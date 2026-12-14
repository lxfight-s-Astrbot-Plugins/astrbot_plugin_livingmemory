"""
插件初始化器
负责插件的初始化逻辑
"""

import asyncio
import time
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.star import Context

from ..storage.conversation_store import ConversationStore
from ..storage.db_migration import DBMigration
from ..storage.sqlite_connection import resolve_journal_mode
from .astrbot_compat import EmbeddingProvider, Provider
from .base.config_manager import ConfigManager
from .base.exceptions import InitializationError, ProviderNotReadyError
from .faiss_async_persist import install_async_persist
from .managers.consolidation_manager import MemoryConsolidationManager
from .managers.conversation_manager import ConversationManager
from .managers.memory_engine import MemoryEngine
from .plugin_initializer_faiss import InitializerFaissMixin
from .plugin_initializer_maintenance import InitializerMaintenanceMixin
from .plugin_initializer_providers import InitializerProvidersMixin
from .processors.memory_processor import MemoryProcessor
from .schedulers.decay_scheduler import DecayScheduler
from .validators.index_maintenance import IndexValidator

FaissVecDB: Any = None

# ── Faiss C++ fopen() 在 Windows 上使用 ANSI codepage ──
# Python 传给 Faiss 的路径是 UTF-8 字节，Windows fopen 期望 ANSI 编码，
# 含非 ASCII 字符的路径（如 C:\Users\<中文名>\...）被解读为乱码 →
# RuntimeError: could not open ... for reading: No such file or directory。
# 通过 monkey-patch faiss.read_index / write_index，经纯 ASCII 临时文件桥接。


class PluginInitializer(
    InitializerFaissMixin,
    InitializerProvidersMixin,
    InitializerMaintenanceMixin,
):
    """插件初始化器"""

    def __init__(self, context: Context, config_manager: ConfigManager, data_dir: str):
        """
        初始化插件初始化器

        Args:
            context: AstrBot上下文
            config_manager: 配置管理器
            data_dir: 插件数据目录路径
        """
        self.context = context
        self.config_manager = config_manager
        self.data_dir = data_dir

        # 组件实例
        self.embedding_provider: EmbeddingProvider | None = None
        self.llm_provider: Provider | None = None
        self.db: Any | None = None
        self.graph_db: Any | None = None
        # FAISS 索引异步落盘器（core/faiss_async_persist.py），随 db/graph_db 创建
        self._index_persisters: list = []
        # _open_vector_storage() 的返回值，运行期刷新配置时复用
        self._storage: dict[str, Any] | None = None
        self.memory_engine: MemoryEngine | None = None
        self.memory_processor: MemoryProcessor | None = None
        self.db_migration: DBMigration | None = None
        self.conversation_manager: ConversationManager | None = None
        self.index_validator: IndexValidator | None = None
        self.decay_scheduler: DecayScheduler | None = None
        self.consolidation_manager: MemoryConsolidationManager | None = None

        # 初始化状态
        self._initialization_complete = False
        self._initialization_lock = asyncio.Lock()
        self._initialization_failed = False
        self._initialization_error: str | None = None
        self._providers_ready = False
        self._provider_check_attempts = 0
        self._max_provider_attempts = 60
        self._retry_task: asyncio.Task | None = None
        self._index_maintenance_task: asyncio.Task | None = None
        self._graph_index_requires_rebuild = False
        self._index_maintenance_status: dict[str, Any] = {
            "state": "idle",
            "reason": "",
            "current": 0,
            "total": 0,
            "message": "",
            "started_at": None,
            "finished_at": None,
            "result": None,
        }

    async def initialize(self) -> bool:
        """
        执行初始化

        Returns:
            bool: 是否初始化成功
        """
        async with self._initialization_lock:
            if self._initialization_complete or self._initialization_failed:
                return self._initialization_complete

        logger.info("LivingMemory 插件开始后台初始化...")

        # 0. 初始化 PromptManager（尽早初始化，供后续组件使用）
        try:
            from .prompts.prompt_manager import init_prompt_manager

            init_prompt_manager(self.data_dir)
        except Exception as e:
            logger.warning(f"PromptManager 初始化失败（不影响核心功能）: {e}")

        try:
            # 1. 等待 Provider 就绪
            if not await self._wait_for_providers_non_blocking():
                missing = []
                if not self.embedding_provider:
                    missing.append(
                        "Embedding Provider（请在 AstrBot 中配置向量嵌入模型）"
                    )
                if not self.llm_provider:
                    missing.append("LLM Provider（请在 AstrBot 中配置语言模型）")
                logger.warning(
                    f"以下 Provider 暂时不可用，将在后台继续尝试: {', '.join(missing)}"
                )
                self._start_retry_task_if_needed()
                return False

            # 2. Provider 就绪，继续完整初始化
            async with self._initialization_lock:
                if self._initialization_complete or self._initialization_failed:
                    return self._initialization_complete
                await self._complete_initialization()
            return True

        except Exception as e:
            logger.error(f"LivingMemory 插件初始化失败: {e}", exc_info=True)
            self._initialization_error = str(e)
            # 清理半初始化资源并交由后台重试，避免瞬态错误永久禁用插件。
            await self.close_storage()
            self._start_retry_task_if_needed()
            return False

    @property
    def is_initialized(self) -> bool:
        """是否已初始化"""
        return self._initialization_complete

    @property
    def is_failed(self) -> bool:
        """是否初始化失败"""
        return self._initialization_failed

    @property
    def error_message(self) -> str | None:
        """错误消息"""
        return self._initialization_error

    async def ensure_initialized(self, timeout: float = 30.0) -> bool:
        """
        确保插件已初始化

        Args:
            timeout: 超时时间（秒）

        Returns:
            bool: 是否初始化成功
        """
        if self._initialization_complete:
            return True

        if self._initialization_failed:
            return False

        # 等待初始化完成
        start_time = time.time()
        while not self._initialization_complete and not self._initialization_failed:
            if time.time() - start_time > timeout:
                logger.error(f"等待插件初始化超时（{timeout}秒）")
                return False
            await asyncio.sleep(0.2)

        return self._initialization_complete

    async def stop_scheduler(self) -> None:
        """停止衰减调度器"""
        if self.decay_scheduler:
            await self.decay_scheduler.stop()
            self.decay_scheduler = None

    async def stop_background_tasks(self) -> None:
        """停止初始化阶段的后台任务（如Provider重试）"""
        if self._index_maintenance_task and not self._index_maintenance_task.done():
            self._index_maintenance_task.cancel()
            try:
                await self._index_maintenance_task
            except asyncio.CancelledError:
                pass
        self._index_maintenance_task = None

        if self._retry_task and not self._retry_task.done():
            self._retry_task.cancel()
            try:
                await self._retry_task
            except asyncio.CancelledError:
                pass
        self._retry_task = None

    async def _complete_initialization(self):
        """完成完整的初始化流程"""
        if self._initialization_complete:
            return

        logger.info("开始完整初始化流程...")
        try:
            storage = await self._open_vector_storage()
            self._storage = storage
            self.db_migration = DBMigration(str(storage["db_path"]))
            if self.config_manager.get("migration_settings.auto_migrate", True):
                await self._check_and_migrate_database()

            await self._init_memory_engine(storage)
            await self._init_conversation_layer(storage)
            await self._init_index_and_scheduling(storage)

            self._initialization_complete = True
            logger.info("LivingMemory 插件初始化成功。")
        except Exception as e:
            logger.error(f"完整初始化流程失败: {e}", exc_info=True)
            raise InitializationError(f"初始化失败: {e}") from e

    async def _open_vector_storage(self) -> dict[str, Any]:
        """校验 Provider、打开 FAISS 存储并安装异步落盘。"""
        data_dir_path = Path(self.data_dir)
        db_path = data_dir_path / "livingmemory.db"
        index_path = data_dir_path / "livingmemory.index"
        graph_doc_path = data_dir_path / "livingmemory_graph_documents.db"
        graph_index_path = data_dir_path / "livingmemory_graph.index"
        graph_memory_enabled = self.config_manager.get("graph_memory.enabled", True)

        if not self.embedding_provider:
            raise ProviderNotReadyError("Embedding Provider 未初始化")
        if not self.llm_provider or not isinstance(self.llm_provider, Provider):
            raise ProviderNotReadyError("LLM Provider 未初始化或类型不正确")

        # 数据目录可能位于 Docker Desktop 共享挂载等不支持 WAL 共享内存的
        # 文件系统上；必须在建立任何 SQLite 连接前确定 journal 策略。
        # FAISS 运行时探测（subprocess）不访问业务库，可与 WAL 探测并行。
        journal_policy = self.config_manager.get(
            "migration_settings.sqlite_journal_mode", "auto"
        )
        _, faiss_vec_db_cls = await asyncio.gather(
            resolve_journal_mode(data_dir_path, preferred_mode=journal_policy),
            asyncio.to_thread(self._load_faiss_vec_db_class),
        )

        # 主库与图谱向量库是两个独立的 SQLite + FAISS 文件，并行加载缩短启动耗时。
        if graph_memory_enabled:
            (
                (self.db, _),
                (
                    self.graph_db,
                    self._graph_index_requires_rebuild,
                ),
            ) = await asyncio.gather(
                self._prepare_faiss_db(faiss_vec_db_cls, db_path, index_path),
                self._prepare_faiss_db(
                    faiss_vec_db_cls, graph_doc_path, graph_index_path
                ),
            )
        else:
            self.db, _ = await self._prepare_faiss_db(
                faiss_vec_db_cls, db_path, index_path
            )
            self.graph_db = None
        # Own both pools before opening either, and let both finish before teardown.
        databases = [self.db, self.graph_db] if graph_memory_enabled else [self.db]
        results = await asyncio.gather(
            *(db.initialize() for db in databases), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        logger.info(f"数据库已初始化。数据目录: {self.data_dir}")

        # 实例级替换 save_index：变更锁 + 线程内直写 + 防抖合并，
        # 避免大索引整文件同步写阻塞事件循环（详见 core/faiss_async_persist.py）
        self._index_persisters = []
        for vec_db in databases:
            # LivingMemory owns keyword search. The unused host FTS would also
            # load the Jieba dictionary in builtin mode on the first write.
            vec_db.document_storage.fts5_available = False
            storage = getattr(vec_db, "embedding_storage", None)
            persister = install_async_persist(storage)
            if persister is not None:
                self._index_persisters.append(persister)

        stopwords_dir = data_dir_path / "stopwords"
        stopwords_dir.mkdir(parents=True, exist_ok=True)
        return {
            "data_dir": data_dir_path,
            "db_path": db_path,
            "graph_doc_path": graph_doc_path,
            "graph_memory_enabled": graph_memory_enabled,
            "stopwords_dir": stopwords_dir,
        }

    async def _init_memory_engine(self, storage: dict[str, Any]) -> None:
        """装配 MemoryEngine 及检索/图谱配置。"""
        memory_engine_config = self._build_memory_engine_config(storage)

        def resolve_rerank_provider():
            provider_id = self.config_manager.get("recall_engine.rerank_provider_id")
            if provider_id:
                return self.context.get_provider_by_id(provider_id)
            return None

        # Embedding 提供商动态解析：AstrBot 保存 Provider 配置后会终止旧实例并
        # 重建，插件缓存的实例会一直带着旧 Key 报错，需在使用前重新解析。
        embedding_provider_id = (
            self.config_manager.get("provider_settings.embedding_provider_id", "") or ""
        )

        def resolve_embedding_provider():
            if embedding_provider_id:
                provider = self._get_provider_by_id(embedding_provider_id, silent=True)
                if isinstance(provider, EmbeddingProvider):
                    return provider
            providers = self.context.get_all_embedding_providers()
            return providers[0] if providers else None

        self.memory_engine = MemoryEngine(
            db_path=str(storage["db_path"]),
            faiss_db=self.db,
            graph_vector_db=self.graph_db,
            llm_provider=self.llm_provider,
            config=memory_engine_config,
            rerank_provider_resolver=resolve_rerank_provider,
            embedding_provider_resolver=resolve_embedding_provider,
        )
        await self.memory_engine.initialize()
        logger.info("MemoryEngine 已初始化")

    def _build_memory_engine_config(self, storage: dict[str, Any]) -> dict[str, Any]:
        """把配置管理器的点路径配置整理成引擎运行期配置。"""
        adapter_instances = {
            item["id"]: item["type"]
            for item in self.context.get_config().get("platform", [])
            if item.get("id")
        }
        adapter_instances.update(
            {
                item.meta().id: item.meta().name
                for item in self.context.platform_manager.get_insts()
            }
        )
        graph_memory_enabled = storage["graph_memory_enabled"]
        get = self.config_manager.get
        return {
            "graph_document_path": str(storage["graph_doc_path"])
            if graph_memory_enabled
            else None,
            "adapter_instances": adapter_instances,
            "rrf_k": get("fusion_strategy.rrf_k", 60),
            "decay_rate": get("importance_decay.decay_rate", 0.01),
            "access_decay_window_days": get(
                "importance_decay.access_decay_window_days", 30.0
            ),
            "access_decay_max_count": get(
                "importance_decay.access_decay_max_count", 10
            ),
            "access_count_decay_multiplier": get(
                "importance_decay.access_count_decay_multiplier", 0.5
            ),
            "protected_importance_threshold": get(
                "importance_decay.protected_importance_threshold", 1.0
            ),
            "importance_weight": get("recall_engine.importance_weight", 1.0),
            "min_importance_for_retrieval": get(
                "recall_engine.min_importance_for_retrieval", 0.0
            ),
            "min_similarity_for_retrieval": get(
                "recall_engine.min_similarity_for_retrieval", 0.0
            ),
            "recent_memory_count": get("recall_engine.recent_memory_count", 0),
            "recent_memory_max_age_hours": get(
                "recall_engine.recent_memory_max_age_hours", 72
            ),
            "memory_type_filter": get("recall_engine.memory_type_filter", "all"),
            "search_cache_enabled": get("recall_engine.search_cache_enabled", True),
            "search_cache_ttl_seconds": get(
                "recall_engine.search_cache_ttl_seconds", 45.0
            ),
            "search_cache_max_size": get("recall_engine.search_cache_max_size", 256),
            "retrieval_timeout_seconds": get(
                "recall_engine.retrieval_timeout_seconds", 10.0
            ),
            "fallback_enabled": get("recall_engine.fallback_to_vector", True),
            "embedding_query_prefix": get("recall_engine.embedding_query_prefix", ""),
            "embedding_doc_prefix": get("recall_engine.embedding_doc_prefix", ""),
            "rerank_enabled": get("recall_engine.rerank_enabled", False),
            "rerank_candidates": get("recall_engine.rerank_candidates", 20),
            "fusion_mode": get("recall_engine.fusion_mode", "score"),
            "fusion_bm25_weight": get("recall_engine.fusion_bm25_weight", 0.5),
            "recall_candidate_multiplier": get(
                "recall_engine.recall_candidate_multiplier", 3
            ),
            "fusion_agreement_bonus": get("recall_engine.fusion_agreement_bonus", 0.25),
            "cleanup_days_threshold": get(
                "forgetting_agent.cleanup_days_threshold", 30
            ),
            "cleanup_importance_threshold": get(
                "forgetting_agent.cleanup_importance_threshold", 0.3
            ),
            "auto_cleanup_enabled": get("forgetting_agent.auto_cleanup_enabled", True),
            "auto_archived_enabled": get(
                "forgetting_agent.auto_archived_enabled", False
            ),
            "stopwords_path": str(storage["stopwords_dir"]),
            "tokenizer": get("recall_engine.tokenizer", "jieba"),
            "graph_memory_enabled": graph_memory_enabled,
            "channel_min_user_slots": get("channel_memory.min_user_slots", 1),
            "channel_min_channel_slots": get("channel_memory.min_channel_slots", 1),
            "channel_include_archived": get("channel_memory.include_archived", False),
            "document_route_weight": get("graph_memory.document_route_weight", 0.65),
            "graph_route_weight": get("graph_memory.graph_route_weight", 0.35),
            "cross_route_bonus": get("graph_memory.cross_route_bonus", 0.08),
            "graph_expansion_limit": get("graph_memory.expansion_limit", 24),
            "graph_expansion_hops": get("graph_memory.expansion_hops", 1),
            "graph_second_hop_weight": get("graph_memory.second_hop_weight", 0.4),
            "dynamic_route_weighting": get(
                "graph_memory.dynamic_route_weighting", True
            ),
            "graph_max_topics": get("graph_memory.max_topics_per_memory", 6),
            "graph_max_participants": get(
                "graph_memory.max_participants_per_memory", 8
            ),
            "graph_max_facts": get("graph_memory.max_facts_per_memory", 8),
            "atom_enabled": get("graph_memory.atom_enabled", True),
            "atom_maintenance_interval_hours": get(
                "graph_memory.atom_maintenance_interval_hours", 24.0
            ),
            "atom_forget_delay_days": get("graph_memory.atom_forget_delay_days", 7.0),
            "atom_purge_delay_days": get("graph_memory.atom_purge_delay_days", 30.0),
            "index_rebuild_batch_size": get("index_rebuild_settings.batch_size", 50),
            "index_rebuild_embedding_batch_size": get(
                "index_rebuild_settings.embedding_batch_size", 8
            ),
            "index_rebuild_tasks_limit": get("index_rebuild_settings.tasks_limit", 1),
            "index_rebuild_max_retries": get("index_rebuild_settings.max_retries", 5),
            "index_rebuild_retry_base_delay": get(
                "index_rebuild_settings.retry_base_delay", 30.0
            ),
            "index_rebuild_batch_delay": get("index_rebuild_settings.batch_delay", 5.0),
            "index_rebuild_request_delay": get(
                "index_rebuild_settings.request_delay", 5.0
            ),
            "index_rebuild_max_failure_ratio": get(
                "index_rebuild_settings.max_failure_ratio", 0.02
            ),
            "profile_enabled": get("profile_settings.enabled", True),
            "profile_max_chars": get("profile_settings.max_chars", 300),
            "profile_min_confidence": get("profile_settings.min_confidence", 0.6),
            "profile_history_limit": get("profile_settings.history_limit", 20),
            "profile_max_pending": get("profile_settings.max_pending", 50),
            "memory_dedup": self.config_manager.get_section("memory_dedup"),
            "trace_settings": {
                "enabled": get("trace_settings.enabled", True),
                "max_records": get("trace_settings.max_records", 50),
                "persist_enabled": get("trace_settings.persist_enabled", False),
                "include_query_text": get("trace_settings.include_query_text", False),
                "max_file_mb": get("trace_settings.max_file_mb", 10),
                "retention_days": get("trace_settings.retention_days", 7),
            },
        }

    def reload_runtime_config(self) -> None:
        """Refresh cached configuration on live runtime components after WebUI updates."""
        if self.memory_engine is not None and self._storage is not None:
            # 必须复用 _open_vector_storage() 返回的字典：_build_memory_engine_config()
            # 按 storage["..."] 取值，直接传 data_dir(Path) 会抛
            # TypeError: 'PosixPath' object is not subscriptable
            new_config = self._build_memory_engine_config(self._storage)
            self.memory_engine.config.update(new_config)
            self.memory_engine.recall_cache.enabled = bool(
                new_config.get("search_cache_enabled", True)
            )
            self.memory_engine.recall_cache.ttl = float(
                new_config.get("search_cache_ttl_seconds", 45.0)
            )
            self.memory_engine.recall_cache.max_size = int(
                new_config.get("search_cache_max_size", 256)
            )
            if self.memory_engine.hybrid_retriever is not None:
                hr = self.memory_engine.hybrid_retriever
                hr.config.update(new_config)
                hr.decay_rate = float(new_config.get("decay_rate", 0.01))
                hr.importance_weight = float(new_config.get("importance_weight", 1.0))
                hr.fallback_enabled = bool(new_config.get("fallback_enabled", True))
                hr.fusion_mode = str(
                    new_config.get("fusion_mode", "score") or "score"
                ).lower()
                hr.fusion_bm25_weight = min(
                    1.0, max(0.0, float(new_config.get("fusion_bm25_weight", 0.5)))
                )
                hr.fusion_agreement_bonus = min(
                    1.0,
                    max(0.0, float(new_config.get("fusion_agreement_bonus", 0.25))),
                )
                hr.candidate_multiplier = max(
                    1,
                    min(
                        10,
                        int(new_config.get("recall_candidate_multiplier", 3) or 1),
                    ),
                )
                hr.rerank_enabled = bool(new_config.get("rerank_enabled", False))
                hr.rerank_candidates = max(
                    2, min(100, int(new_config.get("rerank_candidates", 20) or 20))
                )
                if getattr(hr, "rrf_fusion", None) is not None:
                    hr.rrf_fusion.k = int(new_config.get("rrf_k", 60))
            if self.memory_engine.dual_route_retriever is not None:
                dr = self.memory_engine.dual_route_retriever
                dr.config.update(new_config)
                dr.document_route_weight = max(
                    0.0, float(new_config.get("document_route_weight", 0.65))
                )
                dr.graph_route_weight = max(
                    0.0, float(new_config.get("graph_route_weight", 0.35))
                )
                dr.cross_route_bonus = max(
                    0.0, float(new_config.get("cross_route_bonus", 0.08))
                )
                dr.dynamic_route_weighting = bool(
                    new_config.get("dynamic_route_weighting", True)
                )
            if self.memory_engine.graph_keyword_retriever is not None:
                gkr = self.memory_engine.graph_keyword_retriever
                gkr.config.update(new_config)
                gkr.expansion_hops = max(
                    1, min(2, int(new_config.get("graph_expansion_hops", 1)))
                )
                gkr.expansion_limit = max(
                    1, int(new_config.get("graph_expansion_limit", 24))
                )
                gkr.second_hop_weight = max(
                    0.0,
                    min(1.0, float(new_config.get("graph_second_hop_weight", 0.4))),
                )
            if self.memory_engine.graph_retriever is not None:
                gr = self.memory_engine.graph_retriever
                gr.config.update(new_config)
                gr.decay_rate = float(new_config.get("decay_rate", 0.01))
            if self.memory_engine.profile_manager is not None:
                self.memory_engine.profile_manager.config.update(new_config)
            self.memory_engine._invalidate_search_cache()

        if self.conversation_manager is not None:
            self.conversation_manager.identity_aliases = str(
                self.config_manager.get("access_control.identity_aliases", "") or ""
            )

        if self.memory_processor is not None:
            self.memory_processor.config.update(
                {
                    "min_messages_for_summary": self.config_manager.get(
                        "reflection_engine.min_messages_for_summary", 5
                    ),
                    "max_messages_for_summary": self.config_manager.get(
                        "reflection_engine.max_messages_for_summary", 50
                    ),
                    "filter_trivial_messages": self.config_manager.get(
                        "reflection_engine.filter_trivial_messages", True
                    ),
                    "min_message_length": self.config_manager.get(
                        "reflection_engine.min_message_length", 10
                    ),
                    "llm_stream_mode": self.config_manager.get(
                        "provider_settings.llm_stream_mode", "auto"
                    ),
                    "llm_fallback_provider_ids": self.config_manager.get(
                        "provider_settings.llm_fallback_provider_ids", []
                    ),
                    "llm_call_timeout_seconds": self.config_manager.get(
                        "provider_settings.llm_call_timeout_seconds", 60
                    ),
                }
            )

    async def _init_conversation_layer(self, storage: dict[str, Any]) -> None:
        """初始化会话存储、会话管理器、记忆处理器与整合管理器。"""
        conversation_db_path = storage["data_dir"] / "conversations.db"
        conversation_store = ConversationStore(str(conversation_db_path))

        session_config = self.config_manager.session_manager
        self.conversation_manager = ConversationManager(
            store=conversation_store,
            max_cache_size=session_config.get("max_sessions", 100),
            context_window_size=session_config.get("context_window_size", 50),
            session_ttl=session_config.get("session_ttl", 3600),
            identity_aliases=self.config_manager.get(
                "access_control.identity_aliases", ""
            ),
        )
        await conversation_store.initialize()
        logger.info("ConversationManager 已初始化")

        await self._repair_message_counts(conversation_store)

        # MemoryProcessor 不直接持有 llm_provider 实例引用，而是在每次调用时
        # 通过 AstrBot 上下文动态解析 Provider，避免宿主重建 Provider 后旧实例
        # 的 httpx client 被关闭（"Cannot send a request..."）。
        llm_id = self.config_manager.get("provider_settings.llm_provider_id")
        self.memory_processor = MemoryProcessor(
            self.context,
            llm_provider=llm_id if llm_id else None,
            config={
                "atom_enabled": self.config_manager.get(
                    "graph_memory.atom_enabled", True
                ),
                "include_source_time_tags": self.config_manager.get(
                    "reflection_engine.include_source_time_tags", True
                ),
                "llm_stream_mode": self.config_manager.get(
                    "provider_settings.llm_stream_mode", "auto"
                ),
                "llm_fallback_provider_ids": self.config_manager.get(
                    "provider_settings.llm_fallback_provider_ids", []
                ),
                "llm_call_timeout_seconds": self.config_manager.get(
                    "provider_settings.llm_call_timeout_seconds", 60
                ),
            },
        )
        logger.info("MemoryProcessor 已初始化")

        self.consolidation_manager = MemoryConsolidationManager(
            self.memory_engine,
            self.memory_processor,
            self.config_manager,
        )

    async def _init_index_and_scheduling(self, storage: dict[str, Any]) -> None:
        """Initialize index validator, stopwords, and decay scheduler."""
        self.index_validator = IndexValidator(str(storage["db_path"]), self.db)
        await self._auto_rebuild_index_if_needed()

        decay_rate = self.config_manager.get("importance_decay.decay_rate", 0.01)
        auto_cleanup_enabled = self.config_manager.get(
            "forgetting_agent.auto_cleanup_enabled", True
        )
        consolidation_daily = (
            self.config_manager.get("memory_consolidation.enabled", False)
            and self.config_manager.get("memory_consolidation.trigger", "daily")
            == "daily"
        )
        backup_enabled = self.config_manager.get("backup_settings.enabled", True)
        if not (
            decay_rate > 0
            or auto_cleanup_enabled
            or consolidation_daily
            or (backup_enabled and self.db_migration is not None)
        ):
            return

        scheduler = DecayScheduler(
            memory_engine=self.memory_engine,
            decay_rate=decay_rate,
            data_dir=self.data_dir,
            db_migration=self.db_migration,
            backup_enabled=backup_enabled,
            backup_keep_days=self.config_manager.get("backup_settings.keep_days", 7),
            consolidation_manager=self.consolidation_manager,
        )
        await scheduler.start()
        self.decay_scheduler = scheduler
        logger.info("DecayScheduler 已启动")

    async def shutdown_index_persisters(self) -> None:
        """落盘并停止所有索引异步落盘器（terminate / 重新初始化前调用，幂等）。"""
        persisters = getattr(self, "_index_persisters", None) or []
        self._index_persisters = []
        for persister in persisters:
            try:
                await persister.aclose()
            except Exception:
                logger.warning("关闭索引异步落盘器失败", exc_info=True)

    async def close_storage(self) -> None:
        """Release storage on unload or after an interrupted initialization."""
        self._initialization_complete = False
        try:
            await self.stop_scheduler()
        except Exception:
            logger.warning("Failed to stop scheduler", exc_info=True)
        await self.shutdown_index_persisters()
        self._storage = None
        self.index_validator = None
        self.consolidation_manager = None
        if self.conversation_manager is not None:
            try:
                await self.conversation_manager.store.close()
            except Exception:
                logger.warning("Failed to close conversation storage", exc_info=True)
            self.conversation_manager = None

        if self.memory_engine is not None:
            try:
                await self.memory_engine.close()
                self.graph_db = None
            except Exception:
                logger.warning("关闭 MemoryEngine 失败", exc_info=True)
            self.memory_engine = None

        if self.graph_db is not None:
            try:
                await self.graph_db.close()
            except Exception:
                logger.warning("关闭图 FaissVecDB 失败", exc_info=True)
            self.graph_db = None

        if self.db is not None:
            try:
                await self.db.close()
            except Exception:
                logger.warning("关闭 FaissVecDB 失败", exc_info=True)
            self.db = None

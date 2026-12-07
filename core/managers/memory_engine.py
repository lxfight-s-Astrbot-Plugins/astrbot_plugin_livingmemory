"""
统一记忆引擎 - MemoryEngine
提供统一的记忆管理接口,整合所有底层组件
"""

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any

import aiosqlite

from astrbot.api import logger

from ...storage.atom_store import AtomStore
from ...storage.graph_store import GraphStore
from ...storage.schema import (
    DB_VERSION_SCHEMA_STATEMENTS,
    DOCUMENTS_DOC_ID_INDEX_STATEMENT,
    DOCUMENTS_INDEX_STATEMENTS,
    EXTERNAL_API_SCHEMA_STATEMENTS,
    MIGRATION_STATUS_SCHEMA_STATEMENTS,
    PROFILE_SCHEMA_STATEMENTS,
)
from ...storage.sqlite_connection import open_connection
from ..managers.atom_lifecycle_manager import AtomLifecycleManager
from ..managers.graph_memory_manager import GraphMemoryManager
from ..processors.graph_extractor import GraphExtractor
from ..processors.text_processor import TextProcessor
from ..retrieval.atom_retriever import AtomRetriever
from ..retrieval.bm25_retriever import BM25Retriever
from ..retrieval.dual_route_retriever import DualRouteRetriever
from ..retrieval.graph_keyword_retriever import GraphKeywordRetriever
from ..retrieval.graph_retriever import GraphRetriever
from ..retrieval.graph_vector_retriever import GraphVectorRetriever
from ..retrieval.hybrid_retriever import HybridResult, HybridRetriever
from ..retrieval.memory_index_writer import MemoryIndexWriter
from ..retrieval.recall_trace import TRACE_DIR_NAME, RecallTraceRecorder
from ..retrieval.rrf_fusion import RRFFusion
from ..retrieval.vector_retriever import VectorRetriever
from ..retrieval.vector_search import retrieve_documents
from .adapter_migrator import AdapterMigrator
from .engine_context import EngineService, RecallCache
from .memory_engine_agentic import AgenticRecallService
from .memory_engine_batch import MemoryBatchService
from .memory_engine_crud import MemoryCrudService
from .memory_engine_queries import MemoryQueryService
from .memory_engine_recall import MemoryRecallService
from .memory_engine_stats import MemoryStatsService
from .profile_manager import ProfileManager


class MemoryEngine:
    """
    统一记忆引擎

    整合BM25检索、向量检索和混合检索,提供完整的记忆管理接口。

    主要功能:
    1. 记忆CRUD操作(添加、检索、更新、删除)
    2. 自动化记忆整理和清理
    3. 重要性评估和时间衰减
    4. 会话隔离和统计

    ID管理体系说明：
    ==================
    本系统使用三层存储架构，统一使用整数ID作为主键：

    1. **DocumentStorage (FAISS内部)**
       - 表: documents (SQLite，由SQLAlchemy管理)
       - 主键: id (INTEGER, AUTOINCREMENT) - 这是统一的整数标识符
       - UUID字段: doc_id (TEXT) - FAISS内部使用的UUID字符串
       - 关系: id ←→ doc_id (一对一映射)

    2. **BM25 FTS5索引**
       - 表: livingmemory_memories_fts (SQLite FTS5虚拟表)
       - 字段: doc_id (UNINDEXED) - 引用documents.id的整数
       - 注意: 只存储分词后的内容，metadata从documents表读取

    3. **FAISS向量索引**
       - 存储: EmbeddingStorage (FAISS索引文件)
       - 索引ID: 使用documents.id作为向量的整数索引

    插件对外接口：
    - add_memory() 返回: int (documents.id)
    - search_memories() 返回: HybridResult包含doc_id (int)
    - update_memory(memory_id: int) 参数: documents.id
    - delete_memory(memory_id: int) 参数: documents.id

    同步保证：
    - 添加: 先插入DocumentStorage获取id，再用此id插入BM25和FAISS
    - 更新: 通过vector_retriever更新DocumentStorage (自动同步)
    - 删除: 先删除BM25，再通过FaissVecDB.delete()删除DocumentStorage和向量
    """

    def __init__(
        self,
        db_path: str,
        faiss_db,
        graph_vector_db=None,
        llm_provider=None,
        config: dict[str, Any] | None = None,
        rerank_provider_resolver: Callable[[], Any] | None = None,
        embedding_provider_resolver: Callable[[], Any] | None = None,
    ):
        """
        初始化记忆引擎

        Args:
            db_path: SQLite数据库路径
            faiss_db: FAISS向量数据库实例
            llm_provider: LLM提供者(可选,用于高级功能)
            config: 配置字典,支持以下参数:
                - rrf_k: RRF参数,默认60
                - decay_rate: 时间衰减率,默认0.01
                - importance_weight: 重要性权重,默认1.0
                - min_importance_for_retrieval: 召回最低重要性,默认0.0
                - fallback_enabled: 启用退化机制,默认True
                - cleanup_days_threshold: 清理天数阈值,默认30
                - cleanup_importance_threshold: 清理重要性阈值,默认0.3
                - stopwords_path: 停用词文件路径(可选)
            rerank_provider_resolver: 返回RerankProvider实例的可调用对象(可选)。
                动态解析以适配AstrBot的Provider实例重建,传None时跳过重排序。
            embedding_provider_resolver: 返回当前EmbeddingProvider实例的可调用
                对象(可选)。使用前重新解析以适配AstrBot保存 Provider 配置后的
                实例重建,传None时沿用启动时注入的实例。
        """
        self.db_path = db_path
        self.faiss_db = faiss_db
        self.graph_vector_db = graph_vector_db
        self.llm_provider = llm_provider
        self.config = config or {}
        self.rerank_provider_resolver = rerank_provider_resolver
        self.embedding_provider_resolver = embedding_provider_resolver
        self.graph_enabled = bool(self.config.get("graph_memory_enabled", False))
        self.atom_enabled = bool(
            self.config.get(
                "atom_enabled",
                self.config.get("graph_memory_atom_enabled", True),
            )
        )

        # 确保数据库目录存在
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        # 后台任务跟踪
        self._pending_tasks: set[asyncio.Task] = set()

        # 旧会话运行时迁移（unified_msg_origin 化）：进程内缓存，避免已迁移用户
        # 每次召回都创建后台任务、查 migration_status 或打 INFO 日志。
        self._runtime_migration_finished = False
        self._runtime_migration_flag_loaded = False
        self._runtime_migration_checked_sessions: set[str] = set()
        self._runtime_migration_inflight: set[str] = set()

        # 初始化组件(在initialize中完成)
        self.text_processor = None
        self.bm25_retriever = None
        self.vector_retriever = None
        self.rrf_fusion = None
        self.hybrid_retriever = None
        self.graph_store = None
        self.graph_extractor = None
        self.graph_keyword_retriever = None
        self.graph_vector_retriever = None
        self.graph_retriever = None
        self.graph_memory_manager = None
        self.dual_route_retriever = None
        self.atom_store = None
        self.atom_lifecycle_manager = None
        self.atom_retriever = None
        self.profile_manager: ProfileManager | None = None
        self.db_connection = None
        self._db_write_lock = asyncio.Lock()
        self.recall_cache = RecallCache(
            enabled=bool(self.config.get("search_cache_enabled", True)),
            ttl=float(self.config.get("search_cache_ttl_seconds", 45.0)),
            max_size=int(self.config.get("search_cache_max_size", 256)),
        )
        # 访问统计合并写：同一时间窗口内多次召回只落一次库
        self._access_update_pending: set[int] = set()
        self._access_atom_update_pending: set[int] = set()
        self._access_flush_task: asyncio.Task | None = None
        self.index_maintenance_status: dict[str, Any] = {
            "state": "idle",
            "current": 0,
            "total": 0,
            "message": "",
        }

        # 请求级召回追踪：默认只保留内存环形缓冲，JSONL 落盘需显式开启。
        # 关闭时 search_memories 只读一次 recorder.enabled，不构造 trace 对象。
        self.trace_recorder = RecallTraceRecorder(
            self.config.get("trace_settings"),
            trace_dir=Path(db_path).parent / TRACE_DIR_NAME,
        )

        # 组合式领域服务：以当前引擎实例为显式上下文，替代多重 Mixin 继承。
        self.recall_service = MemoryRecallService(self)
        self.query_service = MemoryQueryService(self)
        self.crud_service = MemoryCrudService(self)
        self.batch_service = MemoryBatchService(self)
        self.stats_service = MemoryStatsService(self)
        self.agentic_service = AgenticRecallService(self)
        self._services: tuple[EngineService, ...] = (
            self.recall_service,
            self.query_service,
            self.crud_service,
            self.batch_service,
            self.stats_service,
            self.agentic_service,
        )

    @property
    def _search_cache(
        self,
    ) -> OrderedDict[tuple[Any, ...], tuple[float, list[HybridResult]]]:
        return self.recall_cache.entries

    @_search_cache.setter
    def _search_cache(
        self, value: OrderedDict[tuple[Any, ...], tuple[float, list[HybridResult]]]
    ) -> None:
        self.recall_cache.entries = value

    @property
    def _search_cache_enabled(self) -> bool:
        return self.recall_cache.enabled

    @_search_cache_enabled.setter
    def _search_cache_enabled(self, value: bool) -> None:
        self.recall_cache.enabled = bool(value)

    @property
    def _search_cache_ttl(self) -> float:
        return self.recall_cache.ttl

    @_search_cache_ttl.setter
    def _search_cache_ttl(self, value: float) -> None:
        self.recall_cache.ttl = float(value)

    @property
    def _search_cache_max_size(self) -> int:
        return self.recall_cache.max_size

    @_search_cache_max_size.setter
    def _search_cache_max_size(self, value: int) -> None:
        self.recall_cache.max_size = int(value)

    @property
    def _search_cache_generation(self) -> int:
        return self.recall_cache.generation

    @_search_cache_generation.setter
    def _search_cache_generation(self, value: int) -> None:
        self.recall_cache.generation = int(value)

    def __getattr__(self, name: str) -> Any:
        services = self.__dict__.get("_services")
        if services is not None:
            for service in services:
                for cls in type(service).__mro__:
                    if cls is EngineService or cls is object:
                        break
                    if name in cls.__dict__:
                        return getattr(service, name)
        raise AttributeError(
            f"'{type(self).__name__}' object has no attribute '{name}'"
        )

    async def initialize(self):
        """初始化引擎：打开数据库、建表、迁移归属、装配文档路与图谱路组件。"""
        await self._open_database()
        await self._create_tables()
        self.profile_manager = ProfileManager(self, self.config)
        await self._migrate_adapter_ownership()
        await self._init_document_route()
        if self.graph_enabled and self.graph_vector_db is not None:
            await self._init_graph_route()

    async def _open_database(self) -> None:
        """打开主连接并应用进程级 journal 策略与忙等超时。"""
        self.db_connection = await open_connection(
            self.db_path, apply_journal_mode=True
        )
        self.db_connection.row_factory = aiosqlite.Row

    def _sync_embedding_provider(self) -> None:
        """把向量库指向宿主当前的 Embedding Provider 实例。

        AstrBot 保存 Provider 配置时会终止旧实例并重建（``ProviderManager.reload``），
        启动时注入的实例因此可能属于已终止的 Provider，继续使用会一直带着旧
        Key 报错，只有重载插件才恢复。解析本身是字典查找，调用开销可忽略。
        """
        resolver = getattr(self, "embedding_provider_resolver", None)
        if resolver is None:
            return
        try:
            provider = resolver()
        except Exception as exc:
            logger.debug(f"[MemoryEngine] 解析 Embedding Provider 失败: {exc}")
            return
        if provider is None:
            return
        for vec_db in (self.faiss_db, self.graph_vector_db):
            if vec_db is None:
                continue
            current = getattr(vec_db, "embedding_provider", None)
            if current is provider:
                continue
            try:
                expected_dim = int(provider.get_dim())
            except Exception:
                expected_dim = 0
            storage = getattr(vec_db, "embedding_storage", None)
            index_dim = int(getattr(getattr(storage, "index", None), "d", 0))
            if expected_dim and index_dim and expected_dim != index_dim:
                logger.warning(
                    f"[MemoryEngine] Embedding Provider 维度已从 {index_dim} 变为 "
                    f"{expected_dim}，现有索引不兼容；请重建索引"
                )
            vec_db.embedding_provider = provider
            logger.info("[MemoryEngine] 已刷新 Embedding Provider 实例")

    async def _migrate_adapter_ownership(self) -> None:
        """为历史记忆补写适配器归属。"""
        self.adapter_migrator = AdapterMigrator(
            self.db_path,
            self.config.get("graph_document_path"),
            self.config.get("adapter_instances"),
        )
        await self.adapter_migrator.migrate()

    async def _init_document_route(self) -> None:
        """装配文本处理、BM25、向量、混合检索与写侧索引维护器。"""
        stopwords_path = self.config.get("stopwords_path")
        self.text_processor = TextProcessor(
            stopwords_path,
            tokenizer=str(self.config.get("tokenizer", "jieba")),
        )
        self.rrf_fusion = RRFFusion(k=self.config.get("rrf_k", 60))

        self.bm25_retriever = BM25Retriever(
            self.db_path, self.text_processor, self.config, cache_reads=True
        )
        # 停用词/jieba 后台预热与 BM25 建表互不依赖，并行初始化缩短冷启动。
        await asyncio.gather(
            self.text_processor.async_init(),
            self.bm25_retriever.initialize(),
        )
        self.vector_retriever = VectorRetriever(self.faiss_db, self.config)
        self.hybrid_retriever = HybridRetriever(
            self.bm25_retriever,
            self.vector_retriever,
            self.rrf_fusion,
            self.config,
            rerank_provider_resolver=self.rerank_provider_resolver,
        )
        self.index_writer = MemoryIndexWriter(
            self.bm25_retriever, self.vector_retriever, self._write_transaction
        )

    async def _init_graph_route(self) -> None:
        """装配图谱存储、原子生命周期与双路检索。"""
        self.graph_store = GraphStore(self.db_path, cache_reads=True)
        await self.graph_store.initialize()

        self.atom_store = AtomStore(
            self.db_path,
            cache_reads=True,
            text_processor=self.text_processor,
        )
        await self.atom_store.initialize()

        if self.atom_enabled:
            self.atom_lifecycle_manager = AtomLifecycleManager(
                self.atom_store, self.config
            )
            self.atom_retriever = AtomRetriever(self.atom_store, self.config)
            await self.atom_lifecycle_manager.start()

        self.graph_extractor = GraphExtractor(self.config)
        self.graph_keyword_retriever = GraphKeywordRetriever(
            self.graph_store,
            self.text_processor,
            self.config,
        )
        self.graph_vector_retriever = GraphVectorRetriever(
            self.graph_vector_db,
            self.config,
        )
        self.graph_retriever = GraphRetriever(
            self.graph_keyword_retriever,
            self.graph_vector_retriever,
            self.rrf_fusion,
            self.config,
        )
        self.graph_memory_manager = GraphMemoryManager(
            self.graph_store,
            self.graph_vector_retriever,
            self.graph_extractor,
        )
        self.dual_route_retriever = DualRouteRetriever(
            self.hybrid_retriever,
            self.graph_retriever,
            self.get_memory,
            self.config,
            memory_batch_loader=partial(retrieve_documents, self.faiss_db),
        )

    async def close(self):
        """关闭数据库连接和清理资源"""
        if self.atom_lifecycle_manager is not None:
            await self.atom_lifecycle_manager.stop()
        if self._pending_tasks:
            for task in self._pending_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*self._pending_tasks, return_exceptions=True)
            self._pending_tasks.clear()
        if self.db_connection:
            try:
                await self._flush_access_updates()
            except (asyncio.CancelledError, Exception):
                logger.warning("关闭前写入访问统计失败", exc_info=True)
            if self.db_connection.in_transaction:
                await self.db_connection.rollback()
            await self.db_connection.close()
        if self.trace_recorder is not None:
            await self.trace_recorder.flush_persist()
        if self.graph_store is not None:
            await self.graph_store.close()
        await self._close_read_connections()
        if self.graph_vector_db is not None:
            await self.graph_vector_db.close()

    async def _close_read_connections(self) -> None:
        """Close reusable retrieval read connections (test doubles are skipped)."""
        for component in (self.atom_store, self.bm25_retriever):
            close = getattr(component, "close", None)
            if close is not None and asyncio.iscoroutinefunction(close):
                await close()

    @asynccontextmanager
    async def _write_transaction(self):
        """串行执行主连接写事务，并保证任何失败都不会残留写锁。"""
        if self.db_connection is None:
            raise RuntimeError("memory database is not initialized")

        async with self._db_write_lock:
            connection = self.db_connection
            if connection.in_transaction:
                await connection.rollback()
            await connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                if connection.in_transaction:
                    await connection.rollback()
                raise
            else:
                try:
                    await connection.commit()
                except BaseException:
                    if connection.in_transaction:
                        await connection.rollback()
                    raise

    def _create_tracked_task(self, coro) -> asyncio.Task:
        """Create and track a background task, auto-discarding on completion."""
        task = asyncio.create_task(coro)
        self._pending_tasks.add(task)
        task.add_done_callback(self._on_background_task_done)
        return task

    def _on_background_task_done(self, task: asyncio.Task) -> None:
        """取回后台任务异常并记录，避免静默失败。"""
        self._pending_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(f"[MemoryEngine] 后台任务失败: {exc}", exc_info=exc)

    async def _create_tables(self):
        """创建数据库表

        注意：documents 表主要由 FAISS 的 DocumentStorage 类创建和管理。
        这里使用 CREATE TABLE IF NOT EXISTS 确保兼容性：
        - 如果 FAISS 已创建，不会重复创建（IF NOT EXISTS）
        - 如果 FAISS 未创建（极端情况），插件仍能正常工作
        - 插件需要直接操作此表进行高频更新（如访问时间）
        """
        async with self._write_transaction() as connection:
            await self._drop_legacy_documents_fts_triggers(connection)

            # documents表 - 与FAISS共享，IF NOT EXISTS确保不重复创建
            await connection.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id TEXT,
                text TEXT NOT NULL,
                metadata TEXT DEFAULT '{}',
                created_at TEXT,
                updated_at TEXT
            )
        """)

            # 兼容旧版插件创建的简化 documents 表，确保 FAISS DocumentStorage 所需字段存在
            cursor = await connection.execute("PRAGMA table_info(documents)")
            column_rows = await cursor.fetchall()
            existing_columns = {row[1] for row in column_rows}

            missing_columns = []
            if "doc_id" not in existing_columns:
                await connection.execute("ALTER TABLE documents ADD COLUMN doc_id TEXT")
                missing_columns.append("doc_id")
            if "created_at" not in existing_columns:
                await connection.execute(
                    "ALTER TABLE documents ADD COLUMN created_at TEXT"
                )
                missing_columns.append("created_at")
            if "updated_at" not in existing_columns:
                await connection.execute(
                    "ALTER TABLE documents ADD COLUMN updated_at TEXT"
                )
                missing_columns.append("updated_at")

            if missing_columns:
                logger.warning(
                    "[MemoryEngine] 检测到旧版 documents 表结构，已补齐字段: "
                    f"{', '.join(missing_columns)}"
                )

            # SQLite builds can round JSON floats differently. Rebuild these
            # expression indexes before any writes to an existing documents table.
            for statement in DOCUMENTS_INDEX_STATEMENTS:
                await connection.execute(statement)
            for statement in MIGRATION_STATUS_SCHEMA_STATEMENTS:
                await connection.execute(statement)
            source_id = (
                await connection.execute_fetchall("SELECT sqlite_source_id()")
            )[0][0]
            # Use a new key so the earlier timestamp-only repair runs again.
            float_index_key = "document_float_indexes_sqlite_source"
            previous_source = await connection.execute_fetchall(
                "SELECT value FROM migration_status WHERE key = ?",
                (float_index_key,),
            )
            if not previous_source or previous_source[0][0] != source_id:
                await connection.execute("REINDEX main.idx_doc_create_time")
                await connection.execute("REINDEX main.idx_doc_last_access_metadata")
                await connection.execute("REINDEX main.idx_doc_importance_metadata")
                await connection.execute(
                    """
                    INSERT INTO migration_status (key, value, updated_at)
                    VALUES (?, ?, datetime('now'))
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (float_index_key, source_id),
                )

            # 回填旧数据，避免 doc_id/timestamp 缺失导致删除与展示异常
            await connection.execute("""
            UPDATE documents
            SET doc_id = 'legacy-' || id
            WHERE doc_id IS NULL OR TRIM(doc_id) = ''
        """)
            await connection.execute("""
            UPDATE documents
            SET created_at = datetime('now')
            WHERE created_at IS NULL OR TRIM(CAST(created_at AS TEXT)) = ''
        """)
            await connection.execute("""
            UPDATE documents
            SET updated_at = COALESCE(created_at, datetime('now'))
            WHERE updated_at IS NULL OR TRIM(CAST(updated_at AS TEXT)) = ''
        """)

            await connection.execute(DOCUMENTS_DOC_ID_INDEX_STATEMENT)
            for statement in PROFILE_SCHEMA_STATEMENTS:
                await connection.execute(statement)

            await connection.execute("""
            CREATE TABLE IF NOT EXISTS memory_sources (
                memory_id INTEGER PRIMARY KEY,
                source_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)

            # 版本管理表：与 DBMigration 共用同一份 DDL
            for statement in DB_VERSION_SCHEMA_STATEMENTS:
                await connection.execute(statement)
            for statement in EXTERNAL_API_SCHEMA_STATEMENTS:
                await connection.execute(statement)

            # 检查是否需要初始化版本信息
            cursor = await connection.execute("SELECT COUNT(*) FROM db_version")
            version_result = await cursor.fetchone()
            version_count = version_result[0] if version_result else 0

            if version_count == 0:
                # 全新数据库，设置初始版本为最新迁移版本
                from datetime import datetime, timezone

                from ...storage.db_migration import DBMigration

                await connection.execute(
                    """
                    INSERT INTO db_version (version, description, migrated_at, migration_duration_seconds)
                    VALUES (?, ?, ?, ?)
                """,
                    (
                        DBMigration.CURRENT_VERSION,
                        "初始版本 - 当前架构",
                        datetime.now(timezone.utc).isoformat(),
                        0.0,
                    ),
                )

                logger.info(f"已初始化数据库版本信息: v{DBMigration.CURRENT_VERSION}")

    # ==================== 核心记忆操作 ====================

    # ==================== 高级功能 ====================

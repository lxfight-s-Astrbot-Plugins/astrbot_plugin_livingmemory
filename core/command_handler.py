"""
命令处理器
负责处理插件命令
"""

import asyncio
import os
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult

from .base.config_manager import ConfigManager
from .base.exceptions import LowQualityMemoryError
from .base.usage_metrics import get_usage_snapshot
from .command_handler_diag import DiagnosticsCommandMixin
from .command_handler_external import ExternalApiCommandMixin
from .command_handler_maintenance import MaintenanceCommandMixin
from .i18n_backend import t, t_list
from .managers.conversation_manager import ConversationManager
from .managers.memory_engine import MemoryEngine
from .memory_scope import (
    is_event_memory_allowed,
    resolve_channel_memory_scope,
    resolve_event_memory_access,
    resolve_memory_scope,
)
from .memory_source import serialize_source_messages
from .models.conversation_models import SummaryCommittedCancelled
from .retrieval.recall_trace import trace_request_context
from .validators.index_maintenance import IndexValidator


class CommandHandler(
    ExternalApiCommandMixin,
    DiagnosticsCommandMixin,
    MaintenanceCommandMixin,
):
    """命令处理器"""

    def __init__(
        self,
        context,
        config_manager: ConfigManager,
        memory_engine: MemoryEngine | None,
        conversation_manager: ConversationManager | None,
        index_validator: IndexValidator | None,
        memory_processor=None,
        initialization_status_callback=None,
    ):
        """
        初始化命令处理器

        Args:
            context: AstrBot Context
            config_manager: 配置管理器
            memory_engine: 记忆引擎
            conversation_manager: 会话管理器
            index_validator: 索引验证器
            memory_processor: 记忆处理器（用于手动总结）
            initialization_status_callback: 初始化状态回调函数
        """
        self.context = context
        self.config_manager = config_manager
        self.memory_engine = memory_engine
        self.conversation_manager = conversation_manager
        self.index_validator = index_validator
        self._memory_processor = memory_processor
        self.get_initialization_status = initialization_status_callback

    @staticmethod
    def _format_error_message(
        action: str, error: Exception, suggestions: list[str] | None = None
    ) -> str:
        """Format user-facing error message with actionable hints."""
        message = [
            t("error.format.action_failed", action=action),
            t("error.format.details", error=error),
        ]
        if suggestions:
            message.append("")
            message.append(t("error.format.suggestions"))
            for index, suggestion in enumerate(suggestions, start=1):
                message.append(
                    t(
                        "error.format.suggestion_item",
                        index=index,
                        suggestion=suggestion,
                    )
                )
        return "\n".join(message)

    async def handle_status(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem status 命令"""
        try:
            engine = self.memory_engine
            if engine is None:
                raise RuntimeError("MemoryEngine 未初始化")
            stats = await engine.get_statistics()

            # 格式化时间
            last_update = t("common.never")
            if stats.get("newest_memory"):
                last_update = datetime.fromtimestamp(stats["newest_memory"]).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )

            # 计算数据库大小
            db_size = 0.0
            if os.path.exists(engine.db_path):
                db_size = os.path.getsize(engine.db_path) / (1024 * 1024)

            session_count = len(stats.get("sessions", {}))

            message = t(
                "status.report",
                total=stats["total_memories"],
                session_count=session_count,
                last_update=last_update,
                db_size=db_size,
            )

            usage = get_usage_snapshot()
            message += t(
                "status.usage",
                calls=usage["calls"],
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                fallback_calls=usage.get("fallback_calls", 0),
            )

            maintenance = stats.get("index_maintenance") or {}
            maintenance_state = str(maintenance.get("state") or "idle")
            if maintenance_state not in {"idle", "ready"}:
                message += t(
                    "status.index_maintenance",
                    state=maintenance_state,
                    current=int(maintenance.get("current", 0) or 0),
                    total=int(maintenance.get("total", 0) or 0),
                    message=str(maintenance.get("message") or ""),
                )

            yield event.plain_result(message)
        except Exception as e:
            logger.error(f"获取状态失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("status.action_name"),
                    e,
                    t_list("error.suggestions.status"),
                )
            )

    async def handle_search(
        self, event: AstrMessageEvent, query: str, k: int = 5
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem search 命令"""
        # 输入验证
        if not query or not query.strip():
            yield event.plain_result(t("search.query_empty"))
            return

        # 限制k的范围为1-100
        k = max(1, min(k, 100))

        # 与召回、反思、Agent 工具共用同一套白名单/人格/作用域解析，
        # 避免 global/user 作用域下命令搜不到数据。
        access = await resolve_event_memory_access(
            self.config_manager, self.context, event
        )
        if not access.allowed:
            yield event.plain_result(t("search.access_denied"))
            return

        try:
            engine = self.memory_engine
            if engine is None:
                raise RuntimeError("MemoryEngine 未初始化")
            # /lmem search 属于检索：人格隔离只由 recall_persona_id 决定。
            with trace_request_context(
                session_id=event.unified_msg_origin,
                scope=access.scope,
                persona_id=access.recall_persona_id,
            ):
                search_kwargs: dict[str, Any] = {
                    "query": query.strip(),
                    "k": k,
                    "session_id": access.scope,
                    "persona_id": access.recall_persona_id,
                }
                # 解耦模式与频道记忆会带来附加作用域；无附加作用域时保持原调用形态。
                if access.extra_read_scopes:
                    search_kwargs["extra_scopes"] = access.extra_read_scopes
                results = await engine.search_memories(**search_kwargs)

            if not results:
                yield event.plain_result(t("search.no_results", query=query))
                return

            message = t("search.header", count=len(results))
            for i, result in enumerate(results, 1):
                score = result.final_score
                content = (
                    result.content[:100] + "..."
                    if len(result.content) > 100
                    else result.content
                )
                raw_breakdown = getattr(result, "score_breakdown", {})
                breakdown = raw_breakdown if isinstance(raw_breakdown, dict) else {}
                message += t(
                    "search.item.score",
                    index=i,
                    score=score,
                    content=content,
                )
                message += t("search.item.id", id=result.doc_id)
                message += t(
                    "search.item.breakdown",
                    doc_kw=breakdown.get("document_keyword_score", 0.0),
                    doc_vec=breakdown.get("document_vector_score", 0.0),
                    graph_kw=breakdown.get("graph_keyword_score", 0.0),
                    graph_vec=breakdown.get("graph_vector_score", 0.0),
                )

            yield event.plain_result(message)
        except Exception as e:
            logger.error(f"搜索失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("search.action_name"),
                    e,
                    t_list("error.suggestions.search"),
                )
            )

    async def handle_forget(
        self, event: AstrMessageEvent, doc_id: int
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem forget 命令"""
        # 输入验证
        if doc_id < 0:
            yield event.plain_result(t("forget.id_invalid"))
            return

        try:
            engine = self.memory_engine
            if engine is None:
                raise RuntimeError("MemoryEngine 未初始化")
            success = await engine.delete_memory(doc_id)
            if success:
                yield event.plain_result(t("forget.success", id=doc_id))
            else:
                yield event.plain_result(t("forget.not_found", id=doc_id))
        except Exception as e:
            logger.error(f"删除失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("forget.action_name"),
                    e,
                    t_list("error.suggestions.forget"),
                )
            )

    async def handle_webui(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem webui 命令"""
        yield event.plain_result(t("webui.guide"))

    async def handle_summarize(
        self, event: AstrMessageEvent, message_count: int | None = None
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem summarize 命令 - 立即触发记忆总结"""
        session_id = event.unified_msg_origin
        try:
            if not is_event_memory_allowed(self.config_manager, event):
                logger.debug("当前事件不在记忆白名单中，跳过手动总结")
                yield event.plain_result(t("summarize.access_denied"))
                return

            manager = self.conversation_manager
            engine = self.memory_engine
            processor = self._memory_processor
            if manager is None:
                raise RuntimeError("ConversationManager 未初始化")
            if engine is None:
                raise RuntimeError("MemoryEngine 未初始化")
            if processor is None:
                raise RuntimeError("MemoryProcessor 未初始化")
            requested_count = None
            if message_count is not None:
                try:
                    requested_count = int(message_count)
                except (TypeError, ValueError):
                    requested_count = 0
                if requested_count < 2:
                    yield event.plain_result(t("summarize.invalid_count"))
                    return
            (
                revision,
                last_summarized_index,
                actual_count,
                history_messages,
            ) = await manager.manual_summary_window(session_id, requested_count)

            unsummarized = actual_count - last_summarized_index

            if unsummarized < 2:
                yield event.plain_result(
                    t(
                        "summarize.no_new",
                        total=actual_count,
                        index=last_summarized_index,
                    )
                )
                return

            yield event.plain_result(
                t(
                    "summarize.starting",
                    start=last_summarized_index,
                    end=actual_count,
                    count=unsummarized,
                )
            )

            if not history_messages:
                yield event.plain_result(t("summarize.fetch_failed"))
                return

            # 获取 persona_id
            from .utils import get_persona_id

            persona_id = await get_persona_id(self.context, event)
            memory_scope = (
                resolve_channel_memory_scope(self.config_manager, event)
                or resolve_memory_scope(self.config_manager, event)
                or session_id
            )

            # 判断是否群聊
            is_group_chat = bool(history_messages[0].group_id)
            if not is_group_chat and "GroupMessage" in session_id:
                is_group_chat = True

            content: str = ""
            metadata: dict[str, Any] = {}
            importance: float = 0.0
            for attempt in range(2):
                try:
                    (
                        content,
                        metadata,
                        importance,
                    ) = await processor.process_conversation(
                        messages=history_messages,
                        is_group_chat=is_group_chat,
                        persona_id=persona_id,
                    )
                    break
                except LowQualityMemoryError as exc:
                    if attempt == 0:
                        logger.warning(
                            f"[{session_id}] 手动总结质量未达标，自动重试一次: {exc}"
                        )
                        continue
                    raise

            if await manager.get_session_revision(session_id) != revision:
                yield event.plain_result(t("summarize.changed"))
                return

            atoms = processor.classify_atoms_from_metadata(
                metadata=metadata,
                parent_importance=importance,
                session_id=memory_scope,
                persona_id=persona_id,
            )

            metadata["source_window"] = {
                "session_id": session_id,
                "start_index": last_summarized_index,
                "end_index": actual_count,
                "message_count": actual_count - last_summarized_index,
                "triggered_by": "manual",
            }
            metadata["source_session_id"] = session_id
            profile_updates = metadata.pop("profile_updates", []) or []

            memory_id = await engine.add_memory(
                content=content,
                session_id=memory_scope,
                persona_id=persona_id,
                importance=importance,
                metadata=metadata,
                atoms=atoms,
                source_messages=(
                    serialize_source_messages(history_messages)
                    if importance
                    >= float(
                        self.config_manager.get(
                            "reflection_engine.source_retention_importance_threshold",
                            0.8,
                        )
                    )
                    else None
                ),
            )

            try:
                committed = await manager.commit_summary_cursor(
                    session_id,
                    history_messages[-1],
                    revision,
                    require_progress=requested_count is None,
                )
            except SummaryCommittedCancelled:
                raise
            except (asyncio.CancelledError, Exception):
                await engine.delete_memory(memory_id)
                raise
            if not committed:
                await engine.delete_memory(memory_id)
                yield event.plain_result(t("summarize.changed"))
                return

            if (
                profile_updates
                and memory_id is not None
                and engine.profile_manager is not None
            ):
                await engine.profile_manager.apply_summary_updates(
                    memory_scope,
                    persona_id,
                    history_messages,
                    profile_updates,
                    memory_id,
                    "manual_summary",
                )

            topics = ", ".join(metadata.get("topics", [])) or t("common.none")
            yield event.plain_result(
                t(
                    "summarize.success",
                    importance=importance,
                    topics=topics,
                    count=actual_count,
                )
            )

        except Exception as e:
            logger.error(f"手动触发记忆总结失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("summarize.action_name"),
                    e,
                    t_list("error.suggestions.summarize"),
                )
            )

    async def handle_help(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem help 命令"""
        message = t("help.text")
        yield event.plain_result(message)

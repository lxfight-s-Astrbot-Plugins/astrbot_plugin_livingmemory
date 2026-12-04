"""
命令处理器
负责处理插件命令
"""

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
    resolve_event_memory_access,
    resolve_memory_scope,
)
from .memory_source import serialize_source_messages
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
            stats = await self.memory_engine.get_statistics()

            # 格式化时间
            last_update = t("common.never")
            if stats.get("newest_memory"):
                last_update = datetime.fromtimestamp(stats["newest_memory"]).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )

            # 计算数据库大小
            db_size = 0.0
            if os.path.exists(self.memory_engine.db_path):
                db_size = os.path.getsize(self.memory_engine.db_path) / (1024 * 1024)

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
                results = await self.memory_engine.search_memories(**search_kwargs)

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
            success = await self.memory_engine.delete_memory(doc_id)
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

            # 获取当前消息数和总结进度
            actual_count = await self.conversation_manager.store.get_message_count(
                session_id
            )
            last_summarized_index = (
                await self.conversation_manager.get_session_metadata(
                    session_id, "last_summarized_index", 0
                )
            )
            try:
                last_summarized_index = int(last_summarized_index)
            except (TypeError, ValueError):
                last_summarized_index = 0

            if message_count is not None:
                try:
                    requested_count = int(message_count)
                except (TypeError, ValueError):
                    requested_count = 0
                if requested_count < 2:
                    yield event.plain_result(t("summarize.invalid_count"))
                    return
                last_summarized_index = max(0, actual_count - requested_count)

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

            history_messages = await self.conversation_manager.get_messages_range(
                session_id=session_id,
                start_index=last_summarized_index,
                end_index=actual_count,
            )

            if not history_messages:
                yield event.plain_result(t("summarize.fetch_failed"))
                return

            # 获取 persona_id
            from .utils import get_persona_id

            persona_id = await get_persona_id(self.context, event)
            memory_scope = (
                resolve_memory_scope(self.config_manager, event) or session_id
            )

            # 判断是否群聊
            is_group_chat = bool(
                history_messages[0].group_id if history_messages else False
            )
            if not is_group_chat and "GroupMessage" in session_id:
                is_group_chat = True

            for attempt in range(2):
                try:
                    (
                        content,
                        metadata,
                        importance,
                    ) = await self._memory_processor.process_conversation(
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

            atoms = self._memory_processor.classify_atoms_from_metadata(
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

            memory_id = await self.memory_engine.add_memory(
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

            if profile_updates and memory_id is not None:
                await self._apply_manual_profile_updates(
                    memory_scope,
                    persona_id,
                    profile_updates,
                    memory_id,
                )

            await self.conversation_manager.update_session_metadata(
                session_id, "last_summarized_index", actual_count
            )
            await self.conversation_manager.update_session_metadata(
                session_id, "pending_summary", None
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

    async def _apply_manual_profile_updates(
        self,
        memory_scope: str,
        persona_id,
        updates: list,
        memory_id: int,
    ) -> None:
        """Apply profile updates produced by a manual summary.

        Args:
            memory_scope: Resolved memory scope.
            persona_id: Persona id of the summary.
            updates: Normalised profile updates from the summary metadata.
            memory_id: Memory written by this manual summary (evidence id).
        """
        manager = getattr(self.memory_engine, "profile_manager", None)
        if manager is None:
            return
        try:
            result = await manager.apply_updates(
                memory_scope,
                persona_id,
                updates,
                evidence_memory_ids=[int(memory_id)],
                source="manual_summary",
            )
        except Exception:
            logger.warning(
                "手动总结的用户档案更新失败（不影响记忆入库）", exc_info=True
            )
            return
        logger.info(
            "手动总结的用户档案更新: applied=%s, pending=%s, version=%s",
            result.get("applied", 0),
            result.get("pending", 0),
            result.get("version"),
        )

    async def handle_help(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem help 命令"""
        message = t("help.text")
        yield event.plain_result(message)

"""维护、重建与迁移子命令（``rebuild-index`` / ``rebuild-graph`` / ``migrate-scope`` / ``reset`` / ``cleanup``）。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult

from .astrbot_compat import get_conversations_manager
from .i18n_backend import t, t_list
from .managers.scope_migrator import ScopeMigrator
from .memory_scope import (
    GLOBAL_MEMORY_SCOPE,
    resolve_user_memory_scope,
)

if TYPE_CHECKING:
    from .base.config_manager import ConfigManager
    from .managers.conversation_manager import ConversationManager
    from .managers.memory_engine import MemoryEngine
    from .validators.index_maintenance import IndexValidator


class MaintenanceCommandMixin:
    """索引维护、图谱重建、作用域迁移、重置与清理子命令处理。"""

    if TYPE_CHECKING:
        context: Any
        config_manager: ConfigManager
        memory_engine: MemoryEngine | None
        conversation_manager: ConversationManager | None
        index_validator: IndexValidator | None

        @staticmethod
        def _format_error_message(
            action: str, error: Exception, suggestions: list[str] | None = None
        ) -> str: ...

    async def handle_rebuild_index(
        self, event: AstrMessageEvent, mode: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem rebuild-index 命令"""
        try:
            yield event.plain_result(t("rebuild_index.checking"))

            # 索引维护单入口：直接重建/补写，不再预先做全表一致性比对
            if self.index_validator is None:
                raise RuntimeError("IndexValidator 未初始化")
            result = await self.index_validator.rebuild_indexes(
                self.memory_engine, force_full_vector=mode == "full"
            )

            if result["success"]:
                partial_notice = ""
                if result.get("partial"):
                    partial_notice = t(
                        "rebuild_index.partial_notice",
                        ratio=result.get("failure_ratio", 0),
                    )
                switched_str = (
                    t("common.yes") if result.get("switched") else t("common.no")
                )
                result_msg = t(
                    "rebuild_index.result_template",
                    success=result["processed"],
                    failed=result["errors"],
                    total=result["total"],
                    vector_mode=result.get("vector_mode", "unknown"),
                    switched=switched_str,
                    partial_notice=partial_notice,
                )
                yield event.plain_result(result_msg)
            else:
                yield event.plain_result(
                    t(
                        "rebuild_index.failed",
                        message=result.get("message", t("common.unknown_error")),
                    )
                )

        except Exception as e:
            logger.error(f"重建索引失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("rebuild_index.action_name"),
                    e,
                    t_list("error.suggestions.rebuild_index"),
                )
            )

    def _resolve_target_scope(self, event: AstrMessageEvent, raw: str) -> str:
        """把用户输入解析为目标/来源作用域。

        ``global`` / ``session`` / ``user`` 为关键字，分别解析为全局作用域、
        当前会话的 unified_msg_origin、以及基于当前事件身份构造的用户作用域；
        其余输入按字面作用域原样使用（便于迁移到自定义作用域）。

        ``user`` 需要传入 ``config_manager`` 才能应用 ``access_control.identity_aliases``，
        否则算出的作用域与运行时实际读写的作用域不一致，迁移后的数据仍然失联。
        """
        value = (raw or "").strip()
        if not value:
            return ""

        key = value.casefold()
        if key == "global":
            return GLOBAL_MEMORY_SCOPE
        if key == "session":
            return str(getattr(event, "unified_msg_origin", "") or "")
        if key == "user":
            return resolve_user_memory_scope(self.config_manager, event)
        return value

    def _scope_migration_backup_path(self) -> Path:
        """迁移备份路径：数据库同级 backups 目录，带微秒时间戳避免同秒冲突。"""
        db_path = Path(getattr(self.memory_engine, "db_path", "livingmemory.db"))
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        return db_path.parent / "backups" / f"scope_migration_{stamp}.db"

    async def handle_migrate_scope(
        self,
        event: AstrMessageEvent,
        target: str = "",
        action: str = "",
        source: str = "",
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem migrate-scope 命令。

        用法::

            /lmem migrate-scope <target> [apply] [source]

        AstrBot 的命令过滤器按位置解析参数并丢弃空 token
        （``astrbot/core/star/filter/command.py``），因此 ``apply`` 必须排在可选
        ``source`` 之前：``/lmem migrate-scope global apply`` 才是批量执行，
        ``/lmem migrate-scope global apply <source>`` 仅迁移指定来源。

        默认仅预览（dry-run），传 ``apply`` 才真正写库（写库前自动备份）；第二步
        也接受 ``dry-run`` 以显式预览。``source`` 传 ``all`` / ``*`` / ``-`` 表示
        全部来源，其余按 ``global`` / ``session`` / ``user`` 关键字或字面作用域解析。
        """
        try:
            resolved = self._resolve_target_scope(event, target)
            if not resolved:
                yield event.plain_result(t("migrate_scope.usage"))
                return

            mode = (action or "").strip().casefold()
            if mode in {"apply", "yes", "confirm"}:
                apply_changes = True
            elif mode in {"", "dry-run", "dry_run", "preview"}:
                apply_changes = False
            else:
                # 旧参数顺序或拼写错误：给出正确用法，避免被误当成 source 过滤
                yield event.plain_result(t("migrate_scope.usage"))
                return

            raw_source = (source or "").strip()
            if raw_source.casefold() in {"", "all", "*", "-"}:
                source_scope = None
            else:
                source_scope = self._resolve_target_scope(event, raw_source)

            db_connection = getattr(self.memory_engine, "db_connection", None)
            # 图向量文档在独立库里，检索按 metadata.session_id 过滤，必须一起迁移
            graph_doc_path = getattr(
                getattr(self.memory_engine, "graph_vector_db", None),
                "doc_store_path",
                None,
            )
            if not isinstance(graph_doc_path, (str, Path)):
                graph_doc_path = None
            migrator = ScopeMigrator(db_connection, graph_doc_path=graph_doc_path)
            breakdown = await migrator.survey()
            plan = await migrator.plan(resolved, source=source_scope)

            scopes_detail = "\n".join(
                t(
                    "migrate_scope.scope_line",
                    scope=scope or t("migrate_scope.empty_scope"),
                    documents=breakdown.documents.get(scope, 0),
                    atoms=breakdown.atoms.get(scope, 0),
                    graph_entries=breakdown.graph_entries.get(scope, 0),
                    profiles=breakdown.profiles.get(scope, 0),
                    graph_vectors=breakdown.graph_vectors.get(scope, 0),
                )
                for scope in breakdown.scopes
            )
            yield event.plain_result(
                t(
                    "migrate_scope.survey",
                    scopes=scopes_detail,
                    total=breakdown.total,
                )
            )
            if breakdown.missing_tables:
                yield event.plain_result(
                    t(
                        "migrate_scope.missing_tables",
                        tables=", ".join(breakdown.missing_tables),
                    )
                )

            if plan.is_noop:
                if source_scope is not None:
                    # 来源过滤没命中，与"全部记录已在目标作用域"是两回事，不能混报
                    yield event.plain_result(
                        t(
                            "migrate_scope.source_matched_nothing",
                            target=resolved,
                            source=source_scope,
                        )
                    )
                else:
                    yield event.plain_result(
                        t("migrate_scope.nothing_to_do", target=resolved)
                    )
                return

            impact_detail = "\n".join(
                t(
                    "migrate_scope.impact_line",
                    scope=scope or t("migrate_scope.empty_scope"),
                    count=count,
                )
                for scope, count in sorted(plan.by_source.items())
            )
            yield event.plain_result(
                t(
                    "migrate_scope.plan",
                    target=resolved,
                    documents=plan.documents,
                    atoms=plan.atoms,
                    graph_entries=plan.graph_entries,
                    profiles=plan.profiles,
                    graph_vectors=plan.graph_vectors,
                    total=plan.total,
                    source=source_scope or t("migrate_scope.any_source"),
                    impact=impact_detail,
                )
            )

            if not apply_changes:
                yield event.plain_result(t("migrate_scope.dry_run_hint"))
                return

            result = await migrator.execute(
                plan, backup_path=self._scope_migration_backup_path()
            )
            yield event.plain_result(
                t(
                    "migrate_scope.done",
                    target=result.target,
                    documents=result.documents,
                    atoms=result.atoms,
                    graph_entries=result.graph_entries,
                    profiles=result.profiles,
                    graph_vectors=result.graph_vectors,
                    total=result.total,
                    backup=result.backup_path or t("common.never"),
                )
            )
            if result.remaining:
                yield event.plain_result(
                    t(
                        "migrate_scope.remaining_notice",
                        target=result.target,
                        remaining=result.remaining,
                    )
                )
            yield event.plain_result(t("migrate_scope.rebuild_hint"))

        except Exception as e:
            logger.error(f"作用域迁移失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("migrate_scope.action_name"),
                    e,
                    t_list("error.suggestions.migrate_scope"),
                )
            )

    async def handle_rebuild_graph(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem rebuild-graph 命令"""
        try:
            if self.memory_engine is None:
                raise RuntimeError("MemoryEngine 未初始化")
            yield event.plain_result(t("rebuild_graph.starting"))
            result = await self.memory_engine.rebuild_graph_index()
            yield event.plain_result(
                t(
                    "rebuild_graph.success",
                    rebuilt=result.get("rebuilt", 0),
                    skipped=result.get("skipped", 0),
                )
            )
        except Exception as e:
            logger.error(f"重建图记忆失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("rebuild_graph.action_name"),
                    e,
                    t_list("error.suggestions.rebuild_graph"),
                )
            )

    async def handle_reset(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem reset 命令"""
        session_id = event.unified_msg_origin
        try:
            if self.conversation_manager is None:
                raise RuntimeError("ConversationManager 未初始化")
            await self.conversation_manager.clear_session(session_id)
            message = t("reset.success")
            yield event.plain_result(message)
        except Exception as e:
            logger.error(f"手动重置记忆上下文失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("reset.action_name"),
                    e,
                    t_list("error.suggestions.reset"),
                )
            )

    async def handle_cleanup(
        self, event: AstrMessageEvent, dry_run: bool = False
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem cleanup 命令 - 清理 AstrBot 历史消息中的记忆注入片段"""
        session_id = event.unified_msg_origin
        try:
            mode_text = t("cleanup.mode_preview") if dry_run else t("cleanup.mode_exec")
            yield event.plain_result(t("cleanup.starting", mode_text=mode_text))

            # 检查 context 是否可用
            conv_mgr = get_conversations_manager(self.context)
            if not conv_mgr:
                yield event.plain_result(t("cleanup.context_unavailable"))
                return

            # 获取当前对话 ID
            cid = await conv_mgr.get_curr_conversation_id(session_id)
            if not cid:
                yield event.plain_result(t("cleanup.no_history"))
                return

            # 获取对话历史
            conversation = await conv_mgr.get_conversation(session_id, cid)
            if not conversation or not conversation.history:
                yield event.plain_result(t("cleanup.empty_history"))
                return

            # 清理历史消息中的记忆注入片段
            import json
            import re

            from .base.constants import MEMORY_INJECTION_FOOTER, MEMORY_INJECTION_HEADER

            # 解析 history（字符串格式）
            try:
                history = json.loads(conversation.history)
            except json.JSONDecodeError:
                yield event.plain_result(t("cleanup.parse_failed"))
                return

            # 统计信息
            stats = {
                "scanned": len(history),
                "matched": 0,
                "cleaned": 0,
                "deleted": 0,
            }

            # 编译清理正则
            pattern = re.compile(
                re.escape(MEMORY_INJECTION_HEADER)
                + r".*?"
                + re.escape(MEMORY_INJECTION_FOOTER),
                flags=re.DOTALL,
            )

            # 清理历史消息
            cleaned_history = []
            for msg in history:
                content = msg.get("content", "")
                if not isinstance(content, str):
                    cleaned_history.append(msg)
                    continue

                # 检查是否包含注入标记
                if (
                    MEMORY_INJECTION_HEADER in content
                    and MEMORY_INJECTION_FOOTER in content
                ):
                    stats["matched"] += 1

                    # 清理内容
                    cleaned_content = pattern.sub("", content)
                    cleaned_content = re.sub(r"\n{3,}", "\n\n", cleaned_content).strip()

                    # 如果清理后为空，跳过该消息
                    if not cleaned_content:
                        stats["deleted"] += 1
                        logger.debug(
                            f"[cleanup] 删除纯记忆注入消息: role={msg.get('role')}"
                        )
                        continue

                    # 如果清理后仍有内容，保留清理后的消息
                    if cleaned_content != content:
                        msg_copy = msg.copy()
                        msg_copy["content"] = cleaned_content
                        cleaned_history.append(msg_copy)
                        stats["cleaned"] += 1
                        logger.debug(
                            f"[cleanup] 清理消息内部记忆片段: "
                            f"原长度={len(content)}, 新长度={len(cleaned_content)}"
                        )
                        continue

                cleaned_history.append(msg)

            # 如果不是预演模式，更新数据库
            if not dry_run and (stats["cleaned"] > 0 or stats["deleted"] > 0):
                try:
                    await conv_mgr.update_conversation(
                        unified_msg_origin=session_id,
                        conversation_id=cid,
                        history=cleaned_history,
                    )
                except Exception as update_exc:
                    if type(update_exc).__name__ == "ConversationConflictError":
                        logger.warning(
                            f"[{session_id}] cleanup 更新对话历史遇到并发冲突，请稍后重试: {update_exc}"
                        )
                        yield event.plain_result(
                            self._format_error_message(
                                t("cleanup.action_name"),
                                update_exc,
                                t_list("error.suggestions.cleanup"),
                            )
                        )
                        return
                    raise
                logger.info(
                    f"[{session_id}] cleanup 已更新 AstrBot 对话历史: "
                    f"清理={stats['cleaned']}, 删除={stats['deleted']}"
                )

            # 格式化结果
            notice = (
                t("cleanup.notice_preview") if dry_run else t("cleanup.notice_exec")
            )
            message = t(
                "cleanup.result_template",
                mode_text=mode_text,
                scanned=stats["scanned"],
                matched=stats["matched"],
                cleaned=stats["cleaned"],
                deleted=stats["deleted"],
                notice=notice,
            )

            yield event.plain_result(message)

        except Exception as e:
            logger.error(f"清理历史消息失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("cleanup.action_name"),
                    e,
                    t_list("error.suggestions.cleanup"),
                )
            )

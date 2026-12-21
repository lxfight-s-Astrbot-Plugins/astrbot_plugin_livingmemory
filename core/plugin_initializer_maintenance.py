"""启动期数据库迁移、后台索引维护与消息计数修复（从 ``PluginInitializer`` 拆出）。"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any, cast

from astrbot.api import logger

from ..storage.conversation_store import ConversationStore
from .base.exceptions import InitializationError

if TYPE_CHECKING:
    from ..storage.db_migration import DBMigration
    from .base.config_manager import ConfigManager
    from .managers.memory_engine import MemoryEngine
    from .validators.index_maintenance import IndexValidator


class InitializerMaintenanceMixin:
    """负责数据库迁移、备份恢复、后台索引维护状态机与修复。"""

    if TYPE_CHECKING:
        db_migration: DBMigration | None
        config_manager: ConfigManager
        index_validator: IndexValidator | None
        memory_engine: MemoryEngine | None
        _index_maintenance_task: asyncio.Task[Any] | None
        _index_maintenance_status: dict[str, Any]
        _graph_index_requires_rebuild: bool

    async def _check_and_migrate_database(self):
        """检查并执行数据库迁移"""
        try:
            if not self.db_migration:
                logger.warning("数据库迁移管理器未初始化")
                return

            needs_migration = await self.db_migration.needs_migration()

            if not needs_migration:
                logger.info("数据库版本已是最新，无需迁移")
                return

            logger.info("检测到旧版本数据库，开始自动迁移。")

            require_backup = bool(
                self.config_manager.get("migration_settings.create_backup", True)
            )
            backup_path = await self.db_migration.create_backup()
            if backup_path:
                logger.info(f"迁移前备份已创建: {backup_path}")
            elif require_backup:
                raise InitializationError(
                    "迁移前备份失败，已中止迁移（数据库未修改）；"
                    "请检查磁盘空间与文件权限"
                )
            else:
                logger.warning("迁移前备份失败，按配置继续迁移。")

            result = await self.db_migration.migrate(
                progress_callback=None, create_backup=False
            )

            if result.get("success"):
                logger.info(f"数据库迁移结果: {result.get('message')}")
                logger.info(f"   耗时: {result.get('duration', 0):.2f}秒")
                return

            restored = False
            if backup_path:
                restored = await self._restore_db_backup(backup_path)
            raise InitializationError(
                "数据库迁移失败"
                + ("，已从迁移前备份恢复" if restored else "")
                + f": {result.get('message')}"
            )

        except InitializationError:
            raise
        except Exception as e:
            logger.error(f"数据库迁移检查失败: {e}", exc_info=True)

    async def _restore_db_backup(self, backup_path: str) -> bool:
        """用迁移前备份覆盖当前数据库（SQLite backup API，兼容已打开的连接）。"""
        try:
            if self.db_migration is None:
                return False
            import aiosqlite

            async with aiosqlite.connect(backup_path) as source:
                async with aiosqlite.connect(self.db_migration.db_path) as dest:
                    await source.backup(dest)
            logger.warning(f"已从迁移前备份恢复数据库: {backup_path}")
            return True
        except Exception as e:
            logger.error(f"从迁移前备份恢复数据库失败: {e}", exc_info=True)
            return False

    async def _auto_rebuild_index_if_needed(self):
        """Schedule index checking without blocking core plugin readiness."""
        if self._index_maintenance_task and not self._index_maintenance_task.done():
            return
        if not self.index_validator or not self.memory_engine:
            return

        self._set_index_maintenance_status(
            state="checking",
            reason="startup consistency check",
            current=0,
            total=0,
            message="正在检查索引一致性",
            started_at=time.time(),
            finished_at=None,
            result=None,
        )
        self._index_maintenance_task = asyncio.create_task(
            self._run_index_maintenance()
        )
        self._index_maintenance_task.add_done_callback(self._on_index_maintenance_done)

    def _set_index_maintenance_status(self, **updates: Any) -> None:
        self._index_maintenance_status.update(updates)
        if self.memory_engine is not None:
            self.memory_engine.index_maintenance_status = dict(
                self._index_maintenance_status
            )

    @property
    def index_maintenance_status(self) -> dict[str, Any]:
        return dict(self._index_maintenance_status)

    def _on_index_maintenance_done(self, task: asyncio.Task) -> None:
        if self._index_maintenance_task is task:
            self._index_maintenance_task = None
        if task.cancelled():
            return
        try:
            exception = task.exception()
        except Exception:
            return
        if exception:
            logger.error(f"索引维护任务异常退出: {exception}", exc_info=exception)

    async def _run_index_maintenance(self) -> None:
        """Check and repair indexes while the plugin remains available."""
        try:
            if not self.index_validator or not self.memory_engine:
                return

            fingerprint_changed = False
            check_fingerprint = getattr(
                self.index_validator, "provider_fingerprint_changed", None
            )
            if callable(check_fingerprint):
                fingerprint_changed = bool(await cast(Any, check_fingerprint)())
            if fingerprint_changed:
                await self._run_scheduled_index_rebuild(
                    "Embedding Provider 指纹已变化",
                    0,
                    force_full_vector=True,
                    rebuild_graph=True,
                )
                return

            # 检查v1迁移状态
            (
                needs_migration_rebuild,
                pending_count,
            ) = await self.index_validator.get_migration_status()

            if needs_migration_rebuild:
                reason = f"v1 迁移数据需要重建索引（{pending_count} 条文档）"
                await self._run_scheduled_index_rebuild(reason, pending_count)
                return

            # 增量写入路径已维护索引，启动维护只在指纹/迁移状态触发重建。
            graph_result = None
            if self._graph_index_requires_rebuild:
                graph_result = await self._run_graph_index_rebuild()
            self._set_index_maintenance_status(
                state="ready",
                reason="索引由增量写入维护",
                current=0,
                total=0,
                message=(
                    "索引维护完成，图谱索引已重建"
                    if graph_result is not None
                    else "索引维护完成"
                ),
                finished_at=time.time(),
                result=(
                    {"success": True, "graph_rebuild": graph_result}
                    if graph_result is not None
                    else None
                ),
            )

        except asyncio.CancelledError:
            self._set_index_maintenance_status(
                state="cancelled",
                message="索引维护已取消",
                finished_at=time.time(),
            )
            raise
        except Exception as e:
            logger.error(f"自动重建索引失败: {e}", exc_info=True)
            self._set_index_maintenance_status(
                state="failed",
                message=str(e),
                finished_at=time.time(),
                result={"success": False, "error": str(e)},
            )

    async def _run_scheduled_index_rebuild(
        self,
        reason: str,
        expected_total: int,
        *,
        force_full_vector: bool = False,
        rebuild_graph: bool = False,
    ) -> None:
        if not self.index_validator or not self.memory_engine:
            return

        self._set_index_maintenance_status(
            state="rebuilding",
            reason=reason,
            current=0,
            total=max(0, int(expected_total)),
            message="开始后台重建索引",
        )
        logger.info(f"开始后台索引维护: {reason}")

        async def update_progress(current: int, total: int, message: str) -> None:
            self._set_index_maintenance_status(
                current=max(0, int(current)),
                total=max(0, int(total)),
                message=message,
            )

        rebuild_kwargs: dict[str, Any] = {"progress_callback": update_progress}
        if force_full_vector:
            rebuild_kwargs["force_full_vector"] = True
        result = await self.index_validator.rebuild_indexes(
            self.memory_engine, **rebuild_kwargs
        )
        success = bool(result.get("success"))
        partial = bool(result.get("partial"))

        if (
            success
            and not partial
            and (rebuild_graph or self._graph_index_requires_rebuild)
        ):
            result["graph_rebuild"] = await self._run_graph_index_rebuild()

        result["success"] = success
        result["partial"] = partial
        state = "partial" if success and partial else "ready" if success else "failed"
        self._set_index_maintenance_status(
            state=state,
            current=int(result.get("processed", 0) or 0),
            total=int(result.get("total", expected_total) or 0),
            message=str(result.get("message") or "索引维护完成"),
            finished_at=time.time(),
            result=dict(result),
        )
        if success:
            logger.info(
                f"索引后台维护完成: 成功 {result.get('processed', 0)} 条, "
                f"失败 {result.get('errors', 0)} 条"
            )
        else:
            logger.error(f"索引后台维护失败: {result.get('message')}")

    async def _run_graph_index_rebuild(self) -> dict[str, int]:
        if self.memory_engine is None:
            return {"rebuilt": 0, "skipped": 0}
        self._set_index_maintenance_status(message="正在重建图谱索引")
        result = await self.memory_engine.rebuild_graph_index()
        self._graph_index_requires_rebuild = False
        return result

    async def _repair_message_counts(self, conversation_store: ConversationStore):
        """修复会话表中 message_count 与实际消息数量不一致的问题"""
        try:
            logger.info("开始检查并修复 message_count 一致性。")
            fixed_sessions = await conversation_store.sync_message_counts()

            if fixed_sessions:
                logger.info(f"已修复 {len(fixed_sessions)} 个会话的 message_count")
            else:
                logger.debug("所有会话的 message_count 均正确")

        except Exception as e:
            logger.error(f"修复 message_count 失败: {e}", exc_info=True)

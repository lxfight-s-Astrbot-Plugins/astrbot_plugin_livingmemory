"""
记忆重要性衰减调度器
每日自动对记忆重要性进行衰减处理，并定期备份数据库
"""

import asyncio
import json
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from astrbot.api import logger

if TYPE_CHECKING:
    from ...storage.db_migration import DBMigration
    from ..managers.memory_engine import MemoryEngine

_BACKUP_RETRY_SECONDS = 15 * 60


class DecayScheduler:
    """
    记忆重要性衰减调度器

    功能：
    1. 每日凌晨自动执行衰减
    2. 启动时检查并补偿错过的衰减
    3. 防止同一天重复执行
    4. 定期自动备份数据库
    """

    def __init__(
        self,
        memory_engine: "MemoryEngine",
        decay_rate: float,
        data_dir: str,
        check_hour: int = 0,
        check_minute: int = 5,
        db_migration: "DBMigration | None" = None,
        backup_enabled: bool = True,
        backup_keep_days: int = 7,
        consolidation_manager=None,
    ):
        """
        初始化衰减调度器

        Args:
            memory_engine: 记忆引擎实例
            decay_rate: 每日衰减率 (0-1)
            data_dir: 数据目录，用于存储状态文件
            check_hour: 每日执行时间（小时）
            check_minute: 每日执行时间（分钟）
            db_migration: 数据库迁移管理器（用于备份）
            backup_enabled: 是否启用每日自动备份
            backup_keep_days: 备份保留天数，超期自动删除
            consolidation_manager: 记忆整合管理器（用于每日整合触发）
        """
        self.memory_engine = memory_engine
        self.decay_rate = decay_rate
        self.data_dir = Path(data_dir)
        self.check_hour = check_hour
        self.check_minute = check_minute
        self.db_migration = db_migration
        self.backup_enabled = backup_enabled
        self.backup_keep_days = backup_keep_days
        self.consolidation_manager = consolidation_manager

        self._state_file = self.data_dir / "decay_state.json"
        self._task: asyncio.Task | None = None
        self._running = False
        self._backup_retry_date: str | None = None

    async def _load_state(self) -> dict:
        """加载状态文件"""
        if not self._state_file.exists():
            return {}
        try:
            try:
                import aiofiles
            except ImportError:
                content = await asyncio.to_thread(
                    self._state_file.read_text,
                    encoding="utf-8",
                )
            else:
                async with aiofiles.open(self._state_file, encoding="utf-8") as f:
                    content = await f.read()
            return json.loads(content)
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(f"[衰减调度] 加载状态文件失败: {e}")
            return {}

    async def _save_state(self, state: dict) -> None:
        """Publish the scheduler state without exposing partially written JSON."""
        await asyncio.to_thread(self._write_state, state)

    def _write_state(self, state: dict) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        staged: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.data_dir,
                prefix=".decay_state.",
                delete=False,
            ) as output:
                staged = Path(output.name)
                json.dump(state, output, ensure_ascii=False)
                output.flush()
                os.fsync(output.fileno())
            os.replace(staged, self._state_file)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    async def _get_last_decay_date(self) -> str | None:
        """获取上次衰减日期 (格式: YYYY-MM-DD)"""
        state = await self._load_state()
        return state.get("last_decay_date")

    async def _set_last_decay_date(self, date_str: str) -> None:
        """设置上次衰减日期"""
        state = await self._load_state()
        state["last_decay_date"] = date_str
        state["last_decay_timestamp"] = time.time()
        await self._save_state(state)

    def _get_today_str(self) -> str:
        """获取今天日期字符串"""
        return datetime.now().strftime("%Y-%m-%d")

    async def _calculate_missed_days(self) -> int:
        """计算错过的衰减天数"""
        last_date_str = await self._get_last_decay_date()
        if not last_date_str:
            return 0

        try:
            last_date = datetime.strptime(last_date_str, "%Y-%m-%d").date()
            today = datetime.now().date()
            delta = (today - last_date).days
            return max(0, delta - 1)
        except ValueError:
            return 0

    async def _execute_decay(self, days: int = 1) -> bool:
        """
        执行衰减操作

        Args:
            days: 衰减天数（用于补偿错过的天数）

        Returns:
            是否执行成功
        """
        try:
            if self.decay_rate > 0:
                affected = await self.memory_engine.apply_daily_decay(
                    self.decay_rate, days
                )
                logger.info(
                    f"[衰减调度] 衰减完成，影响 {affected} 条记忆，衰减天数: {days}"
                )
            else:
                logger.info("[衰减调度] 衰减率为0，跳过衰减")

            # 每日衰减后可选执行一次旧记忆清理
            if self.memory_engine.config.get("auto_cleanup_enabled", True):
                try:
                    cleanup_days = self.memory_engine.config.get(
                        "cleanup_days_threshold", 30
                    )
                    cleanup_importance = self.memory_engine.config.get(
                        "cleanup_importance_threshold", 0.3
                    )
                    deleted = await self.memory_engine.cleanup_old_memories(
                        days_threshold=cleanup_days,
                        importance_threshold=cleanup_importance,
                    )
                    action = (
                        "归档"
                        if self.memory_engine.config.get("auto_archived_enabled", False)
                        else "删除"
                    )
                    logger.info(f"[衰减调度] 自动清理完成，{action} {deleted} 条旧记忆")
                except Exception as cleanup_err:
                    logger.error(
                        f"[衰减调度] 自动清理失败: {cleanup_err}", exc_info=True
                    )

            await self._set_last_decay_date(self._get_today_str())

            # 每日执行记忆整合
            if self.consolidation_manager is not None:
                try:
                    result = await self.consolidation_manager.maybe_run("daily")
                    if not result.get("skipped"):
                        logger.info(
                            f"[衰减调度] 记忆整合完成: 候选={result.get('candidates', 0)}, "
                            f"组数={result.get('groups', 0)}, "
                            f"合并={result.get('merged', 0)}"
                        )
                except Exception as consolidation_err:
                    logger.error(
                        f"[衰减调度] 记忆整合失败: {consolidation_err}", exc_info=True
                    )

            # 每日执行备份
            await self._ensure_daily_backup(self._get_today_str())

            try:
                maintenance_result = await self.memory_engine.maintain_storage()
                if maintenance_result.get("success"):
                    reclaimed = int(maintenance_result.get("bytes_reclaimed", 0))
                    logger.info(
                        f"[衰减调度] 存储维护完成，释放 {reclaimed / 1024 / 1024:.2f} MB"
                    )
                else:
                    logger.warning(
                        f"[衰减调度] 存储维护失败: {maintenance_result.get('error')}"
                    )
            except Exception as maintenance_err:
                logger.warning(
                    f"[衰减调度] 存储维护异常: {maintenance_err}",
                    exc_info=True,
                )

            return True
        except Exception as e:
            logger.error(f"[衰减调度] 执行衰减失败: {e}", exc_info=True)
            return False

    async def _check_and_execute(self) -> None:
        """Run today's maintenance or recover its backup if decay already ran."""
        today_str = self._get_today_str()
        last_date_str = await self._get_last_decay_date()

        if last_date_str == today_str:
            logger.debug("[衰减调度] 今日已执行过衰减，跳过")
            await self._ensure_daily_backup(today_str)
            return

        missed_days = await self._calculate_missed_days()
        total_days = missed_days + 1

        if missed_days > 0:
            logger.info(f"[衰减调度] 检测到错过 {missed_days} 天衰减，执行补偿")

        await self._execute_decay(total_days)

    @staticmethod
    def _find_daily_backup(db_path: Path, day: str) -> Path | None:
        directory = db_path.parent / "backups"
        stamp = day.replace("-", "")
        pattern = f"{db_path.stem}_backup_{stamp}_" + "[0-9]" * 6 + db_path.suffix
        for path in sorted(directory.glob(pattern), reverse=True):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                uri = path.resolve(strict=True).as_uri() + "?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=5)) as backup:
                    has_documents = backup.execute(
                        "SELECT 1 FROM sqlite_master "
                        "WHERE type = 'table' AND name = 'documents'"
                    ).fetchone()
                    if has_documents and backup.execute(
                        "PRAGMA quick_check(1)"
                    ).fetchone() == ("ok",):
                        return path
            except (OSError, sqlite3.Error) as error:
                logger.warning(f"[衰减调度] 无法验证既有日备份 {path.name}: {error}")
        return None

    async def _backup_for_day(self, day: str, db_path: Path) -> bool:
        state = await self._load_state()
        recorded_name = state.get("last_backup_file")
        if (
            state.get("last_backup_date") == day
            and isinstance(recorded_name, str)
            and Path(recorded_name).name == recorded_name
        ):
            recorded = db_path.parent / "backups" / recorded_name
            if recorded.is_file() and not recorded.is_symlink():
                return True

        # A previous process may have published the snapshot before writing state.
        path = await asyncio.to_thread(self._find_daily_backup, db_path, day)
        if path is None:
            backup_path = await self._run_backup()
            if backup_path is None:
                return False
            path = Path(backup_path)
        else:
            logger.info(f"[衰减调度] 复用已验证的每日备份: {path.name}")

        state.update(last_backup_date=day, last_backup_file=path.name)
        await self._save_state(state)
        return True

    async def _ensure_daily_backup(self, day: str) -> None:
        if not self.backup_enabled or self.db_migration is None:
            self._backup_retry_date = None
            return
        self._backup_retry_date = day
        backup = asyncio.create_task(
            self._backup_for_day(day, Path(self.db_migration.db_path))
        )
        try:
            if await asyncio.shield(backup):
                self._backup_retry_date = None
        except asyncio.CancelledError:
            # SQLite continues copying in its worker thread. Drain it before
            # a graceful reload can start another backup for the same day.
            await asyncio.gather(backup, return_exceptions=True)
            raise
        except OSError as error:
            logger.error(f"[衰减调度] 无法确认或保存每日备份状态: {error}")

    async def _run_backup(self) -> str | None:
        """执行数据库备份并清理过期备份"""
        if not self.db_migration:
            return None
        try:
            backup_path = await self.db_migration.create_backup()
            if backup_path:
                logger.info(f"[衰减调度] 每日备份完成: {backup_path}")
                await self._cleanup_old_backups()
                return backup_path
            else:
                logger.warning("[衰减调度] 每日备份失败")
        except Exception as e:
            logger.error(f"[衰减调度] 备份异常: {e}", exc_info=True)
        return None

    async def _cleanup_old_backups(self) -> None:
        """Prune expired backups and enforce total backup size budget."""
        try:
            if self.db_migration:
                db_path = Path(self.db_migration.db_path)
                backup_dir = db_path.parent / "backups"
                if backup_dir.exists():
                    cutoff = datetime.now().timestamp() - self.backup_keep_days * 86400
                    removed = 0
                    for f in backup_dir.glob(f"{db_path.stem}_backup_*.db"):
                        if f.stat().st_mtime < cutoff:
                            f.unlink()
                            removed += 1
                    if removed:
                        logger.info(
                            f"[DecayScheduler] Pruned {removed} expired daily backups "
                            f"(keep_days={self.backup_keep_days})"
                        )
                data_root = self.data_dir or db_path.parent
            else:
                data_root = self.data_dir

            if data_root:
                from ..managers.backup_manager import BackupManager

                await BackupManager(str(data_root)).prune_async(
                    keep_days=self.backup_keep_days
                )
        except Exception as e:
            logger.warning(f"[DecayScheduler] Failed to prune old backups: {e}")

    def _seconds_until_next_run(self) -> float:
        """计算距离下次执行的秒数"""
        now = datetime.now()
        target = now.replace(
            hour=self.check_hour,
            minute=self.check_minute,
            second=0,
            microsecond=0,
        )

        if now >= target:
            target += timedelta(days=1)

        return (target - now).total_seconds()

    async def _scheduler_loop(self, *, check_now: bool = False) -> None:
        """调度器主循环"""
        while self._running:
            try:
                if not check_now:
                    daily_wait = self._seconds_until_next_run()
                    clock = asyncio.get_running_loop()
                    daily_deadline = clock.time() + daily_wait
                    retry_date = self._backup_retry_date
                    wait = (
                        min(daily_wait, _BACKUP_RETRY_SECONDS)
                        if retry_date
                        else daily_wait
                    )
                    await asyncio.sleep(wait)
                    if not self._running:
                        break
                    if (
                        retry_date
                        and wait < daily_wait
                        and clock.time() < daily_deadline
                    ):
                        if retry_date == self._get_today_str():
                            await self._ensure_daily_backup(retry_date)
                        else:
                            self._backup_retry_date = None
                        continue

                check_now = False
                await self._check_and_execute()

            except asyncio.CancelledError:
                logger.info("[衰减调度] 调度器被取消")
                break
            except Exception as e:
                logger.error(f"[衰减调度] 循环异常: {e}", exc_info=True)
                await asyncio.sleep(3600)

    async def start(self) -> None:
        """启动调度器"""
        if self._running:
            logger.warning("[衰减调度] 调度器已在运行")
            return

        self._running = True

        try:
            decay_done = await self._get_last_decay_date() == self._get_today_str()
            if not decay_done:
                await self._check_and_execute()
        except BaseException:
            self._running = False
            raise

        # Revalidating a large snapshot must not delay readiness after a reload.
        self._task = asyncio.create_task(self._scheduler_loop(check_now=decay_done))
        logger.info(
            f"[衰减调度] 调度器已启动 (衰减率: {self.decay_rate}, "
            f"执行时间: {self.check_hour:02d}:{self.check_minute:02d})"
        )

    async def stop(self) -> None:
        """停止调度器"""
        self._running = False

        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        self._task = None
        logger.info("[衰减调度] 调度器已停止")

"""Daily backup recovery with a real SQLite backup destination."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from astrbot_plugin_livingmemory.core.plugin_initializer import PluginInitializer
from astrbot_plugin_livingmemory.core.schedulers import decay_scheduler
from astrbot_plugin_livingmemory.core.schedulers.decay_scheduler import DecayScheduler
from astrbot_plugin_livingmemory.storage.db_migration import DBMigration
from astrbot_plugin_livingmemory.storage.sqlite_connection import backup_sqlite_file


@pytest.fixture
def daily(tmp_path: Path) -> tuple[DecayScheduler, DBMigration, SimpleNamespace]:
    db_path = tmp_path / "livingmemory.db"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE TABLE documents (body TEXT)")
        db.execute("INSERT INTO documents VALUES ('sample memory')")
        db.commit()
    migration = DBMigration(str(db_path))
    engine = SimpleNamespace(
        config={"auto_cleanup_enabled": False},
        apply_daily_decay=AsyncMock(return_value=1),
        maintain_storage=AsyncMock(return_value={"success": True}),
    )
    scheduler = DecayScheduler(engine, 0.01, str(tmp_path), db_migration=migration)
    return scheduler, migration, engine


def assert_readable_backup(path: Path) -> None:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert db.execute("SELECT body FROM documents").fetchall() == [
            ("sample memory",)
        ]


@pytest.mark.asyncio
async def test_failed_backup_is_retried_in_the_same_process(daily, monkeypatch):
    scheduler, migration, engine = daily
    create_backup = migration.create_backup
    attempts = []

    async def fail_once():
        attempts.append(scheduler._get_today_str())
        if len(attempts) == 1:
            return None
        return await create_backup()

    monkeypatch.setattr(migration, "create_backup", fail_once)
    await scheduler._check_and_execute()
    state = await scheduler._load_state()
    assert state["last_decay_date"] == scheduler._get_today_str()
    assert "last_backup_date" not in state

    waits = []

    async def advance(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            scheduler._running = False

    monkeypatch.setattr(decay_scheduler.asyncio, "sleep", advance)
    monkeypatch.setattr(scheduler, "_seconds_until_next_run", lambda: 3600)
    scheduler._running = True
    await scheduler._scheduler_loop()

    assert waits == [900, 3600]
    assert len(attempts) == 2
    engine.apply_daily_decay.assert_awaited_once_with(0.01, 1)
    engine.maintain_storage.assert_awaited_once()
    state = await scheduler._load_state()
    assert state["last_backup_date"] == state["last_decay_date"]
    assert_readable_backup(scheduler.data_dir / "backups" / state["last_backup_file"])


@pytest.mark.asyncio
async def test_retry_crossing_midnight_does_not_run_next_days_decay(daily, monkeypatch):
    scheduler, migration, engine = daily
    day = date.fromisoformat(scheduler._get_today_str())
    await scheduler._set_last_decay_date(day.isoformat())
    create_backup = AsyncMock(return_value=None)
    monkeypatch.setattr(migration, "create_backup", create_backup)
    await scheduler._check_and_execute()

    waits = []

    async def advance(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            tomorrow = (day + timedelta(days=1)).isoformat()
            monkeypatch.setattr(scheduler, "_get_today_str", lambda: tomorrow)
        else:
            scheduler._running = False

    monkeypatch.setattr(decay_scheduler.asyncio, "sleep", advance)
    monkeypatch.setattr(scheduler, "_seconds_until_next_run", lambda: 3600)
    scheduler._running = True
    await scheduler._scheduler_loop()

    assert waits == [900, 3600]
    create_backup.assert_awaited_once()
    engine.apply_daily_decay.assert_not_awaited()


@pytest.mark.asyncio
async def test_restart_after_interrupted_backup_ignores_staging_file(
    daily, monkeypatch
):
    scheduler, migration, engine = daily
    day = scheduler._get_today_str()
    backup_dir = scheduler.data_dir / "backups"
    backup_dir.mkdir()
    partial = (
        backup_dir / f".livingmemory_backup_{day.replace('-', '')}_000501.db.1.test.tmp"
    )
    original_create = migration.create_backup

    async def interrupt():
        partial.write_bytes(b"unfinished SQLite staging data")
        raise asyncio.CancelledError

    monkeypatch.setattr(migration, "create_backup", interrupt)
    with pytest.raises(asyncio.CancelledError):
        await scheduler._check_and_execute()
    state = await scheduler._load_state()
    assert state["last_decay_date"] == day
    assert "last_backup_date" not in state

    create_after_restart = AsyncMock(wraps=original_create)
    monkeypatch.setattr(migration, "create_backup", create_after_restart)
    restarted = DecayScheduler(
        engine, 0.01, str(scheduler.data_dir), db_migration=migration
    )
    await restarted._check_and_execute()
    await restarted._check_and_execute()

    create_after_restart.assert_awaited_once()
    engine.apply_daily_decay.assert_awaited_once_with(0.01, 1)
    state = await restarted._load_state()
    assert state["last_backup_date"] == day
    assert_readable_backup(backup_dir / state["last_backup_file"])


@pytest.mark.asyncio
async def test_existing_verified_backup_is_adopted_without_copying(daily, monkeypatch):
    scheduler, migration, engine = daily
    day = scheduler._get_today_str()
    await scheduler._set_last_decay_date(day)
    backup_dir = scheduler.data_dir / "backups"
    backup_dir.mkdir()
    prefix = f"livingmemory_backup_{day.replace('-', '')}_"
    good = backup_dir / f"{prefix}000500.db"
    backup_sqlite_file(Path(migration.db_path), good)
    (backup_dir / f"{prefix}000501.db").write_bytes(b"not a SQLite database")
    with closing(sqlite3.connect(backup_dir / f"{prefix}000502.db")) as db:
        db.execute("CREATE TABLE unrelated (id INTEGER)")
    original_mtime = good.stat().st_mtime_ns
    create_backup = AsyncMock()
    monkeypatch.setattr(migration, "create_backup", create_backup)

    await scheduler._check_and_execute()

    state = await scheduler._load_state()
    assert state["last_backup_date"] == day
    assert state["last_backup_file"] == good.name
    assert good.stat().st_mtime_ns == original_mtime
    create_backup.assert_not_awaited()
    engine.apply_daily_decay.assert_not_awaited()


@pytest.mark.asyncio
async def test_graceful_reload_drains_in_flight_backup(daily, monkeypatch):
    scheduler, migration, engine = daily
    day = scheduler._get_today_str()
    await scheduler._set_last_decay_date(day)
    copying = asyncio.Event()
    finish_copy = asyncio.Event()
    real_create = migration.create_backup

    async def slow_create():
        copying.set()
        await finish_copy.wait()
        return await real_create()

    create_backup = AsyncMock(side_effect=slow_create)
    monkeypatch.setattr(migration, "create_backup", create_backup)
    stop = None
    try:
        # Recovery runs in the scheduler after startup returns.
        await asyncio.wait_for(scheduler.start(), timeout=2)
        await asyncio.wait_for(copying.wait(), timeout=2)
        stop = asyncio.create_task(scheduler.stop())
        await asyncio.sleep(0)
        assert not stop.done()
    finally:
        finish_copy.set()
        if stop is None:
            await scheduler.stop()
        else:
            await asyncio.wait_for(stop, timeout=2)

    restarted = DecayScheduler(
        engine, 0.01, str(scheduler.data_dir), db_migration=migration
    )
    await restarted._check_and_execute()
    state = await restarted._load_state()
    assert state["last_backup_date"] == day
    assert_readable_backup(scheduler.data_dir / "backups" / state["last_backup_file"])
    create_backup.assert_awaited_once()
    engine.apply_daily_decay.assert_not_awaited()


@pytest.mark.asyncio
async def test_initializer_starts_scheduler_with_only_backups_enabled(
    daily, monkeypatch
):
    scheduler, migration, engine = daily
    initializer = SimpleNamespace(
        memory_engine=SimpleNamespace(text_processor=None),
        db=None,
        data_dir=str(scheduler.data_dir),
        db_migration=migration,
        consolidation_manager=None,
        _auto_rebuild_index_if_needed=AsyncMock(),
        config_manager={
            "importance_decay.decay_rate": 0,
            "forgetting_agent.auto_cleanup_enabled": False,
            "backup_settings.enabled": True,
        },
    )
    start = AsyncMock()
    monkeypatch.setattr(DecayScheduler, "start", start)

    await PluginInitializer._init_index_and_scheduling(
        initializer, {"db_path": migration.db_path}
    )

    start.assert_awaited_once()
    assert initializer.decay_scheduler.backup_enabled
    engine.apply_daily_decay.assert_not_awaited()

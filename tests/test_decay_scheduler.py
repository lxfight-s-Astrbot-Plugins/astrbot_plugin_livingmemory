"""Black-box tests for decay scheduler state persistence, failure safety, and backup pruning."""

from __future__ import annotations

import builtins
import os
import time

import pytest
from astrbot_plugin_livingmemory.core.schedulers.decay_scheduler import DecayScheduler

from tests.real_engine_support import close_engine, make_engine


@pytest.mark.asyncio
async def test_decay_scheduler_state_falls_back_without_aiofiles(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_import = builtins.__import__

    def import_without_aiofiles(name, *args, **kwargs):
        if name == "aiofiles":
            raise ImportError("aiofiles intentionally unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_aiofiles)
    engine, db = await make_engine(tmp_path)
    try:
        scheduler = DecayScheduler(
            memory_engine=engine,
            decay_rate=0.01,
            data_dir=str(tmp_path),
        )
        await scheduler._save_state({"last_decay_date": "2026-06-01"})

        assert scheduler._state_file.exists()
        assert await scheduler._load_state() == {"last_decay_date": "2026-06-01"}
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_decay_failure_does_not_persist_today_marker(tmp_path) -> None:
    """When decay fails against a read-only database, today's completion marker must not be written."""
    engine, db = await make_engine(tmp_path)
    try:
        # Use importance below protected_importance_threshold (0.6) so decay attempts a real write.
        await engine.add_memory("Memory subject to decay", session_id="s1", importance=0.4)
        await engine.db_connection.execute("PRAGMA query_only = ON")
        scheduler = DecayScheduler(
            memory_engine=engine,
            decay_rate=0.05,
            data_dir=str(tmp_path),
        )

        result = await scheduler._execute_decay(1)

        assert result is False
        assert not scheduler._state_file.exists()
    finally:
        await engine.db_connection.execute("PRAGMA query_only = OFF")
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_cleanup_old_backups_prunes_expired_backup_files(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        backups_root = tmp_path / "backups"
        backups_root.mkdir(parents=True)
        old_file = backups_root / "livingmemory_backup_20260101.db"
        fresh_file = backups_root / "livingmemory_backup_20261129.db"
        old_file.write_bytes(b"old")
        fresh_file.write_bytes(b"fresh")

        expired_ts = time.time() - 10 * 86400
        os.utime(old_file, (expired_ts, expired_ts))

        scheduler = DecayScheduler(
            memory_engine=engine,
            decay_rate=0.01,
            data_dir=str(tmp_path),
            backup_keep_days=5,
        )
        await scheduler._cleanup_old_backups()

        assert not old_file.exists()
        assert fresh_file.exists()
    finally:
        await close_engine(engine, db)

"""SQLite journal 策略：WAL 能力探测、回退与连接配置。"""

from __future__ import annotations

import sqlite3

import pytest
from astrbot_plugin_livingmemory.storage import sqlite_connection


@pytest.fixture(autouse=True)
def _reset_journal_policy():
    mode = sqlite_connection._journal_mode
    resolved = sqlite_connection._resolved_dir
    policy = sqlite_connection._resolved_policy
    sqlite_connection._error_stat_logged_at.clear()
    yield
    sqlite_connection._journal_mode = mode
    sqlite_connection._resolved_dir = resolved
    sqlite_connection._resolved_policy = policy
    sqlite_connection._error_stat_logged_at.clear()


def test_mount_path_matching_is_component_aware():
    assert sqlite_connection._mount_contains("/", "/a/b")
    assert sqlite_connection._mount_contains("/a", "/a/b")
    assert not sqlite_connection._mount_contains("/a", "/ab")
    assert (
        sqlite_connection._unescape_mount_field("/mnt/with\040space")
        == "/mnt/with space"
    )


def test_unsafe_filesystem_types_are_rejected():
    assert sqlite_connection._is_unsafe_fstype("9p")
    assert sqlite_connection._is_unsafe_fstype("fuse.grpcfuse")
    assert sqlite_connection._is_unsafe_fstype("nfs4")

    assert not sqlite_connection._is_unsafe_fstype("ext4")
    assert not sqlite_connection._is_unsafe_fstype("overlay")
    assert not sqlite_connection._is_unsafe_fstype("fuseblk")


@pytest.mark.asyncio
async def test_resolve_keeps_wal_when_directory_supports_it(tmp_path):
    mode = await sqlite_connection.resolve_journal_mode(tmp_path)

    assert mode == sqlite_connection.JOURNAL_MODE_WAL
    for suffix in ("", "-wal", "-shm", "-journal"):
        assert not (tmp_path / f".wal_probe.db{suffix}").exists()


@pytest.mark.asyncio
async def test_resolve_falls_back_on_shared_mount(tmp_path, monkeypatch):
    """Docker Desktop 的 9p bind mount 不能承载 WAL，探测通过也不采用。"""
    monkeypatch.setattr(sqlite_connection, "_mount_fstype", lambda _path: "9p")
    monkeypatch.setattr(sqlite_connection, "_probe_wal_support", lambda _dir: True)

    mode = await sqlite_connection.resolve_journal_mode(tmp_path)

    assert mode == sqlite_connection.JOURNAL_MODE_DELETE


@pytest.mark.asyncio
async def test_resolve_converts_existing_wal_database(tmp_path, monkeypatch):
    db_path = tmp_path / "livingmemory.db"
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY)")
    connection.execute("INSERT INTO documents VALUES (1)")
    connection.commit()
    connection.close()
    monkeypatch.setattr(sqlite_connection, "_mount_fstype", lambda _path: None)
    monkeypatch.setattr(sqlite_connection, "_probe_wal_support", lambda _dir: False)

    mode = await sqlite_connection.resolve_journal_mode(tmp_path)

    assert mode == sqlite_connection.JOURNAL_MODE_DELETE
    connection = sqlite3.connect(db_path)
    try:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        count = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    finally:
        connection.close()
    assert journal_mode == "delete"
    assert count == 1


@pytest.mark.asyncio
async def test_resolve_raises_when_wal_database_cannot_be_converted(
    tmp_path, monkeypatch
):
    (tmp_path / "livingmemory.db").write_bytes(b"not a sqlite database")
    monkeypatch.setattr(sqlite_connection, "_mount_fstype", lambda _path: None)
    monkeypatch.setattr(sqlite_connection, "_probe_wal_support", lambda _dir: False)

    with pytest.raises(RuntimeError, match="rollback journal"):
        await sqlite_connection.resolve_journal_mode(tmp_path)


@pytest.mark.asyncio
async def test_open_connection_keeps_hot_path_free_of_journal_mode(tmp_path):
    connection = await sqlite_connection.open_connection(str(tmp_path / "memory.db"))
    try:
        cursor = await connection.execute("PRAGMA journal_mode")
        journal_mode = (await cursor.fetchone())[0]
        cursor = await connection.execute("PRAGMA busy_timeout")
        busy_timeout = (await cursor.fetchone())[0]
    finally:
        await connection.close()

    # 新建库保持 SQLite 默认 rollback journal；journal mode 只在启动期设置。
    assert journal_mode == "delete"
    assert busy_timeout == sqlite_connection.BUSY_TIMEOUT_MS


@pytest.mark.asyncio
async def test_open_connection_applies_journal_mode_when_requested(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        sqlite_connection, "_journal_mode", sqlite_connection.JOURNAL_MODE_DELETE
    )

    connection = await sqlite_connection.open_connection(
        str(tmp_path / "memory.db"), apply_journal_mode=True
    )
    try:
        cursor = await connection.execute("PRAGMA journal_mode")
        journal_mode = (await cursor.fetchone())[0]
    finally:
        await connection.close()

    assert journal_mode == "delete"


@pytest.mark.asyncio
async def test_open_connection_sets_wal_safe_pragmas(tmp_path):
    """WAL 下使用 NORMAL 同步级别并启用内存临时表。"""
    sqlite_connection._journal_mode = sqlite_connection.JOURNAL_MODE_WAL
    connection = await sqlite_connection.open_connection(str(tmp_path / "pragmas.db"))
    try:
        cursor = await connection.execute("PRAGMA synchronous")
        assert (await cursor.fetchone())[0] == 1  # NORMAL
        cursor = await connection.execute("PRAGMA temp_store")
        assert (await cursor.fetchone())[0] == 2  # MEMORY
    finally:
        await connection.close()


@pytest.mark.asyncio
async def test_resolve_explicit_delete_and_wal_policies(tmp_path):
    """Explicit sqlite_journal_mode='delete' downgrades existing WAL DBs and removes sidecars."""
    db_path = tmp_path / "livingmemory.db"
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO documents VALUES (42)")
    conn.commit()
    conn.close()

    mode = await sqlite_connection.resolve_journal_mode(
        tmp_path, preferred_mode="delete"
    )
    assert mode == sqlite_connection.JOURNAL_MODE_DELETE
    assert not (tmp_path / "livingmemory.db-wal").exists()
    assert not (tmp_path / "livingmemory.db-shm").exists()

    opened = await sqlite_connection.open_connection(str(db_path))
    try:
        cursor = await opened.execute("PRAGMA journal_mode")
        assert (await cursor.fetchone())[0] == "delete"
        cursor = await opened.execute("PRAGMA synchronous")
        assert (await cursor.fetchone())[0] == 2  # FULL in rollback mode
        cursor = await opened.execute("SELECT id FROM documents")
        assert (await cursor.fetchone())[0] == 42
    finally:
        await opened.close()

    # Changing preferred_mode on the same directory bypasses the prior cache entry.
    mode_wal = await sqlite_connection.resolve_journal_mode(
        tmp_path, preferred_mode="wal"
    )
    assert mode_wal == sqlite_connection.JOURNAL_MODE_WAL


@pytest.mark.asyncio
async def test_open_connection_short_read_522_logs_rate_limited_stats(
    tmp_path, monkeypatch
):
    """Reproduce #534 (-wal/-shm mismatch -> 522) and verify stat metadata + rate limiting."""
    db_path = tmp_path / "livingmemory.db"
    await sqlite_connection.resolve_journal_mode(tmp_path, preferred_mode="wal")

    writer = sqlite3.connect(str(db_path), isolation_level=None)
    warnings: list[str] = []
    monkeypatch.setattr(sqlite_connection.logger, "warning", warnings.append)
    try:
        writer.execute("PRAGMA journal_mode = WAL")
        writer.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
        writer.execute("BEGIN IMMEDIATE")
        for _ in range(500):
            writer.execute("INSERT INTO t(v) VALUES (?)", ("x" * 300,))
        writer.execute("COMMIT")
        # Write page 1 (sqlite_schema) near the tail of -wal, then truncate -wal.
        writer.execute("CREATE TABLE t2(id INTEGER PRIMARY KEY)")
        wal_path = tmp_path / "livingmemory.db-wal"
        assert wal_path.stat().st_size > 32768
        with wal_path.open("r+b") as fh:
            fh.truncate(32768)

        with pytest.raises(sqlite3.OperationalError) as first_err:
            await sqlite_connection.open_connection(str(db_path))
        assert getattr(first_err.value, "sqlite_errorcode", None) == 522

        with pytest.raises(sqlite3.OperationalError) as second_err:
            await sqlite_connection.open_connection(str(db_path))
        assert getattr(second_err.value, "sqlite_errorcode", None) == 522
    finally:
        writer.close()

    assert len(warnings) == 2
    assert "sqlite_errorcode=522" in warnings[0]
    assert "| files: db(size=" in warnings[0]
    assert "wal(size=32768," in warnings[0]
    assert "ino=" in warnings[0]
    assert "mtime_ns=" in warnings[0]
    assert "nlink=" in warnings[0]
    assert "sqlite_journal_mode" in warnings[0]
    # Second warning within the cooldown window must not spam file stat details.
    assert "| files:" not in warnings[1]


def test_backup_sqlite_file_validates_without_raw_open(tmp_path, monkeypatch):
    """backup_sqlite_file must not raw-open the live DB file (avoids POSIX lock drop)."""
    src = tmp_path / "livingmemory.db"
    dest = tmp_path / "backup.db"
    conn = sqlite3.connect(src)
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()

    orig_path_open = sqlite_connection.Path.open

    def _forbid_src_open(self, *args, **kwargs):
        if self == src:
            raise AssertionError("backup_sqlite_file must not call src.open()")
        return orig_path_open(self, *args, **kwargs)

    monkeypatch.setattr(sqlite_connection.Path, "open", _forbid_src_open)
    sqlite_connection.backup_sqlite_file(src, dest)
    assert dest.is_file()

    bad = tmp_path / "corrupt.db"
    bad.write_bytes(b"not a valid sqlite database file at all")
    with pytest.raises(sqlite3.DatabaseError):
        sqlite_connection.backup_sqlite_file(bad, tmp_path / "bad_backup.db")

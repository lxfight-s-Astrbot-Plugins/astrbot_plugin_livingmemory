"""Graph cleanup for old FTS rowids and concurrent index changes."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import aiosqlite
import pytest
from astrbot_plugin_livingmemory.core.models.graph_models import GraphEntry
from astrbot_plugin_livingmemory.storage.graph_store import GraphStore


def _entry(key: str, owner: int, content: str) -> GraphEntry:
    return GraphEntry(key, owner, "sample-session", None, "fact", content)


async def _create_legacy_graph(
    path: Path, journal_mode: str = "WAL"
) -> tuple[GraphStore, int, int, int]:
    store = GraphStore(str(path))
    await store.initialize()
    target = await store.add_entry(_entry("remove", 1, "obsolete target"), {})
    survivor = await store.add_entry(_entry("keep", 2, "original survivor"), {})
    other = await store.add_entry(_entry("other", 3, "other source"), {})
    await store.update_entry_vector_doc_ids({target: 101, survivor: 102, other: 103})
    with closing(sqlite3.connect(path)) as db:
        db.execute(f"PRAGMA journal_mode = {journal_mode}").fetchone()
        db.execute("DELETE FROM livingmemory_graph_entries_fts")
        db.executemany(
            "INSERT INTO livingmemory_graph_entries_fts(rowid, entry_id, content)"
            " VALUES (?, ?, ?)",
            [
                (50, target, "obsolete target"),
                (71, target, "obsolete duplicate"),
                (target, survivor, "original survivor"),
                (survivor, other, "other source"),
            ],
        )
        db.commit()
    return store, target, survivor, other


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["single", "batch", "rebuild", "rollback"])
async def test_cleanup_handles_legacy_rowids_and_duplicate_rows(
    tmp_path: Path, operation: str
) -> None:
    path = tmp_path / "legacy.db"
    store, target, survivor, other = await _create_legacy_graph(path)
    expected_rows = [(target, survivor, "original survivor")]
    expected_entries = [(survivor, 2, 102)]
    if operation != "batch":
        expected_rows.append((survivor, other, "other source"))
        expected_entries.append((other, 3, 103))

    if operation == "single":
        assert await store.delete_memory(1) == [101]
    elif operation == "batch":
        assert await store.batch_delete_memories([3, 1, 3]) == {1: [101], 3: [103]}
    elif operation == "rebuild":
        removed, new_ids = await store.replace_memory_graph(
            1, [], [], [_entry("replacement", 1, "fresh replacement")]
        )
        assert removed == [101]
        (new_id,) = new_ids
        assert new_id != target
        expected_entries.append((new_id, 1, None))
    else:
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                """
                CREATE TRIGGER fail_delete BEFORE DELETE ON graph_entries
                WHEN OLD.source_memory_id = 1
                BEGIN SELECT RAISE(ABORT, 'refuse rebuild'); END
                """
            )
            db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="refuse rebuild"):
            await store.replace_memory_graph(1, [], [], [])
        expected_rows += [
            (50, target, "obsolete target"),
            (71, target, "obsolete duplicate"),
        ]
        expected_entries.insert(0, (target, 1, 101))

    with closing(sqlite3.connect(path)) as db:
        assert (
            db.execute(
                "SELECT id, source_memory_id, vector_doc_id FROM graph_entries ORDER BY id"
            ).fetchall()
            == expected_entries
        )
        fts_rows = db.execute(
            "SELECT rowid, entry_id, content FROM livingmemory_graph_entries_fts "
            "ORDER BY rowid"
        ).fetchall()
        if operation == "rebuild":
            assert fts_rows.pop()[1:] == (new_id, "fresh replacement")
        assert fts_rows == expected_rows
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("journal_mode", "concurrent_commits", "read_lock_states"),
    [
        ("WAL", 1, [False, False]),
        ("DELETE", 1, [False, False]),
        ("WAL", 2, [False, False, True]),
    ],
)
async def test_cleanup_refreshes_fts_rowids_after_concurrent_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    journal_mode: str,
    concurrent_commits: int,
    read_lock_states: list[bool],
) -> None:
    path = tmp_path / "concurrent.db"
    store, target, survivor, other = await _create_legacy_graph(path, journal_mode)
    find_rowids = store._find_fts_rowids
    observed_lock_states = []

    async def read_then_move(
        db: aiosqlite.Connection, source_memory_ids: list[int]
    ) -> list[int]:
        observed_lock_states.append(db.in_transaction)
        rowids = await find_rowids(db, source_memory_ids)
        read_number = len(observed_lock_states)
        if read_number <= concurrent_commits:
            # Reuse one selected rowid for another entry. Only the FTS changes.
            old_rowid = 50 if read_number == 1 else 101
            async with aiosqlite.connect(path, timeout=1) as writer:
                await writer.execute(
                    "DELETE FROM livingmemory_graph_entries_fts WHERE rowid = ?",
                    (old_rowid,),
                )
                await writer.executemany(
                    "INSERT INTO livingmemory_graph_entries_fts(rowid, entry_id, content)"
                    " VALUES (?, ?, ?)",
                    [
                        (old_rowid, survivor, "concurrent survivor"),
                        (100 + read_number, target, "concurrent target"),
                    ],
                )
                await writer.commit()
        return rowids

    monkeypatch.setattr(store, "_find_fts_rowids", read_then_move)
    assert await store.delete_memory(1) == [101]
    assert observed_lock_states == read_lock_states
    expected = [(survivor, "original survivor"), (other, "other source")]
    expected.extend([(survivor, "concurrent survivor")] * concurrent_commits)
    with closing(sqlite3.connect(path)) as db:
        assert (
            db.execute(
                "SELECT entry_id, content FROM livingmemory_graph_entries_fts ORDER BY rowid"
            ).fetchall()
            == expected
        )

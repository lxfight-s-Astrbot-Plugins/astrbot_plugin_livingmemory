"""
Tests for expression-index usage on hot-path document queries.

These are regression guards: the WHERE/ORDER BY expressions in the recall
path and the WebUI memories list must match the expression indexes created
by MemoryEngine._create_tables exactly (COALESCE/CAST wrappers included),
otherwise SQLite silently degrades to full table scans and temp B-tree
sorts as the memory bank grows.
"""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from astrbot_plugin_livingmemory.core.managers.memory_engine import MemoryEngine

from .test_memory_engine import _FakeFaissDB


@pytest.mark.asyncio
async def _make_engine(tmp_path: Path) -> MemoryEngine:
    engine = MemoryEngine(
        db_path=str(tmp_path / "memory.db"),
        faiss_db=_FakeFaissDB(),
        config={"atom_enabled": False, "graph_memory_enabled": False},
    )
    await engine.initialize()
    return engine


async def _plan(engine: MemoryEngine, sql: str, params: list) -> str:
    cursor = await engine.db_connection.execute("EXPLAIN QUERY PLAN " + sql, params)
    rows = await cursor.fetchall()
    return "\n".join(row["detail"] for row in rows)


RECENT_SQL = (
    # Mirrors _get_recent_memory_results (INDEXED BY forces the
    # create_time range scan; without it the planner picks idx_doc_status
    # plus a temp B-tree sort)
    "SELECT id, text, metadata FROM documents INDEXED BY idx_doc_create_time WHERE "
    "COALESCE(json_extract(metadata, '$.status'), 'active') = 'active' "
    "AND json_extract(metadata, '$.session_id') = ? "
    "AND COALESCE(CAST(json_extract(metadata, '$.create_time') AS REAL), 0) >= ? "
    "ORDER BY COALESCE(CAST(json_extract(metadata, '$.create_time') AS REAL), 0) DESC, id DESC "
    "LIMIT ?"
)


@pytest.mark.asyncio
async def test_recent_memory_query_uses_indexes(tmp_path: Path):
    engine = await _make_engine(tmp_path)
    try:
        plan = await _plan(engine, RECENT_SQL, ["s1", time.time() - 72 * 3600, 15])
        assert "SCAN documents" not in plan, plan
        assert "TEMP B-TREE" not in plan, plan
        assert "idx_doc_create_time" in plan, plan
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_memories_list_filters_use_indexes(tmp_path: Path):
    engine = await _make_engine(tmp_path)
    try:
        plan = await _plan(
            engine,
            "SELECT COUNT(*) FROM documents WHERE "
            "json_extract(metadata, '$.session_id') = ? AND "
            "COALESCE(json_extract(metadata, '$.status'), 'active') = ? AND "
            "UPPER(COALESCE(json_extract(metadata, '$.memory_type'), 'GENERAL')) = ?",
            ["s1", "active", "GENERAL"],
        )
        assert "SCAN documents" not in plan, plan

        # 无过滤的默认排序（列表页首屏）必须直接走 create_time 索引，不排序
        plan = await _plan(
            engine,
            "SELECT id FROM documents "
            "ORDER BY COALESCE(CAST(json_extract(metadata, '$.create_time') AS REAL), 0) DESC, id DESC "
            "LIMIT 20 OFFSET 0",
            [],
        )
        assert "TEMP B-TREE" not in plan, plan
        assert "idx_doc_create_time" in plan, plan
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_created_asc_sort_reuses_create_time_index(tmp_path: Path):
    engine = await _make_engine(tmp_path)
    try:
        plan = await _plan(
            engine,
            "SELECT id FROM documents ORDER BY "
            "COALESCE(CAST(json_extract(metadata, '$.create_time') AS REAL), 0) ASC, id ASC "
            "LIMIT 20",
            [],
        )
        assert "TEMP B-TREE" not in plan, plan
        assert "idx_doc_create_time" in plan, plan
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_new_indexes_exist_after_initialize(tmp_path: Path):
    engine = await _make_engine(tmp_path)
    try:
        cursor = await engine.db_connection.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_doc_%'"
        )
        names = {row["name"] for row in await cursor.fetchall()}
        assert {
            "idx_doc_metadata",
            "idx_doc_persona_metadata",
            "idx_doc_status",
            "idx_doc_memory_type",
            "idx_doc_create_time",
        } <= names
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_recent_memory_results_still_correct_with_coalesce_expr(tmp_path: Path):
    engine = await _make_engine(tmp_path)
    try:
        now = time.time()
        for i in range(5):
            await engine.db_connection.execute(
                "INSERT INTO documents(id, doc_id, text, metadata, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
                (
                    i + 1,
                    f"uuid-{i + 1}",
                    f"m{i}",
                    json.dumps(
                        {
                            "session_id": "s1",
                            "status": "active",
                            "create_time": now - (4 - i) * 3600,
                        }
                    ),
                ),
            )
        # memory missing create_time must be excluded by the age window
        await engine.db_connection.execute(
            "INSERT INTO documents(id, doc_id, text, metadata, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
            (99, "uuid-99", "no-time", json.dumps({"session_id": "s1"})),
        )
        await engine.db_connection.commit()

        results = await engine._get_recent_memory_results(3, "s1", None)
        assert [r.doc_id for r in results] == [5, 4, 3]
        assert all(r.doc_id != 99 for r in results)
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_engine_close_releases_reusable_read_connection(tmp_path: Path):
    """MemoryEngine 持有长只读连接，close() 必须把它关掉（避免文件句柄泄漏）。"""
    engine = await _make_engine(tmp_path)
    try:
        await engine.bm25_retriever.search("任何查询", limit=1)
        engine.recall_cache.set((engine.recall_cache.generation, "query"), [])
        assert engine.bm25_retriever._reader.connection is not None
    finally:
        await engine.close()
    assert engine.bm25_retriever._reader.connection is None
    assert engine.db_connection is None
    assert not engine.recall_cache.entries


@pytest.mark.asyncio
async def test_graph_edges_neighbor_query_uses_source_and_target_indexes(
    tmp_path: Path,
):
    """邻居扩展和 hub 度统计必须在 source/target 两侧均命中复合索引，避免扫 status 索引。"""
    from astrbot_plugin_livingmemory.storage.graph_store import GraphStore

    store = GraphStore(str(tmp_path / "graph_idx.db"))
    await store.initialize()
    async with store._connect() as db:
        cursor = await db.execute(
            """
            EXPLAIN QUERY PLAN
            SELECT target_node_id AS neighbor_id, weight AS edge_weight
            FROM graph_edges
            WHERE status = 'active' AND source_node_id IN (1, 2, 3)
            UNION ALL
            SELECT source_node_id AS neighbor_id, weight AS edge_weight
            FROM graph_edges
            WHERE status = 'active' AND target_node_id IN (1, 2, 3)
            """
        )
        plan = "\n".join(str(row[3]) for row in await cursor.fetchall())
    assert "idx_graph_edges_source" in plan, plan
    assert "idx_graph_edges_target" in plan, plan
    assert "idx_graph_edges_status_weight" not in plan, plan


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "previous_source", [None, "previous SQLite source", "legacy key"]
)
async def test_existing_float_indexes_are_rebuilt_before_decay(
    tmp_path: Path, previous_source: str | None
):
    path = tmp_path / "memory.db"
    engine = await _make_engine(tmp_path)
    try:
        async with engine._write_transaction() as db:
            await db.execute(
                "INSERT INTO documents(doc_id, text, metadata, created_at, updated_at) "
                "VALUES ('memory-1', 'synthetic memory', ?, '2026-01-01', '2026-01-01')",
                (
                    json.dumps(
                        {
                            "create_time": 1.25,
                            "last_access_time": 2.5,
                            "importance": 0.5,
                        }
                    ),
                ),
            )
    finally:
        await engine.close()

    # Build stale keys with a different JSON number conversion. Opening the file
    # normally again simulates switching back to SQLite's built-in conversion.
    with closing(sqlite3.connect(path)) as db, db:
        db.create_function("json_extract", 2, lambda *_: 0.0, deterministic=True)
        db.execute("REINDEX idx_doc_create_time")
        db.execute("REINDEX idx_doc_last_access_metadata")
        db.execute("REINDEX idx_doc_importance_metadata")
        if previous_source is None:
            db.execute(
                "DELETE FROM migration_status WHERE key = 'document_float_indexes_sqlite_source'"
            )
        elif previous_source == "legacy key":
            db.execute(
                "UPDATE migration_status SET key = 'document_timestamp_indexes_sqlite_source', "
                "value = sqlite_source_id() "
                "WHERE key = 'document_float_indexes_sqlite_source'"
            )
        else:
            db.execute(
                "UPDATE migration_status SET value = ? "
                "WHERE key = 'document_float_indexes_sqlite_source'",
                (previous_source,),
            )

    with closing(sqlite3.connect(path)) as db:
        before = db.execute("SELECT * FROM documents NOT INDEXED").fetchall()
        problems = [row[0] for row in db.execute("PRAGMA integrity_check")]
        assert any("idx_doc_create_time" in problem for problem in problems)
        assert any("idx_doc_last_access_metadata" in problem for problem in problems)
        assert any("idx_doc_importance_metadata" in problem for problem in problems)

    engine = await _make_engine(tmp_path)
    try:
        db = engine.db_connection
        assert [
            tuple(row)
            for row in await db.execute_fetchall("SELECT * FROM documents NOT INDEXED")
        ] == before
        assert [
            tuple(row) for row in await db.execute_fetchall("PRAGMA integrity_check")
        ] == [("ok",)]
        statements = []
        await db.set_trace_callback(statements.append)
        await engine._create_tables()
        assert not any(sql.startswith("REINDEX") for sql in statements)
        assert await engine.apply_daily_decay(0.1) == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_vector_selector_limits_after_scope_and_keeps_int64(tmp_path):
    from astrbot_plugin_livingmemory.core.retrieval.vector_search import retrieve_documents
    from tests.real_engine_support import make_engine, close_engine

    engine, db = await make_engine(tmp_path)
    try:
        conn = engine.db_connection
        await conn.executemany(
            "INSERT INTO documents(id, doc_id, text, metadata, created_at, updated_at) "
            "VALUES (?, ?, 'tea', ?, datetime('now'), datetime('now'))",
            [(2**33 + i, str(i), json.dumps({"session_id":"mine" if i % 2 else "other"}))
             for i in range(1, 11)],
        )
        await conn.commit()
        ids = await retrieve_documents(db, {"session_id":"mine"}, ids_only=True, limit=3)
        assert len(set(ids)) == 3
        assert set(ids) <= {2**33 + i for i in (1, 3, 5, 7, 9)}
        empty = await retrieve_documents(db, {"session_id":"none"}, ids_only=True)
        assert empty.size == 0
    finally:
        await close_engine(engine, db)

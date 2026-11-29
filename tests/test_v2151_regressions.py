"""Black-box regression tests for 2.15.1 stability fixes (#498, #502, #451, #442, #496)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import aiosqlite
import pytest
from astrbot.api import logger as astrbot_logger
from astrbot.api.platform import MessageType
from astrbot.core.message.components import Plain
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.memory_scope import adapter_access
from astrbot_plugin_livingmemory.core.processors.graph_extractor import GraphExtractor
from astrbot_plugin_livingmemory.core.processors.text_processor import TextProcessor
from astrbot_plugin_livingmemory.core.retrieval.graph_keyword_retriever import (
    GraphKeywordRetriever,
)
from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import HybridRetriever
from astrbot_plugin_livingmemory.core.utils.formatting import (
    format_memories_for_injection,
)
from astrbot_plugin_livingmemory.storage.graph_store import GraphStore
from astrbot_plugin_livingmemory.storage.sqlite_connection import open_connection

from tests.real_engine_support import close_engine, close_handler, make_engine, make_handler


# ── #498: open_connection() closes leaked connections on PRAGMA failure ──────


@pytest.mark.asyncio
async def test_open_connection_closes_connection_when_pragma_fails(
    tmp_path, monkeypatch
) -> None:
    """Regression #498: failed PRAGMA setup must close the aiosqlite connection."""
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"this is definitely not a sqlite database file")

    opened: list[aiosqlite.Connection] = []
    real_connect = aiosqlite.connect

    def _tracking_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(aiosqlite, "connect", _tracking_connect)

    with pytest.raises(sqlite3.DatabaseError):
        await open_connection(str(corrupt_db), apply_journal_mode=True)

    assert len(opened) == 1
    # Connection worker thread must have been stopped and closed cleanly.
    with pytest.raises(ValueError, match="no active connection"):
        _ = opened[0]._conn
    assert opened[0]._running is False


# ── #502: timestamp plausibility & dirty importance/score in injection/recall ─


def test_format_memories_for_injection_handles_dirty_timestamps_and_importance() -> None:
    """Regression #502: placeholders/ms/us timestamps & non-float importance never drop memories."""
    # 2026-11-28 (exact date in UTC+8 and UTC)
    valid_sec = 1795810141.874
    cases = [
        ("normal_sec", valid_sec, 0.7),
        ("bool_true", True, "0.8"),
        ("placeholder_1", 1, None),
        ("placeholder_60", 60, "not-a-number"),
        ("str_1", "1", 1e18),
        ("negative", -1, -5.0),
        ("millis", 1795810141874, 0.6),
        ("micros", 1795810141874000, 0.6),
        ("none_ts", None, 0.5),
        ("zero_ts", 0, 0.5),
    ]
    memories = [
        {
            "content": f"memory_payload_{label}",
            "score": "bad-score" if label == "placeholder_1" else 0.9,
            "metadata": {"create_time": ts, "importance": imp},
        }
        for label, ts, imp in cases
    ]

    output = format_memories_for_injection(memories, max_chars=20000)

    # None of the 10 memories may be silently dropped.
    for label, _ts, _imp in cases:
        assert f"memory_payload_{label}" in output

    # Placeholder timestamps must never render 1970.
    assert "1970-" not in output
    # Clamped importance never renders 1000000000000000000.00.
    assert "1000000000000" not in output
    # Normal, ms, and us timestamps all render valid 2026 dates (3 entries).
    assert output.count("2026-11-") == 3


@pytest.mark.asyncio
async def test_recall_injects_memory_with_dirty_importance_and_placeholder_time(
    tmp_path,
) -> None:
    """Regression #502 end-to-end: recall hook does not crash on dirty DB metadata."""
    session_id = "test:FriendMessage:u502"
    handler, manager, store, engine, db = await make_handler(tmp_path)
    try:
        doc_id = await engine.add_memory(
            "User keeps spare studio keys in the hallway cabinet",
            session_id=session_id,
            importance=0.7,
        )
        # Simulate external/legacy dirty metadata directly in SQLite.
        dirty_meta = json.dumps(
            {
                "session_id": session_id,
                "status": "active",
                "create_time": True,
                "importance": "0.7",
            }
        )
        await engine.db_connection.execute(
            "UPDATE documents SET metadata = ? WHERE id = ?",
            (dirty_meta, doc_id),
        )
        await engine.db_connection.commit()

        class _Evt:
            unified_msg_origin = session_id

            def get_message_type(self):
                return MessageType.FRIEND_MESSAGE

            def get_sender_id(self):
                return "u502"

            def get_self_id(self):
                return "bot"

            def get_sender_name(self):
                return "Tester"

            def get_group_id(self):
                return ""

            def get_message_str(self):
                return "where are my spare studio keys"

            def get_messages(self):
                return [Plain("where are my spare studio keys")]

            def get_platform_name(self):
                return "test"

            def get_platform_id(self):
                return "test-inst"

            def get_extra(self, key, default=None):
                return default

        req = SimpleNamespace(
            prompt="where are my spare studio keys",
            system_prompt="",
            contexts=[],
            extra_user_content_parts=[],
        )
        await handler.handle_memory_recall(_Evt(), req)

        injected = "\n".join(
            getattr(part, "text", "") for part in req.extra_user_content_parts
        )
        assert "spare studio keys" in injected
        assert "1970-" not in injected
    finally:
        await close_handler(handler, manager, store, engine, db)


# ── #451: graph retrieval is invariant to memory insertion order ─────────────


@pytest.mark.asyncio
async def test_graph_keyword_retrieval_is_independent_of_write_order(tmp_path) -> None:
    """Regression #451: writing the same memories in [1,2,3] vs [3,2,1] yields identical hits."""
    records = {
        1: "用户把备用钥匙交给小宁保管。",
        2: "小说里小陈把钥匙丢在车站，和用户无关。",
        3: "同事小王把钥匙放进办公室抽屉，和用户无关。",
    }
    extractor = GraphExtractor()
    text_processor = TextProcessor()

    async def _run_order(order: list[int], subdir: str) -> list[int]:
        db_dir = tmp_path / subdir
        db_dir.mkdir(parents=True, exist_ok=True)
        store = GraphStore(str(db_dir / "graph.db"))
        await store.initialize()
        try:
            for mem_id in order:
                content = records[mem_id]
                extracted = extractor.extract(
                    source_memory_id=mem_id,
                    content=content,
                    metadata={
                        "session_id": "s-order",
                        "persona_id": "p-order",
                        "topics": ["钥匙"],
                        "importance": 0.5,
                        "create_time": 1700000000.0,
                    },
                )
                await store.store_graph_structure(
                    extracted.nodes, extracted.edges, extracted.entries
                )
            retriever = GraphKeywordRetriever(store, text_processor)
            hits = await retriever.search(
                "备用钥匙", limit=2, session_id="s-order", persona_id="p-order"
            )
            return [hit.doc_id for hit in hits]
        finally:
            await store.close()

    forward = await _run_order([1, 2, 3], "forward")
    reverse = await _run_order([3, 2, 1], "reverse")

    assert len(forward) == 2
    assert forward == reverse


# ── #442: debug log when scope/adapter filters result in 0 hits ──────────────


@pytest.mark.asyncio
async def test_zero_hit_recall_under_active_filters_logs_debug_context(
    tmp_path, monkeypatch
) -> None:
    """Regression #442: silent 0-hit scope/adapter filtering emits a debug diagnostic."""
    engine, db = await make_engine(tmp_path)
    recorded_debug: list[str] = []
    real_debug = astrbot_logger.debug

    def _capture_debug(msg, *args, **kwargs):
        recorded_debug.append(str(msg))
        return real_debug(msg, *args, **kwargs)

    monkeypatch.setattr(astrbot_logger, "debug", _capture_debug)
    try:
        cfg = ConfigManager({"filtering_settings": {"shared_adapter_ids": ["qq-a"]}})
        with adapter_access(cfg, "qq-a", write=True):
            await engine.add_memory(
                "User birthday is March 12",
                session_id="livingmemory:user:aiocqhttp:578778930",
            )

        with adapter_access(cfg, "qq-official-b"):
            hits = await engine.search_memories(
                "birthday",
                k=5,
                session_id="livingmemory:user:qq_official:hash-xyz",
            )
        assert hits == []
        assert any(
            "0 hits under active filters" in line
            and "livingmemory:user:qq_official:hash-xyz" in line
            and "qq-official-b" in line
            for line in recorded_debug
        )
    finally:
        await close_engine(engine, db)


# ── #496 secondary: Rerank timeout logs elapsed & timeout instead of empty e ─


@pytest.mark.asyncio
async def test_hybrid_retriever_rerank_timeout_logs_elapsed_and_falls_back(
    tmp_path, monkeypatch
) -> None:
    """Regression #496 note: TimeoutError in rerank logs elapsed/timeout and keeps RRF results."""

    class _SlowRerankProvider:
        async def rerank(self, query: str, documents: list[str]):
            del query, documents
            await asyncio.sleep(5.0)
            return []

    warnings: list[str] = []
    real_warning = astrbot_logger.warning

    def _capture_warning(msg, *args, **kwargs):
        warnings.append(str(msg))
        return real_warning(msg, *args, **kwargs)

    monkeypatch.setattr(astrbot_logger, "warning", _capture_warning)

    engine, db = await make_engine(
        tmp_path,
        config={
            "rerank_enabled": True,
            "retrieval_timeout_seconds": 0.05,
            "min_similarity_for_retrieval": 0.0,
        },
    )
    try:
        await engine.add_memory("User likes roasted oolong tea", session_id="s-rerank")
        await engine.add_memory("User reads sci-fi novels on trains", session_id="s-rerank")

        retriever = HybridRetriever(
            bm25_retriever=engine.bm25_retriever,
            vector_retriever=engine.vector_retriever,
            rrf_fusion=engine.rrf_fusion,
            config={
                **engine.config,
                "rerank_enabled": True,
                "retrieval_timeout_seconds": 0.05,
            },
            rerank_provider_resolver=lambda: _SlowRerankProvider(),
        )
        results = await retriever.search("oolong tea", k=2, session_id="s-rerank")

        assert len(results) >= 1
        assert any(
            "Rerank 超时降级" in msg and "elapsed=" in msg and "timeout=0.05s" in msg
            for msg in warnings
        )
    finally:
        await close_engine(engine, db)

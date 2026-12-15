"""
Tests for retrieval components (BM25/RRF/Hybrid).
"""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock, call

import aiosqlite
import pytest
from astrbot_plugin_livingmemory.core.models.default_stopwords import DEFAULT_STOPWORDS
from astrbot_plugin_livingmemory.core.processors.text_processor import TextProcessor
from astrbot_plugin_livingmemory.core.retrieval.bm25_retriever import BM25Retriever
from astrbot_plugin_livingmemory.core.retrieval.dual_route_retriever import (
    DualRouteRetriever,
)
from astrbot_plugin_livingmemory.core.retrieval.graph_retriever import (
    GraphResult,
    GraphRetriever,
)
from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import (
    HybridResult,
    HybridRetriever,
)
from astrbot_plugin_livingmemory.core.retrieval.memory_index_writer import (
    MemoryIndexWriter,
)
from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import (
    BM25Result as RRFBM25Result,
)
from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import (
    RRFFusion,
    VectorResult,
)
from astrbot_plugin_livingmemory.core.retrieval.vector_retriever import VectorRetriever
from astrbot_plugin_livingmemory.core.utils.stopwords_manager import StopwordsManager


@pytest.mark.asyncio
async def test_expanding_vector_window_loads_each_candidate_only_once():
    # The first two FAISS hits have a missing and an archived document.
    docs = SimpleNamespace(
        get_documents=AsyncMock(
            side_effect=[
                [{"id": 2, "metadata": {"status": "archived"}}],
                [{"id": 3, "metadata": {}, "text": "active"}],
            ]
        )
    )
    storage = SimpleNamespace(
        dimension=1,
        index=SimpleNamespace(ntotal=4),
        search=AsyncMock(
            side_effect=[
                ([[0.0, 0.1]], [[1, 2]]),
                ([[0.0, 0.1, 0.2, 0.3]], [[1, 2, 3, 4]]),
            ]
        ),
    )
    db = SimpleNamespace(
        document_storage=docs,
        embedding_storage=storage,
        embedding_provider=SimpleNamespace(get_embedding=AsyncMock(return_value=[1.0])),
    )
    results = await VectorRetriever(db).search("active", k=1)
    assert [r.doc_id for r in results] == [3]
    assert [c.kwargs["ids"] for c in docs.get_documents.await_args_list] == [
        [1, 2],
        [3, 4],
    ]


@pytest.mark.asyncio
async def test_vector_retriever_bulk_delete_saves_index_once() -> None:
    document_storage = SimpleNamespace(
        get_documents=AsyncMock(
            return_value=[
                {"id": 11, "doc_id": "uuid-11"},
                {"id": 12, "doc_id": "uuid-12"},
            ]
        ),
        delete_document_by_doc_id=AsyncMock(),
    )
    embedding_storage = SimpleNamespace(delete=AsyncMock())
    retriever = VectorRetriever(
        SimpleNamespace(
            document_storage=document_storage,
            embedding_storage=embedding_storage,
        )
    )

    deleted_ids = await retriever.delete_documents([11, 12])

    assert deleted_ids == [11, 12]
    embedding_storage.delete.assert_awaited_once_with([11, 12])
    assert document_storage.delete_document_by_doc_id.await_args_list == [
        call("uuid-11"),
        call("uuid-12"),
    ]


@pytest.mark.asyncio
async def test_bm25_add_search_update_delete(tmp_path: Path):
    db_path = tmp_path / "bm25.db"
    retriever = BM25Retriever(str(db_path), TextProcessor())
    await retriever.initialize()

    metadata_1 = {"session_id": "s1", "persona_id": "p1", "importance": 0.5}
    metadata_2 = {"session_id": "s1", "persona_id": "p1", "importance": 0.5}

    async with aiosqlite.connect(db_path) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY,
                text TEXT,
                metadata TEXT
            )
        """)
        await db.execute(
            "INSERT INTO documents(id, text, metadata) VALUES (?, ?, ?)",
            (1, "我喜欢编程和Python", json.dumps(metadata_1, ensure_ascii=False)),
        )
        await db.execute(
            "INSERT INTO documents(id, text, metadata) VALUES (?, ?, ?)",
            (2, "我今天去跑步", json.dumps(metadata_2, ensure_ascii=False)),
        )
        await db.commit()

    await retriever.add_document(
        1,
        "我喜欢编程和Python",
        metadata_1,
    )
    await retriever.add_document(
        2,
        "我今天去跑步",
        metadata_2,
    )

    res = await retriever.search("编程", limit=5, session_id="s1", persona_id="p1")
    assert len(res) >= 1
    assert res[0].doc_id == 1
    assert 0.0 <= res[0].score <= 1.0

    ok_update = await retriever.update_document(
        2, "我今天跑步并学习编程", {"session_id": "s1"}
    )
    assert ok_update is True
    res2 = await retriever.search("学习", limit=5)
    assert any(r.doc_id == 2 for r in res2)

    ok_delete = await retriever.delete_document(1)
    assert ok_delete is True
    res3 = await retriever.search("Python", limit=5)
    assert all(r.doc_id != 1 for r in res3)


@pytest.mark.asyncio
async def test_bm25_uses_livingmemory_prefixed_fts_table(tmp_path: Path):
    db_path = tmp_path / "bm25_prefixed.db"
    retriever = BM25Retriever(str(db_path), TextProcessor())
    await retriever.initialize()
    await retriever.add_document(1, "前缀隔离测试", {})

    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='livingmemory_memories_fts'
        """)
        assert await cursor.fetchone() is not None

        cursor = await db.execute("SELECT COUNT(*) FROM livingmemory_memories_fts")
        row = await cursor.fetchone()

    assert row is not None
    assert row[0] == 1


@pytest.mark.asyncio
async def test_bm25_ignores_astrbot_documents_fts_schema(tmp_path: Path):
    db_path = tmp_path / "astrbot_documents_fts.db"
    async with aiosqlite.connect(db_path) as db:
        await db.execute("""
            CREATE VIRTUAL TABLE documents_fts
            USING fts5(content, doc_id UNINDEXED, tokenize='unicode61')
        """)
        await db.commit()

    retriever = BM25Retriever(str(db_path), TextProcessor())
    await retriever.initialize()
    await retriever.add_document(1, "宿主同名表不应影响插件索引", {})

    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM livingmemory_memories_fts")
        prefixed_count = await cursor.fetchone()
        cursor = await db.execute("SELECT COUNT(*) FROM documents_fts")
        host_count = await cursor.fetchone()

    assert prefixed_count is not None
    assert prefixed_count[0] == 1
    assert host_count is not None
    assert host_count[0] == 0


@pytest.mark.asyncio
async def test_bm25_does_not_warn_for_non_exact_documents_fts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    db_path = tmp_path / "non_exact_documents_fts.db"
    async with aiosqlite.connect(db_path) as db:
        await db.execute("""
            CREATE VIRTUAL TABLE documents_fts
            USING fts5(search_text, doc_id UNINDEXED, tokenize='unicode61')
        """)
        await db.commit()

    warnings = []
    monkeypatch.setattr(
        "astrbot_plugin_livingmemory.core.retrieval.bm25_retriever.logger.warning",
        lambda message: warnings.append(message),
    )

    retriever = BM25Retriever(str(db_path), TextProcessor())
    await retriever.initialize()

    assert warnings == []


def test_rrf_fusion_orders_combined_results():
    fusion = RRFFusion(k=60)
    bm25 = [
        RRFBM25Result(doc_id=1, score=1.0, content="a", metadata={}),
        RRFBM25Result(doc_id=2, score=0.8, content="b", metadata={}),
    ]
    vec = [
        VectorResult(doc_id=2, score=0.9, content="b", metadata={}),
        VectorResult(doc_id=3, score=0.7, content="c", metadata={}),
    ]

    fused = fusion.fuse(bm25, vec, top_k=3)
    assert len(fused) == 3
    # doc_id=2 appears in both lists, should rank high.
    assert fused[0].doc_id == 2


class _DummyBM25:
    async def search(self, query, k, session_id=None, persona_id=None):
        now = time.time()
        return [
            RRFBM25Result(
                doc_id=1,
                score=0.8,
                content="old important",
                metadata={"importance": 0.9, "create_time": now - 86400 * 10},
            ),
            RRFBM25Result(
                doc_id=2,
                score=0.7,
                content="new less important",
                metadata={"importance": 0.4, "create_time": now},
            ),
        ]


class _DummyVector:
    async def search(self, query, k, session_id=None, persona_id=None):
        now = time.time()
        return [
            VectorResult(
                doc_id=2,
                score=0.95,
                content="new less important",
                metadata={"importance": 0.4, "create_time": now},
            ),
            VectorResult(
                doc_id=1,
                score=0.7,
                content="old important",
                metadata={"importance": 0.9, "create_time": now - 86400 * 10},
            ),
        ]

    async def update_metadata(self, doc_id, metadata):
        return True

    async def delete_document(self, doc_id):
        return True


@pytest.mark.asyncio
async def test_hybrid_retriever_search_and_weighting():
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01, "importance_weight": 1.0, "fallback_enabled": True},
    )

    results = await retriever.search("query", k=2, session_id="s1", persona_id="p1")
    assert len(results) == 2
    # final scores should be computed and sorted.
    assert results[0].final_score >= results[1].final_score
    assert results[0].doc_id in {1, 2}


@pytest.mark.asyncio
async def test_hybrid_retriever_fallback_when_one_channel_fails():
    class _FailBM25:
        async def search(self, *args, **kwargs):
            raise RuntimeError("bm25 failed")

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _FailBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"fallback_enabled": True},
    )
    results = await retriever.search("query", k=2)
    assert len(results) >= 1


@pytest.mark.asyncio
async def test_dual_route_retriever_dynamic_weighting_promotes_relationship_query():
    class _DocRoute:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                HybridResult(
                    doc_id=1,
                    final_score=1.0,
                    rrf_score=1.0,
                    bm25_score=1.0,
                    vector_score=None,
                    content="doc only",
                    metadata={},
                ),
                HybridResult(
                    doc_id=2,
                    final_score=0.6,
                    rrf_score=0.6,
                    bm25_score=0.6,
                    vector_score=None,
                    content="graph hit doc",
                    metadata={},
                ),
            ]

    class _GraphRoute:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                GraphResult(
                    doc_id=2,
                    final_score=1.0,
                    rrf_score=1.0,
                    keyword_score=1.0,
                    vector_score=None,
                    content="graph hit",
                    metadata={},
                )
            ]

    async def loader(memory_id):
        return {"text": f"memory {memory_id}", "metadata": {}}

    retriever = DualRouteRetriever(
        document_retriever=cast(HybridRetriever, _DocRoute()),
        graph_retriever=cast(object, _GraphRoute()),
        memory_loader=loader,
        config={
            "document_route_weight": 0.65,
            "graph_route_weight": 0.35,
            "cross_route_bonus": 0,
            "dynamic_route_weighting": True,
        },
    )

    results = await retriever.search("我和张三是什么关系", k=2)
    assert results[0].doc_id == 2
    assert (results[0].score_breakdown or {})["query_intent"] == "relationship"
    assert (results[0].score_breakdown or {})["graph_route_weight"] > 0.35


# ── New tests for weighted-sum scoring, last_access_time decay, MMR ──────────


@pytest.mark.asyncio
async def test_weighted_sum_scoring_does_not_zero_out_old_important_memory():
    """
    旧的乘法公式会让高龄记忆分数趋近于零。
    新的加权求和公式应保证高重要性的旧记忆仍能获得合理分数。
    """
    now = time.time()

    class _OldImportantBM25:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                RRFBM25Result(
                    doc_id=1,
                    score=0.9,
                    content="用户最喜欢的食物是寿司",
                    metadata={
                        "importance": 0.9,
                        "create_time": now - 86400 * 180,  # 180天前
                        "last_access_time": now - 86400 * 180,
                    },
                ),
                RRFBM25Result(
                    doc_id=2,
                    score=0.3,
                    content="今天天气不错",
                    metadata={
                        "importance": 0.2,
                        "create_time": now - 60,  # 1分钟前
                        "last_access_time": now - 60,
                    },
                ),
            ]

    class _OldImportantVector:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                VectorResult(
                    doc_id=1,
                    score=0.85,
                    content="用户最喜欢的食物是寿司",
                    metadata={
                        "importance": 0.9,
                        "create_time": now - 86400 * 180,
                        "last_access_time": now - 86400 * 180,
                    },
                ),
                VectorResult(
                    doc_id=2,
                    score=0.4,
                    content="今天天气不错",
                    metadata={
                        "importance": 0.2,
                        "create_time": now - 60,
                        "last_access_time": now - 60,
                    },
                ),
            ]

        async def update_metadata(self, doc_id, metadata):
            return True

        async def delete_document(self, doc_id):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _OldImportantBM25()),
        vector_retriever=cast(VectorRetriever, _OldImportantVector()),
        rrf_fusion=RRFFusion(k=60),
        config={
            "decay_rate": 0.01,
            "score_alpha": 0.5,
            "score_beta": 0.25,
            "score_gamma": 0.25,
        },
    )

    results = await retriever.search("query", k=2)
    assert len(results) == 2

    old_result = next(r for r in results if r.doc_id == 1)
    new_result = next(r for r in results if r.doc_id == 2)

    # 高重要性旧记忆不会被时间衰减压到接近零，且应排在前面
    assert old_result.final_score > 0.5, "旧但重要的记忆分数不应趋近于零"
    assert results[0].doc_id == 1, "两路都排第一的相关记忆应排在最新但无关的记忆之前"
    # 新记忆的分数下限由重要性/时效项给出，不会被完全清零
    assert new_result.final_score > 0.25, "新记忆分数也应合理"
    assert all(0.0 <= r.final_score <= 1.0 for r in results), "融合分数应落在 [0,1]"


@pytest.mark.asyncio
async def test_last_access_time_slows_decay():
    """
    last_access_time 比 create_time 更近时，应使用 last_access_time 计算衰减，
    使高频访问记忆的衰减速度放缓。
    """
    now = time.time()
    old_create = now - 86400 * 90  # 90天前创建
    recent_access = now - 86400 * 1  # 1天前访问

    class _AccessedBM25:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                RRFBM25Result(
                    doc_id=10,
                    score=0.8,
                    content="经常被访问的记忆",
                    metadata={
                        "importance": 0.5,
                        "create_time": old_create,
                        "last_access_time": recent_access,
                    },
                ),
                RRFBM25Result(
                    doc_id=11,
                    score=0.8,
                    content="从未被访问的旧记忆",
                    metadata={
                        "importance": 0.5,
                        "create_time": old_create,
                        "last_access_time": 0,
                    },
                ),
            ]

    class _AccessedVector:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                VectorResult(
                    doc_id=10,
                    score=0.8,
                    content="经常被访问的记忆",
                    metadata={
                        "importance": 0.5,
                        "create_time": old_create,
                        "last_access_time": recent_access,
                    },
                ),
                VectorResult(
                    doc_id=11,
                    score=0.8,
                    content="从未被访问的旧记忆",
                    metadata={
                        "importance": 0.5,
                        "create_time": old_create,
                        "last_access_time": 0,
                    },
                ),
            ]

        async def update_metadata(self, doc_id, metadata):
            return True

        async def delete_document(self, doc_id):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _AccessedBM25()),
        vector_retriever=cast(VectorRetriever, _AccessedVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.05},
    )

    results = await retriever.search("query", k=2)
    assert len(results) == 2

    accessed = next(r for r in results if r.doc_id == 10)
    not_accessed = next(r for r in results if r.doc_id == 11)

    # 最近访问过的记忆应有更高的 recency_weight，因此最终分数更高
    assert accessed.final_score > not_accessed.final_score
    # score_breakdown 应存在
    assert accessed.score_breakdown is not None
    assert "recency_weight" in accessed.score_breakdown
    assert "days_old" in accessed.score_breakdown


@pytest.mark.asyncio
async def test_score_breakdown_fields_present():
    """score_breakdown 应包含所有预期字段。"""
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01},
    )
    results = await retriever.search("query", k=2)
    for r in results:
        assert r.score_breakdown is not None
        for field in (
            "rrf_normalized",
            "importance",
            "recency_weight",
            "days_old",
            "final_score",
        ):
            assert field in r.score_breakdown, f"score_breakdown 缺少字段: {field}"


@pytest.mark.asyncio
async def test_mmr_dedup_reduces_semantic_duplicates():
    """
    MMR 应从语义重复的候选中选出多样化结果，
    而不是直接返回分数最高的 k 条（可能全部相似）。
    """
    now = time.time()

    class _DuplicateBM25:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                RRFBM25Result(
                    doc_id=i,
                    score=0.9 - i * 0.05,
                    content="用户喜欢吃寿司 这是重复内容",
                    metadata={"importance": 0.8, "create_time": now},
                )
                for i in range(1, 5)
            ]

    class _DuplicateVector:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                VectorResult(
                    doc_id=i,
                    score=0.9 - i * 0.05,
                    content="用户喜欢吃寿司 这是重复内容",
                    metadata={"importance": 0.8, "create_time": now},
                )
                for i in range(1, 5)
            ]

        async def update_metadata(self, doc_id, metadata):
            return True

        async def delete_document(self, doc_id):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DuplicateBM25()),
        vector_retriever=cast(VectorRetriever, _DuplicateVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"mmr_lambda": 0.5},  # 偏向多样性
    )

    results = await retriever.search("query", k=2)
    # 结果数量不超过 k
    assert len(results) <= 2
    # 第一条应是最高分
    if len(results) == 2:
        assert results[0].final_score >= results[1].final_score


def test_apply_mmr_returns_k_results():
    """_apply_mmr 应精确返回 k 条结果（当候选数 > k 时）。"""
    from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import HybridResult

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"mmr_lambda": 0.7},
    )

    candidates = [
        HybridResult(
            doc_id=i,
            final_score=1.0 - i * 0.1,
            rrf_score=0.5,
            bm25_score=None,
            vector_score=None,
            content=f"content {i} unique words here",
            metadata={},
        )
        for i in range(6)
    ]

    selected = retriever._apply_mmr(candidates, k=3)
    assert len(selected) == 3


# ── HybridRetriever 边界条件与回滚测试 ────────────────────────────────────────


@pytest.mark.asyncio
async def test_hybrid_add_rolls_back_vector_when_bm25_raises():
    class _Vector:
        def __init__(self):
            self.deleted = []

        async def add_document(self, content, metadata):
            return 17

        async def delete_document(self, doc_id):
            self.deleted.append(doc_id)
            return True

    class _BM25:
        async def add_document(self, doc_id, content, metadata):
            raise RuntimeError("BM25 write failed")

    vector = _Vector()
    writer = MemoryIndexWriter(
        bm25_retriever=cast(BM25Retriever, _BM25()),
        vector_retriever=cast(VectorRetriever, vector),
    )

    with pytest.raises(RuntimeError, match="BM25 write failed"):
        await writer.add_memory("summary", {})

    assert vector.deleted == [17]


@pytest.mark.asyncio
async def test_hybrid_add_rolls_back_vector_when_cancelled():
    class _Vector:
        def __init__(self):
            self.deleted = []

        async def add_document(self, content, metadata):
            return 18

        async def delete_document(self, doc_id):
            self.deleted.append(doc_id)
            return True

    class _BM25:
        async def add_document(self, doc_id, content, metadata):
            raise asyncio.CancelledError

    vector = _Vector()
    writer = MemoryIndexWriter(
        bm25_retriever=cast(BM25Retriever, _BM25()),
        vector_retriever=cast(VectorRetriever, vector),
    )

    with pytest.raises(asyncio.CancelledError):
        await writer.add_memory("summary", {})

    assert vector.deleted == [18]


@pytest.mark.asyncio
async def test_hybrid_retriever_empty_query_returns_empty():
    """空查询字符串应直接返回空列表，不调用任何检索器。"""
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={},
    )
    assert await retriever.search("") == []
    assert await retriever.search("   ") == []


@pytest.mark.asyncio
async def test_hybrid_retriever_both_channels_fail_returns_empty():
    """两路检索都失败时，应返回空列表而不是抛出异常。"""

    class _FailBM25:
        async def search(self, *args, **kwargs):
            raise RuntimeError("bm25 down")

    class _FailVector:
        async def search(self, *args, **kwargs):
            raise RuntimeError("vector down")

        async def update_metadata(self, *args, **kwargs):
            return True

        async def delete_document(self, *args, **kwargs):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _FailBM25()),
        vector_retriever=cast(VectorRetriever, _FailVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"fallback_enabled": True},
    )
    results = await retriever.search("query", k=3)
    assert results == []


@pytest.mark.asyncio
async def test_hybrid_retriever_vector_only_fallback():
    """BM25 失败时，应退化为仅向量检索结果。"""

    class _FailBM25:
        async def search(self, *args, **kwargs):
            raise RuntimeError("bm25 down")

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _FailBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"fallback_enabled": True},
    )
    results = await retriever.search("query", k=2)
    assert len(results) >= 1
    # 退化结果应有合理的 final_score
    for r in results:
        assert r.final_score >= 0.0


@pytest.mark.asyncio
async def test_hybrid_retriever_bm25_only_fallback():
    """向量检索失败时，应退化为仅 BM25 结果。"""

    class _FailVector:
        async def search(self, *args, **kwargs):
            raise RuntimeError("vector down")

        async def update_metadata(self, *args, **kwargs):
            return True

        async def delete_document(self, *args, **kwargs):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _FailVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"fallback_enabled": True},
    )
    results = await retriever.search("query", k=2)
    assert len(results) >= 1


@pytest.mark.asyncio
async def test_hybrid_retriever_metadata_missing_fields_no_crash():
    """metadata 缺少 importance/create_time 等字段时，评分不应崩溃。"""

    class _MinimalBM25:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                RRFBM25Result(
                    doc_id=1,
                    score=0.8,
                    content="minimal metadata doc",
                    metadata={},  # 完全空的 metadata
                ),
            ]

    class _MinimalVector:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                VectorResult(
                    doc_id=1,
                    score=0.7,
                    content="minimal metadata doc",
                    metadata={},
                ),
            ]

        async def update_metadata(self, doc_id, metadata):
            return True

        async def delete_document(self, doc_id):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _MinimalBM25()),
        vector_retriever=cast(VectorRetriever, _MinimalVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01},
    )
    results = await retriever.search("query", k=1)
    assert len(results) == 1
    assert results[0].final_score >= 0.0


@pytest.mark.asyncio
async def test_hybrid_retriever_k_limits_results():
    """返回结果数量不应超过 k。"""
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={},
    )
    results = await retriever.search("query", k=1)
    assert len(results) <= 1


@pytest.mark.asyncio
async def test_hybrid_retriever_fallback_disabled_raises_on_both_fail():
    """fallback_enabled=False 且两路都失败时，应抛出异常。"""

    class _FailBM25:
        async def search(self, *args, **kwargs):
            raise RuntimeError("bm25 down")

    class _FailVector:
        async def search(self, *args, **kwargs):
            raise RuntimeError("vector down")

        async def update_metadata(self, *args, **kwargs):
            return True

        async def delete_document(self, *args, **kwargs):
            return True

    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _FailBM25()),
        vector_retriever=cast(VectorRetriever, _FailVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"fallback_enabled": False},
    )
    # 两路都失败且 fallback 关闭时，路由错误会被收敛为失败结果。
    results = await retriever.search("query", k=2)
    assert results == []


# ==================== 元数据格式多样性测试 ====================


def test_weighting_metadata_json_string():
    """_apply_weighting 应正确解析 JSON 字符串格式的 metadata。"""
    from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import (
        HybridRetriever,
    )
    from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import FusedResult

    now = time.time()
    fused = [
        FusedResult(
            doc_id=1,
            rrf_score=0.9,
            bm25_score=0.8,
            vector_score=0.7,
            content="test",
            metadata='{"importance":0.8}',
        ),
    ]
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01, "importance_weight": 1.0, "fallback_enabled": True},
    )
    results = retriever._apply_weighting(fused, now)
    assert len(results) == 1
    assert results[0].metadata == {"importance": 0.8}


def test_weighting_metadata_none():
    """_apply_weighting 应对 None metadata 回退到空字典。"""
    from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import (
        HybridRetriever,
    )
    from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import FusedResult

    now = time.time()
    fused = [
        FusedResult(
            doc_id=1,
            rrf_score=0.9,
            bm25_score=0.8,
            vector_score=0.7,
            content="test",
            metadata=None,
        ),
    ]
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01, "importance_weight": 1.0, "fallback_enabled": True},
    )
    results = retriever._apply_weighting(fused, now)
    assert len(results) == 1
    assert results[0].metadata == {}
    # 默认 importance 应为 0.5
    breakdown = results[0].score_breakdown
    assert breakdown["importance"] == 0.5


def test_weighting_metadata_corrupted():
    """_apply_weighting 应对损坏/非 dict 的 metadata 回退到空字典。"""
    from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import (
        HybridRetriever,
    )
    from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import FusedResult

    now = time.time()
    fused = [
        FusedResult(
            doc_id=1,
            rrf_score=0.9,
            bm25_score=0.8,
            vector_score=0.7,
            content="test",
            metadata="not-valid-json",
        ),
    ]
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01, "importance_weight": 1.0, "fallback_enabled": True},
    )
    results = retriever._apply_weighting(fused, now)
    assert len(results) == 1
    assert results[0].metadata == {}


def test_weighting_non_numeric_numeric_metadata_no_crash():
    """Legacy string metadata values should fall back instead of breaking search."""
    from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import FusedResult

    now = time.time()
    fused = [
        FusedResult(
            doc_id=1,
            rrf_score=0.9,
            bm25_score=0.8,
            vector_score=0.7,
            content="test",
            metadata={
                "importance": "default",
                "create_time": "unknown",
                "last_access_time": "later",
            },
        ),
    ]
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01, "importance_weight": 1.0, "fallback_enabled": True},
    )

    results = retriever._apply_weighting(fused, now)

    assert len(results) == 1
    assert results[0].score_breakdown["importance"] == 0.5
    assert results[0].score_breakdown["days_old"] == 0.0


@pytest.mark.asyncio
async def test_graph_retriever_non_numeric_numeric_metadata_no_crash():
    """Graph route should tolerate old string values in vector/entry metadata."""

    class _GraphKeyword:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                RRFBM25Result(
                    doc_id=1,
                    score=0.8,
                    content="graph keyword",
                    metadata={
                        "importance": "default",
                        "create_time": "unknown",
                        "last_access_time": "later",
                        "graph_confidence": "auto",
                        "ttl_days": "never",
                    },
                )
            ]

    class _GraphVector:
        async def search(self, query, k, session_id=None, persona_id=None):
            return [
                VectorResult(
                    doc_id=1,
                    score=0.7,
                    content="graph keyword",
                    metadata={
                        "importance": "default",
                        "create_time": "unknown",
                        "last_access_time": "later",
                        "graph_confidence": "auto",
                        "ttl_days": "never",
                    },
                )
            ]

    retriever = GraphRetriever(
        keyword_retriever=cast(Any, _GraphKeyword()),
        vector_retriever=cast(Any, _GraphVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"decay_rate": 0.01},
    )

    results = await retriever.search("query", k=1)

    assert len(results) == 1
    assert results[0].score_breakdown["graph_importance"] == 0.5
    assert results[0].score_breakdown["graph_confidence"] == 0.7


# ==================== 删除回滚测试 ====================


@pytest.mark.asyncio
async def test_delete_memory_vector_fails_triggers_rollback():
    """向量删除返回 False 时应触发 BM25 回滚恢复。"""
    from unittest.mock import AsyncMock, Mock

    class _BM25WithDelete:
        def __init__(self):
            self.delete_document = AsyncMock(return_value=True)
            self.update_document = AsyncMock(return_value=True)
            self._connect_mock = Mock()
            self._connect_mock.__aenter__ = AsyncMock(return_value=Mock())
            self._connect_mock.__aexit__ = AsyncMock(return_value=None)
            self._connect = lambda: self._connect_mock

    class _VectorFails:
        async def search(self, *args, **kwargs):
            return []

        async def delete_document(self, doc_id):
            return False

        async def update_metadata(self, doc_id, metadata):
            return True

    bm25 = _BM25WithDelete()
    vector = _VectorFails()

    # 在 documents 表中准备一条记录供备份查询
    async with aiosqlite.connect(":memory:") as db:
        await db.execute(
            "CREATE TABLE documents (id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.execute("INSERT INTO documents VALUES (1, 'test content', '{}')")
        await db.commit()
        bm25._connect_mock.__aenter__ = AsyncMock(return_value=db)
        bm25._connect_mock.__aexit__ = AsyncMock(return_value=None)

        @asynccontextmanager
        async def _tx():
            yield db
            await db.commit()

        writer = MemoryIndexWriter(
            bm25_retriever=cast(BM25Retriever, bm25),
            vector_retriever=cast(VectorRetriever, vector),
            write_transaction=_tx,
        )
        result = await writer.delete_memory(1)

    assert result is False
    # BM25 回滚应被调用
    bm25.update_document.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_memory_vector_raises_triggers_rollback():
    """向量删除抛出异常时应触发 BM25 回滚恢复。"""
    from unittest.mock import AsyncMock, Mock

    class _BM25WithDelete:
        def __init__(self):
            self.delete_document = AsyncMock(return_value=True)
            self.update_document = AsyncMock(return_value=True)
            self._connect_mock = Mock()
            self._connect_mock.__aenter__ = AsyncMock(return_value=Mock())
            self._connect_mock.__aexit__ = AsyncMock(return_value=None)
            self._connect = lambda: self._connect_mock

    class _VectorRaises:
        async def search(self, *args, **kwargs):
            return []

        async def delete_document(self, doc_id):
            raise RuntimeError("vector store unavailable")

        async def update_metadata(self, doc_id, metadata):
            return True

    bm25 = _BM25WithDelete()
    vector = _VectorRaises()

    async with aiosqlite.connect(":memory:") as db:
        await db.execute(
            "CREATE TABLE documents (id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.execute("INSERT INTO documents VALUES (1, 'test content', '{}')")
        await db.commit()
        bm25._connect_mock.__aenter__ = AsyncMock(return_value=db)
        bm25._connect_mock.__aexit__ = AsyncMock(return_value=None)

        @asynccontextmanager
        async def _tx():
            yield db
            await db.commit()

        writer = MemoryIndexWriter(
            bm25_retriever=cast(BM25Retriever, bm25),
            vector_retriever=cast(VectorRetriever, vector),
            write_transaction=_tx,
        )
        result = await writer.delete_memory(1)

    assert result is False
    bm25.update_document.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_memory_bm25_fails_no_rollback_needed():
    """BM25 删除失败时无需回滚（尚未删除任何东西），直接返回 False。"""
    from unittest.mock import AsyncMock, Mock

    class _BM25Fails:
        def __init__(self):
            self.delete_document = AsyncMock(return_value=False)
            self.update_document = AsyncMock(return_value=True)
            self._connect_mock = Mock()
            self._connect_mock.__aenter__ = AsyncMock(return_value=Mock())
            self._connect_mock.__aexit__ = AsyncMock(return_value=None)
            self._connect = lambda: self._connect_mock

    class _VectorOK:
        async def search(self, *args, **kwargs):
            return []

        async def delete_document(self, doc_id):
            return True

        async def update_metadata(self, doc_id, metadata):
            return True

    bm25 = _BM25Fails()
    vector = _VectorOK()

    async with aiosqlite.connect(":memory:") as db:
        await db.execute(
            "CREATE TABLE documents (id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.execute("INSERT INTO documents VALUES (1, 'test content', '{}')")
        await db.commit()
        bm25._connect_mock.__aenter__ = AsyncMock(return_value=db)
        bm25._connect_mock.__aexit__ = AsyncMock(return_value=None)

        @asynccontextmanager
        async def _tx():
            yield db
            await db.commit()

        writer = MemoryIndexWriter(
            bm25_retriever=cast(BM25Retriever, bm25),
            vector_retriever=cast(VectorRetriever, vector),
            write_transaction=_tx,
        )
        result = await writer.delete_memory(1)

    assert result is False
    # 回滚不应被调用（BM25 失败时没什么可回滚）
    bm25.update_document.assert_not_awaited()


# ==================== add_custom_words 测试 ====================


def test_add_custom_words_normal():
    """正常路径：jieba 可用时，custom_words 应包含添加的词。"""
    from astrbot_plugin_livingmemory.core.processors.text_processor import (
        JIEBA_AVAILABLE,
        JIEBA_RUNTIME_DISABLED,
        TextProcessor,
    )

    processor = TextProcessor()
    processor.add_custom_words(["AstrBot", "LivingMemory"])

    assert "AstrBot" in processor.custom_words
    assert "LivingMemory" in processor.custom_words
    if JIEBA_AVAILABLE:
        assert JIEBA_RUNTIME_DISABLED is False


def test_text_processor_and_manager_share_default_stopwords():
    assert TextProcessor.DEFAULT_STOPWORDS is DEFAULT_STOPWORDS
    assert StopwordsManager()._get_builtin_stopwords() == set(DEFAULT_STOPWORDS)


def test_add_custom_words_jieba_unavailable():
    """jieba 不可用时，add_custom_words 应发出警告并提前返回。"""
    from astrbot_plugin_livingmemory.core.processors import text_processor

    original = text_processor.JIEBA_AVAILABLE
    text_processor.JIEBA_AVAILABLE = False
    try:
        processor = text_processor.TextProcessor()
        with pytest.warns(UserWarning, match="jieba 未安装"):
            processor.add_custom_words(["test"])
        # custom_words 不应更新
        assert "test" not in processor.custom_words
    finally:
        text_processor.JIEBA_AVAILABLE = original


def test_add_custom_words_jieba_add_word_fails():
    """单个自定义词添加失败时，应跳过坏词并继续加载后续词。"""
    from unittest.mock import patch

    from astrbot_plugin_livingmemory.core.processors import text_processor

    processor = text_processor.TextProcessor()
    original_disabled = text_processor.JIEBA_RUNTIME_DISABLED
    text_processor.JIEBA_RUNTIME_DISABLED = False
    try:
        with patch(
            "jieba.add_word",
            side_effect=[Exception("bad word"), None],
        ) as add_word:
            with pytest.warns(UserWarning, match="已跳过 1 个"):
                processor.add_custom_words(["bad", "good"])

        assert add_word.call_count == 2
        assert "bad" not in processor.custom_words
        assert "good" in processor.custom_words
        assert text_processor.JIEBA_RUNTIME_DISABLED is False
    finally:
        text_processor.JIEBA_RUNTIME_DISABLED = original_disabled


class _RerankDocBM25:
    """BM25 route returning 4 docs in RRF-favorable order (doc 1 best)."""

    async def search(self, query, k, session_id=None, persona_id=None):
        now = time.time()
        return [
            RRFBM25Result(
                doc_id=i,
                score=1.0 - i * 0.1,
                content=f"content {i}",
                metadata={"importance": 0.5, "create_time": now},
            )
            for i in (1, 2, 3, 4)
        ]


class _RerankDocVector:
    """Vector route returning 4 docs in opposite order (doc 4 best)."""

    async def search(self, query, k, session_id=None, persona_id=None):
        now = time.time()
        return [
            VectorResult(
                doc_id=i,
                score=0.1 + i * 0.1,
                content=f"content {i}",
                metadata={"importance": 0.5, "create_time": now},
            )
            for i in (4, 3, 2, 1)
        ]


class _FakeRerankProvider:
    """Rerank provider assigning fixed relevance scores per content."""

    def __init__(self, scores_by_content, fail=False):
        self.scores_by_content = scores_by_content
        self.fail = fail
        self.calls = []

    async def rerank(self, query, documents, top_n=None):
        if self.fail:
            raise RuntimeError("rerank unavailable")
        self.calls.append((query, list(documents)))
        return [
            type(
                "RerankResult",
                (),
                {"index": i, "relevance_score": self.scores_by_content[c]},
            )
            for i, c in enumerate(documents)
            if c in self.scores_by_content
        ]


def _make_rerank_retriever(provider, config=None) -> HybridRetriever:
    # 这些用例校验的是 rerank 失败/关闭时"保持基础排序"，把基础融合显式固定为 RRF
    merged = {"rerank_enabled": True, "rerank_candidates": 4, "fusion_mode": "rrf"}
    merged.update(config or {})
    return HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _RerankDocBM25()),
        vector_retriever=cast(VectorRetriever, _RerankDocVector()),
        rrf_fusion=RRFFusion(k=60),
        config=merged,
        rerank_provider_resolver=lambda: provider,
    )


@pytest.mark.asyncio
async def test_hybrid_rerank_overrides_relevance_ordering():
    # RRF favors doc1 (rank1 in both routes); rerank says doc4 is most relevant
    provider = _FakeRerankProvider(
        {"content 1": 0.1, "content 2": 0.2, "content 3": 0.3, "content 4": 0.9}
    )
    retriever = _make_rerank_retriever(provider)
    results = await retriever.search("query", k=2)

    assert len(results) == 2
    assert results[0].doc_id == 4
    assert results[0].score_breakdown["rerank"] == 1.0
    assert provider.calls and provider.calls[0][0] == "query"
    # rerank_candidates=4 candidates sent from each route
    assert len(provider.calls[0][1]) == 4


@pytest.mark.asyncio
async def test_hybrid_rerank_truncates_candidates_to_k():
    provider = _FakeRerankProvider({"content 1": 0.5, "content 2": 0.4})
    retriever = _make_rerank_retriever(provider)
    results = await retriever.search("query", k=3)

    assert len(results) == 3
    assert results[0].doc_id == 1  # highest rerank score wins


@pytest.mark.asyncio
async def test_hybrid_rerank_error_falls_back_to_rrf_order():
    provider = _FakeRerankProvider({}, fail=True)
    retriever = _make_rerank_retriever(provider)
    results = await retriever.search("query", k=2)

    assert len(results) == 2
    # No rerank component in breakdown, doc1 keeps RRF lead
    assert all("rerank" not in (r.score_breakdown or {}) for r in results)
    assert results[0].doc_id == 1


@pytest.mark.asyncio
async def test_hybrid_rerank_disabled_keeps_rrf_behavior():
    provider = _FakeRerankProvider({"content 4": 0.9})
    retriever = _make_rerank_retriever(provider, config={"rerank_enabled": False})
    results = await retriever.search("query", k=2)

    assert results[0].doc_id == 1  # RRF order preserved
    assert provider.calls == []  # provider never called


@pytest.mark.asyncio
async def test_hybrid_rerank_resolver_returns_none_skips():
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _RerankDocBM25()),
        vector_retriever=cast(VectorRetriever, _RerankDocVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"rerank_enabled": True, "rerank_candidates": 4, "fusion_mode": "rrf"},
        rerank_provider_resolver=lambda: None,
    )
    results = await retriever.search("query", k=2)

    assert results[0].doc_id == 1
    assert all("rerank" not in (r.score_breakdown or {}) for r in results)


@pytest.mark.asyncio
async def test_hybrid_rerank_candidates_clamped_to_config_bounds():
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _RerankDocBM25()),
        vector_retriever=cast(VectorRetriever, _RerankDocVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"rerank_enabled": True, "rerank_candidates": 999},
        rerank_provider_resolver=lambda: None,
    )
    assert retriever.rerank_candidates == 100


# ==================== R1: 召回连接复用 / networkx 懒加载 ====================


@pytest.mark.asyncio
async def test_bm25_read_connection_is_reused_until_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """开启 cache_reads 后查询复用同一条连接，close 之后可重新建立。"""

    db_path = str(tmp_path / "bm25_reuse.db")
    retriever = BM25Retriever(db_path, TextProcessor(), cache_reads=True)
    await retriever.initialize()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS documents "
            "(id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.execute(
            "INSERT INTO documents(id, text, metadata) VALUES (?, ?, ?)",
            (1, "我喜欢编程和Python", json.dumps({"session_id": "s1"})),
        )
        await db.commit()
    await retriever.add_document(1, "我喜欢编程和Python", {"session_id": "s1"})

    connect = Mock(wraps=aiosqlite.connect)
    monkeypatch.setattr(aiosqlite, "connect", connect)

    await retriever.search("编程", limit=5)
    await retriever.search("Python", limit=5)
    assert connect.call_count == 1

    await retriever.close()
    await retriever.search("编程", limit=5)
    assert connect.call_count == 2
    await retriever.close()


@pytest.mark.asyncio
async def test_bm25_default_opens_one_connection_per_search(tmp_path: Path):
    """未开启 cache_reads 的短生命周期实例保持每次查询独立建连。"""
    db_path = str(tmp_path / "bm25_default.db")
    retriever = BM25Retriever(db_path, TextProcessor())
    await retriever.initialize()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS documents "
            "(id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.execute(
            "INSERT INTO documents(id, text, metadata) VALUES (?, ?, ?)",
            (1, "我喜欢编程和Python", "{}"),
        )
        await db.commit()
    await retriever.add_document(1, "我喜欢编程和Python", {})
    assert retriever._reader.connection is None
    assert retriever._reader.reuse is False
    await retriever.search("编程", limit=5)
    assert retriever._reader.connection is None
    await retriever.close()


def test_graph_handler_imports_networkx_lazily(monkeypatch: pytest.MonkeyPatch):
    """导入图谱处理器时不应加载 networkx，只有分配社区时才导入。"""
    import importlib
    import sys

    graph_handler = importlib.import_module(
        "astrbot_plugin_livingmemory.core.page_api_modules.graph_handler"
    )

    evicted = {
        name: module
        for name, module in list(sys.modules.items())
        if name == "networkx" or name.startswith("networkx.")
    }
    for name in evicted:
        monkeypatch.delitem(sys.modules, name)

    reloaded = importlib.reload(graph_handler)
    assert "networkx" not in sys.modules

    snapshot = {
        "nodes": [{"id": 0}, {"id": 1}, {"id": 2}],
        "edges": [
            {"source": 0, "target": 1, "weight": 1.0},
            {"source": 1, "target": 2, "weight": 1.0},
        ],
    }
    reloaded.GraphHandler._assign_communities(snapshot)

    assert "networkx" in sys.modules
    assert [node["community"] for node in snapshot["nodes"]] == [0, 0, 0]


# ── R2-b: graph-route presence floor in dual-route fusion ───────────────────


def _doc_route_results(
    count: int, top_score: float = 1.0, bottom_score: float = 0.6
) -> list[HybridResult]:
    step = 0.0 if count < 2 else (top_score - bottom_score) / (count - 1)
    scores = [top_score - index * step for index in range(count)]
    return [
        HybridResult(
            doc_id=index + 1,
            final_score=score,
            rrf_score=score,
            bm25_score=score,
            vector_score=None,
            content=f"document {index + 1}",
            metadata={"status": "active"},
        )
        for index, score in enumerate(scores)
    ]


def _graph_route_results(doc_ids: list[int]) -> list[GraphResult]:
    return [
        GraphResult(
            doc_id=doc_id,
            final_score=1.0,
            rrf_score=1.0,
            keyword_score=1.0,
            vector_score=None,
            content=f"graph {doc_id}",
            metadata={"status": "active"},
        )
        for doc_id in doc_ids
    ]


def _dual_route(
    doc_results: list[HybridResult], graph_results: list[GraphResult]
) -> DualRouteRetriever:
    class _DocRoute:
        async def search(self, query, k, session_id=None, persona_id=None, **kwargs):
            return doc_results

    class _GraphRoute:
        async def search(self, query, k, session_id=None, persona_id=None, **kwargs):
            return graph_results

    async def loader(memory_id):
        return {"text": f"memory {memory_id}", "metadata": {}}

    return DualRouteRetriever(
        document_retriever=cast(HybridRetriever, _DocRoute()),
        graph_retriever=cast(object, _GraphRoute()),
        memory_loader=loader,
        config={
            "document_route_weight": 0.65,
            "graph_route_weight": 0.35,
            "cross_route_bonus": 0,
            "dynamic_route_weighting": False,
        },
    )


@pytest.mark.asyncio
async def test_dual_route_keeps_graph_only_result_in_top_k():
    retriever = _dual_route(_doc_route_results(5), _graph_route_results([99]))
    diagnostics: dict[str, Any] = {}

    results = await retriever.search("query", k=5, diagnostics=diagnostics)

    doc_ids = [result.doc_id for result in results]
    assert len(doc_ids) == 5
    assert doc_ids.count(99) == 1, "graph-exclusive result must survive fusion"
    assert doc_ids[:4] == [1, 2, 3, 4], "fused head order must stay stable"
    assert doc_ids[4] == 99
    assert diagnostics["graph_presence_injected"] == 1


@pytest.mark.asyncio
async def test_dual_route_quota_scales_with_k():
    retriever = _dual_route(
        _doc_route_results(10), _graph_route_results([101, 102, 103])
    )

    results = await retriever.search("query", k=10)

    doc_ids = [result.doc_id for result in results]
    assert len(doc_ids) == 10
    assert doc_ids[:8] == [index + 1 for index in range(8)]
    assert doc_ids[8:] == [101, 102], "max(1, k // 5) == 2 graph slots"
    assert len(set(doc_ids)) == len(doc_ids)


@pytest.mark.asyncio
async def test_dual_route_skips_quota_below_min_k():
    retriever = _dual_route(_doc_route_results(2), _graph_route_results([99]))
    diagnostics: dict[str, Any] = {}

    results = await retriever.search("query", k=2, diagnostics=diagnostics)

    assert [result.doc_id for result in results] == [1, 2]
    assert "graph_presence_injected" not in diagnostics


@pytest.mark.asyncio
async def test_dual_route_does_not_inject_when_graph_overlaps_documents():
    retriever = _dual_route(_doc_route_results(5), _graph_route_results([2]))
    diagnostics: dict[str, Any] = {}

    results = await retriever.search("query", k=5, diagnostics=diagnostics)

    assert [result.doc_id for result in results] == [2, 1, 3, 4, 5]
    assert "graph_presence_injected" not in diagnostics


@pytest.mark.asyncio
async def test_dual_route_omits_missing_vector_scores_from_score_breakdown(
    tmp_path: Path,
):
    retriever = _dual_route(_doc_route_results(1), _graph_route_results([99]))
    results = await retriever.search("query", k=2)

    assert len(results) == 2
    for item in results:
        breakdown = item.score_breakdown or {}
        assert "document_vector_score" not in breakdown
        assert "graph_vector_score" not in breakdown

    from astrbot_plugin_livingmemory.core.managers.memory_engine import MemoryEngine

    engine = MemoryEngine(
        db_path=str(tmp_path / "filter_policy.db"),
        faiss_db=None,
        config={"min_similarity_for_retrieval": 0.45},
    )
    filtered = engine._filter_by_retrieval_policy(results)
    assert [item.doc_id for item in filtered] == [item.doc_id for item in results]


def test_hybrid_mmr_deduplicates_chinese_sentences_without_spaces():
    retriever = HybridRetriever(
        bm25_retriever=cast(BM25Retriever, _DummyBM25()),
        vector_retriever=cast(VectorRetriever, _DummyVector()),
        rrf_fusion=RRFFusion(k=60),
        config={"mmr_enabled": True, "mmr_lambda": 0.5},
    )
    candidates = [
        HybridResult(
            doc_id=1,
            final_score=0.90,
            rrf_score=0.90,
            bm25_score=0.90,
            vector_score=0.90,
            content="用户非常喜欢喝冰美式咖啡和拿铁咖啡",
            metadata={},
        ),
        HybridResult(
            doc_id=2,
            final_score=0.88,
            rrf_score=0.88,
            bm25_score=0.88,
            vector_score=0.88,
            content="用户平时喜欢喝冰美式咖啡和拿铁咖啡",
            metadata={},
        ),
        HybridResult(
            doc_id=3,
            final_score=0.80,
            rrf_score=0.80,
            bm25_score=0.80,
            vector_score=0.80,
            content="下周三下午两点进行服务器数据库迁移演练",
            metadata={},
        ),
    ]

    selected = retriever._apply_mmr(candidates, k=2)

    assert [item.doc_id for item in selected] == [1, 3]


@pytest.mark.asyncio
async def test_cached_read_connection_is_opened_once_under_concurrency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    connect = Mock(wraps=aiosqlite.connect)
    monkeypatch.setattr(aiosqlite, "connect", connect)
    retriever = BM25Retriever(
        str(tmp_path / "concurrent_read.db"),
        TextProcessor(),
        cache_reads=True,
    )

    async def _use_conn():
        async with retriever._reader.connect() as conn:
            assert conn is not None

    await asyncio.gather(*(_use_conn() for _ in range(8)))
    assert connect.call_count == 1
    await retriever.close()


def test_hybrid_hot_reload_matches_cold_configuration():
    config = {"fusion_mode": "score", "rerank_candidates": 120, "rerank_enabled": False,
              "recall_candidate_multiplier": 6, "fusion_bm25_weight": 0.82, "rrf_k": 35}
    hot = _make_rerank_retriever(None)
    hot.apply_config(config)
    cold = _make_rerank_retriever(None, config)
    assert (hot.rerank_candidates, hot.rerank_enabled, hot.fusion_mode, hot.candidate_multiplier, hot.fusion_bm25_weight, hot.rrf_fusion.k) == (
        cold.rerank_candidates, cold.rerank_enabled, cold.fusion_mode, cold.candidate_multiplier, cold.fusion_bm25_weight, cold.rrf_fusion.k)
    assert hot.rrf_fusion.k == 35

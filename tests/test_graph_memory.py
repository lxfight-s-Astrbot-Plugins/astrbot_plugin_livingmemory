"""Tests for graph-memory indexing and dual-route retrieval."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest
from astrbot_plugin_livingmemory.core.managers.graph_memory_manager import (
    GraphMemoryManager,
)
from astrbot_plugin_livingmemory.core.managers.memory_engine import MemoryEngine
from astrbot_plugin_livingmemory.core.models.graph_models import (
    GraphEdge,
    GraphEntry,
    GraphNode,
)
from astrbot_plugin_livingmemory.core.processors.graph_extractor import GraphExtractor
from astrbot_plugin_livingmemory.core.processors.text_processor import TextProcessor
from astrbot_plugin_livingmemory.core.retrieval.graph_keyword_retriever import (
    GraphKeywordRetriever,
)
from astrbot_plugin_livingmemory.core.retrieval.graph_retriever import GraphRetriever
from astrbot_plugin_livingmemory.core.retrieval.graph_vector_retriever import (
    GraphVectorRetriever,
)
from astrbot_plugin_livingmemory.core.retrieval.rrf_fusion import RRFFusion
from astrbot_plugin_livingmemory.storage.graph_store import GraphStore
from astrbot_plugin_livingmemory.storage.schema import DOCUMENTS_INDEX_STATEMENTS


@dataclass
class _FakeRetrieveResult:
    similarity: float
    data: dict


class _FakeDocumentStorage:
    def __init__(self, db: "_FakeFaissDB"):
        self._db = db

    async def get_documents(self, metadata_filters, ids=None, limit=50, offset=0):
        docs = list(self._db.docs.values())
        if ids is not None:
            id_set = set(ids)
            docs = [doc for doc in docs if doc["id"] in id_set]

        for key, value in (metadata_filters or {}).items():
            docs = [doc for doc in docs if doc["metadata"].get(key) == value]

        docs = docs[offset : offset + limit]
        return [dict(doc) for doc in docs]

    async def count_documents(self, metadata_filters):
        docs = list(self._db.docs.values())
        for key, value in (metadata_filters or {}).items():
            docs = [doc for doc in docs if doc["metadata"].get(key) == value]
        return len(docs)


class _FakeFaissDB:
    def __init__(self):
        self.docs: dict[int, dict] = {}
        self._next_id = 1
        self.insert_batch_calls = 0
        self.delete_documents_calls = 0
        self.document_storage = _FakeDocumentStorage(self)

    async def insert(self, content: str, metadata: dict) -> int:
        doc_id = self._next_id
        self._next_id += 1
        self.docs[doc_id] = {
            "id": doc_id,
            "doc_id": f"uuid-{doc_id}",
            "text": content,
            "metadata": dict(metadata),
        }
        return doc_id

    async def insert_batch(self, contents: list[str], metadatas: list[dict]):
        self.insert_batch_calls += 1
        return [
            await self.insert(content, metadata)
            for content, metadata in zip(contents, metadatas, strict=True)
        ]

    async def retrieve(
        self, query: str, k: int, fetch_k: int, rerank: bool, metadata_filters=None
    ):
        results: list[_FakeRetrieveResult] = []
        for doc in self.docs.values():
            if metadata_filters:
                matched = True
                for key, value in metadata_filters.items():
                    if doc["metadata"].get(key) != value:
                        matched = False
                        break
                if not matched:
                    continue

            text = doc["text"]
            score = 0.9 if query in text else 0.2
            results.append(
                _FakeRetrieveResult(
                    similarity=score,
                    data={
                        "id": doc["id"],
                        "text": text,
                        "metadata": dict(doc["metadata"]),
                    },
                )
            )

        results.sort(key=lambda item: item.similarity, reverse=True)
        return results[:k]

    async def delete(self, uuid_doc_id: str) -> None:
        target = None
        for doc_id, doc in self.docs.items():
            if doc["doc_id"] == uuid_doc_id:
                target = doc_id
                break
        if target is not None:
            self.docs.pop(target, None)

    async def delete_documents(self, metadata_filters: dict) -> None:
        self.delete_documents_calls += 1
        matching_ids = [
            doc_id
            for doc_id, doc in self.docs.items()
            if all(
                doc["metadata"].get(key) == value
                for key, value in metadata_filters.items()
            )
        ]
        for doc_id in matching_ids:
            self.docs.pop(doc_id, None)

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_graph_vector_retriever_uses_bulk_faiss_operations():
    vector_db = SimpleNamespace(
        insert_batch=AsyncMock(return_value=[11]),
        delete_documents=AsyncMock(),
    )
    retriever = GraphVectorRetriever(vector_db)

    ids = await retriever.add_entries(
        [
            ("entry one", {"source_memory_id": 7}),
            ("entry two", {"source_memory_id": 7}),
        ]
    )
    await retriever.delete_entries(7, ids)

    assert ids == [11]
    vector_db.insert_batch.assert_awaited_once_with(
        contents=["entry one\nentry two"],
        metadatas=[
            {
                "source_memory_id": 7,
                "graph_vector_granularity": "memory",
                "graph_entry_count": 2,
            }
        ],
    )
    vector_db.delete_documents.assert_awaited_once_with(
        metadata_filters={"source_memory_id": 7}
    )


@pytest.mark.asyncio
async def test_graph_vector_retriever_batches_multiple_memories_in_one_save():
    vector_db = SimpleNamespace(insert_batch=AsyncMock(return_value=[11, 12]))
    retriever = GraphVectorRetriever(vector_db)

    ids = await retriever.add_memory_entries_batch(
        [
            [("memory one topic", {"source_memory_id": 7})],
            [
                ("memory two topic", {"source_memory_id": 8}),
                ("memory two fact", {"source_memory_id": 8}),
            ],
        ]
    )

    assert ids == [11, 12]
    vector_db.insert_batch.assert_awaited_once()
    call = vector_db.insert_batch.await_args.kwargs
    assert call["contents"] == [
        "memory one topic",
        "memory two topic\nmemory two fact",
    ]
    assert [metadata["source_memory_id"] for metadata in call["metadatas"]] == [
        7,
        8,
    ]


@pytest.mark.asyncio
async def test_graph_vector_retriever_skips_empty_bulk_delete():
    vector_db = SimpleNamespace(delete_documents=AsyncMock())
    retriever = GraphVectorRetriever(vector_db)

    await retriever.delete_entries(7, [])

    vector_db.delete_documents.assert_not_awaited()


@pytest.mark.asyncio
async def test_graph_vector_retriever_batches_multiple_source_deletes():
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
    retriever = GraphVectorRetriever(
        SimpleNamespace(
            document_storage=document_storage,
            embedding_storage=embedding_storage,
        )
    )

    await retriever.delete_entries_batch({7: [11], 8: [12]})

    embedding_storage.delete.assert_awaited_once_with([11, 12])
    assert document_storage.delete_document_by_doc_id.await_count == 2


@pytest.mark.asyncio
async def test_graph_memory_manager_indexes_nodes_edges_and_entries(tmp_path: Path):
    db_path = tmp_path / "graph_memory.db"
    graph_store = GraphStore(str(db_path))
    await graph_store.initialize()

    vector_db = _FakeFaissDB()
    graph_manager = GraphMemoryManager(
        graph_store=graph_store,
        graph_vector_retriever=GraphVectorRetriever(vector_db),
        graph_extractor=GraphExtractor(),
    )

    metadata = {
        "session_id": "test:private:s1",
        "persona_id": "persona_1",
        "importance": 0.8,
        "create_time": 1.0,
        "last_access_time": 1.0,
        "canonical_summary": "项目会议安排在明天下午三点",
        "topics": ["项目会议"],
        "participants": ["张三", "李四"],
        "key_facts": ["明天下午三点开会"],
    }

    await graph_manager.index_memory(1, metadata["canonical_summary"], metadata)

    stats = await graph_store.get_memory_entry_stats()
    assert stats["graph_nodes"] >= 4
    assert stats["graph_edges"] >= 3
    assert stats["graph_entries"] >= 4
    assert len(vector_db.docs) == 1
    vector_doc = next(iter(vector_db.docs.values()))
    assert vector_doc["metadata"]["graph_vector_granularity"] == "memory"
    assert vector_doc["metadata"]["graph_entry_count"] == stats["graph_entries"]


@pytest.mark.asyncio
async def test_graph_rebuild_failure_preserves_live_generation(
    tmp_path: Path, monkeypatch
):
    graph_store = GraphStore(str(tmp_path / "graph_rebuild_failure.db"))
    await graph_store.initialize()
    vector_db = _FakeFaissDB()
    manager = GraphMemoryManager(
        graph_store=graph_store,
        graph_vector_retriever=GraphVectorRetriever(vector_db),
        graph_extractor=GraphExtractor(),
    )
    metadata = {
        "canonical_summary": "live generation",
        "topics": ["stable"],
        "participants": ["Alice"],
        "key_facts": ["old graph remains available"],
    }
    await manager.index_memory(1, "live generation", metadata)
    live_snapshot = await graph_store.get_subgraph_for_memories([1])
    live_vector_ids = set(vector_db.docs)

    monkeypatch.setattr(
        manager.graph_vector_retriever,
        "add_memory_entries_batch",
        AsyncMock(side_effect=RuntimeError("embedding failed")),
    )

    async def _batches():
        yield [(2, "shadow generation", {**metadata, "topics": ["new"]})]

    with pytest.raises(RuntimeError, match="embedding failed"):
        await manager.rebuild_memory_batches(_batches())

    assert await graph_store.get_subgraph_for_memories([1]) == live_snapshot
    assert set(vector_db.docs) == live_vector_ids


@pytest.mark.asyncio
async def test_graph_rebuild_replays_concurrent_changes(tmp_path: Path):
    graph_store = GraphStore(str(tmp_path / "graph_rebuild_delta.db"))
    await graph_store.initialize()
    vector_db = _FakeFaissDB()
    manager = GraphMemoryManager(
        graph_store=graph_store,
        graph_vector_retriever=GraphVectorRetriever(vector_db),
        graph_extractor=GraphExtractor(),
    )
    metadata = {
        "canonical_summary": "initial memory",
        "topics": ["initial"],
        "participants": ["Alice"],
        "key_facts": ["initial fact"],
    }
    await manager.index_memory(1, "initial memory", metadata)

    rebuild_started = asyncio.Event()
    finish_rebuild = asyncio.Event()

    async def batches():
        yield [(1, "initial memory", metadata)]
        rebuild_started.set()
        await finish_rebuild.wait()

    rebuild_task = asyncio.create_task(manager.rebuild_memory_batches(batches()))
    await rebuild_started.wait()
    await manager.delete_memory(1)
    await manager.index_memory(
        2,
        "concurrent memory",
        {
            **metadata,
            "canonical_summary": "concurrent memory",
            "topics": ["concurrent"],
        },
    )
    finish_rebuild.set()
    await rebuild_task

    assert not (await graph_store.get_subgraph_for_memories([1]))["memories"]
    snapshot = await graph_store.get_subgraph_for_memories([2])
    assert {item["memory_id"] for item in snapshot["memories"]} == {2}
    assert len(vector_db.docs) == 1


@pytest.mark.asyncio
async def test_graph_memory_manager_rejects_entry_id_mismatch(tmp_path: Path):
    db_path = tmp_path / "graph_memory_mismatch.db"
    graph_store = GraphStore(str(db_path))
    await graph_store.initialize()

    class MismatchedGraphStore:
        async def replace_memory_graph(self, source_memory_id, nodes, edges, entries):
            removed, entry_ids = await graph_store.replace_memory_graph(
                source_memory_id, nodes, edges, entries
            )
            return removed, entry_ids[:-1]

        async def update_entry_vector_doc_ids(self, entry_vector_doc_ids):
            return await graph_store.update_entry_vector_doc_ids(entry_vector_doc_ids)

        async def delete_memory(self, source_memory_id):
            return await graph_store.delete_memory(source_memory_id)

    graph_manager = GraphMemoryManager(
        graph_store=MismatchedGraphStore(),
        graph_vector_retriever=GraphVectorRetriever(_FakeFaissDB()),
        graph_extractor=GraphExtractor(),
    )

    with pytest.raises(RuntimeError, match="graph entry id count mismatch"):
        await graph_manager.index_memory(
            1,
            "项目会议安排在明天下午三点",
            {
                "topics": ["项目会议"],
                "participants": ["张三"],
                "key_facts": ["明天下午三点开会"],
            },
        )


@pytest.mark.asyncio
async def test_graph_store_snapshot_builds_ui_ready_subgraphs(tmp_path: Path):
    db_path = tmp_path / "graph_snapshot.db"
    graph_store = GraphStore(str(db_path))
    await graph_store.initialize()

    manager = GraphMemoryManager(
        graph_store=graph_store,
        graph_vector_retriever=GraphVectorRetriever(_FakeFaissDB()),
        graph_extractor=GraphExtractor(),
    )

    await manager.index_memory(
        11,
        "Roadmap workshop with Alice",
        {
            "session_id": "test:private:s1",
            "persona_id": "persona_1",
            "importance": 0.82,
            "create_time": 10.0,
            "last_access_time": 12.0,
            "canonical_summary": "Roadmap workshop with Alice",
            "topics": ["roadmap"],
            "participants": ["Alice"],
            "key_facts": ["Finalize Q2 roadmap"],
        },
    )
    await manager.index_memory(
        12,
        "Deployment sync with Bob",
        {
            "session_id": "test:private:s1",
            "persona_id": "persona_1",
            "importance": 0.74,
            "create_time": 11.0,
            "last_access_time": 13.0,
            "canonical_summary": "Deployment sync with Bob",
            "topics": ["deployment"],
            "participants": ["Bob"],
            "key_facts": ["Prepare release checklist"],
        },
    )

    snapshot = await graph_store.get_graph_snapshot(session_id="test:private:s1")
    assert snapshot["nodes"]
    assert snapshot["edges"]
    assert snapshot["entries"]
    assert {memory["memory_id"] for memory in snapshot["memories"]} >= {11, 12}

    compact_snapshot = await graph_store.get_graph_snapshot(
        session_id="test:private:s1",
        limit_memories=1,
    )
    full_snapshot = await graph_store.get_full_graph_snapshot(
        session_id="test:private:s1"
    )
    assert {memory["memory_id"] for memory in full_snapshot["memories"]} == {11, 12}
    assert len(full_snapshot["memories"]) > len(compact_snapshot["memories"])
    assert len(full_snapshot["nodes"]) >= len(compact_snapshot["nodes"])
    assert len(full_snapshot["edges"]) >= len(compact_snapshot["edges"])

    focused = await graph_store.get_subgraph_for_memories([11])
    assert focused["memories"]
    assert focused["memories"][0]["memory_id"] == 11
    assert all(entry["memory_id"] == 11 for entry in focused["entries"])
    assert any(node["type"] == "person" for node in focused["nodes"])


@pytest.mark.asyncio
async def test_graph_retriever_supports_keyword_and_vector_search(tmp_path: Path):
    db_path = tmp_path / "graph_search.db"
    graph_store = GraphStore(str(db_path))
    await graph_store.initialize()
    vector_db = _FakeFaissDB()

    manager = GraphMemoryManager(
        graph_store=graph_store,
        graph_vector_retriever=GraphVectorRetriever(vector_db),
        graph_extractor=GraphExtractor(),
    )
    metadata = {
        "session_id": "test:private:s1",
        "persona_id": "persona_1",
        "importance": 0.7,
        "create_time": 1.0,
        "last_access_time": 1.0,
        "canonical_summary": "项目讨论记录",
        "topics": ["项目讨论"],
        "participants": ["张三"],
        "key_facts": ["明天下午三点开会"],
    }
    await manager.index_memory(5, metadata["canonical_summary"], metadata)

    text_processor = TextProcessor()
    retriever = GraphRetriever(
        keyword_retriever=GraphKeywordRetriever(graph_store, text_processor),
        vector_retriever=GraphVectorRetriever(vector_db),
        rrf_fusion=RRFFusion(60),
        config={},
    )

    results = await retriever.search("张三", k=3, session_id="test:private:s1")
    assert results
    assert results[0].doc_id == 5
    assert (results[0].keyword_score or 0) > 0

    results = await retriever.search(
        "明天下午三点开会", k=3, session_id="test:private:s1"
    )
    assert results
    assert results[0].doc_id == 5
    assert (results[0].vector_score or 0) > 0


@pytest.mark.asyncio
async def test_graph_keyword_retriever_supports_configurable_second_hop(
    tmp_path: Path,
):
    db_path = tmp_path / "graph_second_hop.db"
    graph_store = GraphStore(str(db_path))
    await graph_store.initialize()

    nodes = [
        GraphNode("person", "张三", "张三"),
        GraphNode("topic", "项目", "项目"),
        GraphNode("fact", "周五上线", "周五上线"),
    ]
    node_key_to_id = await graph_store.upsert_nodes(nodes)
    edges = [
        GraphEdge(
            source_key="person:张三",
            target_key="topic:项目",
            relation_type="mentioned_in",
            source_memory_id=1,
        ),
        GraphEdge(
            source_key="topic:项目",
            target_key="fact:周五上线",
            relation_type="describes",
            source_memory_id=2,
        ),
    ]
    edge_key_to_id = await graph_store.add_edges(edges, node_key_to_id)
    await graph_store.add_entries(
        [
            GraphEntry(
                entry_key="entry-1",
                source_memory_id=1,
                session_id="s1",
                persona_id="p1",
                entry_type="participant",
                content="Participant: 张三",
                metadata={"importance": 0.5},
                node_keys=["person:张三"],
                relation_type="participant",
            ),
            GraphEntry(
                entry_key="entry-2",
                source_memory_id=2,
                session_id="s1",
                persona_id="p1",
                entry_type="fact",
                content="Fact: 周五上线",
                metadata={"importance": 0.5},
                node_keys=["fact:周五上线"],
                relation_type="fact",
            ),
        ],
        node_key_to_id,
        edge_key_to_id,
    )

    retriever = GraphKeywordRetriever(
        graph_store,
        TextProcessor(),
        config={
            "graph_expansion_hops": 2,
            "graph_expansion_limit": 12,
            "graph_second_hop_weight": 0.4,
        },
    )

    stages = {}
    results = await retriever.search(
        "张三", limit=5, session_id="s1", persona_id="p1", stages=stages
    )
    assert stages["nodes"]["count"] == 1
    assert stages["neighbors"]["count"] == 1
    assert stages["second_hop_entries"]["count"] == 1
    assert {item.doc_id for item in results} >= {1, 2}
    second_hop = next(item for item in results if item.doc_id == 2)
    assert "graph_second_hop" in second_hop.metadata["graph_match_source"]


@pytest.mark.asyncio
async def test_memory_engine_dual_route_promotes_graph_hits(tmp_path: Path):
    doc_db_path = tmp_path / "memory.db"
    engine = MemoryEngine(
        db_path=str(doc_db_path),
        faiss_db=_FakeFaissDB(),
        graph_vector_db=_FakeFaissDB(),
        config={
            "fallback_enabled": True,
            "graph_memory_enabled": True,
            "document_route_weight": 0.6,
            "graph_route_weight": 0.4,
        },
    )
    await engine.initialize()

    matching_id = await engine.add_memory(
        content="项目讨论记录",
        session_id="test:private:s1",
        persona_id="persona_1",
        importance=0.8,
        metadata={
            "topics": ["项目讨论"],
            "participants": ["张三"],
            "key_facts": ["明天下午三点开会"],
            "canonical_summary": "项目讨论记录",
            "summary_schema_version": "v2",
        },
    )
    other_id = await engine.add_memory(
        content="普通对话记录",
        session_id="test:private:s1",
        persona_id="persona_1",
        importance=0.5,
        metadata={
            "topics": ["闲聊"],
            "participants": ["王五"],
            "key_facts": ["天气不错"],
            "canonical_summary": "普通对话记录",
        },
    )

    assert matching_id != other_id

    results = await engine.search_memories(
        query="张三",
        k=2,
        session_id="test:private:s1",
        persona_id="persona_1",
    )
    assert results
    assert results[0].doc_id == matching_id
    assert (results[0].score_breakdown or {}).get("graph_keyword_score", 0.0) > 0

    await engine.close()


@pytest.mark.asyncio
async def test_memory_engine_rebuild_graph_index(tmp_path: Path):
    doc_db_path = tmp_path / "memory_rebuild.db"
    graph_vector_db = _FakeFaissDB()
    engine = MemoryEngine(
        db_path=str(doc_db_path),
        faiss_db=_FakeFaissDB(),
        graph_vector_db=graph_vector_db,
        config={"fallback_enabled": True, "graph_memory_enabled": True},
    )
    await engine.initialize()

    memory_id = await engine.add_memory(
        content="项目讨论记录",
        session_id="test:private:s1",
        persona_id="persona_1",
        importance=0.8,
        metadata={
            "topics": ["项目讨论"],
            "participants": ["张三"],
            "key_facts": ["明天下午三点开会"],
            "canonical_summary": "项目讨论记录",
            "summary_schema_version": "v2",
        },
    )
    assert memory_id > 0

    # The lightweight FAISS fake does not persist its document row in SQLite.
    # Graph rebuild deliberately streams from SQLite as the source of truth.
    source_doc = engine.faiss_db.docs[memory_id]
    await engine.db_connection.execute(
        """
        INSERT OR REPLACE INTO documents(id, doc_id, text, metadata)
        VALUES (?, ?, ?, ?)
        """,
        (
            memory_id,
            source_doc["doc_id"],
            source_doc["text"],
            json.dumps(source_doc["metadata"], ensure_ascii=False),
        ),
    )
    archived_id = memory_id + 100
    await engine.db_connection.execute(
        """
        INSERT INTO documents(id, doc_id, text, metadata)
        VALUES (?, ?, ?, ?)
        """,
        (
            archived_id,
            f"archived-{archived_id}",
            "不应进入图谱重建",
            json.dumps(
                {
                    **source_doc["metadata"],
                    "status": "archived",
                    "canonical_summary": "不应进入图谱重建",
                },
                ensure_ascii=False,
            ),
        ),
    )
    await engine.db_connection.commit()

    assert engine.graph_memory_manager is not None
    await engine.graph_memory_manager.delete_memory(memory_id)

    graph_vector_db.insert_batch_calls = 0
    graph_vector_db.delete_documents_calls = 0

    rebuild_result = await engine.rebuild_graph_index()
    assert rebuild_result == {"rebuilt": 1, "skipped": 0}
    assert graph_vector_db.delete_documents_calls == 0
    assert graph_vector_db.insert_batch_calls == 1
    assert len(graph_vector_db.docs) == rebuild_result["rebuilt"]

    stats = await engine.get_statistics()
    assert stats.get("graph_entries", 0) >= 1
    assert engine.atom_store is not None
    atoms_for_memory = await engine.atom_store.get_by_parent(memory_id)
    assert len(atoms_for_memory) == 1
    rebuilt_hits = await engine.graph_store.search_entries_by_bm25('"明天"', 10)
    assert any(
        hit["metadata"].get("atom_type") == "planned"
        and (hit["metadata"].get("ttl_days") or 0) > 0
        for hit in rebuilt_hits
    )
    archived_graph = await engine.graph_store.get_subgraph_for_memories([archived_id])
    assert not archived_graph["memories"]
    await engine.close()


@pytest.mark.asyncio
async def test_memory_engine_streams_active_graph_rebuild_batches(tmp_path: Path):
    engine = MemoryEngine(
        db_path=str(tmp_path / "memory_stream_rebuild.db"),
        faiss_db=_FakeFaissDB(),
        graph_vector_db=_FakeFaissDB(),
        config={"fallback_enabled": True, "graph_memory_enabled": True},
    )
    await engine.initialize()
    rows = []
    for memory_id in range(1, 406):
        status = "archived" if memory_id > 400 else "active"
        rows.append(
            (
                memory_id,
                f"doc-{memory_id}",
                f"memory {memory_id}",
                json.dumps({"status": status}),
            )
        )
    await engine.db_connection.executemany(
        "INSERT INTO documents(id, doc_id, text, metadata) VALUES (?, ?, ?, ?)",
        rows,
    )
    await engine.db_connection.commit()

    class RecordingGraphManager:
        def __init__(self):
            self.batch_sizes = []
            self.memory_ids = []
            self.vector_batch_size = None

        async def rebuild_memory_batches(self, batches, *, vector_batch_size=100):
            self.vector_batch_size = vector_batch_size
            async for batch in batches:
                self.batch_sizes.append(len(batch))
                self.memory_ids.extend(memory_id for memory_id, _, _ in batch)
            return {"rebuilt": len(self.memory_ids), "skipped": 0}

    recorder = RecordingGraphManager()
    engine.graph_memory_manager = recorder
    result = await engine.rebuild_graph_index()

    assert result == {"rebuilt": 400, "skipped": 0}
    assert recorder.batch_sizes == [200, 200]
    assert recorder.vector_batch_size == 8
    assert recorder.memory_ids == list(range(1, 401))
    await engine.close()


@pytest.mark.asyncio
async def test_graph_store_batch_delete_memories(tmp_path: Path):
    """GraphStore.batch_delete_memories 应一次删除多条 source_memory 的图数据。"""
    doc_db_path = tmp_path / "graph_batch_del.db"
    engine = MemoryEngine(
        db_path=str(doc_db_path),
        faiss_db=_FakeFaissDB(),
        graph_vector_db=_FakeFaissDB(),
        config={"fallback_enabled": True, "graph_memory_enabled": True},
    )
    await engine.initialize()

    ids = []
    for i in range(3):
        mid = await engine.add_memory(
            content=f"批量图删除测试{i}：讨论项目进度",
            session_id="test:private:s1",
            persona_id="persona_1",
            importance=0.8,
            metadata={
                "topics": ["项目"],
                "canonical_summary": f"批量图删除测试{i}",
            },
        )
        ids.append(mid)

    stats_before = await engine.graph_store.get_memory_entry_stats()

    assert engine.graph_memory_manager is not None
    await engine.graph_memory_manager.batch_delete_memories(ids)

    stats_after = await engine.graph_store.get_memory_entry_stats()
    assert stats_after["graph_entries"] < stats_before["graph_entries"]

    await engine.close()


# ── R2-b: archived-memory filtering and hub penalty in graph retrieval ──────


async def _seed_documents(db_path: Path, rows: list[tuple[int, str]]) -> None:
    """Create the host ``documents`` table with explicit per-memory status."""
    async with aiosqlite.connect(str(db_path)) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS documents ("
            "id INTEGER PRIMARY KEY, metadata TEXT)"
        )
        await db.executemany(
            "INSERT OR REPLACE INTO documents(id, metadata) VALUES (?, ?)",
            [(memory_id, json.dumps({"status": status})) for memory_id, status in rows],
        )
        await db.commit()


@pytest.mark.asyncio
async def test_graph_retrieval_skips_archived_memory_entries(tmp_path):
    db_path = tmp_path / "graph_archived.db"
    store = GraphStore(str(db_path))
    await store.initialize()
    await _seed_documents(db_path, [(1, "active"), (2, "archived")])

    active_node = GraphNode("topic", "杭州活跃", "杭州活跃")
    archived_node = GraphNode("topic", "杭州归档", "杭州归档")
    node_ids = await store.upsert_nodes([active_node, archived_node])
    await store.add_entry(
        GraphEntry(
            entry_key="active-entry",
            source_memory_id=1,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="杭州 active",
            node_keys=[active_node.node_key],
        ),
        node_ids,
    )
    await store.add_entry(
        GraphEntry(
            entry_key="archived-entry",
            source_memory_id=2,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="杭州 archived",
            node_keys=[archived_node.node_key],
        ),
        node_ids,
    )

    bm25_hits = await store.search_entries_by_bm25('"杭州"', 10)
    assert [hit["source_memory_id"] for hit in bm25_hits] == [1]

    nodes = await store.search_nodes_by_tokens(["杭州"], limit=10)
    assert {node["node_key"] for node in nodes} == {active_node.node_key}

    expansion_hits = await store.get_entries_for_node_ids(
        list(node_ids.values()), limit=10
    )
    assert [hit["source_memory_id"] for hit in expansion_hits] == [1]

    await store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("indexed", [False, True])
@pytest.mark.parametrize("non_active_status", ["archived", False])
async def test_graph_retrieval_keeps_memories_without_status(
    tmp_path, monkeypatch, indexed, non_active_status
):
    """NULL metadata and missing status remain active with or without the index."""
    db_path = tmp_path / "graph_statusless.db"
    store = GraphStore(str(db_path), cache_reads=True)
    await store.initialize()
    async with aiosqlite.connect(str(db_path)) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY, metadata TEXT)"
        )
        await db.executemany(
            "INSERT INTO documents(id, metadata) VALUES (?, ?)",
            [
                (1, None),
                (2, "{}"),
                (3, json.dumps({"status": "active"})),
                (4, json.dumps({"status": None})),
            ],
        )
        if indexed:
            for statement in DOCUMENTS_INDEX_STATEMENTS:
                await db.execute(statement)
        await db.commit()

    nodes = {
        memory_id: GraphNode("topic", f"苏州{memory_id}", f"苏州{memory_id}")
        for memory_id in (1, 2, 3, 4, 5)
    }
    node_ids = await store.upsert_nodes(list(nodes.values()))
    for memory_id, node in nodes.items():
        await store.add_entry(
            GraphEntry(
                entry_key=f"statusless-entry-{memory_id}",
                source_memory_id=memory_id,
                session_id="s",
                persona_id="p",
                entry_type="topic",
                content=f"苏州 {memory_id}",
                node_keys=[node.node_key]
                + ([nodes[1].node_key] if memory_id == 3 else []),
            ),
            node_ids,
        )

    try:
        nodes_found = await store.search_nodes_by_tokens(["苏州"], limit=10)
        assert [node["node_key"] for node in nodes_found] == [
            node.node_key for node in nodes.values()
        ]

        # Commit from another connection just before the node SELECT, after
        # a separate archive probe would have seen only active documents.
        async with store._reader.connect() as reader:
            execute = reader.execute_fetchall
            changed = False

            async def archive_before_node_select(sql, parameters=None):
                nonlocal changed
                if not changed and "FROM graph_nodes" in sql:
                    async with aiosqlite.connect(str(db_path)) as writer:
                        await writer.execute(
                            "UPDATE documents SET metadata = ? WHERE id = 3",
                            (json.dumps({"status": non_active_status}),),
                        )
                        await writer.commit()
                    changed = True
                return await execute(sql, parameters)

            with monkeypatch.context() as patch:
                patch.setattr(reader, "execute_fetchall", archive_before_node_select)
                nodes_found = await store.search_nodes_by_tokens(["苏州"], limit=10)
        assert changed
        # A node with both active and archived sources is excluded; a missing
        # document, missing status, or explicit null status is still active.
        assert [node["node_key"] for node in nodes_found] == [
            nodes[memory_id].node_key for memory_id in (2, 4, 5)
        ]

        bm25_hits = await store.search_entries_by_bm25('"苏州"', 10)
        assert {hit["source_memory_id"] for hit in bm25_hits} == {1, 2, 4, 5}

        expansion_hits = await store.get_entries_for_node_ids(
            list(node_ids.values()), limit=10
        )
        assert {hit["source_memory_id"] for hit in expansion_hits} == {1, 2, 4, 5}
    finally:
        await store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("non_active_status", "first_archived_id", "source_memory_ids"),
    [
        pytest.param(None, 12000, [12000], id="no-archives"),
        pytest.param(False, 12000, [12000], id="linked-below-active"),
        pytest.param("archived", 12000, [12000], id="linked-above-active"),
        pytest.param("archived", 6001, [1], id="many-unlinked-archives"),
        pytest.param("archived", 6001, [1, 2], id="two-links-many-archives"),
        pytest.param(False, 6001, [1, 6001], id="two-links-mixed-status"),
        pytest.param("archived", 6001, range(1, 65), id="64-links-many-archives"),
        pytest.param(False, 6001, range(1, 65), id="64-links-many-below-active"),
        pytest.param(
            "archived", 6001, [*range(1, 65), 12000], id="65-links-mixed-status"
        ),
        pytest.param("archived", 12000, range(1, 3001), id="hub-one-archive"),
        pytest.param("archived", 11937, range(1, 3001), id="hub-64-archives"),
    ],
)
async def test_indexed_node_archive_filter_avoids_document_scans(
    tmp_path, non_active_status, first_archived_id, source_memory_ids
):
    """Keep archive checks cheap for both small nodes and hubs with few archives."""
    db_path = tmp_path / "graph_status_index.db"
    store = GraphStore(str(db_path), cache_reads=True)
    await store.initialize()
    try:
        async with aiosqlite.connect(str(db_path)) as db:
            await db.execute(
                "CREATE TABLE documents (id INTEGER PRIMARY KEY, metadata TEXT)"
            )
            await db.execute("""
                WITH RECURSIVE ids(id) AS (
                    VALUES (1) UNION ALL SELECT id + 1 FROM ids WHERE id < 12000
                )
                INSERT INTO documents SELECT id, '{"status":"active"}' FROM ids
            """)
            for statement in DOCUMENTS_INDEX_STATEMENTS:
                await db.execute(statement)
            await db.execute(
                "UPDATE documents SET metadata = ? WHERE id >= ?",
                (json.dumps({"status": non_active_status}), first_archived_id),
            )
            await db.commit()

        node = GraphNode("topic", "苏州", "苏州")
        node_ids = await store.upsert_nodes([node])
        async with store._connect() as db:
            # Seed graph entries in one transaction; this test only searches
            # nodes and doesn't need the separate graph-entry FTS index.
            await db.executemany(
                """
                INSERT INTO graph_entries (id, entry_key, source_memory_id, entry_type,
                                           content, created_at, updated_at)
                VALUES (?, ?, ?, 'topic', '苏州', '', '')
                """,
                (
                    (i, f"status-index-entry-{i}", source_memory_id)
                    for i, source_memory_id in enumerate(source_memory_ids, 1)
                ),
            )
            await db.executemany(
                "INSERT INTO graph_entry_nodes (entry_id, node_id) VALUES (?, ?)",
                (
                    (i, node_ids[node.node_key])
                    for i in range(1, len(source_memory_ids) + 1)
                ),
            )
            await db.execute("ANALYZE")
            await db.commit()

        progress_calls = 0

        def count_progress():
            nonlocal progress_calls
            progress_calls += 1
            return 0

        async with store._reader.connect() as reader:
            await reader.set_progress_handler(count_progress, 100)
            try:
                found = await store.search_nodes_by_tokens(["苏州"])
            finally:
                await reader.set_progress_handler(None, 0)

        linked_archive = non_active_status is not None and any(
            memory_id >= first_archived_id for memory_id in source_memory_ids
        )
        assert [item["node_key"] for item in found] == (
            [] if linked_archive else [node.node_key]
        )
        # Budget for FTS and bounded probes, but not a scan of all documents,
        # all archived IDs, or all of a hub's sources when archives are sparse.
        assert progress_calls < 30, f"{progress_calls} callbacks per 100 VM steps"
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_graph_expansion_skips_unrelated_entries_in_same_persona(tmp_path):
    store = GraphStore(str(tmp_path / "expansion.db"), cache_reads=True)
    await store.initialize()
    try:
        nodes = await store.upsert_nodes([GraphNode("topic", "tea", "tea")])
        async with store._connect() as db:
            await db.execute("""
                WITH RECURSIVE ids(id) AS (
                    VALUES (1) UNION ALL SELECT id + 1 FROM ids WHERE id < 5000
                )
                INSERT INTO graph_entries (id, entry_key, source_memory_id, session_id,
                    persona_id, entry_type, content, created_at, updated_at)
                SELECT id, id, id, 'chat', 'p', 'topic', 'tea', '', '' FROM ids
            """)
            await db.execute(
                "INSERT INTO graph_entry_nodes VALUES (1, ?)", (nodes["topic:tea"],)
            )
            await db.commit()

        async with store._reader.connect() as reader:
            # Interrupt a scan of the whole persona, independent of machine speed.
            await reader.set_progress_handler(lambda: 1, 20000)
            hits = await store.get_entries_for_node_ids(
                list(range(1, 31)), 30, "chat", "p"
            )
        assert [hit["source_memory_id"] for hit in hits] == [1]
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_graph_recall_node_ids_follow_display_order_across_token_batches(
    tmp_path,
):
    store = GraphStore(str(tmp_path / "node_ids.db"))
    await store.initialize()
    store._NODE_TOKEN_QUERY_BATCH_SIZE = 2
    await store.upsert_nodes(
        [
            GraphNode("topic", text, text)
            for text in ("杭州书店", "书店", "苏州书店", "杭州")
        ]
    )
    tokens = ["杭州", "苏州", "书店"]
    nodes = await store.search_nodes_by_tokens(tokens, limit=3)
    ids = await store.search_node_ids_by_tokens(tokens, limit=3)
    assert len(set(ids)) == 3
    assert ids == [node["id"] for node in nodes]
    await store.close()


@pytest.mark.asyncio
async def test_graph_node_search_matches_short_cjk_tokens(tmp_path):
    """2 字/单字中文 token 走 bigram 索引，且按相邻二字组匹配。"""
    store = GraphStore(str(tmp_path / "graph_bigram.db"))
    await store.initialize()
    node = GraphNode("topic", "知识图谱重构", "知识图谱重构")
    await store.upsert_nodes([node])

    for token in ("知识", "图谱", "图"):
        found = await store.search_nodes_by_tokens([token], limit=10)
        assert {item["node_key"] for item in found} == {node.node_key}, token
    assert await store.search_nodes_by_tokens(["谱图"], limit=10) == []

    await store.close()


@pytest.mark.asyncio
async def test_graph_bigram_index_is_backfilled_for_existing_nodes(tmp_path):
    """升级旧库后缺失的 bigram 行在 initialize 时补齐。"""
    db_path = str(tmp_path / "graph_bigram_backfill.db")
    store = GraphStore(db_path)
    await store.initialize()
    await store.upsert_nodes([GraphNode("topic", "知识图谱", "知识图谱")])
    await store.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM livingmemory_graph_nodes_bigram_fts")
        await db.commit()

    reopened = GraphStore(db_path)
    await reopened.initialize()
    found = await reopened.search_nodes_by_tokens(["知识"], limit=10)
    assert [item["canonical_value"] for item in found] == ["知识图谱"]
    await reopened.close()


@pytest.mark.asyncio
async def test_graph_bigram_index_follows_snapshot_replacement(tmp_path):
    live = GraphStore(str(tmp_path / "graph_bigram_live.db"))
    await live.initialize()
    await live.upsert_nodes([GraphNode("topic", "旧节点", "旧节点")])

    shadow = GraphStore(str(tmp_path / "graph_bigram_shadow.db"))
    await shadow.initialize()
    await shadow.upsert_nodes([GraphNode("topic", "新节点", "新节点")])
    await live.replace_all_from(shadow.db_path)

    assert await live.search_nodes_by_tokens(["旧节"], limit=10) == []
    found = await live.search_nodes_by_tokens(["节点"], limit=10)
    assert [item["canonical_value"] for item in found] == ["新节点"]

    await live.close()
    await shadow.close()


@pytest.mark.asyncio
async def test_graph_delete_removes_only_unreferenced_nodes(tmp_path):
    """Deleting one memory keeps nodes that other memories still reference."""
    store = GraphStore(str(tmp_path / "graph_delete_orphans.db"))
    await store.initialize()
    shared_node = GraphNode("topic", "共享节点", "共享节点")
    exclusive_node = GraphNode("topic", "独占节点", "独占节点")
    node_ids = await store.upsert_nodes([shared_node, exclusive_node])
    await store.add_entry(
        GraphEntry(
            entry_key="keep-entry",
            source_memory_id=1,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="共享节点 保留",
            node_keys=[shared_node.node_key],
        ),
        node_ids,
    )
    await store.add_entry(
        GraphEntry(
            entry_key="drop-entry",
            source_memory_id=2,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="共享节点 独占节点 删除",
            node_keys=[shared_node.node_key, exclusive_node.node_key],
        ),
        node_ids,
    )

    await store.delete_memory(2)

    remaining = await store.search_nodes_by_tokens(["节点"], limit=10)
    assert {node["node_key"] for node in remaining} == {shared_node.node_key}
    async with store._connect() as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM livingmemory_graph_nodes_bigram_fts WHERE rowid = ?",
            (node_ids[exclusive_node.node_key],),
        )
        assert (await cursor.fetchone())[0] == 0

    await store.close()


@pytest.mark.asyncio
async def test_graph_node_search_keeps_nodes_without_entries(tmp_path):
    """Only nodes bound to archived memories are filtered; entry-less nodes stay."""
    db_path = tmp_path / "graph_orphan_node.db"
    store = GraphStore(str(db_path))
    await store.initialize()
    await _seed_documents(db_path, [(2, "archived")])

    archived_node = GraphNode("topic", "杭州归档点", "杭州归档点")
    orphan_node = GraphNode("topic", "杭州孤点", "杭州孤点")
    node_ids = await store.upsert_nodes([archived_node, orphan_node])
    await store.add_entry(
        GraphEntry(
            entry_key="orphan-check-archived-entry",
            source_memory_id=2,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="杭州 归档",
            node_keys=[archived_node.node_key],
        ),
        node_ids,
    )

    nodes = await store.search_nodes_by_tokens(["杭州"], limit=10)
    assert {node["node_key"] for node in nodes} == {orphan_node.node_key}

    await store.close()


@pytest.mark.asyncio
async def test_graph_retrieval_without_documents_table_keeps_all_entries(tmp_path):
    """Standalone graph databases (rebuild shadow/test stores) degrade to no filter."""
    store = GraphStore(str(tmp_path / "graph_standalone.db"))
    await store.initialize()
    node = GraphNode("topic", "杭州", "杭州")
    node_ids = await store.upsert_nodes([node])
    await store.add_entry(
        GraphEntry(
            entry_key="standalone-entry",
            source_memory_id=77,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="杭州 独立",
            node_keys=[node.node_key],
        ),
        node_ids,
    )

    assert [
        hit["source_memory_id"]
        for hit in await store.search_entries_by_bm25('"杭州"', 10)
    ] == [77]
    assert await store.search_nodes_by_tokens(["杭州"], limit=10)
    assert [
        hit["source_memory_id"]
        for hit in await store.get_entries_for_node_ids(
            [node_ids[node.node_key]], limit=10
        )
    ] == [77]

    await store.close()


@pytest.mark.asyncio
async def test_graph_expansion_penalizes_high_degree_hub_nodes(tmp_path):
    store = GraphStore(str(tmp_path / "graph_hub.db"))
    await store.initialize()

    hub = GraphNode("topic", "hub", "hub")
    leaf = GraphNode("topic", "leaf", "leaf")
    spokes = [GraphNode("topic", f"spoke{i}", f"spoke{i}") for i in range(10)]
    node_ids = await store.upsert_nodes([hub, leaf, *spokes])
    await store.add_edges(
        [GraphEdge(hub.node_key, spoke.node_key, "related", 1) for spoke in spokes],
        node_ids,
    )
    hub_entry_id = await store.add_entry(
        GraphEntry(
            entry_key="hub-entry",
            source_memory_id=1,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="hub entry",
            node_keys=[hub.node_key],
        ),
        node_ids,
    )
    leaf_entry_id = await store.add_entry(
        GraphEntry(
            entry_key="leaf-entry",
            source_memory_id=2,
            session_id="s",
            persona_id="p",
            entry_type="topic",
            content="leaf entry",
            node_keys=[leaf.node_key],
        ),
        node_ids,
    )

    hits = await store.get_entries_for_node_ids(
        [node_ids[hub.node_key], node_ids[leaf.node_key]], limit=5
    )
    by_entry = {hit["entry_id"]: hit for hit in hits}

    assert hits[0]["entry_id"] == leaf_entry_id, "leaf expansion must rank first"
    assert by_entry[hub_entry_id]["hub_penalty"] < 1.0
    assert by_entry[leaf_entry_id]["hub_penalty"] == pytest.approx(1.0)
    assert by_entry[hub_entry_id]["score"] < by_entry[leaf_entry_id]["score"]

    await store.close()

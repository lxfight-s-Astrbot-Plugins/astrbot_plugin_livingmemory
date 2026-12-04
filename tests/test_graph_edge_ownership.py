"""Regression tests for graph edges shared by older plugin versions."""

from __future__ import annotations

import json
from pathlib import Path

import aiosqlite
import pytest
from astrbot_plugin_livingmemory.core.models.graph_models import (
    GraphEdge,
    GraphEntry,
    GraphNode,
)
from astrbot_plugin_livingmemory.storage.graph_store import GraphStore


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["delete", "batch", "rebuild", "rollback"])
async def test_legacy_shared_edge_preserves_other_memories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    path = str(tmp_path / "graph.db")
    store = GraphStore(path)
    await store.initialize()

    project = GraphNode("topic", "Project", "project")
    release = GraphNode("fact", "Release", "release")
    node_keys = [project.node_key, release.node_key]
    node_ids = await store.upsert_nodes([project, release])
    shared_edge_id = await store.add_edge(
        GraphEdge(*node_keys, "describes", 1, metadata={"summary": "Owner evidence"}),
        node_ids,
    )
    separate_edge = GraphEdge(
        *node_keys,
        "describes",
        3,
        weight=2.0,
        metadata={"summary": "Existing evidence"},
    )

    entries = {}
    for memory_id in (1, 2, 3, 4):
        entry = GraphEntry(
            f"entry-{memory_id}",
            memory_id,
            f"scope-{memory_id}",
            "persona",
            "edge",
            f"legacy evidence {memory_id}",
            metadata={
                "graph_confidence": 0.6,
                "canonical_summary": f"Summary {memory_id}",
            },
            node_keys=node_keys,
            relation_type="describes",
        )
        entries[memory_id] = await store.add_entry(entry, node_ids, shared_edge_id)
    await store.update_entry_vector_doc_ids(
        {entry_id: 100 + memory_id for memory_id, entry_id in entries.items()}
    )
    # Seed an already repaired edge as well as the old cross-source references.
    async with aiosqlite.connect(path) as db:
        cursor = await db.execute(
            """
            INSERT INTO graph_edges (
                edge_key, source_node_id, target_node_id, relation_type,
                source_memory_id, weight, metadata, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'before', 'before')
            RETURNING id
            """,
            (
                separate_edge.edge_key,
                *[node_ids[key] for key in node_keys],
                separate_edge.relation_type,
                separate_edge.source_memory_id,
                separate_edge.weight,
                json.dumps(separate_edge.metadata),
            ),
        )
        existing_edge_id = (await cursor.fetchone())[0]
        await cursor.close()
        if operation == "rollback":
            await db.execute(
                """
                CREATE TRIGGER reject_rebuild BEFORE INSERT ON graph_entries
                WHEN NEW.entry_key = 'replacement'
                BEGIN SELECT RAISE(ABORT, 'cannot rebuild'); END
                """
            )
        await db.commit()

    # Reopening exercises the on-disk legacy state on a new store instance.
    store = GraphStore(path)
    expected_survivors = {2, 3, 4}
    replacement_id = None
    if operation == "delete":
        assert await store.delete_memory(1) == [101]
    elif operation == "batch":
        monkeypatch.setattr(store, "_SQLITE_BATCH_SIZE", 1)
        assert await store.batch_delete_memories([4, 1, 4]) == {1: [101], 4: [104]}
        expected_survivors.remove(4)
    else:
        replacement = GraphEntry(
            "replacement",
            1,
            "scope-1",
            "persona",
            "edge",
            "fresh evidence",
            node_keys=node_keys,
            relation_type="describes",
        )
        rebuilt_edge = GraphEdge(*node_keys, "describes", 1)
        if operation == "rollback":
            with pytest.raises(aiosqlite.IntegrityError, match="cannot rebuild"):
                await store.replace_memory_graph(
                    1, [project, release], [rebuilt_edge], [replacement]
                )
            expected_survivors.add(1)
        else:
            removed, new_ids = await store.replace_memory_graph(
                1, [project, release], [rebuilt_edge], [replacement]
            )
            assert removed == [101]
            (replacement_id,) = new_ids

    async with aiosqlite.connect(path) as db:
        async with db.execute(
            """
            SELECT entry.source_memory_id, entry.id, entry.vector_doc_id,
                   entry.session_id, entry.persona_id, edge.source_memory_id,
                   edge.id, edge.weight, edge.confidence, edge.metadata
            FROM graph_entries AS entry
            JOIN graph_edges AS edge ON edge.id = entry.edge_id
            """
        ) as cursor:
            by_memory = {row[0]: row[1:] for row in await cursor.fetchall()}
        expected_memories = expected_survivors | (
            {1} if replacement_id is not None else set()
        )
        assert set(by_memory) == expected_memories
        for memory_id in expected_survivors:
            assert by_memory[memory_id][:4] == (
                entries[memory_id],
                100 + memory_id,
                f"scope-{memory_id}",
                "persona",
            )
        if operation == "rollback":
            assert all(row[5] == shared_edge_id for row in by_memory.values())
        else:
            assert all(row[4] == memory_id for memory_id, row in by_memory.items())
            assert len({row[5] for row in by_memory.values()}) == len(by_memory)
            assert by_memory[3][5:7] == (existing_edge_id, 2.0)
            assert json.loads(by_memory[3][8]) == separate_edge.metadata
            assert by_memory[2][7] == pytest.approx(0.6)
            assert json.loads(by_memory[2][8]) == {"summary": "Summary 2"}
        if replacement_id is not None:
            assert by_memory[1][:2] == (replacement_id, None)
        async with db.execute(
            "SELECT entry_id FROM livingmemory_graph_entries_fts"
        ) as cursor:
            assert sorted(row[0] for row in await cursor.fetchall()) == sorted(
                row[0] for row in by_memory.values()
            )
        async with db.execute("PRAGMA foreign_key_check") as cursor:
            assert await cursor.fetchall() == []

    found = await store.search_entries_by_bm25("legacy", 10, "scope-2", "persona")
    assert [hit["entry_id"] for hit in found] == [entries[2]]

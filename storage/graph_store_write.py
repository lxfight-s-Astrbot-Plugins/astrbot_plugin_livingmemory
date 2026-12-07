"""GraphStore 的写入方法集合。

宿主契约：``_connect`` / ``_now_iso`` / ``_to_json`` / ``_chunked`` /
``_tokenize_cjk_text`` 由 ``GraphStore`` 提供。
"""

from __future__ import annotations

import json

import aiosqlite

from ..core.models.graph_models import GraphEdge, GraphEntry, GraphNode
from ..core.utils.json_utils import safe_json_dict


class GraphStoreWriteMixin:
    """GraphStore 的写入方法集合。"""

    async def upsert_node(self, node: GraphNode) -> int:
        """Insert or update one graph node and return its identifier."""
        now = self._now_iso()
        async with self._connect() as db:
            node_id = await self._upsert_node(db, node, now)
            await db.commit()
            return node_id

    async def upsert_nodes(self, nodes: list[GraphNode]) -> dict[str, int]:
        """Insert or update nodes in one transaction."""
        if not nodes:
            return {}

        now = self._now_iso()
        node_key_to_id: dict[str, int] = {}
        async with self._connect() as db:
            for node in nodes:
                node_key_to_id[node.node_key] = await self._upsert_node(db, node, now)
            await db.commit()
        return node_key_to_id

    async def _upsert_node(
        self,
        db: aiosqlite.Connection,
        node: GraphNode,
        now: str,
    ) -> int:
        # 已存在节点不改 canonical_value，走轻量 UPDATE 并跳过冗余 bigram FTS 重写。
        existing_cursor = await db.execute(
            "SELECT id FROM graph_nodes WHERE node_key = ?",
            (node.node_key,),
        )
        existing_row = await existing_cursor.fetchone()
        if existing_row is not None:
            node_id = int(existing_row[0])
            await db.execute(
                """
                UPDATE graph_nodes
                SET node_value = ?, metadata = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    node.value,
                    self._to_json(node.metadata),
                    now,
                    node_id,
                ),
            )
            return node_id

        cursor = await db.execute(
            """
            INSERT INTO graph_nodes(
                node_key, node_type, node_value, canonical_value,
                metadata, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_key) DO UPDATE SET
                node_value = excluded.node_value,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            RETURNING id
            """,
            (
                node.node_key,
                node.node_type,
                node.value,
                node.canonical_value,
                self._to_json(node.metadata),
                now,
                now,
            ),
        )
        row = await cursor.fetchone()
        node_id = int(row[0])
        # bigram FTS 没有触发器（内容需要 Python 侧展开），新节点写入时同步维护。
        await db.execute(
            "DELETE FROM livingmemory_graph_nodes_bigram_fts WHERE rowid = ?",
            (node_id,),
        )
        await db.execute(
            "INSERT INTO livingmemory_graph_nodes_bigram_fts(rowid, tokenized) "
            "VALUES (?, ?)",
            (node_id, self._tokenize_cjk_text(node.canonical_value)),
        )
        return node_id

    async def add_edge(
        self,
        edge: GraphEdge,
        node_key_to_id: dict[str, int],
    ) -> int:
        """Insert or update an edge owned by one source memory."""
        source_node_id = node_key_to_id[edge.source_key]
        target_node_id = node_key_to_id[edge.target_key]
        now = self._now_iso()
        async with self._connect() as db:
            edge_id = await self._add_edge(
                db,
                edge,
                source_node_id,
                target_node_id,
                now,
            )
            await db.commit()
            return edge_id

    async def add_edges(
        self,
        edges: list[GraphEdge],
        node_key_to_id: dict[str, int],
    ) -> dict[str, int]:
        """Insert or update edges in one transaction."""
        if not edges:
            return {}

        now = self._now_iso()
        edge_key_to_id: dict[str, int] = {}
        async with self._connect() as db:
            for edge in edges:
                source_node_id = node_key_to_id.get(edge.source_key)
                target_node_id = node_key_to_id.get(edge.target_key)
                if source_node_id is None or target_node_id is None:
                    continue
                edge_key_to_id[edge.edge_key] = await self._add_edge(
                    db,
                    edge,
                    source_node_id,
                    target_node_id,
                    now,
                )
            await db.commit()
        return edge_key_to_id

    async def _add_edge(
        self,
        db: aiosqlite.Connection,
        edge: GraphEdge,
        source_node_id: int,
        target_node_id: int,
        now: str,
    ) -> int:
        cursor = await db.execute(
            """
            INSERT INTO graph_edges(
                edge_key, source_node_id, target_node_id, relation_type,
                source_memory_id, weight, confidence, status,
                metadata, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(edge_key) DO UPDATE SET
                weight = excluded.weight,
                confidence = excluded.confidence,
                status = excluded.status,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            RETURNING id
            """,
            (
                edge.edge_key,
                source_node_id,
                target_node_id,
                edge.relation_type,
                edge.source_memory_id,
                edge.weight,
                edge.confidence,
                edge.status,
                self._to_json(edge.metadata),
                now,
                now,
            ),
        )
        row = await cursor.fetchone()
        return int(row[0])

    async def add_entry(
        self,
        entry: GraphEntry,
        node_key_to_id: dict[str, int],
        edge_id: int | None = None,
    ) -> int:
        """Insert or update a searchable graph entry."""
        now = self._now_iso()
        async with self._connect() as db:
            entry_id = await self._add_entry(db, entry, node_key_to_id, edge_id, now)
            await db.commit()
            return entry_id

    async def add_entries(
        self,
        entries: list[GraphEntry],
        node_key_to_id: dict[str, int],
        edge_key_to_id: dict[str, int],
    ) -> list[int]:
        """Insert or update searchable graph entries in one transaction."""
        if not entries:
            return []

        now = self._now_iso()
        entry_ids: list[int] = []
        async with self._connect() as db:
            for entry in entries:
                edge_id = None
                if entry.relation_type and len(entry.node_keys) >= 2:
                    edge_key = (
                        f"{entry.node_keys[0]}|{entry.relation_type}|"
                        f"{entry.node_keys[1]}|{entry.source_memory_id}"
                    )
                    edge_id = edge_key_to_id.get(edge_key)
                entry_ids.append(
                    await self._add_entry(db, entry, node_key_to_id, edge_id, now)
                )
            await db.commit()
        return entry_ids

    async def _add_entry(
        self,
        db: aiosqlite.Connection,
        entry: GraphEntry,
        node_key_to_id: dict[str, int],
        edge_id: int | None,
        now: str,
    ) -> int:
        cursor = await db.execute(
            "SELECT id FROM graph_entries WHERE entry_key = ?",
            (entry.entry_key,),
        )
        row = await cursor.fetchone()

        if row:
            entry_id = int(row[0])
            await db.execute(
                """
                UPDATE graph_entries
                SET session_id = ?, persona_id = ?, entry_type = ?, relation_type = ?,
                    content = ?, metadata = ?, edge_id = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    entry.session_id,
                    entry.persona_id,
                    entry.entry_type,
                    entry.relation_type,
                    entry.content,
                    self._to_json(entry.metadata),
                    edge_id,
                    now,
                    entry_id,
                ),
            )
            await db.execute(
                "DELETE FROM livingmemory_graph_entries_fts WHERE entry_id = ?",
                (entry_id,),
            )
            await db.execute(
                "DELETE FROM graph_entry_nodes WHERE entry_id = ?",
                (entry_id,),
            )
        else:
            cursor = await db.execute(
                """
                INSERT INTO graph_entries(
                    entry_key, source_memory_id, session_id, persona_id,
                    entry_type, relation_type, content, metadata,
                    edge_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.entry_key,
                    entry.source_memory_id,
                    entry.session_id,
                    entry.persona_id,
                    entry.entry_type,
                    entry.relation_type,
                    entry.content,
                    self._to_json(entry.metadata),
                    edge_id,
                    now,
                    now,
                ),
            )
            entry_id = int(cursor.lastrowid)

        await db.execute(
            "INSERT INTO livingmemory_graph_entries_fts(entry_id, content) VALUES (?, ?)",
            (entry_id, self._tokenize_cjk_text(entry.content)),
        )
        entry_node_rows = [
            (entry_id, node_id)
            for node_id in (
                node_key_to_id.get(node_key) for node_key in entry.node_keys
            )
            if node_id is not None
        ]
        if entry_node_rows:
            await db.executemany(
                "INSERT OR IGNORE INTO graph_entry_nodes(entry_id, node_id) VALUES (?, ?)",
                entry_node_rows,
            )
        return entry_id

    async def update_entry_vector_doc_id(
        self, entry_id: int, vector_doc_id: int
    ) -> None:
        """Persist the vector-store identifier for one graph entry."""
        async with self._connect() as db:
            await db.execute(
                "UPDATE graph_entries SET vector_doc_id = ?, updated_at = ? WHERE id = ?",
                (vector_doc_id, self._now_iso(), entry_id),
            )
            await db.commit()

    async def update_entry_vector_doc_ids(
        self,
        entry_vector_doc_ids: dict[int, int],
    ) -> None:
        """Persist vector-store identifiers for graph entries in one transaction."""
        if not entry_vector_doc_ids:
            return

        now = self._now_iso()
        async with self._connect() as db:
            await db.executemany(
                "UPDATE graph_entries SET vector_doc_id = ?, updated_at = ? WHERE id = ?",
                [
                    (vector_doc_id, now, entry_id)
                    for entry_id, vector_doc_id in entry_vector_doc_ids.items()
                ],
            )
            await db.commit()

    async def clear_all(self) -> list[int]:
        """Clear every graph artifact and return referenced vector document IDs."""
        async with self._connect() as db:
            cursor = await db.execute(
                "SELECT DISTINCT vector_doc_id FROM graph_entries "
                "WHERE vector_doc_id IS NOT NULL"
            )
            vector_doc_ids = [int(row[0]) for row in await cursor.fetchall()]
            await db.execute("DELETE FROM livingmemory_graph_entries_fts")
            await db.execute("DELETE FROM livingmemory_graph_nodes_bigram_fts")
            await db.execute("DELETE FROM graph_entry_nodes")
            await db.execute("DELETE FROM graph_entries")
            await db.execute("DELETE FROM graph_edges")
            await db.execute("DELETE FROM graph_nodes")
            await db.commit()
        return vector_doc_ids

    async def replace_all_from(self, shadow_db_path: str) -> None:
        """Atomically replace live graph tables from a fully built shadow DB."""
        async with self._connect() as db:
            await db.execute("PRAGMA foreign_keys = OFF")
            await db.execute("ATTACH DATABASE ? AS shadow_graph", (shadow_db_path,))
            try:
                await db.execute("BEGIN IMMEDIATE")
                await db.execute("DELETE FROM livingmemory_graph_entries_fts")
                await db.execute("DELETE FROM livingmemory_graph_nodes_bigram_fts")
                await db.execute("DELETE FROM graph_entry_nodes")
                await db.execute("DELETE FROM graph_entries")
                await db.execute("DELETE FROM graph_edges")
                await db.execute("DELETE FROM graph_nodes")

                await db.execute(
                    """
                    INSERT INTO graph_nodes(
                        id, node_key, node_type, node_value, canonical_value,
                        metadata, created_at, updated_at
                    )
                    SELECT id, node_key, node_type, node_value, canonical_value,
                           metadata, created_at, updated_at
                    FROM shadow_graph.graph_nodes
                    """
                )
                await db.execute(
                    """
                    INSERT INTO graph_edges(
                        id, edge_key, source_node_id, target_node_id,
                        relation_type, source_memory_id, weight, confidence,
                        status, metadata, created_at, updated_at
                    )
                    SELECT id, edge_key, source_node_id, target_node_id,
                           relation_type, source_memory_id, weight, confidence,
                           status, metadata, created_at, updated_at
                    FROM shadow_graph.graph_edges
                    """
                )
                await db.execute(
                    """
                    INSERT INTO graph_entries(
                        id, entry_key, source_memory_id, session_id, persona_id,
                        entry_type, relation_type, content, metadata, edge_id,
                        vector_doc_id, created_at, updated_at
                    )
                    SELECT id, entry_key, source_memory_id, session_id, persona_id,
                           entry_type, relation_type, content, metadata, edge_id,
                           vector_doc_id, created_at, updated_at
                    FROM shadow_graph.graph_entries
                    """
                )
                await db.execute(
                    """
                    INSERT INTO graph_entry_nodes(entry_id, node_id)
                    SELECT entry_id, node_id
                    FROM shadow_graph.graph_entry_nodes
                    """
                )
                await db.execute(
                    """
                    INSERT INTO livingmemory_graph_entries_fts(content, entry_id)
                    SELECT content, entry_id
                    FROM shadow_graph.livingmemory_graph_entries_fts
                    """
                )
                cursor = await db.execute("SELECT id, canonical_value FROM graph_nodes")
                await db.executemany(
                    "INSERT INTO livingmemory_graph_nodes_bigram_fts(rowid, tokenized) "
                    "VALUES (?, ?)",
                    [
                        (int(node_id), self._tokenize_cjk_text(canonical_value))
                        for node_id, canonical_value in await cursor.fetchall()
                    ],
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise
            finally:
                await db.execute("DETACH DATABASE shadow_graph")

    async def delete_memory(self, source_memory_id: int) -> list[int]:
        """Delete graph artifacts belonging to one source memory."""
        async with self._connect() as db:
            await self._begin_memory_cleanup(db, [source_memory_id])
            vector_doc_ids, candidate_node_ids = await self._delete_memory_rows(
                db, source_memory_id
            )
            await self._delete_orphan_nodes(db, candidate_node_ids)
            await db.commit()
        return vector_doc_ids

    @staticmethod
    async def _find_fts_rowids(
        db: aiosqlite.Connection, source_memory_ids: list[int]
    ) -> list[int]:
        async with db.execute(
            """
            SELECT id FROM graph_entries
            WHERE source_memory_id IN (SELECT value FROM json_each(?))
            """,
            (json.dumps(source_memory_ids),),
        ) as cursor:
            entry_ids = [row[0] for row in await cursor.fetchall()]
        if not entry_ids:
            return []

        # Older FTS rows have independent rowids, and an entry can have duplicates.
        async with db.execute(
            """
            SELECT rowid FROM livingmemory_graph_entries_fts
            WHERE entry_id IN (SELECT value FROM json_each(?))
            """,
            (json.dumps(entry_ids),),
        ) as cursor:
            return [row[0] for row in await cursor.fetchall()]

    @staticmethod
    async def _data_version(db: aiosqlite.Connection) -> int:
        async with db.execute("PRAGMA data_version") as cursor:
            (version,) = await cursor.fetchone()
            return int(version)

    async def _begin_memory_cleanup(
        self, db: aiosqlite.Connection, source_memory_ids: list[int]
    ) -> None:
        """Remove FTS rows and leave the write transaction open for graph cleanup."""
        for _ in range(2):
            version = await self._data_version(db)
            rowids = await self._find_fts_rowids(db, source_memory_ids)
            await db.execute("BEGIN IMMEDIATE")
            # A concurrent writer may have changed or reused a rowid after lookup.
            if version == await self._data_version(db):
                break
            await db.rollback()
        else:
            # Make progress on a busy database with one scan under the writer lock.
            await db.execute("BEGIN IMMEDIATE")
            rowids = await self._find_fts_rowids(db, source_memory_ids)

        for batch in self._chunked(rowids, self._SQLITE_BATCH_SIZE):
            placeholders = ",".join("?" for _ in batch)
            await db.execute(
                f"DELETE FROM livingmemory_graph_entries_fts WHERE rowid IN ({placeholders})",
                batch,
            )

    async def _delete_memory_rows(
        self, db: aiosqlite.Connection, source_memory_id: int
    ) -> tuple[list[int], set[int]]:
        """Delete one memory's entries/edges without committing or pruning nodes."""
        if not db.in_transaction:
            await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT id, vector_doc_id FROM graph_entries WHERE source_memory_id = ?",
            (source_memory_id,),
        )
        rows = await cursor.fetchall()
        entry_ids = [int(row[0]) for row in rows]
        vector_doc_ids = [int(row[1]) for row in rows if row[1] is not None]
        candidate_node_ids = await self._memory_node_ids(
            db, source_memory_id, entry_ids
        )

        for entry_batch in self._chunked(entry_ids, self._SQLITE_BATCH_SIZE):
            entry_placeholders = ",".join("?" for _ in entry_batch)
            await db.execute(
                f"DELETE FROM graph_entry_nodes WHERE entry_id IN ({entry_placeholders})",
                entry_batch,
            )
            await db.execute(
                f"DELETE FROM graph_entries WHERE id IN ({entry_placeholders})",
                entry_batch,
            )

        await self._preserve_shared_edges(db, [source_memory_id])
        await db.execute(
            "DELETE FROM graph_edges WHERE source_memory_id = ?",
            (source_memory_id,),
        )
        return vector_doc_ids, candidate_node_ids

    async def store_graph_structure(
        self,
        nodes: list[GraphNode],
        edges: list[GraphEdge],
        entries: list[GraphEntry],
    ) -> list[int]:
        """Upsert one memory's nodes, edges and entries in a single transaction."""
        async with self._connect() as db:
            entry_ids = await self._write_structure_rows(
                db, nodes, edges, entries, self._now_iso()
            )
            await db.commit()
        return entry_ids

    async def replace_memory_graph(
        self,
        source_memory_id: int,
        nodes: list[GraphNode],
        edges: list[GraphEdge],
        entries: list[GraphEntry],
    ) -> tuple[list[int], list[int]]:
        """Replace one memory's graph artifacts in a single transaction.

        旧图数据、孤儿节点清理与新图写入合并为一次提交，写一条记忆不再为
        节点/边/入口/删除各开一次连接。旧向量 id 返回给调用方，在 SQL 提交后
        由 FAISS 侧删除，避免把网络型 embedding 调用留在写事务里。

        Returns:
            (removed_vector_doc_ids, entry_ids) 二元组.
        """
        async with self._connect() as db:
            await self._begin_memory_cleanup(db, [source_memory_id])
            removed_vector_doc_ids, candidate_node_ids = await self._delete_memory_rows(
                db, source_memory_id
            )
            entry_ids = await self._write_structure_rows(
                db, nodes, edges, entries, self._now_iso()
            )
            await self._delete_orphan_nodes(db, candidate_node_ids)
            await db.commit()
        return removed_vector_doc_ids, entry_ids

    async def _write_structure_rows(
        self,
        db: aiosqlite.Connection,
        nodes: list[GraphNode],
        edges: list[GraphEdge],
        entries: list[GraphEntry],
        now: str,
    ) -> list[int]:
        """Write nodes, edges and entries through an existing connection."""
        node_key_to_id: dict[str, int] = {}
        edge_key_to_id: dict[str, int] = {}
        entry_ids: list[int] = []

        for node in nodes:
            node_key_to_id[node.node_key] = await self._upsert_node(db, node, now)

        for edge in edges:
            source_node_id = node_key_to_id.get(edge.source_key)
            target_node_id = node_key_to_id.get(edge.target_key)
            if source_node_id is None or target_node_id is None:
                continue
            edge_key_to_id[edge.edge_key] = await self._add_edge(
                db, edge, source_node_id, target_node_id, now
            )

        for entry in entries:
            edge_id = None
            if entry.relation_type and len(entry.node_keys) >= 2:
                edge_key = (
                    f"{entry.node_keys[0]}|{entry.relation_type}|"
                    f"{entry.node_keys[1]}|{entry.source_memory_id}"
                )
                edge_id = edge_key_to_id.get(edge_key)
            entry_ids.append(
                await self._add_entry(db, entry, node_key_to_id, edge_id, now)
            )
        return entry_ids

    async def batch_delete_memories(
        self, source_memory_ids: list[int]
    ) -> dict[int, list[int]]:
        """Batch delete graph artifacts for multiple source memories."""
        result: dict[int, list[int]] = {}
        if not source_memory_ids:
            return result

        normalized_ids = sorted({int(item) for item in source_memory_ids})
        candidate_node_ids: set[int] = set()
        async with self._connect() as db:
            await self._begin_memory_cleanup(db, normalized_ids)
            for batch in self._chunked(normalized_ids, self._SQLITE_BATCH_SIZE):
                memory_placeholders = ",".join("?" * len(batch))
                if not db.in_transaction:
                    await db.execute("BEGIN IMMEDIATE")

                cursor = await db.execute(
                    f"""
                    SELECT id, source_memory_id, vector_doc_id
                    FROM graph_entries
                    WHERE source_memory_id IN ({memory_placeholders})
                    """,
                    batch,
                )
                rows = await cursor.fetchall()
                entry_ids: list[int] = []
                for row in rows:
                    entry_id = int(row[0])
                    memory_id = int(row[1])
                    vector_doc_id = row[2]
                    entry_ids.append(entry_id)
                    if vector_doc_id is not None:
                        result.setdefault(memory_id, []).append(int(vector_doc_id))

                entry_node_ids = await self._entry_node_ids(db, entry_ids)
                candidate_node_ids.update(entry_node_ids)

                for entry_batch in self._chunked(entry_ids, self._SQLITE_BATCH_SIZE):
                    entry_placeholders = ",".join("?" * len(entry_batch))
                    await db.execute(
                        f"DELETE FROM graph_entry_nodes WHERE entry_id IN ({entry_placeholders})",
                        entry_batch,
                    )
                    await db.execute(
                        f"DELETE FROM graph_entries WHERE id IN ({entry_placeholders})",
                        entry_batch,
                    )

                cursor = await db.execute(
                    f"""
                    SELECT source_node_id, target_node_id
                    FROM graph_edges
                    WHERE source_memory_id IN ({memory_placeholders})
                    """,
                    batch,
                )
                for source_node_id, target_node_id in await cursor.fetchall():
                    candidate_node_ids.add(int(source_node_id))
                    candidate_node_ids.add(int(target_node_id))
                await self._preserve_shared_edges(db, batch)
                await db.execute(
                    f"DELETE FROM graph_edges WHERE source_memory_id IN ({memory_placeholders})",
                    batch,
                )

            await self._delete_orphan_nodes(db, candidate_node_ids)
            await db.commit()
        return result

    async def _preserve_shared_edges(
        self, db: aiosqlite.Connection, source_memory_ids: list[int]
    ) -> None:
        """Give legacy entries their own edge before the old edge can cascade."""
        placeholders = ",".join("?" for _ in source_memory_ids)
        async with db.execute(
            f"""
            SELECT edge.id, entry.source_memory_id, source.node_key, target.node_key,
                   edge.relation_type, edge.source_node_id, edge.target_node_id,
                   entry.metadata
            FROM graph_edges AS edge
            JOIN graph_entries AS entry ON entry.edge_id = edge.id
            JOIN graph_nodes AS source ON source.id = edge.source_node_id
            JOIN graph_nodes AS target ON target.id = edge.target_node_id
            WHERE edge.source_memory_id IN ({placeholders})
            ORDER BY entry.id
            """,
            source_memory_ids,
        ) as cursor:
            survivors = await cursor.fetchall()

        moved: set[tuple[int, int]] = set()
        for (
            old_edge_id,
            owner_id,
            source_key,
            target_key,
            relation_type,
            source_node_id,
            target_node_id,
            raw_metadata,
        ) in survivors:
            if (old_edge_id, owner_id) in moved:
                continue
            moved.add((old_edge_id, owner_id))

            # Older edges contain aggregated weights and the original owner's
            # payload. Reconstruct evidence only from the surviving entry.
            metadata = safe_json_dict(raw_metadata)
            confidence = metadata.get("graph_confidence")
            summary = metadata.get("canonical_summary")
            edge = GraphEdge(
                source_key=source_key,
                target_key=target_key,
                relation_type=relation_type,
                source_memory_id=owner_id,
                confidence=(
                    confidence
                    if isinstance(confidence, (int, float)) and 0 <= confidence <= 1
                    else 0.8
                ),
                metadata={"summary": summary} if isinstance(summary, str) else {},
            )
            async with db.execute(
                "SELECT id FROM graph_edges WHERE edge_key = ?", (edge.edge_key,)
            ) as cursor:
                existing = await cursor.fetchone()
            new_edge_id = (
                existing[0]
                if existing is not None
                else await self._add_edge(
                    db, edge, source_node_id, target_node_id, self._now_iso()
                )
            )
            await db.execute(
                """
                UPDATE graph_entries SET edge_id = ?
                WHERE edge_id = ? AND source_memory_id = ?
                """,
                (new_edge_id, old_edge_id, owner_id),
            )

    async def _memory_node_ids(
        self,
        db: aiosqlite.Connection,
        source_memory_id: int,
        entry_ids: list[int],
    ) -> set[int]:
        """Collect nodes referenced by one memory's entries and edges."""
        node_ids = await self._entry_node_ids(db, entry_ids)
        cursor = await db.execute(
            "SELECT source_node_id, target_node_id FROM graph_edges WHERE source_memory_id = ?",
            (source_memory_id,),
        )
        for source_node_id, target_node_id in await cursor.fetchall():
            node_ids.add(int(source_node_id))
            node_ids.add(int(target_node_id))
        return node_ids

    async def _entry_node_ids(
        self, db: aiosqlite.Connection, entry_ids: list[int]
    ) -> set[int]:
        """Collect node ids linked to the given entries."""
        node_ids: set[int] = set()
        for entry_batch in self._chunked(entry_ids, self._SQLITE_BATCH_SIZE):
            placeholders = ",".join("?" * len(entry_batch))
            cursor = await db.execute(
                f"SELECT DISTINCT node_id FROM graph_entry_nodes "
                f"WHERE entry_id IN ({placeholders})",
                entry_batch,
            )
            node_ids.update(int(row[0]) for row in await cursor.fetchall())
        return node_ids

    async def _delete_orphan_nodes(
        self, db: aiosqlite.Connection, node_ids: set[int]
    ) -> None:
        """Delete the given nodes only when no edge or entry references them."""
        for batch in self._chunked(sorted(node_ids), self._SQLITE_BATCH_SIZE):
            placeholders = ",".join("?" for _ in batch)
            orphan_condition = f"""
                id IN ({placeholders})
                  AND NOT EXISTS (
                      SELECT 1 FROM graph_edges WHERE source_node_id = graph_nodes.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM graph_edges WHERE target_node_id = graph_nodes.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM graph_entry_nodes WHERE node_id = graph_nodes.id
                  )
            """
            cursor = await db.execute(
                f"SELECT id FROM graph_nodes WHERE {orphan_condition}", batch
            )
            orphan_ids = [int(row[0]) for row in await cursor.fetchall()]
            if not orphan_ids:
                continue
            orphan_placeholders = ",".join("?" for _ in orphan_ids)
            await db.execute(
                "DELETE FROM livingmemory_graph_nodes_bigram_fts "
                f"WHERE rowid IN ({orphan_placeholders})",
                orphan_ids,
            )
            await db.execute(
                f"DELETE FROM graph_nodes WHERE id IN ({orphan_placeholders})",
                orphan_ids,
            )

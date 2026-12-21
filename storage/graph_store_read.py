"""GraphStore 的读取方法与图快照组装。

宿主契约：``_connect`` / ``_reader.connect`` 连接工厂与
``_NODE_TOKEN_QUERY_BATCH_SIZE`` 批量常量由 ``GraphStore`` 提供。
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any

import aiosqlite

from ..core.memory_scope import adapter_sql, memory_scope_sql
from ..core.utils.json_utils import safe_json_dict
from ..core.utils.number_utils import safe_float
from .schema import DOCUMENT_STATUS_EXPRESSION, DOCUMENT_STATUS_INDEX_NAME

if TYPE_CHECKING:
    from .sqlite_connection import SQLiteReader

# 扩展候选先按 3 倍 limit 取回，再按 hub 惩罚重排后截断；
# 3 倍足以让低 degree 邻居/入口挤进前 limit，不会放大成全表扫描。
_EXPANSION_OVERFETCH = 3

# 1～2 个汉字走 bigram FTS；更长的词走 trigram 索引或 LIKE（含通配符时）。
_SHORT_CJK_TOKEN = re.compile(r"^[一-鿿]{1,2}$")


# NULL metadata and missing status are treated as active by the index expression.
# Split the inequality so SQLite can seek both sides of idx_doc_status.
# Without the index the OR still takes a single pass over documents.
_NON_ACTIVE_DOCUMENTS_SQL = (
    f"SELECT id FROM documents WHERE {DOCUMENT_STATUS_EXPRESSION} < 'active' "
    f"OR {DOCUMENT_STATUS_EXPRESSION} > 'active'"
)

# COALESCE makes these disjoint ranges equivalent to <>. Put them in
# separate SELECTs so each can seek the expression index independently.
_NON_ACTIVE_DOCUMENTS_RANGES_SQL = f"""
    SELECT id FROM documents WHERE {DOCUMENT_STATUS_EXPRESSION} < 'active'
    UNION ALL
    SELECT id FROM documents WHERE {DOCUMENT_STATUS_EXPRESSION} > 'active'
"""


# Compare at most this many links before considering the archive-first path.
_ARCHIVE_LINK_PROBE_LIMIT = 32
# Only materialize the archive set when it is small, even for a hub that
# outgrows the link probe. Allow more archives than the link-count sample.
_ARCHIVE_SET_SIZE_LIMIT = 128


def _node_archive_filter(documents_sql: str, *, indexed: bool) -> str:
    # Compare the bounded archive count with the number of links. Only use
    # the indexed set path while the archive set itself is small: reaching
    # the count limit doesn't tell us which side is smaller. With no status
    # index, keep the single-link shortcut without another documents scan.
    if indexed:
        link_probe_offset = f"(SELECT COUNT(*) FROM ({documents_sql} LIMIT {_ARCHIVE_LINK_PROBE_LIMIT}))"
        large_archive_set = (
            f"OR EXISTS ({documents_sql} LIMIT 1 OFFSET {_ARCHIVE_SET_SIZE_LIMIT})"
        )
    else:
        link_probe_offset = "1"
        large_archive_set = ""
    # Both the probe and exclusion share the node SELECT's snapshot.
    return f"""
        CASE WHEN NOT EXISTS ({documents_sql}) THEN 1
        WHEN NOT EXISTS (
            SELECT 1 FROM graph_entry_nodes
            WHERE node_id = graph_nodes.id
            LIMIT 1 OFFSET {link_probe_offset}
        ) {large_archive_set} THEN NOT EXISTS (
            SELECT 1 FROM graph_entry_nodes gen
            JOIN graph_entries ge ON ge.id = gen.entry_id
            WHERE gen.node_id = graph_nodes.id
              AND EXISTS (
                  SELECT 1 FROM documents
                  WHERE id = ge.source_memory_id
                    AND {DOCUMENT_STATUS_EXPRESSION} <> 'active'
              )
        ) ELSE NOT EXISTS (
            SELECT 1 FROM graph_entry_nodes gen
            JOIN graph_entries ge ON ge.id = gen.entry_id
            WHERE gen.node_id = graph_nodes.id
              AND ge.source_memory_id IN ({documents_sql})
        ) END
    """


# Choose the fallback in the same statement; when the status index doesn't
# exist a single predicate needs only one scan rather than two ranges.
_NODE_ARCHIVE_FILTER_SQL = f"""
    AND CASE WHEN EXISTS (
        SELECT 1 FROM sqlite_master
        WHERE type = 'index' AND tbl_name = 'documents'
          AND name = '{DOCUMENT_STATUS_INDEX_NAME}'
    ) THEN {_node_archive_filter(_NON_ACTIVE_DOCUMENTS_RANGES_SQL, indexed=True)}
    ELSE {_node_archive_filter(_NON_ACTIVE_DOCUMENTS_SQL, indexed=False)} END
"""


class GraphStoreReadMixin:
    """GraphStore 的读取方法与图快照组装。"""

    # 宿主共享常量契约
    _NODE_TOKEN_QUERY_BATCH_SIZE: int

    if TYPE_CHECKING:
        _reader: SQLiteReader
        _node_fts_available: bool

        @staticmethod
        def _normalize_snapshot_ids(memory_ids: list[int]) -> list[int]: ...

        async def _read_snapshot_rows(
            self,
            normalized_memory_ids: list[int],
            limit_entries: int,
            limit_edges: int,
        ) -> tuple[list[aiosqlite.Row], list[aiosqlite.Row], list[aiosqlite.Row]]: ...

        @staticmethod
        def _build_snapshot_graph(
            node_rows: list[aiosqlite.Row],
            entry_rows: list[aiosqlite.Row],
            edge_rows: list[aiosqlite.Row],
        ) -> tuple[
            dict[int, dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
            dict[int, dict[str, Any]],
        ]: ...

        @staticmethod
        def _limit_snapshot_nodes(
            node_map: dict[int, dict[str, Any]],
            entries: list[dict[str, Any]],
            edges: list[dict[str, Any]],
            limit_nodes: int,
        ) -> tuple[
            dict[int, dict[str, Any]],
            list[dict[str, Any]],
            list[dict[str, Any]],
            bool,
        ]: ...

        @staticmethod
        def _build_snapshot_memories(
            memory_base: dict[int, dict[str, Any]],
            entries: list[dict[str, Any]],
            edges: list[dict[str, Any]],
            nodes_were_limited: bool,
        ) -> list[dict[str, Any]]: ...

    # initialize() 之后按需探测：只有宿主 documents 表存在时才过滤 archived 记忆；
    # 独立图谱库（重建 shadow / 单元测试）没有该表，退化为不过滤。
    _documents_table_available: bool = False

    async def _documents_table_exists(self, db: aiosqlite.Connection) -> bool:
        """Return whether the shared database carries the host ``documents`` table."""
        if getattr(self, "_documents_table_available", False):
            return True
        cursor = await db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'documents' LIMIT 1"
        )
        self._documents_table_available = await cursor.fetchone() is not None
        return self._documents_table_available

    async def _archived_memory_exclusion(
        self, db: aiosqlite.Connection, column: str
    ) -> str | None:
        """Exclude inactive sources while retaining entries without a source row."""
        if not await self._documents_table_exists(db):
            return None
        return f"{column} NOT IN ({_NON_ACTIVE_DOCUMENTS_SQL})"

    @staticmethod
    def _hub_penalty(degree: int) -> float:
        """Weight multiplier for a node with the given active-edge degree."""
        return 1.0 / (1.0 + math.log1p(max(0, int(degree))))

    async def _node_hub_factors(
        self, db: aiosqlite.Connection, node_ids: list[int]
    ) -> dict[int, float]:
        """Return normalized ``1/(1+log1p(degree))`` factors for expansion nodes.

        Degrees are computed from active edges so hub nodes (high degree) expand
        with a lower weight than specific leaf nodes. Factors are normalized by
        the maximum so the most specific node keeps weight 1.0 and results stay
        in the same score range as before.

        Args:
            db: Open read connection.
            node_ids: Nodes being expanded from.

        Returns:
            Mapping ``node_id -> factor`` in ``(0, 1]``; missing nodes mean degree 0.
        """
        unique_ids = sorted({int(node_id) for node_id in node_ids})
        # A single factor always normalizes to one.
        if len(unique_ids) <= 1:
            return dict.fromkeys(unique_ids, 1.0)
        placeholders = ",".join("?" * len(unique_ids))
        rows = await db.execute_fetchall(
            f"""
            SELECT node_id, COUNT(*) AS degree
            FROM (
                SELECT source_node_id AS node_id FROM graph_edges
                WHERE status = 'active' AND source_node_id IN ({placeholders})
                UNION ALL
                SELECT target_node_id AS node_id FROM graph_edges
                WHERE status = 'active' AND target_node_id IN ({placeholders})
            )
            GROUP BY node_id
            """,
            (*unique_ids, *unique_ids),
        )
        degrees = {int(row[0]): int(row[1]) for row in rows}
        raw = {
            node_id: self._hub_penalty(degrees.get(node_id, 0))
            for node_id in unique_ids
        }
        peak = max(raw.values())
        return {node_id: value / peak for node_id, value in raw.items()}

    async def list_vector_doc_ids(self) -> list[int]:
        async with self._reader.connect() as db:
            cursor = await db.execute(
                "SELECT DISTINCT vector_doc_id FROM graph_entries "
                "WHERE vector_doc_id IS NOT NULL"
            )
            return [int(row[0]) for row in await cursor.fetchall()]

    async def list_vector_doc_ids_by_source(self) -> dict[int, list[int]]:
        async with self._reader.connect() as db:
            cursor = await db.execute(
                """
                SELECT source_memory_id, vector_doc_id
                FROM graph_entries
                WHERE vector_doc_id IS NOT NULL
                GROUP BY source_memory_id, vector_doc_id
                """
            )
            result: dict[int, list[int]] = {}
            for source_memory_id, vector_doc_id in await cursor.fetchall():
                result.setdefault(int(source_memory_id), []).append(int(vector_doc_id))
            return result

    async def iter_memory_entry_groups(self, batch_size: int = 100):
        """Yield graph-vector payloads grouped by source memory."""
        last_memory_id = -1
        async with self._reader.connect() as db:
            while True:
                cursor = await db.execute(
                    """
                    SELECT DISTINCT source_memory_id
                    FROM graph_entries
                    WHERE source_memory_id > ?
                    ORDER BY source_memory_id
                    LIMIT ?
                    """,
                    (last_memory_id, max(1, int(batch_size))),
                )
                memory_ids = [int(row[0]) for row in await cursor.fetchall()]
                if not memory_ids:
                    break

                placeholders = ",".join("?" for _ in memory_ids)
                entry_cursor = await db.execute(
                    f"""
                    SELECT id, source_memory_id, content, metadata
                    FROM graph_entries
                    WHERE source_memory_id IN ({placeholders})
                    ORDER BY source_memory_id, id
                    """,
                    memory_ids,
                )
                rows = await entry_cursor.fetchall()

                grouped: dict[int, list[tuple[int, str, dict[str, Any]]]] = {}
                for entry_id, source_memory_id, content, metadata in rows:
                    grouped.setdefault(int(source_memory_id), []).append(
                        (int(entry_id), str(content or ""), safe_json_dict(metadata))
                    )
                yield [
                    (
                        source_memory_id,
                        entries[0][0],
                        [(content, metadata) for _, content, metadata in entries],
                    )
                    for source_memory_id, entries in grouped.items()
                    if entries
                ]
                last_memory_id = memory_ids[-1]

    async def search_entries_by_bm25(
        self,
        fts_query: str,
        limit: int,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search graph entries through the FTS table."""
        filters: list[str] = []
        params: list[Any] = [fts_query]
        scope_clause, scope_params = memory_scope_sql("ge.session_id", session_id)
        if scope_clause:
            filters.append(scope_clause)
            params.extend(scope_params)
        if persona_id is not None:
            filters.append("ge.persona_id = ?")
            params.append(persona_id)
        ownership, ownership_params = adapter_sql("ge.metadata")
        filters.append(ownership)
        params.extend(ownership_params)

        async with self._reader.connect() as db:
            db.row_factory = aiosqlite.Row
            archived_exclusion = await self._archived_memory_exclusion(
                db, "ge.source_memory_id"
            )
            if archived_exclusion is not None:
                filters.append(archived_exclusion)
            where_clause = f"AND {' AND '.join(filters)}" if filters else ""
            rows = await db.execute_fetchall(
                f"""
                SELECT ge.id, ge.source_memory_id, ge.content, ge.metadata,
                       ge.entry_type, ge.relation_type, ge.session_id, ge.persona_id,
                       bm25(livingmemory_graph_entries_fts) AS score
                FROM livingmemory_graph_entries_fts
                JOIN graph_entries ge ON ge.id = livingmemory_graph_entries_fts.entry_id
                WHERE livingmemory_graph_entries_fts MATCH ? {where_clause}
                ORDER BY score ASC, ge.source_memory_id DESC, ge.content DESC
                LIMIT ?
                """,
                (*params, limit),
            )

        if not rows:
            return []

        scores = [float(row["score"]) for row in rows]
        max_score = max(scores)
        min_score = min(scores)
        score_range = max_score - min_score
        hits: list[dict[str, Any]] = []
        for row in rows:
            normalized = (
                1.0
                if score_range == 0
                else (max_score - float(row["score"])) / score_range
            )
            metadata = safe_json_dict(row["metadata"])
            hits.append(
                {
                    "entry_id": int(row["id"]),
                    "source_memory_id": int(row["source_memory_id"]),
                    "content": row["content"],
                    "metadata": metadata,
                    "entry_type": row["entry_type"],
                    "relation_type": row["relation_type"],
                    "score": normalized,
                }
            )
        return hits

    async def search_node_ids_by_tokens(
        self, tokens: list[str], limit: int
    ) -> list[int]:
        """Retrieve ordered node IDs for expansion without loading display metadata."""
        rows = await self._matching_nodes(tokens, limit, ids_only=True)
        return [row["id"] for row in rows]

    async def search_nodes_by_tokens(
        self, tokens: list[str], limit: int = 20
    ) -> list[dict[str, Any]]:
        """Return the full node records used by graph views."""
        rows = await self._matching_nodes(tokens, limit, ids_only=False)
        return [
            {
                "id": int(row["id"]),
                "node_key": row["node_key"],
                "node_type": row["node_type"],
                "node_value": row["node_value"],
                "canonical_value": row["canonical_value"],
                "metadata": safe_json_dict(row["metadata"]),
            }
            for row in rows
        ]

    async def _matching_nodes(
        self, tokens: list[str], limit: int, *, ids_only: bool
    ) -> list[aiosqlite.Row]:
        normalized_tokens = list(
            dict.fromkeys(t for token in tokens if (t := token.strip()))
        )
        if not normalized_tokens:
            return []

        ownership, ownership_params = adapter_sql("ge.metadata")
        ownership_filter = (
            "AND id IN (SELECT gen.node_id FROM graph_entry_nodes gen "
            "JOIN graph_entries ge ON ge.id=gen.entry_id "
            f"WHERE {ownership})"
            if ownership_params
            else ""
        )
        single_batch = len(normalized_tokens) <= self._NODE_TOKEN_QUERY_BATCH_SIZE
        columns = "id, node_key, node_type, node_value, canonical_value, metadata"
        if ids_only:
            columns = "id" if single_batch else "id, node_key, canonical_value"
        rows_by_id: dict[int, aiosqlite.Row] = {}
        async with self._reader.connect() as db:
            db.row_factory = aiosqlite.Row
            archived_filter = (
                _NODE_ARCHIVE_FILTER_SQL
                if await self._documents_table_exists(db)
                else ""
            )
            for start in range(
                0, len(normalized_tokens), self._NODE_TOKEN_QUERY_BATCH_SIZE
            ):
                batch = normalized_tokens[
                    start : start + self._NODE_TOKEN_QUERY_BATCH_SIZE
                ]
                params: list[Any] = []
                clauses: list[str] = []
                short_tokens: list[str] = []
                for token in batch:
                    if _SHORT_CJK_TOKEN.match(token):
                        short_tokens.append(token)
                    elif (
                        self._node_fts_available
                        and len(token) >= 3
                        and "%" not in token
                        and "_" not in token
                    ):
                        clauses.append(
                            "id IN (SELECT rowid FROM livingmemory_graph_nodes_fts "
                            "WHERE canonical_value LIKE ?)"
                        )
                        params.append(f"%{token}%")
                    else:
                        clauses.append("canonical_value LIKE ?")
                        params.append(f"%{token}%")
                if short_tokens:
                    clauses.append(
                        "id IN (SELECT rowid FROM livingmemory_graph_nodes_bigram_fts "
                        "WHERE livingmemory_graph_nodes_bigram_fts MATCH ?)"
                    )
                    params.append(
                        " OR ".join(
                            '"' + token.replace('"', '""') + '"'
                            for token in short_tokens
                        )
                    )
                rows = await db.execute_fetchall(
                    f"""
                    SELECT {columns} FROM graph_nodes
                    WHERE ({" OR ".join(clauses)}) {ownership_filter} {archived_filter}
                    ORDER BY LENGTH(canonical_value) ASC, node_key ASC
                    LIMIT ?
                    """,
                    (*params, *ownership_params, limit),
                )
                if single_batch:
                    return list(rows)
                for row in rows:
                    rows_by_id.setdefault(row["id"], row)

        return sorted(
            rows_by_id.values(),
            key=lambda row: (len(str(row["canonical_value"])), str(row["node_key"])),
        )[:limit]

    async def get_entries_for_node_ids(
        self,
        node_ids: list[int],
        limit: int,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Expand one hop from matched nodes to their linked entries."""
        if not node_ids:
            return []

        placeholders = ",".join("?" * len(node_ids))
        filters: list[str] = []
        params: list[Any] = list(node_ids)

        scope_clause, scope_params = memory_scope_sql("ge.session_id", session_id)
        if scope_clause:
            filters.append(scope_clause)
            params.extend(scope_params)
        if persona_id is not None:
            filters.append("ge.persona_id = ?")
            params.append(persona_id)
        ownership, ownership_params = adapter_sql("ge.metadata")
        filters.append(ownership)
        params.extend(ownership_params)

        async with self._reader.connect() as db:
            db.row_factory = aiosqlite.Row
            archived_exclusion = await self._archived_memory_exclusion(
                db, "ge.source_memory_id"
            )
            if archived_exclusion is not None:
                filters.append(archived_exclusion)
            where_clause = f"AND {' AND '.join(filters)}" if filters else ""
            factors = await self._node_hub_factors(db, node_ids)
            # Keep the node index first even when many entries share a persona (#583).
            rows = await db.execute_fetchall(
                f"""
                SELECT ge.id, ge.source_memory_id, ge.content, ge.metadata,
                       ge.entry_type, ge.relation_type,
                       COUNT(DISTINCT gen.node_id) AS hit_count,
                       GROUP_CONCAT(DISTINCT gen.node_id) AS linked_node_ids
                FROM graph_entry_nodes gen
                CROSS JOIN graph_entries ge ON ge.id = gen.entry_id
                WHERE gen.node_id IN ({placeholders}) {where_clause}
                GROUP BY ge.id
                ORDER BY hit_count DESC, ge.source_memory_id DESC, ge.content DESC
                LIMIT ?
                """,
                (*params, max(1, limit) * _EXPANSION_OVERFETCH),
            )

        hits: list[dict[str, Any]] = []
        for row in rows:
            linked_node_ids = [
                int(value)
                for value in str(row["linked_node_ids"] or "").split(",")
                if value
            ]
            # 从低 degree 节点扩展出来的入口权重更高；hub 节点命中多但信息泛，
            # 用最大因子（最具体的那条路径）避免多路径命中被过度惩罚。
            penalty = max(
                (factors.get(node_id, 1.0) for node_id in linked_node_ids),
                default=1.0,
            )
            base_score = min(1.0, 0.35 + 0.15 * int(row["hit_count"]))
            hits.append(
                {
                    "entry_id": int(row["id"]),
                    "source_memory_id": int(row["source_memory_id"]),
                    "content": row["content"],
                    "metadata": row["metadata"],
                    "entry_type": row["entry_type"],
                    "relation_type": row["relation_type"],
                    "score": min(1.0, base_score * penalty),
                    "hit_count": int(row["hit_count"]),
                    "hub_penalty": round(penalty, 4),
                }
            )
        # Tie-break on source_memory_id and content instead of physical entry_id so
        # retrieval does not depend on insertion order (#451).
        hits.sort(
            key=lambda hit: (hit["score"], hit["source_memory_id"], hit["content"]),
            reverse=True,
        )
        del hits[max(1, limit) :]
        for hit in hits:
            hit["metadata"] = safe_json_dict(hit["metadata"])
        return hits

    async def get_neighbor_node_ids(
        self,
        node_ids: list[int],
        limit: int,
    ) -> list[int]:
        """Return graph nodes adjacent to the given nodes through active edges."""
        if not node_ids:
            return []

        normalized_ids = sorted({int(item) for item in node_ids})
        placeholders = ",".join("?" * len(normalized_ids))
        limit = max(1, min(limit, 500))

        ownership, ownership_params = adapter_sql("metadata")
        owner_filter = (
            f"AND source_memory_id IN (SELECT source_memory_id FROM graph_entries WHERE {ownership})"
            if ownership_params
            else ""
        )
        async with self._reader.connect() as db:
            rows = await db.execute_fetchall(
                f"""
                SELECT agg.neighbor_id, agg.total_weight, COALESCE(gn.node_key, '') AS node_key
                FROM (
                    SELECT neighbor_id, SUM(edge_weight) AS total_weight
                    FROM (
                        SELECT target_node_id AS neighbor_id, weight AS edge_weight
                        FROM graph_edges
                        WHERE source_node_id IN ({placeholders})
                          AND status = 'active' {owner_filter}
                        UNION ALL
                        SELECT source_node_id AS neighbor_id, weight AS edge_weight
                        FROM graph_edges
                        WHERE target_node_id IN ({placeholders})
                          AND status = 'active' {owner_filter}
                    )
                    WHERE neighbor_id NOT IN ({placeholders})
                    GROUP BY neighbor_id
                ) agg
                LEFT JOIN graph_nodes gn ON gn.id = agg.neighbor_id
                ORDER BY agg.total_weight DESC, node_key ASC, agg.neighbor_id ASC
                LIMIT ?
                """,
                (
                    *normalized_ids,
                    *ownership_params,
                    *normalized_ids,
                    *ownership_params,
                    *normalized_ids,
                    max(1, limit) * _EXPANSION_OVERFETCH,
                ),
            )
            factors = await self._node_hub_factors(db, [int(row[0]) for row in rows])

        # Rank by edge weight * hub penalty, tie-breaking on stable node_key
        # rather than physical node id so neighbor selection is order-independent.
        ranked = sorted(
            (
                (
                    float(row[1] or 0.0) * factors.get(int(row[0]), 1.0),
                    str(row[2] or ""),
                    int(row[0]),
                )
                for row in rows
            ),
            key=lambda item: (-item[0], item[1], item[2]),
        )
        return [neighbor_id for _, _, neighbor_id in ranked[: max(1, limit)]]

    async def get_memory_entry_stats(self) -> dict[str, int]:
        """Return graph storage counts for status reporting."""
        ownership, ownership_params = adapter_sql("ge.metadata")
        if ownership_params:
            async with self._reader.connect() as db:
                entries = await (
                    await db.execute(
                        f"SELECT COUNT(*) FROM graph_entries ge WHERE {ownership}",
                        ownership_params,
                    )
                ).fetchone()
                nodes = await (
                    await db.execute(
                        f"SELECT COUNT(DISTINCT gen.node_id) FROM graph_entry_nodes gen JOIN graph_entries ge ON ge.id=gen.entry_id WHERE {ownership}",
                        ownership_params,
                    )
                ).fetchone()
                edges = await (
                    await db.execute(
                        f"SELECT COUNT(DISTINCT ge.edge_id) FROM graph_entries ge WHERE {ownership}",
                        ownership_params,
                    )
                ).fetchone()
            return {
                "graph_nodes": int(nodes[0]) if nodes is not None else 0,
                "graph_edges": int(edges[0]) if edges is not None else 0,
                "graph_entries": int(entries[0]) if entries is not None else 0,
            }
        async with self._reader.connect() as db:
            node_cursor = await db.execute("SELECT COUNT(*) FROM graph_nodes")
            edge_cursor = await db.execute("SELECT COUNT(*) FROM graph_edges")
            entry_cursor = await db.execute("SELECT COUNT(*) FROM graph_entries")
            node_count_row = await node_cursor.fetchone()
            edge_count_row = await edge_cursor.fetchone()
            entry_count_row = await entry_cursor.fetchone()
        return {
            "graph_nodes": int(node_count_row[0]) if node_count_row else 0,
            "graph_edges": int(edge_count_row[0]) if edge_count_row else 0,
            "graph_entries": int(entry_count_row[0]) if entry_count_row else 0,
        }

    # ==================== 图快照 ====================

    async def get_subgraph_for_memories(
        self,
        memory_ids: list[int],
        limit_entries: int = 36,
        limit_nodes: int = 48,
        limit_edges: int = 72,
    ) -> dict[str, Any]:
        """Return a compact graph snapshot for the provided memory identifiers."""
        normalized_memory_ids = self._normalize_snapshot_ids(memory_ids)
        if not normalized_memory_ids:
            return {"nodes": [], "edges": [], "entries": [], "memories": []}

        limit_entries = max(1, min(limit_entries, 400))
        limit_nodes = max(1, min(limit_nodes, 200))
        limit_edges = max(1, min(limit_edges, 400))

        entry_rows, node_rows, edge_rows = await self._read_snapshot_rows(
            normalized_memory_ids, limit_entries, limit_edges
        )
        if not entry_rows:
            return {"nodes": [], "edges": [], "entries": [], "memories": []}

        node_map, entries, edges, memory_base = self._build_snapshot_graph(
            node_rows, entry_rows, edge_rows
        )
        node_map, entries, edges, nodes_were_limited = self._limit_snapshot_nodes(
            node_map, entries, edges, limit_nodes
        )
        memories = self._build_snapshot_memories(
            memory_base, entries, edges, nodes_were_limited
        )

        nodes = sorted(
            node_map.values(),
            key=lambda item: (
                -safe_float(item.get("weight"), 0.0),
                -int(item.get("entry_count", 0)),
                -int(item.get("degree", 0)),
                str(item.get("label", "")),
            ),
        )
        memories.sort(
            key=lambda item: (
                -int(item.get("entry_count", 0)),
                -int(item.get("node_count", 0)),
                -int(item.get("edge_count", 0)),
                -safe_float(item.get("importance"), 0.0),
            )
        )

        return {
            "nodes": nodes,
            "edges": edges,
            "entries": entries,
            "memories": memories,
        }

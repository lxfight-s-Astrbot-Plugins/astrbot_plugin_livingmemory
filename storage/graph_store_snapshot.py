"""GraphStore 的 WebUI 图谱快照与全图导出查询。

从 ``GraphStoreReadMixin`` 拆出可视化/快照组装职责，使检索热路径与后台展示查询边界清晰。
宿主契约：``_read_connect`` / ``_archived_memory_exclusion`` 由 ``GraphStore`` 及
``GraphStoreReadMixin`` 提供。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import aiosqlite

from ..core.memory_scope import adapter_sql
from ..core.utils.json_utils import safe_json_dict
from ..core.utils.number_utils import safe_float

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager


class GraphStoreSnapshotMixin:
    """GraphStore 的图谱快照组装与全图导出方法。"""

    if TYPE_CHECKING:

        def _connect(self) -> AbstractAsyncContextManager[aiosqlite.Connection]: ...

        async def get_subgraph_for_memories(
            self,
            memory_ids: list[int],
            limit_entries: int = 36,
            limit_nodes: int = 48,
            limit_edges: int = 72,
        ) -> dict[str, Any]: ...

    @staticmethod
    def _normalize_snapshot_ids(memory_ids: list[int]) -> list[int]:
        """去重并转成整数，非法 ID 直接跳过。"""
        normalized_memory_ids: list[int] = []
        seen_memory_ids: set[int] = set()
        for memory_id in memory_ids:
            try:
                normalized = int(memory_id)
            except (TypeError, ValueError):
                continue
            if normalized in seen_memory_ids:
                continue
            seen_memory_ids.add(normalized)
            normalized_memory_ids.append(normalized)
        return normalized_memory_ids

    async def _read_snapshot_rows(
        self,
        normalized_memory_ids: list[int],
        limit_entries: int,
        limit_edges: int,
    ) -> tuple[list[aiosqlite.Row], list[aiosqlite.Row], list[aiosqlite.Row]]:
        """一次连接内读取 entry / node / edge 三批快照行。"""
        ownership, ownership_params = adapter_sql("metadata")
        memory_placeholders = ",".join("?" * len(normalized_memory_ids))
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            entry_cursor = await db.execute(
                f"""
                SELECT id, source_memory_id, session_id, persona_id,
                       entry_type, relation_type, content, metadata, edge_id
                FROM graph_entries
                WHERE source_memory_id IN ({memory_placeholders}) AND {ownership}
                ORDER BY id DESC
                LIMIT ?
                """,
                (*normalized_memory_ids, *ownership_params, limit_entries),
            )
            entry_rows = list(await entry_cursor.fetchall())

            if not entry_rows:
                return [], [], []

            entry_ids = [int(row["id"]) for row in entry_rows]
            entry_placeholders = ",".join("?" * len(entry_ids))
            node_cursor = await db.execute(
                f"""
                SELECT gen.entry_id,
                       gn.id AS node_id,
                       gn.node_key,
                       gn.node_type,
                       gn.node_value,
                       gn.canonical_value,
                       gn.metadata
                FROM graph_entry_nodes gen
                JOIN graph_nodes gn ON gn.id = gen.node_id
                WHERE gen.entry_id IN ({entry_placeholders})
                ORDER BY gn.id ASC
                """,
                tuple(entry_ids),
            )
            node_rows = list(await node_cursor.fetchall())

            node_ids = sorted({int(row["node_id"]) for row in node_rows})
            edge_rows: list[aiosqlite.Row] = []
            if node_ids:
                node_placeholders = ",".join("?" * len(node_ids))
                edge_cursor = await db.execute(
                    f"""
                    SELECT id, edge_key, source_node_id, target_node_id,
                           relation_type, source_memory_id, weight,
                           confidence, status, metadata
                    FROM graph_edges
                    WHERE source_memory_id IN ({memory_placeholders})
                      AND source_node_id IN ({node_placeholders})
                      AND target_node_id IN ({node_placeholders})
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (
                        *normalized_memory_ids,
                        *node_ids,
                        *node_ids,
                        limit_edges,
                    ),
                )
                edge_rows = list(await edge_cursor.fetchall())

        return entry_rows, node_rows, edge_rows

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
    ]:
        """把快照行组装成节点/条目/边和按记忆聚合的基础视图。"""
        entry_node_map: dict[int, list[int]] = {}
        node_map: dict[int, dict[str, Any]] = {}
        memory_base: dict[int, dict[str, Any]] = {}

        for row in node_rows:
            entry_id = int(row["entry_id"])
            node_id = int(row["node_id"])
            entry_node_map.setdefault(entry_id, []).append(node_id)
            if node_id not in node_map:
                node_map[node_id] = {
                    "id": node_id,
                    "key": row["node_key"],
                    "type": row["node_type"],
                    "label": row["node_value"],
                    "canonical_value": row["canonical_value"],
                    "metadata": safe_json_dict(row["metadata"]),
                    "entry_count": 0,
                    "memory_count": 0,
                    "degree": 0,
                    "weight": 0.0,
                    "_memory_ids": set(),
                }

        entries: list[dict[str, Any]] = []
        for row in entry_rows:
            entry_id = int(row["id"])
            memory_id = int(row["source_memory_id"])
            metadata = safe_json_dict(row["metadata"])
            node_ids_for_entry = list(dict.fromkeys(entry_node_map.get(entry_id, [])))

            entries.append(
                {
                    "id": entry_id,
                    "memory_id": memory_id,
                    "entry_type": row["entry_type"],
                    "relation_type": row["relation_type"],
                    "content": row["content"],
                    "metadata": metadata,
                    "session_id": row["session_id"],
                    "persona_id": row["persona_id"],
                    "edge_id": int(row["edge_id"]) if row["edge_id"] else None,
                    "node_ids": node_ids_for_entry,
                }
            )

            base = memory_base.setdefault(
                memory_id,
                {
                    "memory_id": memory_id,
                    "summary": metadata.get("canonical_summary") or row["content"],
                    "session_id": metadata.get("session_id") or row["session_id"],
                    "persona_id": metadata.get("persona_id") or row["persona_id"],
                    "importance": safe_float(metadata.get("importance"), 0.0),
                    "entry_count": 0,
                    "edge_count": 0,
                    "node_ids": set(),
                    "entry_types": set(),
                },
            )
            base["entry_count"] += 1
            base["entry_types"].add(row["entry_type"])
            base["node_ids"].update(node_ids_for_entry)

            for node_id in node_ids_for_entry:
                node = node_map.get(node_id)
                if node is None:
                    continue
                node["entry_count"] += 1
                node["_memory_ids"].add(memory_id)

        edges: list[dict[str, Any]] = []
        for row in edge_rows:
            source_node_id = int(row["source_node_id"])
            target_node_id = int(row["target_node_id"])
            edge = {
                "id": int(row["id"]),
                "key": row["edge_key"],
                "source": source_node_id,
                "target": target_node_id,
                "relation_type": row["relation_type"],
                "memory_id": int(row["source_memory_id"]),
                "weight": float(row["weight"]),
                "confidence": float(row["confidence"]),
                "status": row["status"],
                "metadata": safe_json_dict(row["metadata"]),
            }
            edges.append(edge)

            if source_node_id in node_map:
                node_map[source_node_id]["degree"] += 1
            if target_node_id in node_map:
                node_map[target_node_id]["degree"] += 1
            if edge["memory_id"] in memory_base:
                memory_base[edge["memory_id"]]["edge_count"] += 1

        for node in node_map.values():
            memory_ids_for_node = node.pop("_memory_ids", set())
            node["memory_count"] = len(memory_ids_for_node)
            node["weight"] = round(
                node["entry_count"]
                + node["memory_count"] * 0.75
                + node["degree"] * 0.35,
                4,
            )

        return node_map, entries, edges, memory_base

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
    ]:
        """节点数超限时按权重截断，并同步裁掉条目与边。"""
        nodes_were_limited = len(node_map) > limit_nodes
        if not nodes_were_limited:
            return node_map, entries, edges, False

        ranked_nodes = sorted(
            node_map.values(),
            key=lambda item: (
                -safe_float(item.get("weight"), 0.0),
                -int(item.get("entry_count", 0)),
                -int(item.get("degree", 0)),
                str(item.get("label", "")),
            ),
        )
        allowed_node_ids = {node["id"] for node in ranked_nodes[:limit_nodes]}
        node_map = {
            node_id: node
            for node_id, node in node_map.items()
            if node_id in allowed_node_ids
        }
        edges = [
            edge
            for edge in edges
            if edge["source"] in allowed_node_ids and edge["target"] in allowed_node_ids
        ]
        filtered_entries: list[dict[str, Any]] = []
        for entry in entries:
            entry["node_ids"] = [
                node_id for node_id in entry["node_ids"] if node_id in allowed_node_ids
            ]
            if entry["node_ids"] or entry["entry_type"] == "summary":
                filtered_entries.append(entry)
        return node_map, filtered_entries, edges, True

    @staticmethod
    def _build_snapshot_memories(
        memory_base: dict[int, dict[str, Any]],
        entries: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        nodes_were_limited: bool,
    ) -> list[dict[str, Any]]:
        """按（可选的）截断后条目/边重建记忆视图。"""
        memory_view: dict[int, dict[str, Any]] = {}
        for memory_id, base in memory_base.items():
            memory_view[memory_id] = {
                "memory_id": memory_id,
                "summary": base["summary"],
                "session_id": base["session_id"],
                "persona_id": base["persona_id"],
                "importance": base["importance"],
                "entry_count": base["entry_count"],
                "edge_count": base["edge_count"],
                "node_ids": set(base["node_ids"]),
                "entry_types": set(base["entry_types"]),
            }

        if nodes_were_limited:
            filtered_memory_map = {
                memory_id: {
                    **base,
                    "entry_count": 0,
                    "edge_count": 0,
                    "node_ids": set(),
                    "entry_types": set(),
                }
                for memory_id, base in memory_view.items()
            }
            for entry in entries:
                memory = filtered_memory_map.get(entry["memory_id"])
                if memory is None:
                    continue
                memory["entry_count"] += 1
                memory["node_ids"].update(entry["node_ids"])
                memory["entry_types"].add(entry["entry_type"])
            for edge in edges:
                memory = filtered_memory_map.get(edge["memory_id"])
                if memory is not None:
                    memory["edge_count"] += 1
        else:
            filtered_memory_map = memory_view

        memories: list[dict[str, Any]] = []
        for memory in filtered_memory_map.values():
            if memory["entry_count"] == 0 and memory["edge_count"] == 0:
                continue
            node_ids_for_memory = memory.pop("node_ids")
            entry_types = memory.pop("entry_types")
            memory["node_count"] = len(node_ids_for_memory)
            memory["entry_types"] = sorted(entry_types)
            memories.append(memory)
        return memories

    async def get_graph_snapshot(
        self,
        session_id: str | None = None,
        persona_id: str | None = None,
        limit_memories: int = 12,
        limit_entries: int = 36,
        limit_nodes: int = 48,
        limit_edges: int = 72,
    ) -> dict[str, Any]:
        """Return a recent graph snapshot for overview screens."""
        memory_ids = await self.get_recent_memory_ids(
            limit=limit_memories,
            session_id=session_id,
            persona_id=persona_id,
        )
        return await self.get_subgraph_for_memories(
            memory_ids,
            limit_entries=limit_entries,
            limit_nodes=limit_nodes,
            limit_edges=limit_edges,
        )

    async def get_full_graph_snapshot(
        self,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> dict[str, Any]:
        """Return the scoped graph and memory-node associations in full.

        The full-graph view is intentionally complete: archived and superseded
        memories and their relations stay in the graph so the dashboard can
        render the whole history (only deleted relations and out-of-scope
        entries are excluded).

        Args:
            session_id: Optional session scope.
            persona_id: Optional persona scope.

        Returns:
            Nodes, relations and memories with their associated node IDs.
        """
        filters: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            filters.append("ge.session_id = ?")
            params.append(session_id)
        if persona_id is not None:
            filters.append("ge.persona_id = ?")
            params.append(persona_id)
        ownership, ownership_params = adapter_sql("ge.metadata")
        filters.append(ownership)
        params.extend(ownership_params)

        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            entry_where = f"WHERE {' AND '.join(filters)}"
            edge_conditions = [
                "EXISTS (SELECT 1 FROM graph_entries ge "
                "WHERE ge.source_memory_id = edge.source_memory_id "
                f"AND {' AND '.join(filters)})",
                "edge.status IN ('active', 'archived')",
            ]
            edge_where = " AND ".join(edge_conditions)

            node_cursor = await db.execute(
                f"""
                SELECT gn.id, gn.node_key, gn.node_type, gn.node_value,
                       gn.canonical_value, gn.metadata,
                       COUNT(ge.id) AS entry_count,
                       GROUP_CONCAT(DISTINCT ge.source_memory_id) AS memory_ids
                FROM graph_nodes gn
                JOIN graph_entry_nodes gen ON gen.node_id = gn.id
                JOIN graph_entries ge ON ge.id = gen.entry_id
                {entry_where}
                GROUP BY gn.id
                ORDER BY COUNT(ge.id) DESC, gn.id ASC
                """,
                tuple(params),
            )
            node_rows = list(await node_cursor.fetchall())

            edge_cursor = await db.execute(
                f"""
                SELECT edge.id, edge.source_node_id, edge.target_node_id,
                       edge.relation_type, edge.source_memory_id, edge.weight,
                       edge.confidence
                FROM graph_edges edge
                WHERE {edge_where}
                ORDER BY edge.weight DESC, edge.id ASC
                """,
                tuple(params),
            )
            edge_rows = await edge_cursor.fetchall()

            memory_cursor = await db.execute(
                f"""
                SELECT ge.source_memory_id, ge.session_id, ge.persona_id,
                       ge.content, ge.metadata
                FROM graph_entries ge
                JOIN (
                    SELECT ge.source_memory_id, MAX(ge.id) AS latest_entry_id
                    FROM graph_entries ge
                    {entry_where}
                    GROUP BY ge.source_memory_id
                ) latest ON latest.latest_entry_id = ge.id
                ORDER BY ge.source_memory_id ASC
                """,
                tuple(params),
            )
            memory_rows = await memory_cursor.fetchall()

        node_map: dict[int, dict[str, Any]] = {}
        memory_node_ids: dict[int, list[int]] = {}
        for row in node_rows:
            node_id = int(row["id"])
            memory_ids = row["memory_ids"].split(",")
            node_map[node_id] = {
                "id": node_id,
                "key": row["node_key"],
                "type": row["node_type"],
                "label": row["node_value"],
                "canonical_value": row["canonical_value"],
                "metadata": safe_json_dict(row["metadata"]),
                "entry_count": int(row["entry_count"] or 0),
                "memory_count": len(memory_ids),
                "degree": 0,
                "weight": 0.0,
            }
            for memory_id in memory_ids:
                memory_node_ids.setdefault(int(memory_id), []).append(node_id)

        edges: list[dict[str, Any]] = []
        for row in edge_rows:
            source = int(row["source_node_id"])
            target = int(row["target_node_id"])
            if source not in node_map or target not in node_map:
                continue
            edges.append(
                {
                    "id": int(row["id"]),
                    "source": source,
                    "target": target,
                    "relation_type": row["relation_type"],
                    "memory_id": int(row["source_memory_id"]),
                    "weight": float(row["weight"]),
                    "confidence": float(row["confidence"]),
                }
            )
            node_map[source]["degree"] += 1
            node_map[target]["degree"] += 1

        for node in node_map.values():
            node["weight"] = round(
                node["entry_count"]
                + node["memory_count"] * 0.75
                + node["degree"] * 0.35,
                4,
            )

        referenced_memory_ids = set(memory_node_ids)
        referenced_memory_ids.update(edge["memory_id"] for edge in edges)
        memories: list[dict[str, Any]] = []
        for row in memory_rows:
            memory_id = int(row["source_memory_id"])
            if memory_id not in referenced_memory_ids:
                continue
            metadata = safe_json_dict(row["metadata"])
            summary = str(metadata.get("canonical_summary") or row["content"] or "")[
                :500
            ]
            memories.append(
                {
                    "memory_id": memory_id,
                    "summary": summary,
                    "session_id": metadata.get("session_id") or row["session_id"],
                    "persona_id": metadata.get("persona_id") or row["persona_id"],
                    "importance": safe_float(metadata.get("importance"), 0.0),
                    "node_ids": sorted(
                        node_id
                        for node_id in memory_node_ids.get(memory_id, [])
                        if node_id in node_map
                    ),
                }
            )

        nodes = sorted(
            node_map.values(),
            key=lambda item: (
                -safe_float(item.get("weight"), 0.0),
                -int(item.get("degree", 0)),
                str(item.get("label", "")),
            ),
        )
        return {
            "nodes": nodes,
            "edges": edges,
            "entries": [],
            "memories": memories,
        }

    # ==================== 最近记忆 ====================

    async def get_recent_memory_ids(
        self,
        limit: int = 12,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> list[int]:
        """Return recently updated memory identifiers represented in the graph."""
        limit = max(1, min(limit, 200))
        filters: list[str] = []
        params: list[Any] = []

        if session_id is not None:
            filters.append("session_id = ?")
            params.append(session_id)
        if persona_id is not None:
            filters.append("persona_id = ?")
            params.append(persona_id)
        ownership, ownership_params = adapter_sql("metadata")
        filters.append(ownership)
        params.extend(ownership_params)

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""

        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                f"""
                SELECT source_memory_id, MAX(id) AS latest_entry_id
                FROM graph_entries
                {where_clause}
                GROUP BY source_memory_id
                ORDER BY latest_entry_id DESC
                LIMIT ?
                """,
                (*params, limit),
            )
            rows = await cursor.fetchall()

        return [int(row["source_memory_id"]) for row in rows]

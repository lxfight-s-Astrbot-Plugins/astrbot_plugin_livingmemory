"""Keyword retrieval for the graph-memory route."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from astrbot.api import logger

from ...storage.graph_store import GraphStore
from ..processors.text_processor import TextProcessor

# 入口 FTS 存的是 CJK 单字 + 相邻二字组；3 字及以上的查询词元需展开成二字组
# 才能命中同一套词元（1～2 字词元本身已是词元）。
_CJK_TOKEN = re.compile(r"[一-鿿]+")


@dataclass(slots=True)
class GraphKeywordResult:
    """Keyword match aggregated to one source memory."""

    doc_id: int
    score: float
    content: str
    metadata: dict[str, Any]


class GraphKeywordRetriever:
    """Retrieve graph-memory candidates with FTS and one-hop expansion."""

    def __init__(
        self,
        graph_store: GraphStore,
        text_processor: TextProcessor,
        config: dict[str, Any] | None = None,
    ):
        self.graph_store = graph_store
        self.text_processor = text_processor
        self.config = config or {}
        self.expansion_limit = int(self.config.get("graph_expansion_limit", 24))
        self.expansion_hops = max(
            1,
            min(2, int(self.config.get("graph_expansion_hops", 1))),
        )
        self.second_hop_weight = float(self.config.get("graph_second_hop_weight", 0.4))

    async def search(
        self,
        query: str,
        limit: int = 10,
        session_id: str | None = None,
        persona_id: str | None = None,
        *,
        stages: dict[str, dict[str, Any]] | None = None,
    ) -> list[GraphKeywordResult]:
        """Search the graph route with keyword matching."""
        if not query or not query.strip():
            return []

        async def measure(name, operation):
            if stages is None:
                return await operation
            started = time.perf_counter()
            detail = stages[name] = {}
            try:
                rows = await operation
                detail["count"] = len(rows)
                return rows
            finally:
                # Cancellation leaves the interrupted stage without a result count.
                detail["ms"] = round((time.perf_counter() - started) * 1000, 2)

        tokens = await measure(
            "tokenize", self.text_processor.tokenize_async(query, remove_stopwords=True)
        )
        if not tokens:
            return []

        # 与入口 FTS 的写入格式对齐：长中文词展开成相邻二字组，短词/英文原样。
        fts_terms: list[str] = []
        for token in tokens:
            text = str(token or "").strip()
            if not text:
                continue
            if len(text) >= 3 and _CJK_TOKEN.fullmatch(text):
                fts_terms.extend(
                    text[index : index + 2] for index in range(len(text) - 1)
                )
            else:
                fts_terms.append(text)
        if not fts_terms:
            return []

        escaped_tokens = ['"' + token.replace('"', '""') + '"' for token in fts_terms]
        fts_query = " OR ".join(escaped_tokens)

        try:
            direct_hits = await measure(
                "fts",
                self.graph_store.search_entries_by_bm25(
                    fts_query=fts_query,
                    limit=max(limit * 3, 12),
                    session_id=session_id,
                    persona_id=persona_id,
                ),
            )
        except sqlite3.OperationalError as exc:
            # Node expansion remains usable if the FTS index is unavailable.
            logger.warning("Graph FTS failed (%s): %s", type(exc).__name__, exc)
            if stages is not None:
                stages["fts"]["error_type"] = type(exc).__name__
            direct_hits = []
        matched_node_ids = await measure(
            "nodes",
            self.graph_store.search_node_ids_by_tokens(
                tokens=tokens,
                limit=max(limit * 3, 12),
            ),
        )
        expansion_limit = max(self.expansion_limit, limit * 3)
        expansion_hits = await measure(
            "entries",
            self.graph_store.get_entries_for_node_ids(
                node_ids=matched_node_ids,
                limit=expansion_limit,
                session_id=session_id,
                persona_id=persona_id,
            ),
        )
        edge_neighbor_hits: list[dict[str, Any]] = []
        second_hop_hits: list[dict[str, Any]] = []
        if matched_node_ids:
            first_hop_node_ids = await measure(
                "neighbors",
                self.graph_store.get_neighbor_node_ids(
                    node_ids=matched_node_ids,
                    limit=expansion_limit,
                ),
            )
            edge_neighbor_hits = await measure(
                "neighbor_entries",
                self.graph_store.get_entries_for_node_ids(
                    node_ids=first_hop_node_ids,
                    limit=expansion_limit,
                    session_id=session_id,
                    persona_id=persona_id,
                ),
            )

            if self.expansion_hops >= 2 and first_hop_node_ids:
                second_hop_node_ids = await measure(
                    "second_hop",
                    self.graph_store.get_neighbor_node_ids(
                        node_ids=first_hop_node_ids,
                        limit=expansion_limit,
                    ),
                )
                excluded_node_ids = set(matched_node_ids)
                second_hop_node_ids = [
                    node_id
                    for node_id in second_hop_node_ids
                    if node_id not in excluded_node_ids
                ]
                second_hop_hits = await measure(
                    "second_hop_entries",
                    self.graph_store.get_entries_for_node_ids(
                        node_ids=second_hop_node_ids,
                        limit=expansion_limit,
                        session_id=session_id,
                        persona_id=persona_id,
                    ),
                )

        aggregated: dict[int, GraphKeywordResult] = {}

        def merge_hit(hit: dict[str, Any], weight: float, match_source: str) -> None:
            doc_id = int(hit["source_memory_id"])
            weighted_score = max(0.0, min(1.0, float(hit["score"]) * weight))
            current = aggregated.get(doc_id)
            if current is None or weighted_score > current.score:
                hit_metadata = dict(hit.get("metadata") or {})
                hit_metadata["graph_match_source"] = match_source
                hit_metadata["graph_entry_type"] = hit.get("entry_type")
                hit_metadata["graph_relation_type"] = hit.get("relation_type")
                aggregated[doc_id] = GraphKeywordResult(
                    doc_id=doc_id,
                    score=weighted_score,
                    content=str(hit.get("content") or ""),
                    metadata=hit_metadata,
                )
                return
            current.score = min(1.0, current.score + weighted_score * 0.35)
            if "graph_match_source" in current.metadata:
                current.metadata["graph_match_source"] = (
                    f"{current.metadata['graph_match_source']}+{match_source}"
                )

        for hit in direct_hits:
            merge_hit(hit, weight=1.0, match_source="graph_keyword")

        for hit in expansion_hits:
            merge_hit(hit, weight=0.7, match_source="graph_neighbor")

        for hit in edge_neighbor_hits:
            merge_hit(hit, weight=0.7, match_source="graph_edge_neighbor")

        for hit in second_hop_hits:
            merge_hit(
                hit,
                weight=max(0.0, min(1.0, self.second_hop_weight)),
                match_source="graph_second_hop",
            )

        # Tie-break equal scores by doc_id so ordering never depends on dict insertion order (#451).
        results = sorted(
            aggregated.values(),
            key=lambda item: (item.score, item.doc_id),
            reverse=True,
        )
        return results[:limit]


__all__ = ["GraphKeywordRetriever", "GraphKeywordResult"]

"""记忆库定期整合管理器。

把零散的低价值记忆聚合、整理、总结为更精炼的记忆，从源头控制记忆库规模。
聚合粒度（同会话 / 语义聚类）、旧记忆处理（归档 / 删除）、触发方式（每日 / 反思）
均由 memory_consolidation 配置控制。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from astrbot.api import logger

from ..retrieval.vector_search import retrieve_documents
from ..utils.json_utils import safe_json_dict


class MemoryConsolidationManager:
    """按配置定期整合记忆库。"""

    def __init__(self, memory_engine, memory_processor, config_manager):
        self.memory_engine = memory_engine
        self.memory_processor = memory_processor
        self.config_manager = config_manager
        # Minimum interval between reflection-triggered runs to avoid per-message storms.
        self._run_lock = asyncio.Lock()
        self.write_lock = asyncio.Lock()
        self._last_run_at = 0.0
        self._min_run_interval = 6 * 3600.0

    @property
    def config(self) -> dict[str, Any]:
        return self.config_manager.get_section("memory_consolidation")

    async def maybe_run(self, trigger: str) -> dict[str, Any]:
        """按触发方式执行整合（不匹配或未启用时跳过）。

        Args:
            trigger: "daily" 或 "reflection"。
        """
        cfg = self.config
        if not cfg.get("enabled", False) or cfg.get("trigger", "daily") != trigger:
            return {"skipped": True}
        return await self.run_consolidation(force=(trigger == "daily"))

    async def run_consolidation(self, force: bool = False) -> dict[str, Any]:
        """执行一轮记忆整合。返回统计信息。

        Args:
            force: 是否忽略最小运行间隔（每日定时触发时传入 True）。
        """
        cfg = self.config
        if not cfg.get("enabled", False):
            return {"skipped": True}
        if not self.memory_engine or not self.memory_processor:
            logger.warning("[记忆整合] 组件未就绪，跳过")
            return {"skipped": True, "reason": "components not ready"}

        if self._run_lock.locked():
            return {"skipped": True, "reason": "already_running"}

        async with self._run_lock:
            now = time.time()
            if not force and now - self._last_run_at < self._min_run_interval:
                return {"skipped": True, "reason": "cooldown"}
            self._last_run_at = now

            try:
                candidates = await self._query_candidates(cfg)
                if not candidates:
                    return {"candidates": 0, "groups": 0, "merged": 0}

                groups = await self._build_groups(candidates, cfg)
                if not groups:
                    return {"candidates": len(candidates), "groups": 0, "merged": 0}

                max_groups = int(cfg.get("max_groups_per_run", 5))
                keep_original = cfg.get("keep_original", "archive")
                stats = {
                    "candidates": len(candidates),
                    "groups": 0,
                    "merged": 0,
                    "archived": 0,
                    "deleted": 0,
                    "failed": 0,
                }
                for group in groups[:max_groups]:
                    try:
                        result = await self._consolidate_group(group, cfg)
                        stats["groups"] += 1
                        stats["merged"] += result["merged"]
                        if keep_original == "archive":
                            stats["archived"] += result["removed"]
                        else:
                            stats["deleted"] += result["removed"]
                    except Exception as e:
                        stats["failed"] += 1
                        logger.error(f"[记忆整合] 整合组失败: {e}", exc_info=True)

                logger.info(f"[记忆整合] 完成: {stats}")
                return stats
            except Exception as e:
                logger.error(f"[记忆整合] 运行失败: {e}", exc_info=True)
                return {"error": str(e)}

    async def merge_selected(self, ids: list[int]) -> dict[str, int]:
        """Merge active records in one conversation and archive the originals."""
        async with self._run_lock:
            documents = await retrieve_documents(
                self.memory_engine.faiss_db, {}, ids=ids, limit=len(ids)
            )
            group = []
            for doc in documents:
                meta = safe_json_dict(doc["metadata"])
                if (meta.get("status") or "active") != "active" or meta.get(
                    "superseded_by"
                ) is not None:
                    raise ValueError("只能合并有效记忆")
                group.append(
                    {"id": doc["id"], "content": doc["text"], "metadata": meta}
                )

            origins = {
                (
                    m["metadata"].get("source_session_id")
                    or m["metadata"].get("session_id"),
                    m["metadata"].get("visibility", "public"),
                    m["metadata"].get("disclosed", True),
                )
                for m in group
            }
            groups = self._split_by_scope(group)
            if (
                len(group) != len(ids)
                or len(origins) != 1
                or len(groups) != 1
                or len(groups[0]) != len(ids)
            ):
                raise ValueError("请选择同一会话、人格、适配器和可见范围的记忆")
            group.sort(
                key=lambda m: (float(m["metadata"].get("create_time") or 0), m["id"])
            )
            return await self._consolidate_group(group, {"keep_original": "archive"})

    async def _query_candidates(self, cfg: dict[str, Any]) -> list[dict[str, Any]]:
        """查询符合整合条件的候选记忆（低重要度 + 足够旧 + 活跃状态）。"""
        max_importance = float(cfg.get("max_importance", 0.5))
        cutoff = time.time() - int(cfg.get("min_age_days", 7)) * 86400.0
        try:
            return await self.memory_engine.get_consolidation_candidates(
                max_importance, cutoff
            )
        except Exception as e:
            logger.error(f"[记忆整合] 查询候选记忆失败: {e}", exc_info=True)
            return []

    async def _build_groups(
        self, candidates: list[dict[str, Any]], cfg: dict[str, Any]
    ) -> list[list[dict[str, Any]]]:
        granularity = cfg.get("granularity", "session")
        if granularity == "semantic":
            # 语义聚类可能跨会话：合并前必须按 (session_id, persona_id) 拆分，
            # 否则合并记忆要么无作用域（任何会话都召回不到），要么把 A 会话
            # 的内容写进 B 会话的作用域。
            semantic_groups = await self._group_semantic(candidates, cfg)
            groups = [
                scope_group
                for semantic_group in semantic_groups
                for scope_group in self._split_by_scope(semantic_group)
            ]
        else:
            groups = self._split_by_scope(candidates)

        min_per = int(cfg.get("min_memories_per_group", 3))
        groups = [g for g in groups if len(g) >= min_per]
        groups.sort(key=len, reverse=True)
        return groups

    @staticmethod
    def _split_by_scope(
        group: list[dict[str, Any]],
    ) -> list[list[dict[str, Any]]]:
        """Keep session, persona and adapter ownership separate during consolidation."""
        buckets: dict[tuple[str, Any, Any], list[dict[str, Any]]] = {}
        for mem in group:
            metadata = mem["metadata"]
            session_id = metadata.get("session_id")
            if not session_id:
                continue
            key = (
                str(session_id),
                metadata.get("persona_id"),
                metadata.get("adapter_id"),
            )
            buckets.setdefault(key, []).append(mem)
        return list(buckets.values())

    async def _group_semantic(
        self, candidates: list[dict[str, Any]], cfg: dict[str, Any]
    ) -> list[list[dict[str, Any]]]:
        """跨会话语义聚类：复用索引内向量批量查找相似对，再做连通分量合并。

        可扩展到上万条候选：不逐条调用 Embedding API，而是批量 reconstruct + 批量
        Faiss 搜索，内存峰值由 vector_retriever 的分块控制。
        """
        threshold = float(cfg.get("semantic_similarity_threshold", 0.7))
        candidate_ids = [mem["id"] for mem in candidates]

        pairs: list[tuple[int, int, float]] = []
        try:
            pairs = await self.memory_engine.find_similar_pairs(
                candidate_ids, threshold
            )
        except Exception as e:
            logger.warning(f"[记忆整合] 语义聚类失败，回退到同会话聚合: {e}")
            return self._split_by_scope(candidates)

        if not pairs:
            return []

        min_per = max(2, int(cfg.get("min_memories_per_group", 3)))
        max_per = max(min_per, int(cfg.get("max_memories_per_group", 12)))
        parent: dict[int, int] = {mem["id"]: mem["id"] for mem in candidates}
        size: dict[int, int] = {mem["id"]: 1 for mem in candidates}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra == rb or size[ra] + size[rb] > max_per:
                return
            parent[ra] = rb
            size[rb] += size[ra]

        # Merge highest-similarity pairs first and cap cluster size to avoid
        # single-linkage chaining hundreds of loosely related memories together.
        for a, b, _sim in sorted(pairs, key=lambda item: item[2], reverse=True):
            union(a, b)

        groups: dict[int, list[dict[str, Any]]] = {}
        for mem in candidates:
            root = find(mem["id"])
            groups.setdefault(root, []).append(mem)
        return list(groups.values())

    async def _consolidate_group(
        self, group: list[dict[str, Any]], cfg: dict[str, Any]
    ) -> dict[str, Any]:
        merged = await self.memory_processor.merge_memories(group)

        summary = merged["summary"]
        key_facts = merged["key_facts"]
        rich_content = summary
        if key_facts:
            rich_content = f"{summary} | {'；'.join(key_facts)}"

        session_id = group[0]["metadata"].get("session_id")
        persona_id = group[0]["metadata"].get("persona_id")
        if not session_id:
            raise RuntimeError("整合组缺少会话作用域，无法写出可召回的合并记忆")

        metadata = {
            "adapter_id": group[0]["metadata"].get("adapter_id"),
            "topics": merged["topics"],
            "key_facts": key_facts,
            "persona_summary": summary,
            "canonical_summary": rich_content,
            "summary_schema_version": "v2",
            "consolidated_from": [mem["id"] for mem in group],
            "consolidated_at": time.time(),
        }
        for key in (
            "scope_kind",
            "channel_id",
            "channel_platform",
            "source_session_id",
            "visibility",
            "disclosed",
        ):
            value = group[0]["metadata"].get(key)
            if value is not None and all(
                m["metadata"].get(key) == value for m in group
            ):
                metadata[key] = value

        async with self.write_lock:
            new_id = await self.memory_engine.add_memory(
                content=rich_content,
                session_id=session_id,
                persona_id=persona_id,
                importance=merged["importance"],
                metadata=metadata,
            )

            old_ids = [mem["id"] for mem in group]
            try:
                if cfg.get("keep_original", "archive") == "archive":
                    removed = await self.memory_engine.archive_memories(old_ids)
                else:
                    removed = await self.memory_engine.batch_delete_memories(old_ids)
            except Exception:
                # 新记忆已写入而旧记忆未清理：回滚新记忆，避免下一轮重试重复生成。
                try:
                    await self.memory_engine.delete_memory(new_id)
                except Exception:
                    logger.error(
                        f"[记忆整合] 归档失败后回滚新记忆 {new_id} 也失败",
                        exc_info=True,
                    )
                raise

            logger.info(
                f"[记忆整合] 整合 {len(group)} 条记忆 -> 新记忆 {new_id}，"
                f"{cfg.get('keep_original', 'archive')} {removed} 条旧记忆"
            )
            return {"new_id": new_id, "merged": len(group), "removed": removed}


__all__ = ["MemoryConsolidationManager"]

"""Black-box tests for memory consolidation on real SQLite + FAISS IndexIDMap."""

from __future__ import annotations

import asyncio
import json
import math
import time
from typing import Any

import faiss
import pytest
from astrbot.api.provider import LLMResponse
from astrbot.core.provider.provider import EmbeddingProvider
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.managers.consolidation_manager import (
    MemoryConsolidationManager,
)
from astrbot_plugin_livingmemory.core.processors.memory_processor import MemoryProcessor
from astrbot_plugin_livingmemory.core.utils.json_utils import safe_json_dict

from tests.real_engine_support import close_engine, make_engine

_DIM = 8
_OLD_TIME = time.time() - 30 * 86400.0


def _unit_vec(angle_rad: float, plane: tuple[int, int] = (0, 1)) -> list[float]:
    vec = [0.0] * _DIM
    vec[plane[0]] = math.cos(angle_rad)
    vec[plane[1]] = math.sin(angle_rad)
    return vec


class _MappedEmbeddingProvider(EmbeddingProvider):
    """Deterministic embedding double for testing semantic clustering on real FAISS."""

    def __init__(self, vectors: dict[str, list[float]] | None = None) -> None:
        super().__init__({"id": "consolidation-emb", "type": "fake"}, {})
        self._vectors = dict(vectors or {})

    async def get_embedding(self, text: str) -> list[float]:
        for key, vec in self._vectors.items():
            if key in text:
                return list(vec)
        vec = [0.0] * _DIM
        for idx, b in enumerate(text.encode("utf-8")):
            vec[idx % _DIM] += ((b % 29) + 1) / 29.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]

    async def get_embeddings(self, text: list[str]) -> list[list[float]]:
        return [await self.get_embedding(item) for item in text]

    def get_dim(self) -> int:
        return _DIM


class _MergeLLMProvider:
    """External LLM provider double returning configurable consolidation JSON."""

    def __init__(
        self,
        *,
        responses: list[str | Exception] | None = None,
        gate: asyncio.Event | None = None,
        started: asyncio.Event | None = None,
    ) -> None:
        self._responses = list(responses) if responses is not None else []
        self._gate = gate
        self._started = started
        self.calls = 0

    async def text_chat(self, *args: Any, **kwargs: Any) -> LLMResponse:
        del args, kwargs
        self.calls += 1
        if self._started is not None:
            self._started.set()
        if self._gate is not None:
            await self._gate.wait()
        if self._responses:
            nxt = self._responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            text = nxt
        else:
            text = json.dumps(
                {
                    "summary": f"Consolidated memory #{self.calls}",
                    "key_facts": [f"consolidated fact {self.calls}"],
                    "topics": ["consolidated"],
                    "importance": 0.65,
                },
                ensure_ascii=False,
            )
        return LLMResponse(role="assistant", completion_text=text)


def _cfg(**overrides: Any) -> ConfigManager:
    section = {
        "enabled": True,
        "trigger": "daily",
        "granularity": "session",
        "keep_original": "archive",
        "min_memories_per_group": 2,
        "min_age_days": 7,
        "max_importance": 0.5,
        "max_groups_per_run": 5,
        "semantic_similarity_threshold": 0.85,
    }
    section.update(overrides)
    return ConfigManager({"memory_consolidation": section})


async def _seed_old_memory(
    engine,
    content: str,
    *,
    session_id: str = "sess-a",
    persona_id: str | None = "p1",
    adapter_id: str | None = "qq-a",
    importance: float = 0.3,
) -> int:
    metadata: dict[str, Any] = {"create_time": _OLD_TIME}
    if adapter_id is not None:
        metadata["adapter_id"] = adapter_id
    return await engine.add_memory(
        content=content,
        session_id=session_id,
        persona_id=persona_id,
        importance=importance,
        metadata=metadata,
        preserve_create_time=True,
    )


async def _list_all_memories(engine) -> list[dict[str, Any]]:
    page = await engine.list_memories_page(page=1, page_size=200, status="all")
    return [
        {**item, "metadata": safe_json_dict(item.get("metadata"))}
        for item in page["items"]
    ]


async def _get_meta(engine, doc_id: int) -> dict[str, Any]:
    doc = await engine.get_memory(doc_id)
    assert doc is not None
    return safe_json_dict(doc.get("metadata"))


@pytest.mark.asyncio
async def test_disabled_and_cooldown_skip_consolidation(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        llm = _MergeLLMProvider()
        processor = MemoryProcessor(llm_provider=llm, context=None)

        disabled = MemoryConsolidationManager(engine, processor, _cfg(enabled=False))
        assert (await disabled.run_consolidation(force=True)).get("skipped") is True

        await _seed_old_memory(engine, "Old note one")
        await _seed_old_memory(engine, "Old note two")
        mgr = MemoryConsolidationManager(engine, processor, _cfg(trigger="reflection"))
        first = await mgr.maybe_run("reflection")
        assert first["merged"] == 2
        second = await mgr.maybe_run("reflection")
        assert second == {"skipped": True, "reason": "cooldown"}
        wrong_trigger = await mgr.maybe_run("daily")
        assert wrong_trigger == {"skipped": True}
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_session_consolidation_archives_originals_and_isolates_scopes(
    tmp_path,
) -> None:
    """Session consolidation merges per (session, persona, adapter) and archives originals."""
    engine, db = await make_engine(tmp_path)
    try:
        m1 = await _seed_old_memory(
            engine, "Alpha session note 1", session_id="s1", persona_id="p1", adapter_id="a1"
        )
        m2 = await _seed_old_memory(
            engine, "Alpha session note 2", session_id="s1", persona_id="p1", adapter_id="a1"
        )
        other_persona = await _seed_old_memory(
            engine, "Different persona note", session_id="s1", persona_id="p2", adapter_id="a1"
        )
        other_adapter = await _seed_old_memory(
            engine, "Different adapter note", session_id="s1", persona_id="p1", adapter_id="a2"
        )

        llm = _MergeLLMProvider()
        processor = MemoryProcessor(llm_provider=llm, context=None)
        mgr = MemoryConsolidationManager(engine, processor, _cfg(keep_original="archive"))

        stats = await mgr.run_consolidation(force=True)

        assert stats["groups"] == 1
        assert stats["merged"] == 2
        assert stats["archived"] == 2
        assert stats["failed"] == 0

        # Originals in the merged scope are archived; other persona/adapter stay active.
        for old_id in (m1, m2):
            assert (await _get_meta(engine, old_id))["status"] == "archived"

        for untouched_id in (other_persona, other_adapter):
            assert (await _get_meta(engine, untouched_id)).get("status", "active") == "active"

        # One new active consolidated memory exists in the original scope.
        all_docs = await _list_all_memories(engine)
        consolidated = [
            item
            for item in all_docs
            if item["metadata"].get("consolidated_from")
        ]
        assert len(consolidated) == 1
        assert set(consolidated[0]["metadata"]["consolidated_from"]) == {m1, m2}
        assert consolidated[0]["metadata"]["session_id"] == "s1"
        assert consolidated[0]["metadata"]["persona_id"] == "p1"
        assert consolidated[0]["metadata"]["adapter_id"] == "a1"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_delete_mode_removes_originals_and_creates_merged_memory(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        m1 = await _seed_old_memory(engine, "Old draft one", session_id="s-del")
        m2 = await _seed_old_memory(engine, "Old draft two", session_id="s-del")

        llm = _MergeLLMProvider(
            responses=[
                '```json\n{"summary": "Merged draft", "key_facts": ["f1"], '
                '"topics": ["draft"], "importance": 0.6}\n```'
            ]
        )
        processor = MemoryProcessor(llm_provider=llm, context=None)
        mgr = MemoryConsolidationManager(engine, processor, _cfg(keep_original="delete"))

        stats = await mgr.run_consolidation(force=True)

        assert stats["groups"] == 1
        assert stats["merged"] == 2
        assert stats["deleted"] == 2
        assert await engine.get_memory(m1) is None
        assert await engine.get_memory(m2) is None
        remaining = await _list_all_memories(engine)
        assert len(remaining) == 1
        assert "Merged draft" in remaining[0]["text"]
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_llm_failure_or_invalid_output_keeps_originals_active(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        m1 = await _seed_old_memory(engine, "Keep me active 1")
        m2 = await _seed_old_memory(engine, "Keep me active 2")

        for bad_response in (
            RuntimeError("upstream timeout"),
            "not valid json at all",
            json.dumps({"summary": "", "key_facts": []}),
        ):
            llm = _MergeLLMProvider(responses=[bad_response] * 4)
            processor = MemoryProcessor(llm_provider=llm, context=None)
            mgr = MemoryConsolidationManager(engine, processor, _cfg())

            stats = await mgr.run_consolidation(force=True)

            assert stats["failed"] == 1
            assert stats["merged"] == 0
            for doc_id in (m1, m2):
                assert (await _get_meta(engine, doc_id)).get("status", "active") == "active"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_semantic_consolidation_works_with_real_faiss_index_id_map(
    tmp_path,
) -> None:
    """Regression #499: granularity=semantic must reconstruct vectors from faiss.IndexIDMap."""
    provider = _MappedEmbeddingProvider(
        {
            "tea-a": _unit_vec(0.0, (0, 1)),
            "tea-b": _unit_vec(0.1, (0, 1)),  # cos ~= 0.995 with tea-a
            "tea-other-sess": _unit_vec(0.05, (0, 1)),  # same topic, different session
            "space-rockets": _unit_vec(0.0, (2, 3)),  # orthogonal to tea
        }
    )
    engine, db = await make_engine(tmp_path, embedding_provider=provider)
    try:
        # Confirm we are exercising the exact production FAISS index type.
        assert isinstance(db.embedding_storage.index, faiss.IndexIDMap)
        assert not isinstance(db.embedding_storage.index, faiss.IndexIDMap2)

        tea_a = await _seed_old_memory(engine, "User tried oolong tea-a", session_id="s1")
        tea_b = await _seed_old_memory(engine, "User brewed jasmine tea-b", session_id="s1")
        other_sess = await _seed_old_memory(
            engine, "Friend drank tea-other-sess", session_id="s2"
        )
        orthogonal = await _seed_old_memory(
            engine, "User watched space-rockets launch", session_id="s1"
        )

        llm = _MergeLLMProvider()
        processor = MemoryProcessor(llm_provider=llm, context=None)
        mgr = MemoryConsolidationManager(
            engine,
            processor,
            _cfg(
                granularity="semantic",
                semantic_similarity_threshold=0.9,
                min_memories_per_group=2,
            ),
        )

        stats = await mgr.run_consolidation(force=True)

        assert stats["groups"] == 1
        assert stats["merged"] == 2
        assert stats["archived"] == 2
        assert (await _get_meta(engine, tea_a))["status"] == "archived"
        assert (await _get_meta(engine, tea_b))["status"] == "archived"
        # Different session and dissimilar memory must stay untouched.
        assert (await _get_meta(engine, other_sess)).get("status", "active") == "active"
        assert (await _get_meta(engine, orthogonal)).get("status", "active") == "active"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_concurrent_run_consolidation_skips_reentrant_call(tmp_path) -> None:
    """Regression #499: double-clicking Run Now must not merge the same group twice."""
    engine, db = await make_engine(tmp_path)
    try:
        await _seed_old_memory(engine, "Concurrent note 1")
        await _seed_old_memory(engine, "Concurrent note 2")

        started = asyncio.Event()
        release = asyncio.Event()
        llm = _MergeLLMProvider(gate=release, started=started)
        processor = MemoryProcessor(llm_provider=llm, context=None)
        mgr = MemoryConsolidationManager(engine, processor, _cfg())

        first_task = asyncio.create_task(mgr.run_consolidation(force=True))
        await asyncio.wait_for(started.wait(), timeout=5.0)

        second_result = await mgr.run_consolidation(force=True)
        assert second_result == {"skipped": True, "reason": "already_running"}

        release.set()
        first_result = await first_task
        assert first_result["groups"] == 1
        assert first_result["merged"] == 2
        assert llm.calls == 1

        all_docs = await _list_all_memories(engine)
        consolidated = [
            item for item in all_docs if item["metadata"].get("consolidated_from")
        ]
        assert len(consolidated) == 1
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_semantic_consolidation_caps_cluster_size(tmp_path) -> None:
    """Regression #499: union-find chaining must cap oversized clusters (default <= 12)."""
    # Chain 15 memories along small steps so every adjacent pair exceeds 0.90 similarity.
    vectors = {f"chain-{i:02d}": _unit_vec(i * 0.08, (0, 1)) for i in range(15)}
    provider = _MappedEmbeddingProvider(vectors)
    engine, db = await make_engine(tmp_path, embedding_provider=provider)
    try:
        for i in range(15):
            await _seed_old_memory(
                engine, f"Memory item chain-{i:02d}", session_id="s-chain"
            )

        llm = _MergeLLMProvider()
        processor = MemoryProcessor(llm_provider=llm, context=None)
        mgr = MemoryConsolidationManager(
            engine,
            processor,
            _cfg(
                granularity="semantic",
                semantic_similarity_threshold=0.90,
                min_memories_per_group=2,
            ),
        )

        stats = await mgr.run_consolidation(force=True)

        assert stats["groups"] >= 2
        all_docs = await _list_all_memories(engine)
        consolidated = [
            item for item in all_docs if item["metadata"].get("consolidated_from")
        ]
        assert len(consolidated) >= 2
        assert all(len(doc["metadata"]["consolidated_from"]) <= 12 for doc in consolidated)
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_manual_selection_archives_originals_even_with_delete_policy(tmp_path):
    engine, db = await make_engine(tmp_path)
    try:
        ids = [await _seed_old_memory(engine, text) for text in ("first", "second", "keep")]
        llm = _MergeLLMProvider()
        mgr = MemoryConsolidationManager(
            engine, MemoryProcessor(llm_provider=llm, context=None),
            _cfg(enabled=False, keep_original="delete"),
        )
        result = await mgr.merge_selected([ids[1], ids[0]])
        assert (await _get_meta(engine, result["new_id"]))["consolidated_from"] == ids[:2]
        for mid in ids[:2]:
            assert (await _get_meta(engine, mid))["status"] == "archived"
        assert (await _get_meta(engine, ids[2]))["status"] == "active"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_manual_selection_rejects_mixed_personas_before_llm(tmp_path):
    engine, db = await make_engine(tmp_path)
    try:
        a = await _seed_old_memory(engine, "first")
        b = await _seed_old_memory(engine, "second", persona_id="other")
        llm = _MergeLLMProvider()
        mgr = MemoryConsolidationManager(engine, MemoryProcessor(llm_provider=llm, context=None), _cfg())
        with pytest.raises(ValueError, match="人格"):
            await mgr.merge_selected([a, b])
        assert llm.calls == 0
    finally:
        await close_engine(engine, db)

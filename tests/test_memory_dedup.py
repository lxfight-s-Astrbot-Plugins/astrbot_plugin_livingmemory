"""Black-box tests for write-time near-duplicate detection and merging."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest
from astrbot.api.provider import LLMResponse
from astrbot.core.db.vec_db.faiss_impl.vec_db import FaissVecDB
from astrbot.core.provider.provider import EmbeddingProvider
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.event_handler import EventHandler
from astrbot_plugin_livingmemory.core.managers.conversation_manager import (
    ConversationManager,
)
from astrbot_plugin_livingmemory.core.managers.memory_engine import MemoryEngine
from astrbot_plugin_livingmemory.core.processors.memory_processor import MemoryProcessor
from astrbot_plugin_livingmemory.core.utils.json_utils import safe_json_dict
from astrbot_plugin_livingmemory.storage.conversation_store import ConversationStore

from tests.real_engine_support import HostContext, close_handler

_DIM = 8


def _unit_vec(angle: float) -> list[float]:
    vec = [0.0] * _DIM
    vec[0] = math.cos(angle)
    vec[1] = math.sin(angle)
    return vec


class _CountingEmbeddingProvider(EmbeddingProvider):
    """Deterministic embedding double recording call count and texts."""

    def __init__(
        self,
        vectors: dict[str, list[float]] | None = None,
        *,
        fail_on: str | None = None,
    ) -> None:
        super().__init__({"id": "dedup-emb", "type": "fake"}, {})
        self._vectors = dict(vectors or {})
        self._fail_on = fail_on
        self.calls = 0
        self.texts: list[str] = []

    async def get_embedding(self, text: str) -> list[float]:
        self.calls += 1
        self.texts.append(text)
        if self._fail_on and self._fail_on in text:
            raise RuntimeError("embedding unavailable")
        for key, vec in self._vectors.items():
            if key in text:
                return list(vec)
        vector = [0.0] * _DIM
        for index, byte in enumerate(text.encode("utf-8")):
            vector[index % _DIM] += ((byte % 31) + 1) / 31.0
        norm = sum(value * value for value in vector) ** 0.5 or 1.0
        return [value / norm for value in vector]

    async def get_embeddings(self, text: list[str]) -> list[list[float]]:
        return [await self.get_embedding(item) for item in text]

    def get_dim(self) -> int:
        return _DIM


class _Event:
    def __init__(self, session_id: str, text: str) -> None:
        self.unified_msg_origin = session_id
        self._text = text

    def get_message_str(self) -> str:
        return self._text

    def get_messages(self) -> list:
        return []

    def get_sender_id(self) -> str:
        return "u1"

    def get_sender_name(self) -> str:
        return "Tester"

    def get_self_id(self) -> str:
        return "bot-1"

    def get_platform_name(self) -> str:
        return "test"

    def get_platform_id(self) -> str:
        return "test-inst"

    def get_group_id(self) -> str:
        return ""

    def get_message_type(self):
        from astrbot.api.platform import MessageType

        return MessageType.FRIEND_MESSAGE


async def _make_real_engine(
    tmp_path: Path,
    provider: _CountingEmbeddingProvider,
    *,
    config: dict | None = None,
) -> tuple[MemoryEngine, FaissVecDB]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = str(tmp_path / "dedup.db")
    faiss_db = FaissVecDB(
        doc_store_path=db_path,
        index_store_path=str(tmp_path / "dedup.index"),
        embedding_provider=provider,
    )
    await faiss_db.initialize()
    engine = MemoryEngine(
        db_path=db_path,
        faiss_db=faiss_db,
        graph_vector_db=None,
        config={"graph_memory_enabled": False, "atom_enabled": False, **(config or {})},
    )
    await engine.initialize()
    return engine, faiss_db


async def _run_reflection_round(
    handler: EventHandler, session_id: str, user_text: str, reply_text: str
) -> None:
    event = _Event(session_id, user_text)
    req = SimpleNamespace(
        prompt=user_text,
        system_prompt="",
        contexts=[],
        extra_user_content_parts=[],
    )
    resp = SimpleNamespace(
        role="assistant",
        completion_text=reply_text,
        tools_call_name=None,
        tools_call_extra_content=None,
    )
    await handler.handle_memory_recall(event, req)
    await handler.handle_memory_reflection(event, resp)
    tasks = list(handler._storage_tasks)
    if tasks:
        await asyncio.gather(*tasks)


@pytest.mark.asyncio
async def test_find_similar_memory_respects_threshold_and_survives_embedding_failure(
    tmp_path,
) -> None:
    near_angle = math.acos(0.95)
    far_angle = math.acos(0.40)
    provider = _CountingEmbeddingProvider(
        {
            "target-query": _unit_vec(0.0),
            "near-doc": _unit_vec(near_angle),
            "far-doc": _unit_vec(far_angle),
        },
        fail_on="trigger-embedding-failure",
    )
    engine, faiss_db = await _make_real_engine(tmp_path, provider)
    try:
        near_id = await engine.add_memory(
            "User note near-doc", session_id="scope", persona_id="persona"
        )
        await engine.add_memory(
            "User note far-doc", session_id="scope", persona_id="persona"
        )

        matched = await engine.find_similar_memory(
            "target-query", session_id="scope", persona_id="persona", threshold=0.92
        )
        assert matched is not None
        assert matched["id"] == near_id
        assert matched["similarity"] >= 0.92

        assert (
            await engine.find_similar_memory(
                "target-query", session_id="scope", persona_id="persona", threshold=0.99
            )
            is None
        )
        assert (
            await engine.find_similar_memory(
                "trigger-embedding-failure",
                session_id="scope",
                persona_id="persona",
                threshold=0.9,
            )
            is None
        )
    finally:
        await engine.close()
        await faiss_db.close()


@pytest.mark.asyncio
async def test_merge_duplicate_memory_updates_metadata_body_and_sources(
    tmp_path,
) -> None:
    provider = _CountingEmbeddingProvider()
    engine, faiss_db = await _make_real_engine(
        tmp_path,
        provider,
        config={"memory_dedup": {"merge_sources": True, "max_source_messages": 2}},
    )
    try:
        doc_id = await engine.add_memory(
            "用户喜欢喝茶。",
            session_id="scope",
            persona_id="persona",
            importance=0.4,
            metadata={"topics": ["饮品"], "dedup_merge_count": 1},
            source_messages=[{"role": "user", "content": "old"}],
        )

        # Metadata-only merge keeps the same doc id and deduplicates sources within cap.
        kept_id = await engine.merge_duplicate_memory(
            doc_id,
            content="用户喜欢喝茶。",
            importance=0.8,
            metadata={
                "topics": ["饮品", "日常"],
                "key_facts": ["喜欢喝茶"],
                "source_window": {"start_index": 1},
            },
            source_messages=[
                {"role": "user", "content": "new"},
                {"role": "user", "content": "old"},
            ],
        )
        assert kept_id == doc_id
        updated = await engine.get_memory(kept_id)
        assert updated is not None
        updated_meta = safe_json_dict(updated.get("metadata"))
        assert updated_meta["importance"] == pytest.approx(0.8)
        assert updated_meta["topics"] == ["饮品", "日常"]
        assert updated_meta["dedup_merge_count"] == 2
        assert updated_meta["source_windows"] == [{"start_index": 1}]
        assert await engine.get_memory_source(kept_id) == [
            {"role": "user", "content": "old"},
            {"role": "user", "content": "new"},
        ]

        # Body-changing merge replaces the memory and makes the new sentence searchable.
        replaced_id = await engine.merge_duplicate_memory(
            kept_id,
            content="用户住在杭州。",
            importance=0.9,
            metadata={"topics": ["居住地"], "key_facts": ["用户住在杭州"]},
        )
        assert replaced_id is not None and replaced_id != kept_id
        assert await engine.get_memory(kept_id) is None
        replaced = await engine.get_memory(replaced_id)
        assert replaced is not None
        replaced_meta = safe_json_dict(replaced.get("metadata"))
        assert replaced["text"] == "用户喜欢喝茶。用户住在杭州。"
        assert replaced_meta["importance"] == pytest.approx(0.9)
        assert set(replaced_meta["topics"]) >= {"饮品", "日常", "居住地"}
        assert replaced_meta["dedup_merge_count"] == 3
    finally:
        await engine.close()
        await faiss_db.close()


@pytest.mark.asyncio
async def test_merge_duplicate_memory_marks_rebuild_when_embedding_fails(
    tmp_path,
) -> None:
    provider = _CountingEmbeddingProvider(fail_on="用户住在杭州。")
    engine, faiss_db = await _make_real_engine(
        tmp_path, provider, config={"memory_dedup": {"merge_sources": False}}
    )
    try:
        doc_id = await engine.add_memory(
            "用户喜欢喝茶。", session_id="scope", persona_id="persona", importance=0.4
        )
        merged = await engine.merge_duplicate_memory(
            doc_id, content="用户住在杭州。", importance=0.9
        )
        assert merged is None
        cursor = await engine.db_connection.execute(
            "SELECT value FROM migration_status WHERE key = 'needs_index_rebuild'"
        )
        row = await cursor.fetchone()
        assert row is not None and row[0] == "true"
    finally:
        await engine.close()
        await faiss_db.close()


@pytest.mark.asyncio
async def test_reflection_merges_near_duplicate_and_reuses_embedding(tmp_path) -> None:
    """End-to-end reflection dedup: merges near duplicates and embeds new text only once."""
    provider = _CountingEmbeddingProvider(
        {
            "用户每周五打羽毛球。": _unit_vec(0.0),
            "用户每周五打羽毛球，使用尤尼克斯球拍。": _unit_vec(math.acos(0.96)),
            "用户计划下周去杭州出差。": _unit_vec(math.acos(0.2)),
        }
    )
    summaries = [
        json.dumps(
            {
                "summary": "用户每周五打羽毛球。",
                "key_facts": ["周五打羽毛球"],
                "topics": ["运动"],
                "participants": ["Tester"],
                "importance": 0.6,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "summary": "用户每周五打羽毛球，使用尤尼克斯球拍。",
                "key_facts": ["使用尤尼克斯球拍"],
                "topics": ["运动", "装备"],
                "participants": ["Tester"],
                "importance": 0.85,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "summary": "用户计划下周去杭州出差。",
                "key_facts": ["下周杭州出差"],
                "topics": ["出差"],
                "participants": ["Tester"],
                "importance": 0.7,
            },
            ensure_ascii=False,
        ),
    ]
    class _ScriptedLLM:
        def __init__(self, payloads: list[str]) -> None:
            self._payloads = list(payloads)

        async def text_chat(self, *args, **kwargs) -> LLMResponse:
            del args, kwargs
            return LLMResponse(role="assistant", completion_text=self._payloads.pop(0))

    llm = _ScriptedLLM(summaries)
    raw_cfg = {
        "reflection_engine": {
            "summary_trigger_rounds": 1,
            "min_messages_for_summary": 2,
            "filter_trivial_messages": False,
            "min_message_length": 1,
        },
        "memory_dedup": {
            "enabled": True,
            "similarity_threshold": 0.92,
            "max_candidates": 5,
        },
        "filtering_settings": {
            "memory_scope_mode": "session",
            "use_persona_filtering": False,
        },
    }
    engine, db = await _make_real_engine(tmp_path / "engine", provider)
    store = ConversationStore(str(tmp_path / "conversations.db"))
    await store.initialize()
    manager = ConversationManager(
        store=store, max_cache_size=10, context_window_size=50, session_ttl=3600
    )
    host = HostContext()
    handler = EventHandler(
        context=host,
        config_manager=ConfigManager(raw_cfg),
        memory_engine=engine,
        memory_processor=MemoryProcessor(config=raw_cfg, llm_provider=llm, context=host),
        conversation_manager=manager,
    )
    try:
        session_id = "test:FriendMessage:u1"
        await _run_reflection_round(handler, session_id, "我每周五打羽毛球", "太棒了")
        page1 = await engine.list_memories_page(page=1, page_size=20, status="active")
        assert page1["total"] == 1

        # Second near-duplicate round merges into the existing record instead of duplicating.
        await _run_reflection_round(
            handler, session_id, "我用尤尼克斯球拍打羽毛球", "好拍子"
        )
        page2 = await engine.list_memories_page(page=1, page_size=20, status="active")
        assert page2["total"] == 1
        assert "尤尼克斯球拍" in page2["items"][0]["text"]
        assert safe_json_dict(page2["items"][0]["metadata"])["dedup_merge_count"] == 1

        # Third distinct round: recall uses 1 embedding call, reflection dedup+insert reuses 1 call.
        provider.calls = 0
        provider.texts.clear()
        await _run_reflection_round(
            handler, session_id, "下周要去杭州出差一周", "祝顺利"
        )
        page3 = await engine.list_memories_page(page=1, page_size=20, status="active")
        assert page3["total"] == 2
        # 1 call for recall query + 1 call shared between dedup lookup and insert.
        assert provider.calls == 2
        assert sum(1 for text in provider.texts if "用户计划下周去杭州出差。" in text) == 1
    finally:
        await close_handler(handler, manager, store, engine, db)


@pytest.mark.asyncio
async def test_precomputed_embedding_insert_is_searchable(tmp_path) -> None:
    provider = _CountingEmbeddingProvider()
    engine, faiss_db = await _make_real_engine(tmp_path, provider)
    try:
        fallback_id = await engine.add_memory(
            "fallback 路径记忆", session_id="scope", persona_id="persona"
        )
        embedding = await provider.get_embedding("预计算路径记忆")
        calls_before = provider.calls

        precomputed_id = await engine.add_memory(
            "预计算路径记忆",
            session_id="scope",
            persona_id="persona",
            embedding=embedding,
        )

        assert provider.calls == calls_before
        assert precomputed_id != fallback_id
        stored = await engine.get_memory(precomputed_id)
        assert stored is not None
        assert stored["text"] == "预计算路径记忆"

        duplicate = await engine.find_similar_memory(
            "预计算路径记忆",
            session_id="scope",
            persona_id="persona",
            threshold=0.99,
        )
        assert duplicate is not None
        assert duplicate["id"] == precomputed_id
    finally:
        await engine.close()
        await faiss_db.close()


@pytest.mark.asyncio
async def test_opposite_preference_is_not_a_duplicate_even_at_identical_similarity(tmp_path):
    old, new = "饮品。 | 用户喜欢喝茶", "近况。 | 用户现在不喜欢喝茶了"
    provider = _CountingEmbeddingProvider({old: _unit_vec(0), new: _unit_vec(0)})
    engine, db = await _make_real_engine(tmp_path, provider)
    try:
        await engine.add_memory(old, session_id="s")
        assert await engine.find_similar_memory(new, session_id="s") is None
    finally:
        await engine.close()
        await db.close()


@pytest.mark.asyncio
async def test_superseded_record_cannot_win_dedup_or_recent_filler(tmp_path):
    provider = _CountingEmbeddingProvider({"周五": _unit_vec(0), "周六": _unit_vec(1.4)})
    engine, db = await _make_real_engine(tmp_path, provider)
    try:
        old = await engine.add_memory("周五", session_id="s")
        await engine.add_memory("周六", session_id="s", metadata={"superseded_memory_ids": [old]})
        assert await engine.find_similar_memory("周五", session_id="s") is None
        recent = await engine._get_recent_memory_results(5, "s", None)
        assert old not in [m.doc_id for m in recent]
    finally:
        await engine.close()
        await db.close()


@pytest.mark.asyncio
async def test_correction_cannot_hide_another_scope_or_persona(tmp_path):
    engine, db = await _make_real_engine(tmp_path, _CountingEmbeddingProvider({}))
    try:
        other = await engine.add_memory("周五", "other", "p")
        persona = await engine.add_memory("周五", "s", "other")
        await engine.add_memory("周六", "s", "p", metadata={"superseded_memory_ids": [other, persona]})
        for target in (other, persona):
            assert "superseded_by" not in safe_json_dict((await engine.get_memory(target))["metadata"])
    finally:
        await engine.close()
        await db.close()


@pytest.mark.asyncio
async def test_explicit_summary_correction_survives_near_duplicate_matching(tmp_path):
    from tests.real_engine_support import make_handler_bundle

    old, new = "用户约定周五下午在书店见面。", "用户改为周六下午在书店见面。"
    provider = _CountingEmbeddingProvider({old: _unit_vec(0), new: _unit_vec(0)})
    engine, db = await _make_real_engine(tmp_path / "engine", provider)

    class Summaries:
        async def text_chat(self, *args, **kwargs):
            data = {"summary": new, "topics": ["约定"], "importance": 0.8,
                    "key_facts": ["周六下午见面"], "superseded_memory_ids": [old_id]}
            return LLMResponse(role="assistant", completion_text=json.dumps(data, ensure_ascii=False))

    sid = "test:FriendMessage:u1"
    old_id = await engine.add_memory(old, sid, None, metadata={"adapter_id": "test-inst"})
    handler, manager, store = await make_handler_bundle(
        tmp_path, memory_engine=engine, host=HostContext(persona_id=None), llm_provider=Summaries()
    )
    try:
        await _run_reflection_round(handler, sid, "见面改到周六下午", "好，周六见")
        previous = await engine.get_memory(old_id)
        replacement_id = safe_json_dict(previous["metadata"])["superseded_by"]
        replacement = await engine.get_memory(replacement_id)
        assert previous["text"] == old
        assert new in replacement["text"]
        assert old not in replacement["text"]
        assert safe_json_dict(replacement["metadata"])["superseded_memory_ids"] == [old_id]
    finally:
        await close_handler(handler, manager, store, engine, db)

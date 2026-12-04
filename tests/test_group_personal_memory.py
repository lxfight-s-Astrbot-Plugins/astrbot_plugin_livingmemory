"""End-to-end checks for speaker evidence, audience rules, and the call budget."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
import pytest_asyncio
from astrbot.api.message_components import Plain
from astrbot.api.platform import MessageType
from astrbot.api.provider import LLMResponse
from astrbot_plugin_livingmemory.core.event_handler_modules import memory_reflection
from astrbot_plugin_livingmemory.core.group_personal import (
    GROUP_PERSONAL_SCOPE,
    GROUP_PERSONAL_SOURCE,
)
from astrbot_plugin_livingmemory.core.memory_scope import (
    adapter_access,
    resolve_event_memory_access,
)
from astrbot_plugin_livingmemory.storage.conversation_store import ConversationStore

from tests.real_engine_support import close_handler, make_handler

_ALICE = ("I prefer ginger tea after a walk.", "I usually read on Sunday afternoons.")
_BOB = ("I love making tomato soup.", "I usually cycle to the market.")
_TEST_STATEMENTS = _ALICE + _BOB


class _Event:
    def __init__(self, sender, group, *, text="", message_id=None, adapter="onebot-1"):
        self.sender = sender
        self.group = group
        self.adapter = adapter
        self.message_str = text
        kind = "GroupMessage" if group else "FriendMessage"
        self.unified_msg_origin = f"{adapter}:{kind}:{group or sender}"
        self.message_obj = SimpleNamespace(message_id=message_id, timestamp=time.time())

    def get_sender_id(self):
        return self.sender

    def get_sender_name(self):
        return "Same nickname"

    def get_self_id(self):
        return "test-bot"

    def get_group_id(self):
        return self.group or ""

    def get_platform_id(self):
        return self.adapter

    def get_platform_name(self):
        return "onebot"

    def get_message_type(self):
        return MessageType.GROUP_MESSAGE if self.group else MessageType.FRIEND_MESSAGE

    def get_messages(self):
        return [Plain(self.message_str)]


class _Provider:
    def __init__(self):
        self.calls = 0
        self.fail = False
        self.gate = asyncio.Event()
        self.gate.set()
        self.started = asyncio.Event()
        self.active = 0
        self.max_active = 0

    async def text_chat(self, *, prompt, system_prompt):
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.started.set()
        try:
            await self.gate.wait()
            return self._summarize(prompt)
        finally:
            self.active -= 1

    def _summarize(self, prompt):
        if self.fail:
            raise RuntimeError("timeout")
        # Include an invented fact to exercise source evidence validation.
        facts = ["I prefer an invented habit."] + [
            statement for statement in _TEST_STATEMENTS if statement in prompt
        ]
        payload = {
            "summary": "An invented preference should never be written.",
            "key_facts": facts,
            "topics": ["hallucinated topic"],
            "sentiment": "neutral",
            "importance": 0.85,
        }
        return LLMResponse(role="assistant", completion_text=json.dumps(payload))


@pytest_asyncio.fixture
async def personal_bundle(tmp_path):
    provider = _Provider()
    bundle = await make_handler(
        tmp_path,
        config={
            "channel_memory": {
                "enabled": True,
                "personal_capture_enabled": True,
                "personal_min_messages": 2,
            },
            "filtering_settings": {"memory_scope_mode": "user"},
            "profile_settings": {"enabled": False},
        },
        llm_provider=provider,
    )
    try:
        yield bundle, provider
    finally:
        provider.gate.set()
        await close_handler(*bundle)


async def _capture(handler, sender, texts, *, group="room-1"):
    for index, statement in enumerate(texts):
        await handler.handle_all_group_messages(
            _Event(sender, group, text=statement, message_id=index + 1)
        )


async def _settle(handler):
    if handler._storage_tasks:
        await asyncio.wait_for(asyncio.gather(*handler._storage_tasks), timeout=4)


async def _visible(handler, engine, event):
    with adapter_access(handler.config_manager, event):
        access = await resolve_event_memory_access(
            handler.config_manager, handler.context, event
        )
        matches = await engine.search_memories(
            "personal preferences tea soup weekend",
            k=10,
            session_id=access.scope,
            persona_id=access.recall_persona_id,
            extra_scopes=access.extra_read_scopes,
        )
        return [
            match
            for match in matches
            if match.metadata.get("scope_kind") == "group_personal"
        ]


@pytest.mark.asyncio
async def test_personal_group_memory_is_disabled_by_default(personal_bundle):
    (handler, _, store, _, _), provider = personal_bundle
    handler.config_manager.get_section("channel_memory").pop("personal_capture_enabled")
    await _capture(handler, "alice", _ALICE)
    assert await store.get_message_count("onebot-1:GroupMessage:room-1") == 2
    assert await store.count_group_personal_sources(GROUP_PERSONAL_SOURCE + "*") == 0
    assert provider.calls == 0


@pytest.mark.asyncio
async def test_same_group_speakers_and_audience_policy(personal_bundle):
    (handler, _, store, engine, _), provider = personal_bundle
    for i in range(2):
        # Identical transport IDs and display names must not merge two speakers.
        await handler.handle_all_group_messages(
            _Event("alice", "room-1", text=_ALICE[i], message_id=i + 1)
        )
        await handler.handle_all_group_messages(
            _Event("bob", "room-1", text=_BOB[i], message_id=i + 1)
        )
    await _settle(handler)
    assert provider.calls == 2
    assert await store.get_message_count("onebot-1:GroupMessage:room-1") == 4
    (alice,) = await _visible(handler, engine, _Event("alice", "room-1"))
    (bob,) = await _visible(handler, engine, _Event("bob", "room-1"))
    assert alice.doc_id != bob.doc_id
    assert alice.metadata["key_facts"] == list(_ALICE)
    assert bob.metadata["key_facts"] == list(_BOB)
    assert "invented" not in alice.content
    assert not alice.metadata["topics"]
    assert alice.metadata["session_id"].startswith(GROUP_PERSONAL_SCOPE)
    assert await _visible(handler, engine, _Event("alice", "room-2")) == []
    (private,) = await _visible(handler, engine, _Event("alice", None))
    assert private.doc_id == alice.doc_id
    assert (
        await _visible(handler, engine, _Event("alice", None, adapter="onebot-2")) == []
    )

    handler.config_manager.get_section("channel_memory")["personal_audience"] = (
        "user_scope"
    )
    (cross_group,) = await _visible(handler, engine, _Event("alice", "room-2"))
    assert cross_group.doc_id == alice.doc_id
    with adapter_access(handler.config_manager, _Event("bob", "room-2")):
        assert await engine.get_memory(alice.doc_id) is None
        assert await engine.get_memory_source(alice.doc_id) == []
    assert await engine.get_memory(alice.doc_id) is None
    handler.config_manager.get_section("channel_memory")["personal_capture_enabled"] = (
        False
    )
    assert await _visible(handler, engine, _Event("alice", None)) == []


@pytest.mark.asyncio
async def test_extra_call_limit_includes_failures_and_survives_reopen(
    personal_bundle, monkeypatch
):
    (handler, manager, store, _, _), provider = personal_bundle
    hour = int(time.time()) // 3600
    monkeypatch.setattr(
        memory_reflection, "time", SimpleNamespace(time=lambda: hour * 3600)
    )
    handler.config_manager.get_section("channel_memory")["personal_calls_per_hour"] = 1
    provider.fail = True
    await _capture(handler, "alice", _ALICE)
    await _settle(handler)
    await _capture(handler, "bob", _BOB)
    await _settle(handler)
    assert provider.calls == 1
    assert (
        await manager.store.count_group_personal_sources(GROUP_PERSONAL_SOURCE + "*")
        == 2
    )

    reopened = ConversationStore(store.db_path)
    await reopened.initialize()
    try:
        assert not await reopened.reserve_group_personal_call(hour, 1)
    finally:
        await reopened.close()


@pytest.mark.asyncio
async def test_overlapping_group_sources_have_one_running_personal_summary(
    personal_bundle,
):
    (handler, _, store, _, _), provider = personal_bundle
    provider.gate.clear()
    await _capture(handler, "speaker-0", _ALICE)
    await asyncio.wait_for(provider.started.wait(), timeout=3)
    for index in range(1, 6):
        await _capture(handler, f"speaker-{index}", _ALICE)
    assert len(handler._storage_tasks) == 4
    assert provider.calls == 1
    assert await store.count_group_personal_sources(GROUP_PERSONAL_SOURCE + "*") == 6

    provider.gate.set()
    await _settle(handler)
    assert provider.calls == 4
    assert provider.max_active == 1

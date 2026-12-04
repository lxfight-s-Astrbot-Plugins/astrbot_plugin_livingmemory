"""Idle summary tests using real conversation and memory stores."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from astrbot.api.platform import MessageType
from astrbot_plugin_livingmemory.core.event_handler_modules import idle_summary

from tests.real_engine_support import (
    HostContext,
    SummaryProvider,
    close_handler,
    make_handler,
)


class _Event:
    sender_id = "alice"
    sender_name = "Alice"

    def __init__(self, timestamp: float, *, group: bool = False):
        self.group_id = "room" if group else ""
        self.unified_msg_origin = (
            "onebot-instance:GroupMessage:room"
            if group
            else "onebot-instance:FriendMessage:alice"
        )
        self.message_obj = SimpleNamespace(timestamp=timestamp)

    def get_message_type(self):
        return (
            MessageType.GROUP_MESSAGE if self.group_id else MessageType.FRIEND_MESSAGE
        )

    def get_group_id(self):
        return self.group_id

    def get_platform_id(self):
        return "onebot-instance"

    def get_platform_name(self):
        return "onebot"

    def get_self_id(self):
        return "assistant"


class _Provider(SummaryProvider):
    def __init__(self):
        super().__init__(gate=asyncio.Event())
        self.started = asyncio.Event()
        self.gate.set()

    async def text_chat(self, *args, **kwargs):
        self.started.set()
        return await super().text_chat(*args, **kwargs)


@pytest_asyncio.fixture
async def idle_bundle(tmp_path, monkeypatch):
    clock = [time.time() - 3600]
    monkeypatch.setattr(idle_summary, "time", lambda: clock[0])
    provider = _Provider()
    host = HostContext(persona_id="persona-1")
    host.persona_manager.get_persona = AsyncMock(return_value=None)
    bundle = await make_handler(
        tmp_path,
        config={
            "reflection_engine": {
                "summary_trigger_rounds": 10,
                "idle_summary_minutes": 1,
                "background_idle_summary_enabled": True,
            },
            "filtering_settings": {"memory_scope_mode": "user"},
            "channel_memory": {"enabled": True},
            "profile_settings": {"enabled": False},
        },
        llm_provider=provider,
        host=host,
    )
    try:
        yield *bundle[:4], clock, provider
    finally:
        provider.gate.set()
        await close_handler(*bundle)


async def _complete_turn(handler, manager, event):
    await manager.add_message_from_event(
        event, "user", "I'd like to plan a weekend run."
    )
    await handler.handle_memory_reflection(
        event,
        SimpleNamespace(
            role="assistant",
            completion_text="We can plan a short run and choose a route.",
            is_chunk=False,
            tools_call_name=None,
            tools_call_extra_content=None,
        ),
    )


async def _wait_for_summary(handler):
    assert handler._storage_tasks
    await asyncio.wait_for(asyncio.gather(*handler._storage_tasks), timeout=3)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("group", "scope"),
    [
        (False, "livingmemory:user:onebot:alice"),
        (True, "livingmemory:channel:onebot:room"),
    ],
)
async def test_completed_turn_is_summarized_at_idle_threshold(
    idle_bundle, group, scope
):
    handler, manager, _, engine, clock, provider = idle_bundle
    event = _Event(clock[0], group=group)
    await _complete_turn(handler, manager, event)
    assert provider.calls == 0
    assert not handler._storage_tasks

    clock[0] += 59
    await handler._idle_summary.poll()
    assert not handler._storage_tasks

    clock[0] += 1
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)

    session_id = event.unified_msg_origin
    assert await manager.store.get_message_count(session_id) == 2
    assert await manager.get_session_metadata(session_id, "last_summarized_index") == 2
    assert provider.calls == 1
    (memory,) = (await engine.list_memories_page(page_size=10))["items"]
    metadata = json.loads(memory["metadata"])
    assert metadata["session_id"] == scope
    assert metadata["adapter_id"] == "onebot-instance"
    assert metadata["persona_id"] == "persona-1"


@pytest.mark.asyncio
async def test_idle_session_with_no_pending_messages_is_skipped(idle_bundle):
    handler, manager, _, engine, clock, provider = idle_bundle
    event = _Event(clock[0])
    await _complete_turn(handler, manager, event)
    await manager.update_session_metadata(
        event.unified_msg_origin, "last_summarized_index", 2
    )

    clock[0] += 60
    await handler._idle_summary.poll()
    assert not handler._storage_tasks
    assert provider.calls == 0
    assert (await engine.list_memories_page(page_size=10))["items"] == []


@pytest.mark.asyncio
async def test_disabled_idle_summary_does_not_scan_sessions(idle_bundle, monkeypatch):
    handler, manager, store, _, clock, provider = idle_bundle
    await _complete_turn(handler, manager, _Event(clock[0]))
    config = handler.config_manager.get_section("reflection_engine")
    config["background_idle_summary_enabled"] = False
    scan = AsyncMock(wraps=store.get_idle_summary_scan_page)
    monkeypatch.setattr(store, "get_idle_summary_scan_page", scan)

    clock[0] += 60
    await handler._idle_summary.poll()
    scan.assert_not_awaited()
    assert not handler._storage_tasks
    assert provider.calls == 0


@pytest.mark.asyncio
async def test_repeated_polls_do_not_duplicate_in_flight_or_committed_summary(
    idle_bundle,
):
    handler, manager, _, engine, clock, provider = idle_bundle
    event = _Event(clock[0])
    await _complete_turn(handler, manager, event)

    provider.gate.clear()
    clock[0] += 60
    await handler._idle_summary.poll()
    await asyncio.wait_for(provider.started.wait(), timeout=3)
    await handler._idle_summary.poll()
    assert len(handler._storage_tasks) == 1
    assert provider.calls == 1
    last_message = await manager.store.get_last_message(event.unified_msg_origin)
    assert last_message is not None
    assert (
        await handler._memory_reflection.schedule_idle_reflection(
            event.unified_msg_origin, last_message.id
        )
        is None
    )

    provider.gate.set()
    await _wait_for_summary(handler)
    await handler._idle_summary.poll()
    assert not handler._storage_tasks
    assert provider.calls == 1
    assert len((await engine.list_memories_page(page_size=10))["items"]) == 1


@pytest.mark.asyncio
async def test_scanner_resumes_at_next_bounded_page(idle_bundle, monkeypatch):
    handler, manager, store, _, clock, provider = idle_bundle
    for index in range(4):
        await store.create_session(f"empty-{index}", "onebot")
    await _complete_turn(handler, manager, _Event(clock[0]))
    read_page = AsyncMock(wraps=store.get_idle_summary_scan_page)
    monkeypatch.setattr(store, "get_idle_summary_scan_page", read_page)
    monkeypatch.setattr(idle_summary, "_SESSIONS_PER_POLL", 2)

    clock[0] += 60
    for _ in range(2):
        await handler._idle_summary.poll()
        assert not handler._storage_tasks
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)
    assert [call.kwargs for call in read_page.await_args_list] == [
        {"after_id": 0, "limit": 2},
        {"after_id": 2, "limit": 2},
        {"after_id": 4, "limit": 2},
    ]
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_idle_summary_rechecks_access_to_saved_group(idle_bundle):
    handler, manager, _, _, clock, provider = idle_bundle
    event = _Event(clock[0], group=True)
    await _complete_turn(handler, manager, event)
    handler.config_manager.get_section("filtering_settings")["group_blacklist"] = "room"

    clock[0] += 60
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)
    assert provider.calls == 0
    assert not await manager.get_session_metadata(
        event.unified_msg_origin, "last_summarized_index"
    )


@pytest.mark.asyncio
async def test_new_message_during_idle_planning_defers_summary(
    idle_bundle, monkeypatch
):
    handler, manager, _, _, clock, provider = idle_bundle
    event = _Event(clock[0])
    await _complete_turn(handler, manager, event)
    planning = asyncio.Event()
    resume = asyncio.Event()

    async def resolve_persona(umo):
        planning.set()
        await resume.wait()
        return {"name": "persona-1"}

    monkeypatch.setattr(
        handler.context.persona_manager, "get_default_persona_v3", resolve_persona
    )
    clock[0] += 60
    try:
        await handler._idle_summary.poll()
        await asyncio.wait_for(planning.wait(), timeout=3)
        await manager.add_message_from_event(
            _Event(clock[0]), "user", "There is one more thing."
        )
    finally:
        resume.set()
    await _wait_for_summary(handler)
    assert provider.calls == 0
    assert not await manager.get_session_metadata(
        event.unified_msg_origin, "last_summarized_index"
    )


@pytest.mark.asyncio
async def test_background_loop_starts_once_and_shuts_down(idle_bundle):
    handler, manager, _, engine, clock, provider = idle_bundle
    await _complete_turn(handler, manager, _Event(clock[0]))

    clock[0] += 60
    handler.start_idle_summary()
    monitor_task = handler._idle_summary_task
    assert monitor_task is not None
    handler.start_idle_summary()
    assert handler._idle_summary_task is monitor_task
    await asyncio.wait_for(provider.started.wait(), timeout=3)
    await handler.shutdown()

    assert monitor_task.done()
    assert not handler._storage_tasks
    assert provider.calls == 1
    assert len((await engine.list_memories_page(page_size=10))["items"]) == 1

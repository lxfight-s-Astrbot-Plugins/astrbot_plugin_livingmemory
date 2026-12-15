"""Idle summary tests using real conversation and memory stores."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from astrbot.api.message_components import Plain
from astrbot.api.platform import MessageType
from astrbot_plugin_livingmemory.core.event_handler_modules import idle_summary
from astrbot_plugin_livingmemory.storage import conversation_store_maintenance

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

    def get_sender_id(self):
        return self.sender_id

    def get_sender_name(self):
        return self.sender_name

    def get_messages(self):
        return [Plain("Does that route pass the park?")]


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
    monkeypatch.setattr(conversation_store_maintenance, "time", lambda: clock[0])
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
async def test_idle_summary_uses_saved_sessions_timezone(idle_bundle, monkeypatch):
    handler, manager, _, engine, clock, _ = idle_bundle
    event = _Event(clock[0])
    await _complete_turn(handler, manager, event)
    monkeypatch.setattr(
        handler.context,
        "get_config",
        lambda umo=None: (
            {"timezone": "Asia/Kathmandu"}
            if umo == event.unified_msg_origin
            else {"timezone": "UTC"}
        ),
    )

    clock[0] += 60
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)

    (memory,) = (await engine.list_memories_page(page_size=10))["items"]
    metadata = json.loads(memory["metadata"])
    assert metadata["source_time_start"].endswith("+05:45")
    assert metadata["source_time_end"].endswith("+05:45")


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
    await handler.sync_idle_summary()
    assert handler._idle_summary_task is None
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
async def test_idle_retry_cooldown_is_per_session(idle_bundle):
    handler, manager, _, _, clock, provider = idle_bundle
    event = _Event(clock[0])
    session_id = event.unified_msg_origin
    await _complete_turn(handler, manager, event)
    await _complete_turn(handler, manager, _Event(clock[0], group=True))

    clock[0] += 60
    provider.error = RuntimeError("summary provider is unavailable")
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)
    failed_at = clock[0]
    pending = await manager.get_session_metadata(session_id, "pending_summary")
    assert pending == {
        "start_index": 0,
        "end_index": 2,
        "retry_count": 1,
        "failed_at": failed_at,
    }
    calls_after_failure = provider.calls
    provider.error = None

    clock[0] += 30
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)
    assert provider.calls == calls_after_failure + 1

    # A failure recorded after the scan must also stop an already queued job.
    last_message = await manager.store.get_last_message(session_id)
    task = await handler._memory_reflection.schedule_idle_reflection(
        session_id, last_message.id
    )
    assert task is not None
    await task
    assert provider.calls == calls_after_failure + 1

    # A fresh monitor must honor the stored cooldown as well.
    monitor = idle_summary.IdleSummaryMonitor(handler._memory_reflection)
    for elapsed in (60, 90, 120, 299):
        clock[0] = failed_at + elapsed
        await monitor.poll()
        assert not handler._storage_tasks
    assert provider.calls == calls_after_failure + 1
    assert await manager.get_session_metadata(session_id, "pending_summary") == pending
    assert (
        await manager.get_session_metadata(session_id, "last_summarized_index", 0) == 0
    )

    clock[0] = failed_at + 300
    await monitor.poll()
    await _wait_for_summary(handler)
    assert provider.calls == calls_after_failure + 2
    assert await manager.get_session_metadata(session_id, "pending_summary") is None
    assert await manager.get_session_metadata(session_id, "last_summarized_index") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("busy_before_scan", [True, False])
async def test_busy_reflection_resumes_at_unprocessed_session(
    idle_bundle, monkeypatch, busy_before_scan
):
    handler, manager, store, _, clock, provider = idle_bundle
    first = await store.create_session("empty-first", "onebot")
    await _complete_turn(handler, manager, _Event(clock[0]))
    semaphore = asyncio.Semaphore(1)
    monkeypatch.setattr(handler._memory_reflection, "_reflection_semaphore", semaphore)
    monkeypatch.setattr(idle_summary, "_SESSIONS_PER_POLL", 1)
    read_page = AsyncMock(wraps=store.get_idle_summary_scan_page)
    monkeypatch.setattr(store, "get_idle_summary_scan_page", read_page)
    clock[0] += 60
    await handler._idle_summary.poll()
    assert handler._idle_summary._after_session_id == first.id
    read_page.reset_mock()

    async def scan_while_reflection_starts(**kwargs):
        rows = await read_page(**kwargs)
        await semaphore.acquire()
        return rows

    if busy_before_scan:
        await semaphore.acquire()
    else:
        monkeypatch.setattr(
            store, "get_idle_summary_scan_page", scan_while_reflection_starts
        )
    try:
        await handler._idle_summary.poll()
        assert handler._idle_summary._after_session_id == first.id
        assert not handler._storage_tasks
        if busy_before_scan:
            read_page.assert_not_awaited()
        else:
            read_page.assert_awaited_once()
    finally:
        semaphore.release()
        monkeypatch.setattr(store, "get_idle_summary_scan_page", read_page)

    await handler._idle_summary.poll()
    await _wait_for_summary(handler)
    assert provider.calls == 1


@pytest.mark.asyncio
async def test_full_group_capture_waits_for_a_completed_reply(idle_bundle):
    handler, manager, store, _, clock, provider = idle_bundle
    event = _Event(clock[0], group=True)
    await _complete_turn(handler, manager, event)
    clock[0] += 1
    await handler.handle_all_group_messages(_Event(clock[0], group=True))
    last_message = await store.get_last_message(event.unified_msg_origin)
    assert last_message.role == "user"

    clock[0] += 60
    await handler._idle_summary.poll()
    assert not handler._storage_tasks
    assert provider.calls == 0

    await _complete_turn(handler, manager, _Event(clock[0], group=True))
    clock[0] += 60
    await handler._idle_summary.poll()
    await _wait_for_summary(handler)
    assert provider.calls == 1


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
    assert [call.kwargs["after_id"] for call in read_page.await_args_list] == [0, 2, 4]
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
    await handler.sync_idle_summary()
    monitor_task = handler._idle_summary_task
    assert monitor_task is not None
    await handler.sync_idle_summary()
    assert handler._idle_summary_task is monitor_task
    await asyncio.wait_for(provider.started.wait(), timeout=3)
    await handler.shutdown()

    assert monitor_task.done()
    assert not handler._storage_tasks
    assert provider.calls == 1
    assert len((await engine.list_memories_page(page_size=10))["items"]) == 1


@pytest.mark.asyncio
async def test_disable_and_reenable_idle_waits_for_exit(idle_bundle):
    handler, *_ = idle_bundle
    config = handler.config_manager.get_section("reflection_engine")
    try:
        await handler.sync_idle_summary()
        old_task = handler._idle_summary_task
        config["background_idle_summary_enabled"] = False
        await handler.sync_idle_summary()
        assert old_task.done()
        config["background_idle_summary_enabled"] = True
        await handler.sync_idle_summary()
        assert handler._idle_summary_task is not old_task
        assert not handler._idle_summary_task.done()
    finally:
        await handler.shutdown()

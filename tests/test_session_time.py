"""The same UTC messages can span different calendar days in different sessions."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_livingmemory.core.event_handler import EventHandler
from astrbot_plugin_livingmemory.core.event_handler_modules.memory_reflection import (
    MemoryReflection,
)
from astrbot_plugin_livingmemory.core.models.conversation_models import Message
from astrbot_plugin_livingmemory.core.processors import atom_classifier
from astrbot_plugin_livingmemory.core.processors.memory_processor_parse import (
    apply_source_time_tags,
    format_sender_info,
)
from astrbot_plugin_livingmemory.core.utils.formatting import (
    format_memories_for_injection,
)
from astrbot_plugin_livingmemory.main import LivingMemoryPlugin

STAMP = datetime(2026, 1, 1, 16, 30, tzinfo=timezone.utc).timestamp()


def _message(ts=STAMP):
    return Message(
        1, "session", "user", "hello", "alice", group_id="room", timestamp=ts
    )


def _plugin():
    return SimpleNamespace(
        context=SimpleNamespace(get_config=lambda umo: {"timezone": umo}),
        config_manager={},
        _ensure_plugin_ready=AsyncMock(return_value=(True, "")),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("zone", "expected", "boundary"),
    [
        ("Asia/Shanghai", "2026-01-02T00:30:00+08:00", (2, "day")),
        ("UTC", "2026-01-01T16:30:00+00:00", None),
    ],
)
async def test_summarize_observes_session_midnight(
    zone, expected, boundary, monkeypatch
):
    plugin = _plugin()
    event = SimpleNamespace(unified_msg_origin=zone)
    messages = [_message(STAMP - delta) for delta in (3600, 2400, 0)]
    monkeypatch.setattr(atom_classifier, "time", SimpleNamespace(time=lambda: STAMP))

    async def summarize(event):
        yield "starting"
        metadata = {}
        apply_source_time_tags("", metadata, messages, True)
        assert metadata["source_time_end"] == expected
        assert metadata["time_tags"] == sorted({"2026-01-01", expected[:10]})
        assert (
            MemoryReflection._find_window_split_boundary(
                messages, split_by_day=True, gap_minutes=0
            )
            == boundary
        )
        date = datetime.fromisoformat(expected)
        assert date.strftime("%Y-%m-%d %H:%M:%S") in format_sender_info(messages[-1])
        assert (
            atom_classifier._parse_event_time("1月2日")
            == datetime(2026, 1, 2, tzinfo=date.tzinfo).timestamp()
        )
        atom_type, _, _ = atom_classifier._classify_single("2026-01-01 开会")
        assert atom_type == (
            atom_classifier.AtomType.EPISODIC
            if boundary
            else atom_classifier.AtomType.PLANNED
        )
        yield "done"

    plugin.command_handler = SimpleNamespace(handle_summarize=summarize)
    replies = LivingMemoryPlugin._run_command(
        plugin, event, "handle_summarize", write=True
    )
    assert await anext(replies) == "starting"
    assert datetime.fromtimestamp(STAMP).strftime(
        "%Y-%m-%d %H:%M:%S"
    ) in format_sender_info(_message())
    assert [reply async for reply in replies] == ["done"]


@pytest.mark.asyncio
async def test_concurrent_recall_and_background_reflection_do_not_leak_timezones():
    plugin = _plugin()
    host = datetime.fromtimestamp(STAMP).strftime("%Y-%m-%d %H:%M:%S")
    background = []

    async def recall(event, req):
        await asyncio.sleep(0)
        req.append(
            format_memories_for_injection([{"content": "hello", "timestamp": STAMP}])
        )

    async def reflect(event, resp):
        async def run():
            await asyncio.sleep(0)
            return _message().format_for_llm()["content"]

        background.append(asyncio.create_task(run()))

    plugin._memory_recall = SimpleNamespace(handle_memory_recall=recall)
    plugin._memory_reflection = SimpleNamespace(handle_memory_reflection=reflect)

    async def run(zone, expected):
        req = []
        event = SimpleNamespace(unified_msg_origin=zone)
        await EventHandler.handle_memory_recall(plugin, event, req)
        assert expected in req[0]
        await EventHandler.handle_memory_reflection(plugin, event, None)
        assert host in format_sender_info(_message())

    await asyncio.gather(
        run("Asia/Shanghai", "2026-01-02 00:30"), run("UTC", "2026-01-01 16:30")
    )
    results = await asyncio.gather(*background)
    assert any("2026-01-02 00:30:00" in value for value in results)
    assert any("2026-01-01 16:30:00" in value for value in results)


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", [None, "", "Not/AZone", 123])
async def test_missing_or_invalid_zone_keeps_system_time(zone):
    plugin = _plugin()
    event = SimpleNamespace(unified_msg_origin=zone)
    expected = datetime.fromtimestamp(STAMP).astimezone().isoformat()

    async def recall(event, req):
        metadata = {}
        apply_source_time_tags("", metadata, [_message()], True)
        assert metadata["source_time_start"] == expected

    plugin._memory_recall = SimpleNamespace(handle_memory_recall=recall)
    await EventHandler.handle_memory_recall(plugin, event, None)

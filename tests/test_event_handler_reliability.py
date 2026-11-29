"""Black-box reliability tests for EventHandler backed by real storage."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from astrbot.api.platform import MessageType
from astrbot.core.message.components import Plain
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.event_handler import EventHandler

from tests.real_engine_support import SummaryProvider, close_handler, make_handler

SESSION_ID = "test:FriendMessage:user-1"


class _Event:
    def __init__(
        self,
        *,
        text: str = "hello",
        group: bool = False,
        parts: list | None = None,
    ) -> None:
        self.unified_msg_origin = (
            "test:GroupMessage:g1" if group else SESSION_ID
        )
        self._text = text
        self._group = group
        self._parts = parts if parts is not None else [Plain(text)]

    def get_message_type(self):
        return MessageType.GROUP_MESSAGE if self._group else MessageType.FRIEND_MESSAGE

    def get_sender_id(self) -> str:
        return "user-1"

    def get_self_id(self) -> str:
        return "bot-1"

    def get_sender_name(self) -> str:
        return "Tester"

    def get_group_id(self) -> str:
        return "g1" if self._group else ""

    def get_message_str(self) -> str:
        return self._text

    def get_messages(self) -> list:
        return list(self._parts)

    def get_platform_name(self) -> str:
        return "test"

    def get_platform_id(self) -> str:
        return "test-inst"

    def get_extra(self, key, default=None):
        return default


def _req(prompt: str = "hello") -> SimpleNamespace:
    return SimpleNamespace(
        prompt=prompt,
        system_prompt="",
        contexts=[],
        extra_user_content_parts=[],
    )


def _resp(text: str = "assistant reply") -> SimpleNamespace:
    return SimpleNamespace(
        role="assistant",
        completion_text=text,
        tools_call_name=None,
        tools_call_extra_content=None,
    )


@pytest.mark.asyncio
async def test_handle_memory_recall_awaits_async_get_message_str_and_injects(
    tmp_path,
) -> None:
    handler, manager, store, engine, db = await make_handler(tmp_path)
    try:
        await engine.add_memory(
            "User keeps a secret recipe for green matcha cake",
            session_id=SESSION_ID,
            persona_id=None,
        )
        event = _Event(text="matcha cake")

        async def _async_message_str() -> str:
            return "where is my green matcha cake recipe"

        event.get_message_str = _async_message_str  # type: ignore[method-assign]
        req = _req("query")

        await handler.handle_memory_recall(event, req)

        injected = "\n".join(
            getattr(part, "text", "") for part in req.extra_user_content_parts
        )
        assert "green matcha cake" in injected
    finally:
        await close_handler(handler, manager, store, engine, db)


@pytest.mark.asyncio
async def test_recall_skips_unknown_message_components_when_recording_history(
    tmp_path,
) -> None:
    handler, manager, store, engine, db = await make_handler(tmp_path)
    try:
        unknown = SimpleNamespace(type="sticker")
        event = _Event(text="hello", parts=[Plain("hello world"), unknown])
        req = _req("hello world")

        await handler.handle_memory_recall(event, req)

        messages = await manager.get_context(
            SESSION_ID, max_messages=10, format_for_llm=False
        )
        assert any("hello world" in str(m.get("content", "")) for m in messages)
    finally:
        await close_handler(handler, manager, store, engine, db)


@pytest.mark.asyncio
async def test_cancelled_recall_task_propagates_cancellation(tmp_path) -> None:
    """Shutting down while a reflection task is hung cancels it within the timeout."""
    gate = asyncio.Event()
    started = asyncio.Event()

    class _GatedProvider(SummaryProvider):
        async def text_chat(self, prompt=None, **kwargs):
            started.set()
            return await super().text_chat(prompt=prompt, **kwargs)

    llm = _GatedProvider(gate=gate)
    raw_cfg = {
        "reflection_engine": {
            "summary_trigger_rounds": 1,
            "min_messages_for_summary": 2,
            "filter_trivial_messages": False,
            "min_message_length": 1,
        },
        "filtering_settings": {"memory_scope_mode": "session"},
    }
    handler, manager, store, engine, db = await make_handler(
        tmp_path, config=raw_cfg, llm_provider=llm
    )
    try:
        # Trigger a real background reflection task blocked on the LLM double.
        event = _Event(text="Remember my favorite jazz album")
        await handler.handle_memory_recall(event, _req("Remember my favorite jazz album"))
        await handler.handle_memory_reflection(event, _resp("Noted your jazz album."))
        await asyncio.wait_for(started.wait(), timeout=5.0)

        # Shutdown with a tight timeout must cancel the hung task cleanly.
        orig_timeout = EventHandler._SHUTDOWN_TIMEOUT_SECONDS
        EventHandler._SHUTDOWN_TIMEOUT_SECONDS = 0.05
        try:
            await asyncio.wait_for(handler.shutdown(), timeout=3.0)
        finally:
            EventHandler._SHUTDOWN_TIMEOUT_SECONDS = orig_timeout

        assert not handler._storage_tasks
    finally:
        gate.set()
        await close_handler(handler, manager, store, engine, db)

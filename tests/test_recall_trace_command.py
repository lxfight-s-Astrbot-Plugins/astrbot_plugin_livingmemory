"""Black-box tests for ``/lmem trace`` command output against a real MemoryEngine."""

from __future__ import annotations

import pytest
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.command_handler import CommandHandler

from tests.real_engine_support import HostContext, close_engine, make_engine


class _Event:
    def __init__(self) -> None:
        self.unified_msg_origin = "test:private:session"

    def plain_result(self, message: str) -> str:
        return message


async def _run(handler: CommandHandler, arg: str = "") -> list[str]:
    return [message async for message in handler.handle_trace(_Event(), arg)]


@pytest.mark.asyncio
async def test_trace_command_reports_disabled_state(tmp_path) -> None:
    engine, db = await make_engine(
        tmp_path, config={"trace_settings": {"enabled": False}}
    )
    try:
        handler = CommandHandler(
            context=HostContext(),
            config_manager=ConfigManager(),
            memory_engine=engine,
            conversation_manager=None,
            index_validator=None,
        )
        messages = await _run(handler)
        assert len(messages) == 1
        assert "召回追踪已关闭" in messages[0]
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_trace_command_lists_and_inspects_real_recall_traces(tmp_path) -> None:
    engine, db = await make_engine(
        tmp_path, config={"trace_settings": {"enabled": True, "max_records": 20}}
    )
    try:
        handler = CommandHandler(
            context=HostContext(),
            config_manager=ConfigManager(),
            memory_engine=engine,
            conversation_manager=None,
            index_validator=None,
        )
        assert await _run(handler) == ["暂无召回追踪记录。"]

        await engine.add_memory(
            "User prefers pour-over Ethiopian coffee in the morning",
            session_id="test:private:session",
            importance=0.8,
        )
        await engine.search_memories("Ethiopian coffee", k=5, session_id="test:private:session")
        await engine.search_memories("morning coffee", k=5, session_id="test:private:session")

        summary_messages = await _run(handler, "2")
        assert len(summary_messages) == 1
        summary = summary_messages[0]
        assert "最近召回追踪（2 条）" in summary
        assert "路由=" in summary

        latest_id = engine.trace_recorder.recent(1)[0]["id"]
        assert latest_id in summary
        detail_messages = await _run(handler, latest_id)
        assert len(detail_messages) == 1
        assert latest_id in detail_messages[0]
        assert "路由" in detail_messages[0]

        missing_messages = await _run(handler, "nonexistent-trace-id")
        assert "未找到" in missing_messages[0]
    finally:
        await close_engine(engine, db)

"""Black-box tests for the active long-term memory memorize tool on real SQLite + FAISS."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from astrbot.api.platform import MessageType
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.processors.memory_processor import MemoryProcessor
from astrbot_plugin_livingmemory.core.tools.memory_memorize_tool import (
    MemoryMemorizeTool,
)
from astrbot_plugin_livingmemory.core.utils.json_utils import safe_json_dict

from tests.real_engine_support import HostContext, close_engine, make_engine


def _run_context(message_type=MessageType.FRIEND_MESSAGE):
    event = SimpleNamespace(
        unified_msg_origin="test:private:session-1",
        get_message_type=lambda: message_type,
        get_platform_name=lambda: "test",
        get_platform_id=lambda: "test-inst",
        get_sender_id=lambda: "user-1",
        get_sender_name=lambda: "Tester",
        get_group_id=lambda: "g1" if message_type == MessageType.GROUP_MESSAGE else "",
    )
    return SimpleNamespace(context=SimpleNamespace(event=event))


@pytest.mark.asyncio
async def test_memorize_tool_persists_structured_memory_with_metadata(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        host = HostContext(persona_id="persona_a")
        tool = MemoryMemorizeTool(
            context=host,
            memory_engine=engine,
            memory_processor=MemoryProcessor(llm_provider=None, context=host),
        )

        raw = await tool.call(
            _run_context(),
            memory="用户喜欢黑咖啡",
            topics=["饮食偏好", "", "咖啡"],
            key_facts=["不加糖"],
            sentiment="neutral",
            importance=2.0,
            reason="用户明确要求记住",
        )
        result = json.loads(raw)
        assert result["memorized"] is True
        assert result["session_id"] == "test:private:session-1"
        assert result["persona_id"] == "persona_a"

        stored = await engine.get_memory(result["id"])
        assert stored is not None
        assert "用户喜欢黑咖啡" in stored["text"]
        assert "不加糖" in stored["text"]
        meta = safe_json_dict(stored["metadata"])
        assert meta["session_id"] == "test:private:session-1"
        assert meta["persona_id"] == "persona_a"
        assert meta["topics"] == ["饮食偏好", "咖啡"]
        assert meta["key_facts"] == ["不加糖"]
        assert meta["importance"] <= 1.0
        assert meta["interaction_type"] == "private_chat"
        assert meta["memory_origin"] == "agent_memorize_tool"
        assert meta["memorize_reason"] == "用户明确要求记住"
        assert meta["source_window"] == {
            "session_id": "test:private:session-1",
            "triggered_by": "agent_tool",
            "tool_name": "memorize_long_term_memory",
        }
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_memorize_tool_resolves_user_scope_group_chat_and_sentiment(
    tmp_path,
) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        host = HostContext(persona_id="persona_a")
        tool = MemoryMemorizeTool(
            context=host,
            config_manager=ConfigManager(
                {"filtering_settings": {"memory_scope_mode": "user"}}
            ),
            memory_engine=engine,
            memory_processor=MemoryProcessor(llm_provider=None, context=host),
        )

        res_user = json.loads(
            await tool.call(_run_context(), memory="remember this", sentiment="SURPRISED")
        )
        assert res_user["memorized"] is True
        doc = await engine.get_memory(res_user["id"])
        meta = safe_json_dict(doc["metadata"])
        assert meta["session_id"] == "livingmemory:user:test:user-1"
        assert meta["source_session_id"] == "test:private:session-1"
        assert meta["sentiment"] == "neutral"

        res_group = json.loads(
            await tool.call(
                _run_context(MessageType.GROUP_MESSAGE),
                memory="群里约定周五复盘",
                sentiment=1,
            )
        )
        assert res_group["memorized"] is True
        group_doc = await engine.get_memory(res_group["id"])
        group_meta = safe_json_dict(group_doc["metadata"])
        assert group_meta["interaction_type"] == "group_chat"
        assert group_meta["sentiment"] == "neutral"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_memorize_tool_validation_not_initialized_and_error_masking(
    tmp_path,
) -> None:
    engine, db = await make_engine(tmp_path)
    host = HostContext(persona_id="persona_a")
    tool = MemoryMemorizeTool(
        context=host,
        memory_engine=engine,
        memory_processor=MemoryProcessor(llm_provider=None, context=host),
    )

    empty = json.loads(await tool.call(_run_context(), memory="   "))
    assert empty == {"memorized": False, "error": "memory is empty"}

    uninit = MemoryMemorizeTool(context=None, memory_engine=engine, memory_processor=None)
    assert json.loads(await uninit.call(_run_context(), memory="需要记住的内容")) == {
        "memorized": False,
        "error": "memory memorize tool is not initialized",
    }

    # Close real storage to trigger a genuine internal failure and verify path masking.
    await close_engine(engine, db)
    raw_err = await tool.call(_run_context(), memory="异常测试")
    assert json.loads(raw_err) == {"memorized": False, "error": "internal_error"}
    assert str(tmp_path) not in raw_err

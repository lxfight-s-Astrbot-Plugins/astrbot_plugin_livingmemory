"""Black-box tests for the admin memory forget tool (#279) on real SQLite + FAISS."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.tools.memory_forget_tool import (
    MemoryForgetTool,
)
from astrbot_plugin_livingmemory.core.utils.json_utils import safe_json_dict

from tests.real_engine_support import HostContext, close_engine, make_engine

SESSION_ID = "test:private:session-1"
INVALID_IDS_ERROR = "memory_ids must be a non-empty list of integers"


def _config(*, agent_tools=None, persona_filtering=True, whitelist=None) -> ConfigManager:
    config = {
        "filtering_settings": {"use_persona_filtering": persona_filtering},
        "agent_tools": {
            "forget_tool_max_memories": 3,
            "forget_tool_cooldown_seconds": 0,
            **(agent_tools or {}),
        },
    }
    if whitelist is not None:
        config["access_control"] = {
            "whitelist_enabled": True,
            "allowed_ids": whitelist,
        }
    return ConfigManager(config)


def _run_context(*, is_admin: bool = True, raise_admin: bool = False, sender_id: str = "user-1"):
    def _is_admin():
        if raise_admin:
            raise RuntimeError("boom")
        return is_admin

    event = SimpleNamespace(
        unified_msg_origin=SESSION_ID,
        is_admin=_is_admin,
        get_sender_id=lambda: sender_id,
        get_sender_name=lambda: "Tester",
        get_platform_name=lambda: "test",
        get_platform_id=lambda: "test-inst",
        get_group_id=lambda: "",
    )
    return SimpleNamespace(context=SimpleNamespace(event=event))


async def _meta(engine, doc_id: int) -> dict:
    doc = await engine.get_memory(doc_id)
    assert doc is not None
    return safe_json_dict(doc.get("metadata"))


@pytest.mark.asyncio
async def test_forget_tool_returns_not_initialized_error() -> None:
    tool = MemoryForgetTool(context=None, config_manager=None, memory_engine=None)
    result = json.loads(await tool.call(_run_context(), memory_ids=[1]))
    assert result == {
        "forgotten": False,
        "error": "memory forget tool is not initialized",
    }


@pytest.mark.asyncio
async def test_forget_tool_gates_whitelist_and_admin_permission(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        doc_id = await engine.add_memory(
            "Sensitive note", session_id=SESSION_ID, persona_id="persona_a"
        )
        host = HostContext(persona_id="persona_a")

        # Denied by whitelist.
        wl_tool = MemoryForgetTool(
            context=host,
            config_manager=_config(whitelist="another-user"),
            memory_engine=engine,
        )
        res = json.loads(await wl_tool.call(_run_context(), memory_ids=[doc_id]))
        assert res == {"forgotten": False, "error": "memory access is not allowed"}
        assert (await _meta(engine, doc_id)).get("status", "active") == "active"

        # Denied for non-admin and when is_admin raises.
        tool = MemoryForgetTool(
            context=host, config_manager=_config(), memory_engine=engine
        )
        non_admin = json.loads(
            await tool.call(_run_context(is_admin=False), memory_ids=[doc_id])
        )
        assert non_admin == {"forgotten": False, "error": "admin permission required"}

        err_admin = json.loads(
            await tool.call(_run_context(raise_admin=True), memory_ids=[doc_id])
        )
        assert err_admin == {"forgotten": False, "error": "admin permission required"}
        assert (await _meta(engine, doc_id)).get("status", "active") == "active"
    finally:
        await close_engine(engine, db)


@pytest.mark.parametrize(
    "memory_ids",
    [[], "1", [1, "2"], [1, True], [0], [-3], [1.5]],
    ids=["empty", "string", "mixed", "bool", "zero", "negative", "float"],
)
@pytest.mark.asyncio
async def test_forget_tool_rejects_invalid_memory_ids(tmp_path, memory_ids) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        doc_id = await engine.add_memory(
            "Keep active", session_id=SESSION_ID, persona_id="persona_a"
        )
        tool = MemoryForgetTool(
            context=HostContext(persona_id="persona_a"),
            config_manager=_config(),
            memory_engine=engine,
        )
        result = json.loads(await tool.call(_run_context(), memory_ids=memory_ids))
        assert result["forgotten"] is False
        assert result["error"] == INVALID_IDS_ERROR
        assert (await _meta(engine, doc_id)).get("status", "active") == "active"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_forget_tool_enforces_max_ids_and_all_or_nothing_scope_checks(
    tmp_path,
) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        id1 = await engine.add_memory("m1", session_id=SESSION_ID, persona_id="persona_a")
        id2 = await engine.add_memory("m2", session_id=SESSION_ID, persona_id="persona_a")
        id3 = await engine.add_memory("m3", session_id=SESSION_ID, persona_id="persona_a")
        id4 = await engine.add_memory("m4", session_id=SESSION_ID, persona_id="persona_a")
        archived_id = await engine.add_memory(
            "m-archived", session_id=SESSION_ID, persona_id="persona_a"
        )
        await engine.archive_memories([archived_id])
        other_session = await engine.add_memory(
            "m-other-sess", session_id="test:private:other", persona_id="persona_a"
        )
        other_persona = await engine.add_memory(
            "m-other-persona", session_id=SESSION_ID, persona_id="persona_b"
        )

        tool = MemoryForgetTool(
            context=HostContext(persona_id="persona_a"),
            config_manager=_config(agent_tools={"forget_tool_max_memories": 3}),
            memory_engine=engine,
        )

        too_many = json.loads(
            await tool.call(_run_context(), memory_ids=[id1, id2, id3, id4])
        )
        assert too_many == {
            "forgotten": False,
            "error": "too many memory_ids",
            "max_memories": 3,
        }

        for bad_id in (99999, archived_id, other_session, other_persona):
            res = json.loads(await tool.call(_run_context(), memory_ids=[id1, bad_id]))
            assert res["forgotten"] is False
            assert res["invalid_ids"] == [bad_id]
            # All-or-nothing: id1 must remain active.
            assert (await _meta(engine, id1)).get("status", "active") == "active"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_forget_tool_archives_with_audit_and_enforces_cooldown(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        id1 = await engine.add_memory("m1", session_id=SESSION_ID, persona_id="persona_a")
        id2 = await engine.add_memory("m2", session_id=SESSION_ID, persona_id="persona_a")
        id3 = await engine.add_memory("m3", session_id=SESSION_ID, persona_id="persona_a")

        tool = MemoryForgetTool(
            context=HostContext(persona_id="persona_a"),
            config_manager=_config(agent_tools={"forget_tool_cooldown_seconds": 60}),
            memory_engine=engine,
        )

        first = json.loads(
            await tool.call(
                _run_context(), memory_ids=[id2, id1, id2], reason="  用户要求删除  "
            )
        )
        assert first["forgotten"] is True
        assert first["memory_ids"] == [id2, id1]
        assert first["archived_count"] == 2
        assert first["reversible"] is True

        for archived_id in (id1, id2):
            meta = await _meta(engine, archived_id)
            assert meta["status"] == "archived"
            assert meta["archived_by"] == "llm_tool"
            assert meta["archive_reason"] == "用户要求删除"
            assert meta["archive_session_id"] == SESSION_ID

        # Immediate second call is rate limited and leaves id3 active.
        second = json.loads(await tool.call(_run_context(), memory_ids=[id3]))
        assert second["forgotten"] is False
        assert second["error"] == "rate limited"
        assert 1 <= second["retry_after_seconds"] <= 60
        assert (await _meta(engine, id3)).get("status", "active") == "active"

        # After cooldown window elapses, archiving id3 succeeds.
        tool.rate_limit_state[SESSION_ID] = time.time() - 61
        third = json.loads(await tool.call(_run_context(), memory_ids=[id3]))
        assert third["forgotten"] is True
        assert (await _meta(engine, id3))["status"] == "archived"
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_forget_tool_hides_internal_storage_error_details(tmp_path) -> None:
    engine, db = await make_engine(tmp_path)
    try:
        doc_id = await engine.add_memory("m1", session_id=SESSION_ID, persona_id="persona_a")
        tool = MemoryForgetTool(
            context=HostContext(persona_id="persona_a"),
            config_manager=_config(),
            memory_engine=engine,
        )
        # Put the real SQLite connection in read-only mode so reads pass and archive write fails.
        await engine.db_connection.execute("PRAGMA query_only = ON")

        raw_result = await tool.call(_run_context(), memory_ids=[doc_id])
        assert json.loads(raw_result) == {"forgotten": False, "error": "internal_error"}
        assert str(tmp_path) not in raw_result
    finally:
        await engine.db_connection.execute("PRAGMA query_only = OFF")
        await close_engine(engine, db)

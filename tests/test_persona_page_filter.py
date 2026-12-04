"""Black-box tests for WebUI memory pagination filtering by persona_id (#509)."""

from __future__ import annotations

import pytest
from quart import Quart

from astrbot_plugin_livingmemory.core.page_api_modules.memory_handler import (
    MemoryHandler,
)
from astrbot_plugin_livingmemory.core.page_api_modules.utils import PageApiUtils

from tests.real_engine_support import close_engine, make_engine


@pytest.mark.asyncio
async def test_list_memories_page_and_handler_filter_by_persona_id(tmp_path):
    engine, db = await make_engine(tmp_path)
    try:
        alice_id = await engine.add_memory(
            "爱丽丝记得用户喜欢蓝山咖啡",
            session_id="livingmemory:user:qq:u1",
            persona_id="alice",
        )
        bob_id = await engine.add_memory(
            "鲍勃记得用户每周三打羽毛球",
            session_id="livingmemory:user:qq:u1",
            persona_id="bob",
        )
        default_id = await engine.add_memory(
            "未指定人设的通用记忆",
            session_id="livingmemory:user:qq:u1",
            persona_id=None,
        )

        # 引擎层：可用人设列表与分页筛选
        assert await engine.list_available_personas() == ["alice", "bob", "default"]

        alice_page = await engine.list_memories_page(persona_id="alice")
        assert [row["id"] for row in alice_page["items"]] == [alice_id]
        assert alice_page["total"] == 1

        default_page = await engine.list_memories_page(persona_id="default")
        assert [row["id"] for row in default_page["items"]] == [default_id]

        all_page = await engine.list_memories_page(persona_id="all")
        assert {row["id"] for row in all_page["items"]} == {
            alice_id,
            bob_id,
            default_id,
        }

        # Page API 层：查询参数透传与 personas 返回
        app = Quart(__name__)
        handler = MemoryHandler(PageApiUtils())

        async with app.test_request_context("/memories?persona_id=bob"):
            resp = await handler.list_memories(engine)
        assert resp["status"] == "ok"
        data = resp["data"]
        assert [item["id"] for item in data["items"]] == [bob_id]
        assert data["personas"] == ["alice", "bob", "default"]
        assert data["filters"]["persona_id"] == "bob"

        async with app.test_request_context("/memories?persona_id=all"):
            resp_all = await handler.list_memories(engine)
        assert resp_all["status"] == "ok"
        assert resp_all["data"]["total"] == 3
        assert resp_all["data"]["filters"]["persona_id"] is None
    finally:
        await close_engine(engine, db)

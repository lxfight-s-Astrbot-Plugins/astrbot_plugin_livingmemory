"""Black-box tests for configured platform aliases in user memory scopes (#390).

The real ``MemoryEngine`` (SQLite + FAISS) stores and recalls memories; only the
AstrBot event shape is provided by a test double. No plugin internals are
mocked, so the assertions cover what a write on one platform and a recall on
another actually see.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from astrbot.api.platform import MessageType
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.memory_scope import (
    GLOBAL_MEMORY_SCOPE,
    is_event_memory_allowed,
    parse_scope_platform_aliases,
    resolve_channel_memory_scope,
    resolve_event_memory_access,
    resolve_memory_scope,
    resolve_user_memory_scope,
)

from tests.real_engine_support import (
    HostContext,
    close_engine,
    close_handler,
    make_engine,
    make_handler,
)


class _Event:
    """Minimal AstrBot event surface used by scope resolution and recall."""

    def __init__(
        self,
        platform: str,
        *,
        sender_id: str = "1000000001",
        sender_name: str = "user-a",
        unified_msg_origin: str | None = None,
        group_id: str = "",
        message_type: MessageType | None = None,
        message: str = "",
    ) -> None:
        self.platform = platform
        self.sender_id = sender_id
        self.sender_name = sender_name
        self.group_id = group_id
        self.message_type = message_type or MessageType.FRIEND_MESSAGE
        self.message = message
        self.unified_msg_origin = unified_msg_origin or (
            f"{platform}:FriendMessage:{sender_id}"
        )

    def get_platform_name(self):
        return self.platform

    def get_platform_id(self):
        return f"{self.platform}-instance"

    def get_sender_id(self):
        return self.sender_id

    def get_sender_name(self):
        return self.sender_name

    def get_group_id(self):
        return self.group_id

    def get_message_type(self):
        return self.message_type

    def get_message_str(self):
        return self.message

    def get_messages(self):
        return []

    def get_extra(self, key: str):
        return None


def _config(**filtering_overrides: object) -> dict:
    filtering = {
        "memory_scope_mode": "user",
        "use_session_filtering": True,
        "use_persona_filtering": True,
        "user_scope_ignore_platform": False,
        "scope_platform_aliases": "",
    }
    filtering.update(filtering_overrides)
    return {
        "access_control": {"whitelist_enabled": False, "identity_aliases": ""},
        "filtering_settings": filtering,
    }


def _cron_event() -> _Event:
    """Cron event whose target session belongs to the aiocqhttp adapter."""
    return _Event(
        "cron",
        sender_id="1000000001",
        sender_name="Scheduler",
        unified_msg_origin="aiocqhttp:FriendMessage:1000000001",
    )


def _private_event(sender_id: str = "1000000001", sender_name: str = "user-a"):
    return _Event("aiocqhttp", sender_id=sender_id, sender_name=sender_name)


GROUP_ID = "2000000001"


def _cron_group_event(group_id: str = GROUP_ID) -> _Event:
    """Cron event whose target session is the aiocqhttp group chat."""
    return _Event(
        "cron",
        sender_id=group_id,
        sender_name="Scheduler",
        unified_msg_origin=f"aiocqhttp:GroupMessage:{group_id}",
        group_id=group_id,
        message_type=MessageType.GROUP_MESSAGE,
    )


def test_parse_scope_platform_aliases_normalizes_and_skips_invalid_lines():
    aliases = parse_scope_platform_aliases(
        "\n  CrOn = AIOCQHTTP  \nno-separator\n=aiocqhttp\ncron=\n"
        " telegram = QQ_official \n"
    )

    assert aliases == {"cron": "aiocqhttp", "telegram": "qq_official"}
    assert parse_scope_platform_aliases("") == {}
    assert parse_scope_platform_aliases(None) == {}


def test_alias_only_replaces_matched_platform_segment():
    config = _config(scope_platform_aliases="cron=aiocqhttp")

    assert (
        resolve_user_memory_scope(config, _cron_event())
        == "livingmemory:user:aiocqhttp:1000000001"
    )
    assert (
        resolve_user_memory_scope(config, _private_event())
        == "livingmemory:user:aiocqhttp:1000000001"
    )
    # 未命中的平台原样保留
    assert (
        resolve_memory_scope(
            config, _Event("telegram", sender_id="1000000001", sender_name="user-a")
        )
        == "livingmemory:user:telegram:1000000001"
    )


def test_alias_keeps_identity_segment_resolution():
    config = _config(scope_platform_aliases="cron=aiocqhttp")
    config["access_control"]["identity_aliases"] = "1000000001=user-a"

    cron_scope = resolve_user_memory_scope(config, _cron_event())
    private_scope = resolve_user_memory_scope(config, _private_event())

    assert cron_scope == private_scope == "livingmemory:user:aiocqhttp:user-a"


@pytest.mark.asyncio
async def test_cron_write_is_recalled_from_target_platform_private_chat(tmp_path):
    config = _config(scope_platform_aliases="cron=aiocqhttp")
    context = HostContext()
    cron_access = await resolve_event_memory_access(config, context, _cron_event())
    private_access = await resolve_event_memory_access(
        config, context, _private_event()
    )
    assert cron_access.allowed and private_access.allowed
    write_scope = cron_access.scope
    recall_scope = private_access.scope
    assert write_scope == recall_scope == "livingmemory:user:aiocqhttp:1000000001"

    engine, db = await make_engine(tmp_path / "engine")
    try:
        memory_id = await engine.add_memory(
            "用户计划周末去山里徒步",
            session_id=write_scope,
            persona_id=None,
        )

        results = await engine.search_memories(
            "周末徒步", k=5, session_id=recall_scope, persona_id=None
        )

        assert [result.doc_id for result in results] == [memory_id]
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_cron_write_stays_isolated_without_alias(tmp_path):
    config = _config()
    write_scope = resolve_memory_scope(config, _cron_event())
    recall_scope = resolve_memory_scope(config, _private_event())

    assert write_scope == "livingmemory:user:cron:1000000001"
    assert recall_scope == "livingmemory:user:aiocqhttp:1000000001"
    assert write_scope != recall_scope

    engine, db = await make_engine(tmp_path / "engine")
    try:
        await engine.add_memory(
            "用户计划周末去山里徒步",
            session_id=write_scope,
            persona_id=None,
        )

        assert (
            await engine.search_memories(
                "周末徒步", k=5, session_id=recall_scope, persona_id=None
            )
            == []
        )
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_alias_to_another_platform_does_not_recall_cron_memory(tmp_path):
    config = _config(scope_platform_aliases="cron=telegram")
    write_scope = resolve_memory_scope(config, _cron_event())
    recall_scope = resolve_memory_scope(config, _private_event())

    assert write_scope == "livingmemory:user:telegram:1000000001"
    assert recall_scope == "livingmemory:user:aiocqhttp:1000000001"

    engine, db = await make_engine(tmp_path / "engine")
    try:
        await engine.add_memory(
            "用户计划周末去山里徒步",
            session_id=write_scope,
            persona_id=None,
        )

        assert (
            await engine.search_memories(
                "周末徒步", k=5, session_id=recall_scope, persona_id=None
            )
            == []
        )
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_other_user_stays_isolated_under_platform_alias(tmp_path):
    config = _config(scope_platform_aliases="cron=aiocqhttp")
    write_scope = resolve_memory_scope(config, _cron_event())
    other_scope = resolve_memory_scope(
        config, _private_event(sender_id="1000000002", sender_name="user-b")
    )

    assert write_scope == "livingmemory:user:aiocqhttp:1000000001"
    assert other_scope == "livingmemory:user:aiocqhttp:1000000002"

    engine, db = await make_engine(tmp_path / "engine")
    try:
        await engine.add_memory(
            "用户计划周末去山里徒步",
            session_id=write_scope,
            persona_id=None,
        )

        assert (
            await engine.search_memories(
                "周末徒步", k=5, session_id=other_scope, persona_id=None
            )
            == []
        )
    finally:
        await close_engine(engine, db)


def test_platform_alias_is_ignored_when_cross_adapter_sharing_is_enabled():
    config = _config(
        scope_platform_aliases="cron=aiocqhttp",
        user_scope_ignore_platform=True,
    )

    assert (
        resolve_user_memory_scope(config, _cron_event())
        == "livingmemory:user:1000000001"
    )
    assert (
        resolve_user_memory_scope(config, _private_event())
        == "livingmemory:user:1000000001"
    )


@pytest.mark.parametrize("mode", ["session", "global"])
def test_platform_alias_is_ignored_outside_user_scope_mode(mode: str):
    config = _config(memory_scope_mode=mode, scope_platform_aliases="cron=aiocqhttp")
    cron = _cron_event()
    private = _private_event()

    expected_cron = GLOBAL_MEMORY_SCOPE if mode == "global" else cron.unified_msg_origin
    expected_private = (
        GLOBAL_MEMORY_SCOPE if mode == "global" else private.unified_msg_origin
    )

    assert resolve_memory_scope(config, cron) == expected_cron
    assert resolve_memory_scope(config, private) == expected_private


def test_cron_group_target_uses_group_id_in_identity_segment():
    """群聊目标时 cron 事件的身份段是群 ID，不是群成员用户 ID。"""
    config = _config(scope_platform_aliases="cron=aiocqhttp")

    cron_scope = resolve_user_memory_scope(config, _cron_group_event())
    member_scope = resolve_user_memory_scope(config, _private_event())

    assert cron_scope == f"livingmemory:user:aiocqhttp:{GROUP_ID}"
    assert member_scope == "livingmemory:user:aiocqhttp:1000000001"
    assert cron_scope != member_scope


def test_platform_qualified_identity_alias_does_not_apply_to_cron():
    """文档限制：按平台限定的身份别名按事件原平台匹配，cron 事件不命中。"""
    config = _config(scope_platform_aliases="cron=aiocqhttp")
    config["access_control"]["identity_aliases"] = "aiocqhttp:1000000001=user-a"

    cron_scope = resolve_user_memory_scope(config, _cron_event())
    private_scope = resolve_user_memory_scope(config, _private_event())

    assert cron_scope == "livingmemory:user:aiocqhttp:1000000001"
    assert private_scope == "livingmemory:user:aiocqhttp:user-a"
    assert cron_scope != private_scope


def test_channel_scope_keeps_event_platform_under_alias():
    config = _config(scope_platform_aliases="cron=aiocqhttp")
    config["channel_memory"] = {"enabled": True}

    assert (
        resolve_user_memory_scope(config, _cron_group_event())
        == f"livingmemory:user:aiocqhttp:{GROUP_ID}"
    )
    assert (
        resolve_channel_memory_scope(config, _cron_group_event())
        == f"livingmemory:channel:cron:{GROUP_ID}"
    )


def test_event_platform_is_case_insensitive_for_alias():
    config = _config(scope_platform_aliases="cron=aiocqhttp")

    assert (
        resolve_user_memory_scope(config, _Event("CRON"))
        == "livingmemory:user:aiocqhttp:1000000001"
    )


def test_allowlist_matches_original_event_platform_not_alias():
    config = _config(scope_platform_aliases="cron=aiocqhttp")
    config["access_control"]["whitelist_enabled"] = True
    config["access_control"]["allowed_ids"] = "aiocqhttp:1000000001"

    assert is_event_memory_allowed(config, _cron_event()) is False

    config["access_control"]["allowed_ids"] = "1000000001"
    assert is_event_memory_allowed(config, _cron_event()) is True


def test_parse_scope_platform_aliases_rejects_colons_and_whitespace():
    aliases = parse_scope_platform_aliases(
        "cron=foo:bar\n"
        "st:age=aiocqhttp\n"
        "telegram=qq official\n"
        " cron = AIOCQHTTP \n"
        "discord=\n"
    )

    assert aliases == {"cron": "aiocqhttp"}


def test_duplicate_source_platform_keeps_last_mapping():
    assert parse_scope_platform_aliases("cron=aiocqhttp\ncron=telegram") == {
        "cron": "telegram"
    }


def test_platform_aliases_are_single_hop():
    config = _config(scope_platform_aliases="cron=aiocqhttp\naiocqhttp=telegram")

    assert (
        resolve_user_memory_scope(config, _cron_event())
        == "livingmemory:user:aiocqhttp:1000000001"
    )
    assert (
        resolve_user_memory_scope(config, _private_event())
        == "livingmemory:user:telegram:1000000001"
    )


def test_config_manager_round_trip_keeps_alias_setting():
    manager = ConfigManager(
        {
            "filtering_settings": {
                "memory_scope_mode": "user",
                "scope_platform_aliases": "cron=aiocqhttp",
            }
        }
    )

    assert (
        resolve_user_memory_scope(manager, _cron_event())
        == "livingmemory:user:aiocqhttp:1000000001"
    )


@pytest.mark.asyncio
async def test_handler_recall_reads_cron_scope_through_alias(tmp_path):
    handler, manager, store, engine, db = await make_handler(
        tmp_path,
        config={
            "filtering_settings": {
                "memory_scope_mode": "user",
                "scope_platform_aliases": "cron=aiocqhttp",
                "use_persona_filtering": False,
            }
        },
    )
    try:
        cron_access = await resolve_event_memory_access(
            handler.config_manager, handler.context, _cron_event()
        )
        assert cron_access.scope == "livingmemory:user:aiocqhttp:1000000001"
        await engine.add_memory(
            "用户计划周末去山里徒步并准备了装备",
            session_id=cron_access.scope,
            persona_id=None,
        )
        event = _Event(
            "aiocqhttp",
            sender_id="1000000001",
            sender_name="user-a",
            message="周末去哪徒步比较好",
        )
        req = SimpleNamespace(
            prompt="周末去哪徒步比较好",
            system_prompt="",
            contexts=[],
            extra_user_content_parts=[],
        )

        await handler.handle_memory_recall(event, req)

        assert len(req.extra_user_content_parts) == 1
        assert "周末去山里徒步" in req.extra_user_content_parts[0].text
    finally:
        await close_handler(handler, manager, store, engine, db)

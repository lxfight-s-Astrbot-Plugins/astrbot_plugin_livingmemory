"""Memory access, identity mapping, and scope resolution tests."""

import pytest

from astrbot_plugin_livingmemory.core.managers.conversation_manager import (
    ConversationManager,
)
from astrbot_plugin_livingmemory.core.memory_scope import (
    GLOBAL_MEMORY_SCOPE,
    is_event_memory_allowed,
    is_suspicious_session_id,
    parse_identity_aliases,
    parse_value_list,
    resolve_event_identity,
    resolve_memory_scope,
    resolve_sender_alias,
)
from astrbot_plugin_livingmemory.storage.conversation_store import ConversationStore


class _Event:
    def __init__(
        self,
        session_id: str = "test:private:session-1",
        sender_id: str = "user-1",
        sender_name: str = "Original Name",
        platform: str = "test",
        group_id: str = "",
        self_id: str = "bot-1",
    ) -> None:
        self.unified_msg_origin = session_id
        self.sender_id = sender_id
        self.sender_name = sender_name
        self.platform = platform
        self.group_id = group_id
        self.self_id = self_id

    def get_sender_id(self):
        return self.sender_id

    def get_sender_name(self):
        return self.sender_name

    def get_platform_name(self):
        return self.platform

    def get_platform_id(self):
        return f"{self.platform}-instance"

    def get_self_id(self):
        return self.self_id

    def get_group_id(self):
        return self.group_id


def _config(**overrides):
    config = {
        "access_control": {
            "whitelist_enabled": False,
            "allowed_ids": "",
            "identity_aliases": "",
        },
        "filtering_settings": {
            "memory_scope_mode": "legacy",
            "use_session_filtering": True,
            "isolated_sessions": "",
        },
    }
    for section, values in overrides.items():
        config[section].update(values)
    return config


def test_parse_lists_and_aliases():
    assert parse_value_list("one, two;three\none") == ["one", "two", "three"]
    assert parse_identity_aliases("test:user-1=Alex\nOriginal Name=Alice") == {
        "test:user-1": "Alex",
        "original name": "Alice",
    }


@pytest.mark.parametrize(
    "allowed_ids",
    [
        "user-1",
        "test:user-1",
        "test:private:session-1",
        "group-1",
        "Canonical Name",
    ],
)
def test_whitelist_accepts_supported_identifiers(allowed_ids):
    config = _config(
        access_control={
            "whitelist_enabled": True,
            "allowed_ids": allowed_ids,
            "identity_aliases": "test:user-1=Canonical Name",
        }
    )
    assert is_event_memory_allowed(config, _Event(group_id="group-1")) is True


def test_enabled_empty_whitelist_denies_access():
    config = _config(access_control={"whitelist_enabled": True, "allowed_ids": ""})
    assert is_event_memory_allowed(config, _Event()) is False


def test_alias_priority_and_sender_mapping():
    config = _config(
        access_control={
            "identity_aliases": (
                "Original Name=By Name\nuser-1=By ID\ntest:user-1=By Platform"
            )
        }
    )
    assert resolve_event_identity(config, _Event()) == "By Platform"
    assert (
        resolve_sender_alias(
            config["access_control"]["identity_aliases"],
            "test",
            "user-1",
            "Original Name",
        )
        == "By Platform"
    )


def test_scope_modes_and_isolated_override():
    first = _Event(session_id="test:private:first")
    second = _Event(session_id="test:group:second")
    user_config = _config(filtering_settings={"memory_scope_mode": "user"})
    assert resolve_memory_scope(user_config, first) == resolve_memory_scope(
        user_config, second
    )

    assert (
        resolve_memory_scope(
            _config(filtering_settings={"memory_scope_mode": "global"}), first
        )
        == GLOBAL_MEMORY_SCOPE
    )
    assert (
        resolve_memory_scope(
            _config(filtering_settings={"memory_scope_mode": "session"}), first
        )
        == first.unified_msg_origin
    )
    assert (
        resolve_memory_scope(
            _config(
                filtering_settings={
                    "memory_scope_mode": "global",
                    "isolated_sessions": first.unified_msg_origin,
                }
            ),
            first,
        )
        == first.unified_msg_origin
    )


def test_legacy_scope_compatibility():
    event = _Event()
    assert resolve_memory_scope(_config(), event) == event.unified_msg_origin
    assert (
        resolve_memory_scope(
            _config(filtering_settings={"use_session_filtering": False}), event
        )
        is None
    )


def test_legacy_shared_pool_excludes_configured_isolated_sessions():
    shared = _Event(session_id="test:private:shared")
    isolated = _Event(session_id="test:private:isolated")
    config = _config(
        filtering_settings={
            "use_session_filtering": False,
            "isolated_sessions": isolated.unified_msg_origin,
        }
    )

    assert resolve_memory_scope(config, shared) == GLOBAL_MEMORY_SCOPE
    assert resolve_memory_scope(config, isolated) == isolated.unified_msg_origin


@pytest.mark.asyncio
async def test_legacy_unfiltered_profile_scope_matches_session_fallback(monkeypatch):
    from unittest.mock import AsyncMock

    from astrbot_plugin_livingmemory.core.memory_scope import (
        EventMemoryAccess,
        global_profile_scope,
        resolve_event_memory_access,
    )

    monkeypatch.setattr(
        "astrbot_plugin_livingmemory.core.utils.get_persona_id",
        AsyncMock(return_value="doro"),
    )
    event = _Event(session_id="test:private:unfiltered")
    unfiltered = _config(
        filtering_settings={
            "memory_scope_mode": "legacy",
            "use_session_filtering": False,
            "isolated_sessions": "",
        }
    )
    access = await resolve_event_memory_access(unfiltered, None, event)
    assert access.scope is None
    assert access.profile_scope(event) == event.unified_msg_origin

    denied = EventMemoryAccess(allowed=False, persona_id=None, scope=None)
    assert denied.profile_scope(event) is None

    shared_with_isolated = _config(
        filtering_settings={
            "memory_scope_mode": "legacy",
            "use_session_filtering": False,
            "isolated_sessions": "other:session:1",
        }
    )
    global_access = await resolve_event_memory_access(shared_with_isolated, None, event)
    assert global_access.scope == GLOBAL_MEMORY_SCOPE
    assert global_access.profile_scope(event) == global_profile_scope(
        event.unified_msg_origin, event.sender_id
    )


@pytest.mark.asyncio
async def test_conversation_manager_applies_user_alias_only_to_user_messages(tmp_path):
    store = ConversationStore(str(tmp_path / "aliases.db"))
    await store.initialize()
    manager = ConversationManager(
        store=store,
        identity_aliases="test:user-1=Canonical Name",
    )
    event = _Event()

    user_message = await manager.add_message_from_event(event, "user", "hello")
    assistant_message = await manager.add_message_from_event(event, "assistant", "hi")

    assert user_message.sender_name == "Canonical Name"
    assert assistant_message.sender_id == "bot-1"
    assert assistant_message.sender_name == "bot-1"
    await store.close()


def test_is_suspicious_session_id_detects_leaked_errors():
    assert is_suspicious_session_id("aiocqhttp:Error: connection refused") is True
    assert is_suspicious_session_id("webrtc:ERROR:timeout") is True
    assert is_suspicious_session_id("test:private:session-1") is False
    assert is_suspicious_session_id("") is False
    assert is_suspicious_session_id(None) is False


def test_shared_adapters_and_isolated_instance_scope():
    from astrbot_plugin_livingmemory.core.memory_scope import (
        adapter_access,
        adapter_sql,
        current_adapter_access,
    )

    config = _config(
        filtering_settings={"shared_adapter_ids": ["qq-instance", "wechat-instance"]}
    )
    with adapter_access(config, _Event(platform="qq")):
        access = current_adapter_access.get()
        assert access.adapter_id == "qq-instance"
        assert access.adapter_ids == ("qq-instance", "wechat-instance")
        sql, params = adapter_sql("metadata")
        assert "IN (?,?)" in sql
        assert params == ["qq-instance", "wechat-instance"]
    with adapter_access(config, _Event(platform="telegram")):
        assert current_adapter_access.get().adapter_ids == ("telegram-instance",)
    assert current_adapter_access.get() is None


def test_adapter_scope_preserves_existing_session_and_persona_settings():
    from astrbot_plugin_livingmemory.core.memory_scope import (
        adapter_access,
        adapter_sql,
    )

    event = _Event()
    legacy = _config()
    with adapter_access(legacy, event):
        assert adapter_sql("metadata") == ("1", [])
        assert resolve_memory_scope(legacy, event) == event.unified_msg_origin
    # 空名单等同未配置：不额外限制适配器（#442）。
    empty = _config(
        filtering_settings={"shared_adapter_ids": [], "memory_scope_mode": "global"}
    )
    with adapter_access(empty, event):
        assert adapter_sql("metadata") == ("1", [])
        assert resolve_memory_scope(empty, event) == GLOBAL_MEMORY_SCOPE
    listed = _config(
        filtering_settings={
            "shared_adapter_ids": ["test-instance"],
            "memory_scope_mode": "global",
        }
    )
    with adapter_access(listed, event):
        assert adapter_sql("metadata")[1] == ["test-instance"]
        assert resolve_memory_scope(listed, event) == GLOBAL_MEMORY_SCOPE


@pytest.mark.asyncio
async def test_adapter_access_is_task_local():
    import asyncio
    from astrbot_plugin_livingmemory.core.memory_scope import (
        adapter_access,
        current_adapter_access,
    )

    config = _config(filtering_settings={"shared_adapter_ids": ["qq-instance"]})

    async def read(platform):
        with adapter_access(config, _Event(platform=platform)):
            await asyncio.sleep(0)
            return current_adapter_access.get().adapter_ids

    # 名单只含 qq-instance：qq 看到自己，wechat 未入选时也只看自己。
    assert await asyncio.gather(read("qq"), read("wechat")) == [
        ("qq-instance",),
        ("wechat-instance",),
    ]

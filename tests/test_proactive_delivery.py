"""Issue #596: delivered send_message payloads must land in conversations.db."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from astrbot.core.message.components import Image, Plain
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.managers.conversation_manager import (
    ConversationManager,
)
from astrbot_plugin_livingmemory.core.proactive_delivery import (
    ProactiveDeliveryRecorder,
    chain_to_conversation_text,
)
from astrbot_plugin_livingmemory.storage.conversation_store import ConversationStore
from tests.real_engine_support import make_handler_bundle


class _Chain:
    def __init__(self, *components):
        self.chain = list(components)


class _Host:
    def __init__(self, *, sent: bool = True, error: Exception | None = None):
        self.sent = sent
        self.error = error
        self.calls: list[tuple[object, object]] = []

    async def send_message(self, session, message_chain):
        self.calls.append((session, message_chain))
        if self.error is not None:
            raise self.error
        return self.sent


async def _open(tmp_path: Path):
    store = ConversationStore(str(tmp_path / "conversations.db"))
    await store.initialize()
    manager = ConversationManager(store=store)
    return store, manager


async def _assistant_rows(store: ConversationStore, session_id: str) -> list[str]:
    messages = await store.get_messages(session_id, limit=50)
    return [message.content for message in messages if message.role == "assistant"]


@pytest.mark.asyncio
async def test_successful_send_message_is_stored_on_target_session(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    assert recorder.install()
    try:
        target = "aiocqhttp:FriendMessage:user-b"
        sent = await host.send_message(target, _Chain(Plain("早安")))
        assert sent is True
        assert await _assistant_rows(store, target) == ["早安"]
        last = await store.get_last_message(target)
        assert last is not None
        assert last.metadata.get("is_bot_message") is True
        assert last.metadata.get("proactive_delivery") is True
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_cross_session_delivery_is_not_written_to_origin(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    origin = "aiocqhttp:FriendMessage:user-a"
    target = "aiocqhttp:GroupMessage:group-c"
    try:
        await host.send_message(target, _Chain(Plain("群里提醒一下")))
        assert await _assistant_rows(store, target) == ["群里提醒一下"]
        assert await store.get_message_count(origin) == 0
        last = await store.get_last_message(target)
        assert last is not None
        assert last.group_id == target
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_failed_send_is_not_stored(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host(sent=False)
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    target = "aiocqhttp:FriendMessage:user-b"
    try:
        assert await host.send_message(target, _Chain(Plain("没发出去"))) is False
        assert await store.get_message_count(target) == 0
    finally:
        recorder.uninstall()
        await store.close()

    host = _Host(error=RuntimeError("platform down"))
    raise_dir = tmp_path / "raise"
    raise_dir.mkdir()
    store, manager = await _open(raise_dir)
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    try:
        with pytest.raises(RuntimeError, match="platform down"):
            await host.send_message(target, _Chain(Plain("没发出去")))
        assert await store.get_message_count(target) == 0
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_disabled_config_skips_recording(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    config = ConfigManager({"session_manager": {"record_proactive_deliveries": False}})
    recorder = ProactiveDeliveryRecorder(host, config, manager)
    recorder.install()
    target = "aiocqhttp:FriendMessage:user-b"
    try:
        await host.send_message(target, _Chain(Plain("不记录")))
        assert await store.get_message_count(target) == 0
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_identical_recent_assistant_text_is_not_duplicated(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    target = "aiocqhttp:FriendMessage:user-b"
    try:
        await manager.add_message(
            session_id=target,
            role="assistant",
            content="早安",
            is_bot_message=True,
        )
        await host.send_message(target, _Chain(Plain("早安")))
        assert await _assistant_rows(store, target) == ["早安"]
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_task_complete_and_empty_chains_are_not_stored(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    target = "aiocqhttp:FriendMessage:user-b"
    try:
        await host.send_message(target, _Chain(Plain("Task complete")))
        await host.send_message(target, _Chain())
        assert await store.get_message_count(target) == 0
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_image_delivery_keeps_placeholder(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    target = "aiocqhttp:FriendMessage:user-b"
    try:
        await host.send_message(target, _Chain(Plain("看这张"), Image()))
        assert await _assistant_rows(store, target) == ["看这张 [图片]"]
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_whitelist_bare_user_id_still_records_dm_delivery(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    config = ConfigManager(
        {
            "access_control": {
                "whitelist_enabled": True,
                "allowed_ids": "user-b",
            }
        }
    )
    recorder = ProactiveDeliveryRecorder(host, config, manager)
    recorder.install()
    target = "aiocqhttp:FriendMessage:user-b"
    try:
        await host.send_message(target, _Chain(Plain("早安")))
        assert await _assistant_rows(store, target) == ["早安"]
    finally:
        recorder.uninstall()
        await store.close()


@pytest.mark.asyncio
async def test_uninstall_restores_original_send_message(tmp_path: Path):
    store, manager = await _open(tmp_path)
    host = _Host()
    original = host.send_message
    recorder = ProactiveDeliveryRecorder(host, ConfigManager({}), manager)
    recorder.install()
    recorder.uninstall()
    assert host.send_message == original
    await host.send_message("aiocqhttp:FriendMessage:user-b", _Chain(Plain("卸载后")))
    assert await store.get_message_count("aiocqhttp:FriendMessage:user-b") == 0
    await store.close()


def test_chain_text_joins_plain_and_media():
    text = chain_to_conversation_text(SimpleNamespace(chain=[Plain("你好"), Image()]))
    assert text == "你好 [图片]"


@pytest.mark.asyncio
async def test_llm_response_does_not_duplicate_delivered_text(tmp_path: Path):
    handler, manager, store = await make_handler_bundle(tmp_path)
    host = _Host()
    recorder = ProactiveDeliveryRecorder(host, handler.config_manager, manager)
    recorder.install()
    event = SimpleNamespace(
        unified_msg_origin="test:FriendMessage:sid-1",
        message_str="打个招呼",
        sender_id="user-1",
        sender_name="Tester",
        message_obj=SimpleNamespace(timestamp=None),
        get_message_type=lambda: None,
        get_sender_id=lambda: "user-1",
        get_self_id=lambda: "bot-1",
        get_sender_name=lambda: "Tester",
        get_message_str=lambda: "打个招呼",
        get_messages=lambda: [Plain("打个招呼")],
        get_platform_name=lambda: "test",
        get_platform_id=lambda: "test",
        get_group_id=lambda: "",
        get_extra=lambda key, default=None: default,
    )
    resp = SimpleNamespace(
        role="assistant",
        completion_text="早安",
        is_chunk=False,
        tools_call_name=None,
        tools_call_extra_content=None,
    )
    try:
        await host.send_message(event.unified_msg_origin, _Chain(Plain("早安")))
        await handler.handle_memory_reflection(event, resp)
        assert await _assistant_rows(store, event.unified_msg_origin) == ["早安"]
    finally:
        recorder.uninstall()
        await handler.shutdown()
        await store.close()

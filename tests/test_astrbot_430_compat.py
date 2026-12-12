"""AstrBot 4.30 compatibility regression tests.

Covers:
- 4.30 unified session config & overrides for passive group capture
- 4.30 effective agent config persona resolution (ignoring stale conversation.persona_id)
- 4.30 WebChat turn_id + PlatformMessageHistory active-branch reconciliation
- Steering re-entry user-message deduplication
- Synthetic agent_wakeup short-circuit in memory reflection
- /lmem cleanup with context.conversations and ConversationConflictError handling
- bot_language="auto" session locale resolution via context.get_locale()
- Public API re-exports from core.astrbot_compat
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from astrbot.api.platform import MessageType
from astrbot.core.message.components import Plain

from astrbot_plugin_livingmemory.core import astrbot_compat, i18n_backend
from astrbot_plugin_livingmemory.core.command_handler import CommandHandler
from astrbot_plugin_livingmemory.core.passive_group_capture import (
    PassiveGroupCaptureFilter,
    is_plugin_enabled_for_session,
    is_session_enabled,
)
from astrbot_plugin_livingmemory.core.utils import get_persona_id
from tests.real_engine_support import (
    HostContext,
    close_handler,
    make_handler,
)


class _TurnEvent:
    """Event double mimicking AstrBot 4.30 WebChat (turn_id only, no llm_checkpoint_id)."""

    def __init__(
        self,
        *,
        umo: str = "webchat:FriendMessage:conv-430",
        session_id: str = "conv-430",
        platform_id: str = "webchat",
        platform_name: str = "webchat",
        text: str = "hello",
        turn_id: str | None = None,
        event_kind: str = "message",
        group: bool = False,
    ) -> None:
        self.unified_msg_origin = umo
        self._session_id = session_id
        self._platform_id = platform_id
        self._platform_name = platform_name
        self.message_str = text
        self._extras = {"turn_id": turn_id} if turn_id is not None else {}
        self.event_kind = event_kind
        self._group = group
        self.sender_id = "user-430"
        self.sender_name = "Alice"
        self.message_obj = SimpleNamespace(timestamp=None)

    def get_message_type(self):
        return MessageType.GROUP_MESSAGE if self._group else MessageType.FRIEND_MESSAGE

    def get_sender_id(self):
        return self.sender_id

    def get_self_id(self):
        return "bot-430"

    def get_sender_name(self):
        return self.sender_name

    def get_message_str(self):
        return self.message_str

    def get_messages(self):
        return [Plain(self.message_str)] if self.message_str else []

    def get_platform_name(self):
        return self._platform_name

    def get_platform_id(self):
        return self._platform_id

    def get_session_id(self):
        return self._session_id

    def get_group_id(self):
        return "group-430" if self._group else ""

    def get_extra(self, key, default=None):
        return self._extras.get(key, default)


def _req(prompt: str = "hello", contexts=None):
    return SimpleNamespace(
        prompt=prompt,
        system_prompt="",
        contexts=list(contexts or []),
        extra_user_content_parts=[],
    )


def _resp(text: str = "好的"):
    return SimpleNamespace(
        role="assistant",
        completion_text=text,
        is_chunk=False,
        tools_call_name=None,
        tools_call_extra_content=None,
    )


class _HistoryManagerStub:
    def __init__(self, buckets: dict[tuple[str, str], list[SimpleNamespace]]) -> None:
        self._buckets = buckets

    async def get(self, platform_id: str, user_id: str, page: int = 1, page_size: int = 200):
        return self._buckets.get((platform_id, user_id), [])[-page_size:]


def test_astrbot_compat_public_exports_present() -> None:
    assert astrbot_compat.FunctionTool is not None
    assert astrbot_compat.ToolExecResult is not None
    assert astrbot_compat.AstrAgentContext is not None
    assert astrbot_compat.ContextWrapper is not None
    assert astrbot_compat.TextPart is not None


@pytest.mark.asyncio
async def test_passive_group_capture_respects_430_blacklist_and_plugin_overrides() -> None:
    umo = "aiocqhttp:GroupMessage:group-430"
    ctx_blacklisted_umo = SimpleNamespace(
        get_config=lambda umo=None: {"platform_settings": {"id_blacklist": [umo]}}
    )
    ctx_blacklisted_group = SimpleNamespace(
        get_config=lambda umo=None: {"platform_settings": {"id_blacklist": ["group-430"]}}
    )
    ctx_disabled_plugin = SimpleNamespace(
        get_config=lambda umo=None: {"disabled_plugins": ["astrbot_plugin_livingmemory"]}
    )
    ctx_plugin_set_excluded = SimpleNamespace(
        get_config=lambda umo=None: {"plugin_set": ["other_plugin"]}
    )
    ctx_plugin_set_included = SimpleNamespace(
        get_config=lambda umo=None: {"plugin_set": ["LivingMemory"]}
    )
    ctx_plugin_set_wildcard = SimpleNamespace(
        get_config=lambda umo=None: {"plugin_set": ["*"]}
    )

    with patch(
        "astrbot_plugin_livingmemory.core.passive_group_capture.sp.get_async",
        new=AsyncMock(return_value={}),
    ):
        assert await is_session_enabled(umo, context=ctx_blacklisted_umo) is False
        assert (
            await is_session_enabled(
                umo, context=ctx_blacklisted_group, group_id="group-430"
            )
            is False
        )
        assert (
            await is_plugin_enabled_for_session(umo, context=ctx_disabled_plugin)
            is False
        )
        assert (
            await is_plugin_enabled_for_session(umo, context=ctx_plugin_set_excluded)
            is False
        )
        assert (
            await is_plugin_enabled_for_session(umo, context=ctx_plugin_set_included)
            is True
        )
        assert (
            await is_plugin_enabled_for_session(umo, context=ctx_plugin_set_wildcard)
            is True
        )


def test_passive_group_capture_filter_short_circuits_on_430_cfg() -> None:
    class _PluginStub:
        def __init__(self) -> None:
            self._terminating = False
            self.initializer = SimpleNamespace(is_initialized=True)
            self.config_manager = SimpleNamespace(get=lambda key, default=None: default)
            self._schedule_passive_group_capture = MagicMock()

    plugin = _PluginStub()
    event = _TurnEvent(
        umo="aiocqhttp:GroupMessage:group-430",
        platform_id="aiocqhttp",
        platform_name="aiocqhttp",
        group=True,
    )
    filt = PassiveGroupCaptureFilter(plugin=plugin)

    assert (
        filt.filter(
            event,
            {"platform_settings": {"id_blacklist": ["group-430"]}},
        )
        is False
    )
    plugin._schedule_passive_group_capture.assert_not_called()

    assert (
        filt.filter(
            event,
            {"disabled_plugins": ["LivingMemory"]},
        )
        is False
    )
    plugin._schedule_passive_group_capture.assert_not_called()

    assert (
        filt.filter(
            event,
            {"plugin_set": ["some_other_plugin"]},
        )
        is False
    )
    plugin._schedule_passive_group_capture.assert_not_called()

    assert (
        filt.filter(
            event,
            {"plugin_set": ["*"], "disabled_plugins": []},
        )
        is False
    )
    plugin._schedule_passive_group_capture.assert_called_once_with(event)


@pytest.mark.asyncio
async def test_get_persona_id_uses_430_agent_config_over_stale_conversation() -> None:
    event = _TurnEvent()
    stale_conv_mgr = SimpleNamespace(
        get_curr_conversation_id=AsyncMock(return_value="cid-1"),
        get_conversation=AsyncMock(
            return_value=SimpleNamespace(persona_id="stale_old_persona")
        ),
    )

    ctx_astrbot = SimpleNamespace(
        get_config=lambda umo=None: {
            "agent": {
                "runtime": "astrbot",
                "config": {"persona": {"persona_id": "new_430_persona"}},
            }
        },
        conversation_manager=stale_conv_mgr,
        persona_manager=SimpleNamespace(
            get_default_persona_v3=AsyncMock(return_value={"name": "default"})
        ),
    )
    assert await get_persona_id(ctx_astrbot, event) == "new_430_persona"
    stale_conv_mgr.get_curr_conversation_id.assert_not_awaited()

    ctx_other_runtime = SimpleNamespace(
        get_config=lambda umo=None: {
            "agent": {
                "runtime": "dify",
                "config": {"persona_id": "external_persona"},
            }
        },
        conversation_manager=stale_conv_mgr,
        persona_manager=SimpleNamespace(
            get_default_persona_v3=AsyncMock(return_value={"name": "default"})
        ),
    )
    assert await get_persona_id(ctx_other_runtime, event) == "external_persona"

    ctx_explicit_none = SimpleNamespace(
        get_config=lambda umo=None: {
            "agent": {
                "runtime": "astrbot",
                "config": {"persona": {"persona_id": "[%None]"}},
            }
        },
        conversation_manager=stale_conv_mgr,
        persona_manager=SimpleNamespace(
            get_default_persona_v3=AsyncMock(return_value={"name": "default"})
        ),
    )
    assert await get_persona_id(ctx_explicit_none, event) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("bucket", ["webchat", "webchat_thread"])
async def test_webchat_uses_raw_view_id_and_short_history_for_append(tmp_path, bucket):
    context = HostContext()
    get = AsyncMock(return_value=[SimpleNamespace(turn_id=t) for t in ("T1", "T1", "T2")])
    context.message_history_manager = SimpleNamespace(get=get)
    bundle = await make_handler(tmp_path, host=context)
    handler, manager, store, _, _ = bundle
    event = _TurnEvent(
        umo="webchat:FriendMessage:webchat!alice!chat",
        session_id="webchat!alice!chat",
        turn_id="T2",
    )
    event._extras.update(view_session_id="chat", view_history_platform_id=bucket)
    sid = event.unified_msg_origin
    try:
        await manager.add_message(
            sid, "user", "previous", metadata={"llm_checkpoint_id": "T1"}
        )
        await handler.handle_memory_recall(event, _req("current"))
        get.assert_awaited_once_with(bucket, "chat", page=1, page_size=4)
        assert await store.get_message_count(sid) == 2
    finally:
        await close_handler(*bundle)


@pytest.mark.asyncio
async def test_webchat_rollback_keeps_anchor_before_short_window(tmp_path):
    context = HostContext()
    context.message_history_manager = _HistoryManagerStub(
        {("webchat", "conv-430"): [SimpleNamespace(turn_id=f"T{i}") for i in range(6)]}
    )
    bundle = await make_handler(tmp_path, host=context)
    handler, manager, store, _, _ = bundle
    event = _TurnEvent(turn_id="T5")
    sid = event.unified_msg_origin
    try:
        for turn in ("T0", "replaced"):
            await manager.add_message(
                sid, "user", turn, metadata={"llm_checkpoint_id": turn}
            )
        await handler.handle_memory_recall(event, _req("current"))
        rows = await store.get_session_messages_asc(sid)
        assert [row.content for row in rows] == ["T0", "current"]
    finally:
        await close_handler(*bundle)


@pytest.mark.asyncio
async def test_430_turn_id_reconcile_and_superseded_response(tmp_path) -> None:
    umo = "webchat:FriendMessage:conv-430"
    history_stub = _HistoryManagerStub(
        {
            ("webchat", "conv-430"): [
                SimpleNamespace(turn_id="T1"),
                SimpleNamespace(turn_id="T1"),
                SimpleNamespace(turn_id="T3"),  # T2 was rewound and replaced by T3
            ]
        }
    )
    context = HostContext()
    context.message_history_manager = history_stub
    bundle = await make_handler(
        tmp_path,
        host=context,
        config={
            "recall_engine": {"top_k": 0},
            "reflection_engine": {"summary_trigger_rounds": 10},
        },
    )
    handler, manager, store, _, _ = bundle
    try:
        base_ts = time.time() - 60
        for idx, (role, content, tid) in enumerate(
            [
                ("user", "第一轮问", "T1"),
                ("assistant", "第一轮答", "T1"),
                ("user", "被撤销的问", "T2"),
                ("assistant", "被撤销的答", "T2"),
            ]
        ):
            await manager.add_message(
                session_id=umo,
                role=role,
                content=content,
                sender_id="user-430" if role == "user" else "bot-430",
                metadata={"llm_checkpoint_id": tid},
                timestamp=base_ts + idx,
            )

        # 4.30 request carries turn_id="T3" with no _checkpoint entries in req.contexts
        ev_t3 = _TurnEvent(umo=umo, session_id="conv-430", text="编辑后的问", turn_id="T3")
        await handler.handle_memory_recall(ev_t3, _req("编辑后的问", contexts=[]))

        rows = await store.get_session_messages_asc(umo)
        assert [
            (r.role, r.content, (r.metadata or {}).get("llm_checkpoint_id"))
            for r in rows
        ] == [
            ("user", "第一轮问", "T1"),
            ("assistant", "第一轮答", "T1"),
            ("user", "编辑后的问", "T3"),
        ]

        # Late response from superseded turn T2 must be dropped
        ev_late_t2 = _TurnEvent(umo=umo, session_id="conv-430", text="被撤销的问", turn_id="T2")
        await handler.handle_memory_reflection(ev_late_t2, _resp("迟到的旧回复"))
        rows_after_late = await store.get_session_messages_asc(umo)
        assert len(rows_after_late) == 3

        # Steering / duplicate recall on the exact same T3 turn does not duplicate user row
        await handler.handle_memory_recall(ev_t3, _req("编辑后的问", contexts=[]))
        rows_after_steer = await store.get_session_messages_asc(umo)
        assert len(rows_after_steer) == 3

        # Genuine T3 response is stored normally
        await handler.handle_memory_reflection(ev_t3, _resp("编辑后的答"))
        rows_final = await store.get_session_messages_asc(umo)
        assert len(rows_final) == 4
        assert rows_final[-1].content == "编辑后的答"
        assert rows_final[-1].metadata["llm_checkpoint_id"] == "T3"
    finally:
        await close_handler(*bundle)


@pytest.mark.asyncio
async def test_430_turn_id_reconcile_skips_conservatively_when_current_turn_missing(
    tmp_path,
) -> None:
    umo = "webchat:FriendMessage:conv-430"
    # Active history does not include T99 -> must NOT wipe existing messages.
    history_stub = _HistoryManagerStub(
        {("webchat", "conv-430"): [SimpleNamespace(turn_id="T1")]}
    )
    context = HostContext()
    context.message_history_manager = history_stub
    bundle = await make_handler(
        tmp_path, host=context, config={"recall_engine": {"top_k": 0}}
    )
    handler, manager, store, _, _ = bundle
    try:
        await manager.add_message(
            session_id=umo,
            role="user",
            content="旧问",
            sender_id="user-430",
            metadata={"llm_checkpoint_id": "T2"},
            timestamp=time.time() - 30,
        )
        ev = _TurnEvent(umo=umo, session_id="conv-430", text="新问", turn_id="T99")
        await handler.handle_memory_recall(ev, _req("新问", contexts=[]))
        rows = await store.get_session_messages_asc(umo)
        assert [r.content for r in rows] == ["旧问", "新问"]
    finally:
        await close_handler(*bundle)


@pytest.mark.asyncio
async def test_430_turn_id_reconcile_supports_webchat_thread_bucket_and_first_turn_retry(
    tmp_path,
) -> None:
    umo = "webchat:FriendMessage:thread-1"
    history_stub = _HistoryManagerStub(
        {
            ("webchat_thread", "thread-1"): [
                SimpleNamespace(turn_id="T2"),  # First turn T1 was retried as T2
            ]
        }
    )
    context = HostContext()
    context.message_history_manager = history_stub
    bundle = await make_handler(
        tmp_path, host=context, config={"recall_engine": {"top_k": 0}}
    )
    handler, manager, store, _, _ = bundle
    try:
        await manager.add_message(
            session_id=umo,
            role="user",
            content="旧首轮",
            sender_id="user-430",
            metadata={"llm_checkpoint_id": "T1"},
            timestamp=time.time() - 30,
        )
        ev = _TurnEvent(umo=umo, session_id="thread-1", text="新首轮", turn_id="T2")
        await handler.handle_memory_recall(ev, _req("新首轮", contexts=[]))
        rows = await store.get_session_messages_asc(umo)
        assert [(r.content, r.metadata.get("llm_checkpoint_id")) for r in rows] == [
            ("新首轮", "T2")
        ]
    finally:
        await close_handler(*bundle)


@pytest.mark.asyncio
async def test_agent_wakeup_event_short_circuits_reflection_precheck(tmp_path) -> None:
    provider = SimpleNamespace(text_chat=AsyncMock())
    context = HostContext()
    bundle = await make_handler(
        tmp_path,
        host=context,
        llm_provider=provider,
        config={
            "recall_engine": {"top_k": 0},
            "reflection_engine": {"summary_trigger_rounds": 1},
        },
    )
    handler, manager, store, _, _ = bundle
    umo = "aiocqhttp:FriendMessage:u-wake"
    try:
        # Seed enough prior user messages that a normal reply would trigger summary.
        await manager.add_message(
            session_id=umo,
            role="user",
            content="之前聊的内容",
            sender_id="u-wake",
            timestamp=time.time() - 10,
        )
        await manager.add_message(
            session_id=umo,
            role="assistant",
            content="之前的回复",
            sender_id="bot",
            timestamp=time.time() - 5,
        )
        wakeup_event = _TurnEvent(
            umo=umo,
            platform_id="aiocqhttp",
            platform_name="aiocqhttp",
            event_kind="agent_wakeup",
        )
        await handler.handle_memory_reflection(wakeup_event, _resp("定时提醒已发送"))
        provider.text_chat.assert_not_awaited()
    finally:
        await close_handler(*bundle)


@pytest.mark.asyncio
async def test_cleanup_handles_430_conversations_alias_and_conflict_error() -> None:
    from astrbot_plugin_livingmemory.core.base.constants import (
        MEMORY_INJECTION_FOOTER,
        MEMORY_INJECTION_HEADER,
    )

    class ConversationConflictError(Exception):
        pass

    conversations = SimpleNamespace(
        get_curr_conversation_id=AsyncMock(return_value="cid-430"),
        get_conversation=AsyncMock(
            return_value=SimpleNamespace(
                history=json.dumps(
                    [
                        {
                            "role": "user",
                            "content": f"hello\n{MEMORY_INJECTION_HEADER}\nmem\n{MEMORY_INJECTION_FOOTER}",
                        }
                    ]
                )
            )
        ),
        update_conversation=AsyncMock(
            side_effect=ConversationConflictError("concurrent write")
        ),
    )
    ctx = SimpleNamespace(conversations=conversations)
    cmd = CommandHandler(
        context=ctx,
        config_manager=SimpleNamespace(get=lambda k, d=None: d),
        memory_engine=None,
        conversation_manager=None,
        index_validator=None,
        memory_processor=None,
    )
    event = SimpleNamespace(
        unified_msg_origin="webchat:FriendMessage:c1",
        plain_result=lambda text: text,
    )
    outputs = [msg async for msg in cmd.handle_cleanup(event, dry_run=False)]
    assert len(outputs) == 2
    assert "concurrent write" in outputs[-1]


@pytest.mark.asyncio
async def test_auto_locale_resolution_and_scoped_i18n() -> None:
    ctx_en = SimpleNamespace(get_locale=AsyncMock(return_value="en-US"))
    ctx_sync = SimpleNamespace(locale=lambda umo=None: "ja-JP")

    assert await astrbot_compat.resolve_session_locale(ctx_en, "u:1") == "en-US"
    assert await astrbot_compat.resolve_session_locale(ctx_sync, "u:2") == "ja-JP"
    assert await astrbot_compat.resolve_session_locale(SimpleNamespace(), "u:3") is None

    i18n_backend.init("auto")
    try:
        assert i18n_backend.is_auto_mode() is True
        assert i18n_backend.t("common.yes") == "是"
        with i18n_backend.language_scope("en-US"):
            assert i18n_backend.t("common.yes") == "Yes"
        assert i18n_backend.t("common.yes") == "是"
    finally:
        i18n_backend.init("zh")

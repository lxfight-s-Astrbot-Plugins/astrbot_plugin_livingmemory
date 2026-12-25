"""Record bot messages delivered through Context.send_message.

Ordinary pipeline replies use ``event.send`` and are already captured from
``on_llm_response``. Scheduled tasks, cross-session sends, and proactive DMs
go through ``Context.send_message`` -> ``platform.send_by_session`` and never
reach that hook, so the delivered payload never enters ``conversations.db``.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

from astrbot.api import logger

from .memory_scope import is_event_memory_allowed, is_suspicious_session_id

_DELIVERY_META_KEY = "proactive_delivery"
_DEDUP_WINDOW_SECONDS = 180.0
_WRAPPER_FLAG = "_livingmemory_proactive_delivery"


def chain_to_conversation_text(message_chain: Any) -> str:
    """Turn a delivered message chain into the same text form used for history."""
    chain = getattr(message_chain, "chain", None)
    if chain is None:
        if isinstance(message_chain, (list, tuple)):
            chain = message_chain
        else:
            text = str(message_chain or "").strip()
            return text

    parts: list[str] = []
    for component in chain or []:
        parts.append(_component_text(component))
    return " ".join(part for part in parts if part).strip()


def _component_text(component: Any) -> str:
    kind = str(getattr(component, "type", "") or component.__class__.__name__).lower()
    if kind in {"plain", "text"}:
        return str(getattr(component, "text", "") or "").strip()
    if kind == "image":
        return "[图片]"
    if kind in {"record", "voice"}:
        return "[语音]"
    if kind == "video":
        return "[视频]"
    if kind == "file":
        name = str(getattr(component, "name", "") or "").strip() or "未知文件"
        return f"[文件: {name}]"
    if kind == "face":
        return f"[表情:{getattr(component, 'id', '')}]"
    if kind in {"atall", "at_all"}:
        return "[At:全体成员]"
    if kind == "at":
        target = getattr(component, "qq", None) or getattr(component, "target", "")
        if str(target) in {"all", "All", "0"}:
            return "[At:全体成员]"
        return f"[At:{target}]"
    if kind in {"forward", "node", "nodes"}:
        return "[转发消息]"
    if kind == "reply":
        quoted = str(getattr(component, "message_str", "") or "").strip()
        if quoted:
            return f"[引用: {quoted[:30]}]"
        return "[引用消息]"
    text = str(getattr(component, "text", "") or "").strip()
    return text


def session_umo(session: Any) -> str:
    """Return the unified message origin for a send_message target."""
    if session is None:
        return ""
    if isinstance(session, str):
        return session.strip()
    return str(session).strip()


def parse_session_umo(umo: str) -> tuple[str, str, str, bool]:
    """Split ``platform:type:session`` into platform, type, id, and group flag."""
    parts = umo.split(":", 2)
    if len(parts) != 3:
        return "", "", umo, False
    platform, message_type, session_id = parts
    is_group = message_type in {"GroupMessage", "group", "GROUP_MESSAGE"}
    return platform, message_type, session_id, is_group


async def recent_assistant_matches(
    conversation_manager: Any,
    session_id: str,
    content: str,
    *,
    require_delivery: bool = False,
    window_seconds: float = _DEDUP_WINDOW_SECONDS,
) -> bool:
    """Whether the latest assistant row already stores this delivered text."""
    if not content:
        return False
    try:
        last = await conversation_manager.get_last_message(session_id)
    except Exception as exc:
        logger.debug(f"[{session_id}] 读取最后一条消息失败，跳过去重: {exc}")
        return False
    if last is None or getattr(last, "role", None) != "assistant":
        return False
    if str(getattr(last, "content", "") or "") != content:
        return False
    metadata = getattr(last, "metadata", None) or {}
    if require_delivery and not metadata.get(_DELIVERY_META_KEY):
        return False
    timestamp = getattr(last, "timestamp", None)
    try:
        age = abs(time.time() - float(timestamp))
    except (TypeError, ValueError):
        return True
    return age <= window_seconds


class ProactiveDeliveryRecorder:
    """Wrap ``Context.send_message`` and persist successful deliveries."""

    def __init__(
        self,
        context: Any,
        config_manager: Any,
        conversation_manager: Any,
        message_limit: Any | None = None,
    ):
        self.context = context
        self.config_manager = config_manager
        self.conversation_manager = conversation_manager
        self.message_limit = message_limit
        self._original = None
        self._installed = False

    def install(self) -> bool:
        """Replace this context's send_message with a recording wrapper."""
        original = getattr(self.context, "send_message", None)
        if not callable(original):
            logger.debug("当前宿主没有 Context.send_message，跳过主动投递记录")
            return False
        if getattr(original, _WRAPPER_FLAG, False):
            return False

        recorder = self

        async def _wrapped(session, message_chain, *args, **kwargs):
            sent = await original(session, message_chain, *args, **kwargs)
            if sent:
                try:
                    await recorder.record_delivery(session, message_chain)
                except Exception as exc:
                    logger.error(f"记录主动投递消息失败: {exc}", exc_info=True)
            return sent

        setattr(_wrapped, _WRAPPER_FLAG, True)
        self._original = original
        self.context.send_message = _wrapped
        self._installed = True
        return True

    def uninstall(self) -> None:
        """Restore the host send_message implementation."""
        if not self._installed:
            return
        current = getattr(self.context, "send_message", None)
        if getattr(current, _WRAPPER_FLAG, False) and self._original is not None:
            self.context.send_message = self._original
        self._installed = False
        self._original = None

    async def record_delivery(self, session: Any, message_chain: Any) -> None:
        """Write one successfully delivered chain to the target session."""
        if not self.config_manager.get(
            "session_manager.record_proactive_deliveries", True
        ):
            return
        if self.conversation_manager is None:
            return

        umo = session_umo(session)
        content = chain_to_conversation_text(message_chain)
        if not umo or not content:
            return
        if content.casefold() == "task complete":
            return
        if is_suspicious_session_id(umo):
            logger.warning(f"[{umo}] 主动投递的 session_id 异常，跳过写入")
            return

        platform, _message_type, raw_session_id, is_group = parse_session_umo(umo)
        # The raw session id is the user id in a DM and the group id in a group.
        # Allowlists match that bare id, not only the full unified origin.
        event = _delivery_event(umo, platform, raw_session_id, is_group)
        if not is_event_memory_allowed(self.config_manager, event):
            logger.debug(f"[{umo}] 主动投递会话不在记忆允许范围内，跳过写入")
            return

        if await recent_assistant_matches(self.conversation_manager, umo, content):
            return

        sender_id, sender_name, platform_name = self._bot_identity(platform)
        await self.conversation_manager.add_message(
            session_id=umo,
            role="assistant",
            content=content,
            sender_id=sender_id,
            sender_name=sender_name,
            group_id=umo if is_group else None,
            platform=platform_name or platform or "unknown",
            is_bot_message=True,
            metadata={_DELIVERY_META_KEY: True},
        )
        if self.message_limit is not None:
            await self.message_limit(umo)

    def _bot_identity(self, platform_id: str) -> tuple[str, str, str]:
        platform_name = platform_id
        getter = getattr(self.context, "get_platform_inst", None)
        platform = None
        if callable(getter) and platform_id:
            try:
                platform = getter(platform_id)
            except Exception:
                platform = None
        meta = None
        if platform is not None and callable(getattr(platform, "meta", None)):
            try:
                meta = platform.meta()
            except Exception:
                meta = None
        if meta is not None:
            platform_name = str(getattr(meta, "name", "") or platform_id)
            bot_id = str(getattr(meta, "id", "") or platform_id)
        else:
            bot_id = platform_id or "unknown"
        sender_id = f"bot:{bot_id}" if bot_id else "bot:unknown"
        return sender_id, platform_name or "Bot", platform_name


def _delivery_event(
    umo: str, platform: str, raw_session_id: str, is_group: bool
) -> SimpleNamespace:
    group_id = raw_session_id if is_group else ""
    sender_id = raw_session_id or umo
    return SimpleNamespace(
        unified_msg_origin=umo,
        sender_id=sender_id,
        group_id=group_id,
        get_platform_name=lambda: platform,
        get_sender_id=lambda: sender_id,
        get_group_id=lambda: group_id,
    )

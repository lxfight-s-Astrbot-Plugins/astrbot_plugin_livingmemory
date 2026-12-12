"""Schedule eligible saved conversations without waiting for another event."""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from time import time
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from ..memory_scope import _event_value, is_suspicious_session_id
from ..utils.json_utils import safe_json_dict

if TYPE_CHECKING:
    from ..base.config_manager import ConfigManager
    from ..models.conversation_models import Message, Session
    from .memory_reflection import MemoryReflection

IDLE_SUMMARY_ORIGIN_KEY = "idle_summary_origin"
_POLL_SECONDS = 30
_SESSIONS_PER_POLL = 64
_RETRY_COOLDOWN_SECONDS = 5 * 60


def idle_summary_cutoff(config: ConfigManager) -> float | None:
    minutes = config.get("reflection_engine.idle_summary_minutes", 60)
    if (
        config.get("reflection_engine.background_idle_summary_enabled", False)
        and minutes > 0
    ):
        return time() - minutes * 60
    return None


def idle_summary_retry_is_cooling_down(pending: object) -> bool:
    if not isinstance(pending, dict):
        return False
    failed_at = pending.get("failed_at")
    now = time()
    return (
        isinstance(failed_at, (int, float))
        and now - _RETRY_COOLDOWN_SECONDS < failed_at <= now
    )


def capture_idle_summary_origin(event: Any) -> dict[str, str | float] | None:
    """Record the routing facts from a real, accepted final response."""
    origin = event.unified_msg_origin
    adapter_id = _event_value(event, "get_platform_id") or origin.partition(":")[0]
    sender_id = _event_value(event, "get_sender_id", "sender_id")
    platform = _event_value(event, "get_platform_name", "platform")
    if (
        not sender_id
        or not adapter_id
        or not platform
        or is_suspicious_session_id(origin)
    ):
        return None
    return {
        "completed_at": time(),
        "adapter_id": adapter_id,
        "sender_id": sender_id,
        "sender_name": _event_value(event, "get_sender_name", "sender_name"),
        "group_id": _event_value(event, "get_group_id", "group_id"),
        "platform": platform,
    }


@dataclass(frozen=True, slots=True)
class IdleSummaryOrigin:
    """Saved input to the same permission and scope resolver used on replies."""

    unified_msg_origin: str
    adapter_id: str
    sender_id: str
    sender_name: str
    group_id: str
    platform: str


def read_idle_summary_origin(
    message: Message | None, cutoff: float
) -> IdleSummaryOrigin | None:
    if message is None or message.role != "assistant" or message.timestamp > cutoff:
        return None
    saved = safe_json_dict(message.metadata).get(IDLE_SUMMARY_ORIGIN_KEY)
    if not isinstance(saved, dict):
        return None
    completed_at = saved.get("completed_at")
    if (
        not isinstance(completed_at, (int, float))
        or not math.isfinite(completed_at)
        or not 0 < completed_at <= cutoff
    ):
        return None
    adapter_id = saved.get("adapter_id")
    sender_id = saved.get("sender_id")
    platform = saved.get("platform")
    sender_name = saved.get("sender_name", "")
    group_id = saved.get("group_id", "")
    if not all(
        isinstance(value, str) and value for value in (adapter_id, sender_id, platform)
    ):
        return None
    if not isinstance(sender_name, str) or not isinstance(group_id, str):
        return None
    return IdleSummaryOrigin(
        message.session_id, adapter_id, sender_id, sender_name, group_id, platform
    )


class IdleSummaryMonitor:
    def __init__(self, reflection: MemoryReflection):
        self._reflection = reflection
        self._after_session_id = 0
        self._inflight: asyncio.Task | None = None

    async def poll(self) -> None:
        cutoff = idle_summary_cutoff(self._reflection.config_manager)
        if (
            cutoff is None
            or (self._inflight is not None and not self._inflight.done())
            or not self._reflection.has_reflection_capacity()
        ):
            return
        manager = self._reflection.conversation_manager
        sessions = await manager.store.get_idle_summary_scan_page(
            after_id=self._after_session_id, limit=_SESSIONS_PER_POLL
        )
        for index, session in enumerate(sessions):
            if not self._reflection.has_reflection_capacity():
                return
            task = await self._schedule_ready_session(session, cutoff)
            if task is None and not self._reflection.has_reflection_capacity():
                # A normal reflection can take the last slot during a store read.
                return
            self._after_session_id = session.id
            if index == len(sessions) - 1 and len(sessions) < _SESSIONS_PER_POLL:
                self._after_session_id = 0
            if task is not None:
                self._inflight = task
                return
        if not sessions:
            self._after_session_id = 0

    async def _schedule_ready_session(
        self, session: Session, cutoff: float
    ) -> asyncio.Task | None:
        metadata = safe_json_dict(session.metadata)
        try:
            cursor = int(metadata.get("last_summarized_index", 0) or 0)
            message_count = int(session.message_count or 0)
        except (TypeError, ValueError):
            return None
        if (
            session.last_active_at > cutoff
            or message_count - cursor < 2
            or idle_summary_retry_is_cooling_down(metadata.get("pending_summary"))
        ):
            return None
        store = self._reflection.conversation_manager.store
        last_message = await store.get_last_message(session.session_id)
        if (
            last_message is None
            or read_idle_summary_origin(last_message, cutoff) is None
        ):
            return None
        return await self._reflection.schedule_idle_reflection(
            session.session_id, last_message.id
        )

    async def run(self) -> None:
        while True:
            try:
                await self.poll()
            except Exception:
                logger.warning("[IdleSummary] Idle session scan failed", exc_info=True)
            await asyncio.sleep(_POLL_SECONDS)

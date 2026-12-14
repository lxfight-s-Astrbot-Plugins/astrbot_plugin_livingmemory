"""Schedule eligible saved conversations without waiting for another event."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from time import time
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from ..memory_scope import _event_value, is_suspicious_session_id

if TYPE_CHECKING:
    from ..base.config_manager import ConfigManager
    from ..models.conversation_models import Message
    from .memory_reflection import MemoryReflection

IDLE_SUMMARY_ORIGIN_KEY = "idle_summary_origin"
_POLL_SECONDS = 30
_SESSIONS_PER_POLL = 64
_RETRY_COOLDOWN_SECONDS = 5 * 60


def idle_retry_before() -> float:
    return time() - _RETRY_COOLDOWN_SECONDS


def idle_summary_cutoff(config: ConfigManager) -> float | None:
    minutes = config.get("reflection_engine.idle_summary_minutes", 60)
    if (
        config.get("reflection_engine.background_idle_summary_enabled", False)
        and minutes > 0
    ):
        return time() - minutes * 60
    return None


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
    saved = message.metadata.get(IDLE_SUMMARY_ORIGIN_KEY)
    if not saved or saved["completed_at"] > cutoff:
        return None
    return IdleSummaryOrigin(
        message.session_id,
        saved["adapter_id"],
        saved["sender_id"],
        saved["sender_name"],
        saved["group_id"],
        saved["platform"],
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
        rows = await self._reflection.conversation_manager.store.get_idle_summary_scan_page(
            after_id=self._after_session_id,
            limit=_SESSIONS_PER_POLL,
            cutoff=cutoff,
            retry_before=idle_retry_before(),
        )
        for row in rows:
            if not self._reflection.has_reflection_capacity():
                return
            self._after_session_id = row["id"]
            if row["reply_id"] is not None:
                self._inflight = await self._reflection.schedule_idle_reflection(
                    row["session_id"], row["reply_id"]
                )
                if self._inflight is not None:
                    return
        if len(rows) < _SESSIONS_PER_POLL:
            self._after_session_id = 0

    async def run(self) -> None:
        while True:
            try:
                await self.poll()
            except Exception:
                logger.warning("[IdleSummary] Idle session scan failed", exc_info=True)
            await asyncio.sleep(_POLL_SECONDS)

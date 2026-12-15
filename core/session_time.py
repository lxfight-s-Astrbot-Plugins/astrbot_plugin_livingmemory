"""Use AstrBot's effective timezone for per-session calendar calculations."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .astrbot_compat import get_session_config

current_timezone: ContextVar[ZoneInfo | None] = ContextVar(
    "livingmemory_timezone", default=None
)


@contextmanager
def timezone_scope(context: Any, event: Any) -> Iterator[None]:
    """Keep the host's default local time when no IANA zone is available."""
    config = get_session_config(context, getattr(event, "unified_msg_origin", None))
    name = config.get("timezone")
    zone = None
    if isinstance(name, str) and name.strip():
        try:
            zone = ZoneInfo(name.strip())
        except (ZoneInfoNotFoundError, ValueError):
            pass

    # A background reflection task inherits the session that created it.
    token = current_timezone.set(zone)
    try:
        yield
    finally:
        current_timezone.reset(token)


def session_datetime(timestamp: float, *, aware: bool = False) -> datetime:
    """Include an offset for persisted time tags even on the system-time fallback."""
    value = datetime.fromtimestamp(timestamp, current_timezone.get())
    return value.astimezone() if aware and value.tzinfo is None else value

"""Buffer eligible statements by source group and authenticated speaker."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

from astrbot.api import logger

from ..astrbot_compat import is_synthetic_wakeup_event
from ..group_personal import (
    GROUP_PERSONAL_SOURCE,
    GroupPersonalWindow,
    is_personal_statement,
    stable_group_key,
)
from ..memory_scope import (
    adapter_access,
    group_personal_target,
    is_suspicious_session_id,
    resolve_event_memory_access,
)

if TYPE_CHECKING:
    from astrbot.api.event import AstrMessageEvent

    from ..models.conversation_models import Message
    from .memory_reflection import MemoryReflection

_MAX_SOURCES = 1024
_MAX_SOURCE_MESSAGES = 120
_MAX_PERSONAL_TASKS = 4


class GroupPersonalCapture:
    def __init__(self, reflection: MemoryReflection):
        self._reflection = reflection
        self._capture_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()

    async def capture(self, event: AstrMessageEvent, captured: Message) -> None:
        reflection = self._reflection
        config = reflection.config_manager
        origin = captured.session_id
        if (
            reflection._shutting_down
            or is_synthetic_wakeup_event(event)
            or is_suspicious_session_id(origin)
        ):
            return
        scope = group_personal_target(config, event)
        if scope is None:
            return
        from astrbot.api.message_components import Plain

        # Only top-level text belongs in the speaker's personal buffer.
        parts = event.get_messages()
        if not parts or any(not isinstance(part, Plain) for part in parts):
            return
        text = "".join(part.text for part in parts).strip()
        if not is_personal_statement(text):
            return

        session_id = GROUP_PERSONAL_SOURCE + stable_group_key(origin, scope)
        platform_id = getattr(getattr(event, "message_obj", None), "message_id", None)
        message_key = (
            f"platform:{platform_id}" if platform_id else f"captured:{captured.id}"
        )
        manager = reflection.conversation_manager
        async with self._capture_lock:
            session = await manager.store.get_session(session_id)
            if (
                session is None
                and await manager.store.count_group_personal_sources(
                    GROUP_PERSONAL_SOURCE + "*"
                )
                >= _MAX_SOURCES
            ):
                logger.debug("[GroupPersonal] Personal source limit reached")
                return
            messages = await manager.get_messages(
                session_id, limit=_MAX_SOURCE_MESSAGES, use_cache=False
            )
            if any(
                message.metadata.get("group_personal_message_key") == message_key
                for message in messages
            ):
                return
            summarized = int(
                (session.metadata if session else {}).get("last_summarized_index", 0)
                or 0
            )
            if len(messages) >= _MAX_SOURCE_MESSAGES:
                trimmed = await manager.trim_session_messages(
                    session_id, min(summarized, _MAX_SOURCE_MESSAGES // 2)
                )
                if not trimmed:
                    logger.debug(
                        "[GroupPersonal] Pending personal message buffer is full"
                    )
                messages = messages[trimmed:]
                summarized -= trimmed

            total = len(messages)
            if total < _MAX_SOURCE_MESSAGES:
                timestamp = (
                    max(captured.timestamp, messages[-1].timestamp)
                    if messages
                    else captured.timestamp
                )
                await manager.add_message(
                    session_id=session_id,
                    role="user",
                    content=text,
                    sender_id=captured.sender_id,
                    sender_name=captured.sender_name,
                    group_id=event.get_group_id(),
                    platform=captured.platform,
                    timestamp=timestamp,
                    metadata={
                        "group_personal_message_key": message_key,
                        "channel_message_id": captured.id,
                        "channel_message_timestamp": captured.timestamp,
                    },
                )
                total += 1

            minimum = config.get("channel_memory.personal_min_messages", 20)
            if total - summarized < minimum or len(self._tasks) >= _MAX_PERSONAL_TASKS:
                return
            access = await resolve_event_memory_access(
                config, reflection.context, event
            )
            if not access.allowed:
                return
            with adapter_access(config, event, write=True):
                revision = await reflection._read_session_revision(session_id)
                plan = await reflection._build_reflection_plan_for_cursor(
                    session_id,
                    total,
                    revision,
                    access.persona_id,
                    scope,
                    window_limit=minimum,
                )
                if plan is None:
                    return
                key = stable_group_key(
                    session_id,
                    str(plan.history_messages[0].id),
                    str(plan.history_messages[-1].id),
                )
                await reflection._schedule_reflection(
                    replace(
                        plan, personal_window=GroupPersonalWindow(origin, key, event)
                    )
                )
                task = reflection._storage_session_tasks.get(session_id)
                if task is not None and task not in self._tasks:
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)

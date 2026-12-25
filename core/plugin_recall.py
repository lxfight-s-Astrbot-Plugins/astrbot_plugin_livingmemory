"""Read-only AstrBot service for the current conversation or a bound job."""

import asyncio
from types import SimpleNamespace
from typing import Any

from astrbot.api.platform import MessageSession, MessageType
from astrbot.api.star import ServiceUnavailableError

from ..service_protocol import MemoryHit
from .astrbot_compat import active_message, is_synthetic_wakeup_event
from .memory_scope import (
    PLATFORM_SCOPE_PREFIX,
    adapter_access,
    merge_memory_scopes,
    resolve_event_memory_access,
)


class PluginRecall:
    """Resolve access on each call so reloads and policy changes take effect."""

    def __init__(self, plugin: Any):
        self.plugin = plugin
        self._reads: set[asyncio.Task] = set()

    async def shutdown(self) -> None:
        """Drain only service-owned work, never the consuming plugin's task."""
        pending = tuple(self._reads)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def recent(
        self, *, grant: str, origin: str | None = None, limit: int = 10
    ) -> list[MemoryHit]:
        return await self._read(None, grant, origin, limit)

    async def search(
        self, query: str, *, grant: str, origin: str | None = None, limit: int = 5
    ) -> list[MemoryHit]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("A non-empty query is required")
        return await self._read(query.strip(), grant, origin, limit)

    async def resolve(
        self, ids: list[int], *, grant: str, origin: str | None = None
    ) -> list[MemoryHit]:
        if type(ids) is not list or not 1 <= len(ids) <= 20:
            raise ValueError("ids must be a list of 1 to 20 IDs")
        requested = tuple(ids)
        if any(type(i) is not int or not 1 <= i < 2**63 for i in requested):
            raise ValueError("Each ID must be a positive SQLite integer")
        if len(set(requested)) != len(requested):
            raise ValueError("IDs must be unique")
        return await self._read(None, grant, origin, len(requested), ids=requested)

    def _event(self, key, origin):
        event = active_message()
        if event is not None:
            if (
                key.allowed_scopes
                or is_synthetic_wakeup_event(event)
                or (origin is not None and origin != event.unified_msg_origin)
            ):
                raise PermissionError("Expected an authorized current message")
            return event
        if not origin or key.allowed_scopes != [origin] or not key.allowed_personas:
            raise PermissionError("A bound background grant is required")
        session = MessageSession.from_str(origin)
        adapter = self.plugin.context.get_platform_inst(session.platform_id)
        if adapter is None or session.message_type == MessageType.OTHER_MESSAGE:
            raise PermissionError("Unavailable message origin")
        return SimpleNamespace(
            unified_msg_origin=origin,
            platform=adapter.meta().name,
            group_id=session.session_id
            if session.message_type == MessageType.GROUP_MESSAGE
            else "",
        )

    async def _read(self, query, grant, origin, limit, *, ids=None):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit must be an integer from 1 to 20")
        if not isinstance(grant, str) or not grant:
            raise PermissionError("A plugin grant is required")
        plugin = self.plugin
        if plugin._terminating or not plugin.initializer.is_initialized:
            raise ServiceUnavailableError("LivingMemory is not ready")
        task = asyncio.create_task(
            self._read_granted(query, grant, origin, limit, ids=ids)
        )
        self._reads.add(task)
        try:
            return await task
        except asyncio.CancelledError as exc:
            if plugin._terminating:
                raise ServiceUnavailableError("LivingMemory was unloaded") from exc
            raise
        finally:
            self._reads.discard(task)

    async def _read_granted(self, query, grant, origin, limit, *, ids=None):
        plugin = self.plugin
        service = plugin.page_api.external_handler.get_service()
        key = await service.authorize_plugin(grant)
        event = self._event(key, origin)
        origin = event.unified_msg_origin
        access = await resolve_event_memory_access(
            plugin.config_manager, plugin.context, event
        )
        persona = access.persona_id
        if (
            not access.allowed
            or not persona
            or (key.allowed_personas and persona not in key.allowed_personas)
        ):
            raise PermissionError("Conversation or persona is outside the grant")

        scopes = merge_memory_scopes(
            access.scope or origin,
            access.channel_scope if key.allowed_scopes else access.extra_read_scopes,
        )
        if key.allowed_scopes and (access.scope or "").startswith(
            PLATFORM_SCOPE_PREFIX
        ):
            # A scheduled job has no authenticated speaker.
            if not access.channel_scope:
                raise PermissionError("Personal recall requires a live sender")
            scopes = access.channel_scope
        engine = service.memory_engine
        recall = engine.recall_service
        with adapter_access(plugin.config_manager, origin.partition(":")[0]):
            if query is None:
                rows = await recall._get_recent_memory_results(
                    limit, scopes, persona, origin=origin, ids=ids
                )
            else:
                engine._sync_embedding_provider()
                # No remote reranking or shared result cache before origin filtering.
                rows = await engine.hybrid_retriever.search(
                    query, limit * 3, scopes, persona, allow_rerank=False, origin=origin
                )
                rows = recall._filter_by_retrieval_policy(rows)
            visible = [row for row in rows if _visible(row.metadata, origin, persona)]
            live = await engine.agentic_service._apply_agentic_atom_policy(visible)
        await service.touch_plugin_grant(key)
        if ids is not None:
            by_id = {row.doc_id: row for row in live}
            live = [by_id[i] for i in ids if i in by_id]
        return [
            MemoryHit(
                id=int(row.doc_id),
                text=row.content,
                score=float(row.final_score) if query is not None else None,
                metadata={
                    "create_time": row.metadata.get("create_time"),
                    "importance": row.metadata.get("importance"),
                },
            )
            for row in live[:limit]
        ]


def _visible(meta, origin, persona):
    """Shared scopes may contain other origins or ambiguous merged records."""
    return (
        meta.get("visibility", "public") == "public"
        and not meta.get("source_windows")
        and meta.get("persona_id") == persona
        and meta.get("adapter_id") in (None, origin.partition(":")[0])
        and meta.get("source_session_id", meta.get("session_id")) == origin
        and not meta.get("consolidated_from")
        and not meta.get("dedup_merge_count")
    )

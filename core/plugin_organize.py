"""Opt-in private-chat organization. Keep the document and search indexes intact."""

import asyncio
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import RLock
from typing import Any

from astrbot.api import logger
from astrbot.api.platform import MessageSession, MessageType
from astrbot.api.star import ServiceUnavailableError

from ..storage.organize_store import OrganizeStore
from .memory_scope import (
    PLATFORM_SCOPE_PREFIX,
    adapter_access,
    resolve_event_memory_access,
)
from .organize_service import Access, OrganizeService, Source, _digest, _project
from .plugin_recall import _visible
from .utils.formatting import _MAX_INJECTION_ENTRY_CHARS, _memory_injection_content


def _source(doc_id, content, meta):
    text = _memory_injection_content(content, meta)
    parts = tuple(re.findall(r"[^。！？；\n]*[。！？；\n]|[^。！？；\n]+$", text))
    return Source(
        int(doc_id),
        _digest([meta.get("create_time"), meta.get("session_id"), text]),
        parts,
    )


def _scope(key, origin, persona):
    return _digest([key.id, key.created_at, origin, persona])


def _validate_sources(db, sources, origin, persona):
    """Check the selected source versions again under SQLite's write lock."""
    if not sources:
        return
    ids = [s.key for s in sources]
    marks = ",".join("?" for _ in ids)
    rows = db.execute(
        f"SELECT id,text,metadata FROM documents WHERE id IN ({marks})", ids
    ).fetchall()
    current = {}
    for key, text, metadata in rows:
        meta = json.loads(metadata)
        if (
            _visible(meta, origin, persona)
            and meta.get("status", "active") == "active"
            and meta.get("superseded_by") is None
            and meta.get("disclosed", True)
            and not meta.get("atom_types")
        ):
            current[key] = _source(key, text, meta)
    if any(current.get(s.key) != s for s in sources):
        raise ValueError("source snapshot changed")
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_atoms'"
    ).fetchone():
        if db.execute(
            f"SELECT 1 FROM memory_atoms WHERE parent_memory_id IN ({marks}) LIMIT 1",
            ids,
        ).fetchone():
            raise ValueError("atom state changed")


def _project_hits(hits, payload, origin, persona):
    """Only format complete groups of exact, already selected injection hits."""
    eligible = {}
    for hit in hits:
        meta = hit["metadata"]
        if (
            _visible(meta, origin, persona)
            and meta.get("status", "active") == "active"
            and meta.get("superseded_by") is None
            and meta.get("disclosed", True)
            and not meta.get("atom_types")
            and not meta.get("retrieved_atom_ids")
        ):
            source = _source(hit["id"], hit["content"], meta)
            eligible[source.key] = source
    events, _ = _project(tuple(eligible.values()), payload)
    if not events:
        return hits
    by_doc: dict[int, list] = {}
    for event, refs in events.items():
        for k, _, _ in refs:
            by_doc.setdefault(k, []).append(event)
    emitted = set()
    result = []
    for hit in hits:
        if hit["id"] not in by_doc:
            result.append(hit)
            continue
        for event in by_doc[hit["id"]]:
            if event in emitted:
                continue
            emitted.add(event)
            text = "".join(eligible[k].parts[i] for k, _, i in events[event])
            if len(text) > _MAX_INJECTION_ENTRY_CHARS:
                return hits
            # Avoid copying another fragment's topics, persona summary or date.
            result.append({"content": text, "metadata": {}, "score": hit["score"]})
    return result


class PluginOrganize:
    def __init__(self, plugin: Any, recall: Any):
        self.plugin = plugin
        self.recall = recall
        self._active: dict[tuple[str, str], int] = {}

    async def pending(self, *, grant, origin, cursor=None, limit=20):
        return await self._run("pending", grant, origin, cursor, limit)

    async def candidates(self, source_id, part, *, grant, origin, limit=5):
        return await self._run("candidates", grant, origin, source_id, part, limit)

    async def publish(self, revision, request_id, groups, *, grant, origin):
        return await self._run("publish", grant, origin, revision, request_id, groups)

    async def undo(self, revision, batch, *, grant, origin):
        return await self._run("undo", grant, origin, revision, batch)

    async def _run(self, method, grant, origin, *args):
        plugin = self.plugin
        if plugin._terminating or not plugin.initializer.is_initialized:
            raise ServiceUnavailableError("LivingMemory is not ready")
        api = plugin.page_api.external_handler.get_service()
        key = await api.authorize_organizer(grant, write=method in ("publish", "undo"))
        event = self.recall._event(key, origin)
        if MessageSession.from_str(origin).message_type != MessageType.FRIEND_MESSAGE:
            raise PermissionError("private conversations only")
        access = await resolve_event_memory_access(
            plugin.config_manager, plugin.context, event
        )
        persona = access.persona_id
        if (
            not access.allowed
            or not persona
            or key.allowed_personas != [persona]
            or key.allowed_scopes != [origin]
            or not access.scope
            or access.scope.startswith(PLATFORM_SCOPE_PREFIX)
        ):
            raise PermissionError("unavailable scope")
        engine = api.memory_engine
        with adapter_access(plugin.config_manager, origin.partition(":")[0]):
            rows = await engine.recall_service._get_recent_memory_results(
                201, access.scope, persona, origin=origin
            )
            if len(rows) > 200:
                raise ValueError("scope exceeds the organization preview limit")
            live = await engine.agentic_service._apply_agentic_atom_policy(rows)
        sources = tuple(
            _source(r.doc_id, r.content, r.metadata)
            for r in reversed(live)
            if _visible(r.metadata, origin, persona)
            and r.metadata.get("disclosed", True)
            and not r.metadata.get("retrieved_atom_ids")
            and not r.metadata.get("atom_types")
        )
        bound = Access(_scope(key, origin, persona), sources, automatic=True)
        path = Path(engine.db_path).resolve().as_uri() + "?mode=rw"

        def run():
            with closing(sqlite3.connect(path, uri=True, timeout=1)) as db:

                def check(*_):
                    row = db.execute(
                        "SELECT scopes,allowed_scopes,allowed_personas FROM external_api_keys "
                        "WHERE id=? AND key_hash=? AND revoked_at IS NULL",
                        (key.id, key.key_hash),
                    ).fetchone()
                    if (
                        plugin._terminating
                        or not row
                        or [json.loads(s) for s in row]
                        != [["plugin:organize"], [origin], [persona]]
                    ):
                        raise PermissionError("revoked organization grant")
                    return bound

                def validate():
                    check()
                    _validate_sources(db, sources, origin, persona)

                validate()
                store = OrganizeStore(db, before_write=validate)
                service = OrganizeService(store, check, RLock())
                result = getattr(service, method)(grant, origin, *args)
                if method == "pending":
                    result["batch"] = store.load(bound.scope)[0]
                return result

        result = await asyncio.to_thread(run)
        if method in ("publish", "undo"):
            self._active[origin, persona] = key.id
        elif method == "pending" and result["batch"]:
            self._active.setdefault((origin, persona), key.id)
        return result

    async def project(self, origin, persona, hits):
        key_id = self._active.get((origin, persona))
        if key_id is None:
            return hits
        try:
            api = self.plugin.page_api.external_handler.get_service()
            key = await api.store.get_key(key_id)
            if (
                key is None
                or key.revoked
                or key.scopes != ["plugin:organize"]
                or key.allowed_scopes != [origin]
                or key.allowed_personas != [persona]
            ):
                self._active.pop((origin, persona), None)
                return hits
            rows = await api.memory_engine.db_connection.execute_fetchall(
                "SELECT payload FROM organize_revisions WHERE scope=? ORDER BY revision DESC LIMIT 1",
                (_scope(key, origin, persona),),
            )
            if rows and rows[0][0]:
                return _project_hits(hits, rows[0][0], origin, persona)
        except Exception:
            logger.warning("Organization unavailable, keeping original recall")
        return hits

"""Reference grouping within one authorized snapshot.

The host owns the lock and supplies the complete, currently eligible snapshot
after checking the dedicated organization grant on every call. No SQL access to
documents, index writes, generated prose or client-supplied owner information.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from threading import RLock
from uuid import uuid4

from ..storage.organize_store import OrganizeStore


@dataclass(frozen=True)
class Source:
    key: int
    version: str
    parts: tuple[str, ...] = field(repr=False)

    @property
    def stamp(self):
        return _digest([self.version, self.parts])


@dataclass(frozen=True)
class Access:
    scope: str
    sources: tuple[Source, ...]
    automatic: bool = False


def _digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _limit(n):
    if type(n) is not int or not 1 <= n <= 20:
        raise ValueError("limit")


def _project(sources, payload):
    """Invalidate connected events when a mixed source changes or disappears."""
    live = {d.key: d for d in sources}
    events = json.loads(payload or "{}")
    bad = {
        k
        for refs in events.values()
        for k, v, _ in refs
        if k not in live or live[k].stamp != v
    }
    while True:
        rejected = [
            e for e, refs in events.items() if any(k in bad for k, _, _ in refs)
        ]
        if not rejected:
            break
        for e in rejected:
            bad.update(k for k, _, _ in events.pop(e))
    covered = {k for refs in events.values() for k, _, _ in refs}
    return events, {k: d for k, d in live.items() if k not in covered}


class OrganizeService:
    def __init__(
        self, store: OrganizeStore, authorize: Callable[[str, str], Access], lock: RLock
    ):
        self.store = store
        self.authorize = authorize
        self.lock = lock

    def _state(self, grant, origin, write=False):
        auth = self.authorize(grant, origin)
        if not auth.scope or (write and auth.automatic is not True):
            raise PermissionError("organization grant required")
        rev, payload = self.store.load(auth.scope)
        manifest = [[d.key, d.version, _digest(d.parts)] for d in auth.sources]
        if len({d.key for d in auth.sources}) != len(manifest) or any(
            not d.version or not d.parts or not all(d.parts) for d in auth.sources
        ):
            raise ValueError("invalid trusted snapshot")
        stamp = _digest([auth.scope, origin, rev, manifest])
        events, pending = _project(auth.sources, payload)
        return auth, rev, stamp, events, pending

    def pending(self, grant, origin, cursor=None, limit=20):
        _limit(limit)
        with self.lock:
            _, _, stamp, _, pending = self._state(grant, origin)
            offset = 0
            if cursor is not None:
                if type(cursor) is not list or len(cursor) != 2 or cursor[0] != stamp:
                    raise ValueError("restart pagination")
                offset = cursor[1]
                if type(offset) is not int or not 0 < offset < len(pending):
                    raise ValueError("cursor")
            page = list(pending.values())[offset : offset + limit]
            end = offset + len(page)
            return {
                "revision": stamp,
                "next": [stamp, end] if end < len(pending) else None,
                "items": [
                    {"id": d.key, "version": d.version, "parts": list(d.parts)}
                    for d in page
                ],
            }

    def _render(self, auth, events):
        live = {d.key: d for d in auth.sources}
        order = {k: i for i, k in enumerate(live)}
        return {
            e: "".join(
                live[k].parts[i]
                for k, _, i in sorted(refs, key=lambda r: (order[r[0]], r[2]))
            )
            for e, refs in events.items()
        }

    def candidates(self, grant, origin, source_id, part, limit=5):
        """Synthetic overlap score. Only suggest targets, never auto-link."""
        _limit(limit)
        with self.lock:
            auth, _, stamp, events, pending = self._state(grant, origin)
            if type(source_id) is not int or source_id not in pending:
                raise ValueError("unavailable source")
            parts = pending[source_id].parts
            if type(part) is not int or not 0 <= part < len(parts):
                raise ValueError("unavailable fragment")
            query = set(parts[part])
            hits = []
            for e, text in self._render(auth, events).items():
                overlap = sum(c.isalnum() for c in query.intersection(text))
                if overlap:
                    hits.append((overlap, e, text[:120]))
            return {
                "revision": stamp,
                "items": [
                    {"event": e, "text": text}
                    for _, e, text in sorted(hits, reverse=True)[:limit]
                ],
            }

    def recall(self, grant, origin):
        """Inspect the active extractive view, not a ranked search."""
        with self.lock:
            auth, rev, stamp, events, pending = self._state(grant, origin)
            return {
                "revision": stamp,
                "batch": rev,
                "events": self._render(auth, events),
                "raw": {k: "".join(d.parts) for k, d in pending.items()},
            }

    def publish(self, grant, origin, revision, request_id, groups):
        """Groups are [target, [[document ID, zero-based part index], ...]].

        None creates a cross-document event. "standalone" keeps one contiguous
        fact. Existing event IDs explicitly append new references.
        """
        if type(request_id) is not str or not 1 <= len(request_id) <= 128:
            raise ValueError("request ID")
        if type(groups) is not list or not 1 <= len(groups) <= 256:
            raise ValueError("groups")
        groups = json.loads(json.dumps(groups, allow_nan=False))
        with self.lock:
            auth, rev, stamp, events, pending = self._state(grant, origin, True)
            fingerprint = _digest([origin, revision, groups])
            done = self.store.lookup(auth.scope, request_id, fingerprint)
            if done is not None:
                return done
            if stamp != revision:
                raise ValueError("stale review")
            used, targets = set(), set()
            for group in groups:
                if type(group) is not list or len(group) != 2:
                    raise ValueError("group")
                target, refs = group
                new_event = target is None
                standalone = target == "standalone"
                if new_event or standalone:
                    target = uuid4().hex
                    events[target] = []
                elif (
                    type(target) is not str or target not in events or target in targets
                ):
                    raise ValueError("unknown or repeated target")
                targets.add(target)
                if type(refs) is not list or not refs or len(used) + len(refs) > 256:
                    raise ValueError("references")
                for ref in refs:
                    if (
                        type(ref) is not list
                        or len(ref) != 2
                        or any(type(n) is not int for n in ref)
                    ):
                        raise ValueError("reference")
                    k, i = ref
                    if (
                        k not in pending
                        or not 0 <= i < len(pending[k].parts)
                        or (k, i) in used
                    ):
                        raise ValueError("unknown or duplicate fragment")
                    used.add((k, i))
                    events[target].append([k, pending[k].stamp, i])
                if new_event and len({k for k, _ in refs}) < 2:
                    raise ValueError("expected multiple documents")
                if standalone and any(
                    k != refs[0][0] or i != refs[0][1] + j
                    for j, (k, i) in enumerate(refs)
                ):
                    raise ValueError("expected a single contiguous fact")
            keys = {k for k, _ in used}
            if len(keys) > 20 or len(used) != sum(len(pending[k].parts) for k in keys):
                raise ValueError("incomplete coverage")
            order = {d.key: i for i, d in enumerate(auth.sources)}
            for target in targets:
                events[target].sort(key=lambda r: (order[r[0]], r[2]))
            # The prototype's entire index is the materialized extractive view.
            self._render(auth, events)
            if self._state(grant, origin, True)[2] != stamp:
                raise ValueError("changed during preparation")
            return self.store.commit(
                auth.scope, rev, request_id, fingerprint, json.dumps(events)
            )

    def undo(self, grant, origin, revision, batch):
        with self.lock:
            auth, rev, stamp, _, _ = self._state(grant, origin, True)
            if stamp != revision or type(batch) is not int or batch != rev:
                raise ValueError("stale undo")
            return self.store.undo(auth.scope, rev)

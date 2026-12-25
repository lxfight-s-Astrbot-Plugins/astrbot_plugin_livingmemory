"""Append-only ledger for caller-supplied source-reference JSON."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class OrganizeStore:
    """Use a dedicated, caller-owned SQLite connection for scoped revisions."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        self._db = connection
        self._before_write = before_write
        connection.execute(
            """CREATE TABLE IF NOT EXISTS organize_revisions (
                scope TEXT NOT NULL,
                revision INTEGER NOT NULL,
                request_id TEXT,
                fingerprint TEXT,
                payload TEXT NOT NULL,
                PRIMARY KEY (scope, revision),
                UNIQUE (scope, request_id)
            )"""
        )

    @contextmanager
    def _write(self) -> Iterator[None]:
        if self._db.in_transaction:
            raise ValueError("OrganizeStore requires an idle connection")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            if self._before_write is not None:
                self._before_write()
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def load(self, scope: str) -> tuple[int, str]:
        """Return the latest revision and payload, or the empty initial state."""
        row = self._db.execute(
            """SELECT revision, payload FROM organize_revisions
               WHERE scope = ? ORDER BY revision DESC LIMIT 1""",
            (scope,),
        ).fetchone()
        return (row[0], row[1]) if row else (0, "")

    def lookup(self, scope: str, request_id: str, fingerprint: str) -> int | None:
        """Return the original revision for a matching request, if recorded."""
        if request_id is None:
            raise ValueError("A request ID is required")
        prior = self._db.execute(
            """SELECT revision, fingerprint FROM organize_revisions
               WHERE scope = ? AND request_id = ?""",
            (scope, request_id),
        ).fetchone()
        if prior is None:
            return None
        if prior[1] != fingerprint:
            raise ValueError("Request fingerprint conflict")
        return prior[0]

    def commit(
        self, scope: str, expected: int, request_id: str, fingerprint: str, payload: str
    ) -> int:
        """Append a revision or return the original revision on a matching retry."""
        with self._write():
            prior = self.lookup(scope, request_id, fingerprint)
            if prior is not None:
                return prior
            revision, _ = self.load(scope)
            if revision != expected:
                raise ValueError("Revision conflict")
            self._db.execute(
                """INSERT INTO organize_revisions
                   (scope, revision, request_id, fingerprint, payload)
                   VALUES (?, ?, ?, ?, ?)""",
                (scope, revision + 1, request_id, fingerprint, payload),
            )
            return revision + 1

    def undo(self, scope: str, expected: int) -> int:
        """Restore the state before the latest commit. A NULL request marks undo."""
        with self._write():
            rows = self._db.execute(
                """SELECT revision, request_id, payload FROM organize_revisions
                   WHERE scope = ? ORDER BY revision DESC LIMIT 2""",
                (scope,),
            ).fetchall()
            if not rows or rows[0][1] is None:
                raise ValueError("Nothing to undo")
            revision = rows[0][0]
            if revision != expected:
                raise ValueError("Revision conflict")
            payload = rows[1][2] if len(rows) == 2 else ""
            self._db.execute(
                """INSERT INTO organize_revisions (scope, revision, payload)
                   VALUES (?, ?, ?)""",
                (scope, revision + 1, payload),
            )
            return revision + 1

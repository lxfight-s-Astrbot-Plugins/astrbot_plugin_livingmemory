"""Exercise the organization ledger using synthetic in-memory databases."""

import sqlite3
import unittest
from contextlib import closing

from astrbot_plugin_livingmemory.storage.organize_store import OrganizeStore


class TestOrganizeStore(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.store = OrganizeStore(self.db)

    def test_scope_isolation_and_conflicts(self) -> None:
        store = self.store
        self.assertEqual(store.load("a"), (0, ""))
        self.assertIsNone(store.lookup("a", "r", "f"))
        self.assertEqual(store.commit("a", 0, "r", "f", "[1]"), 1)
        self.assertEqual(store.commit("b", 0, "r", "g", "[2]"), 1)
        with self.assertRaises(ValueError):
            store.lookup("a", "r", "g")
        with self.assertRaises(ValueError):
            store.commit("a", 1, "r", "g", "[2]")
        with self.assertRaises(ValueError):
            store.commit("a", 0, "new", "h", "[3]")
        with self.assertRaises(ValueError):
            store.undo("a", 0)
        self.assertIsNone(store.lookup("a", "new", "h"))
        self.assertEqual(store.load("a"), (1, "[1]"))
        self.assertEqual(store.load("b"), (1, "[2]"))
        self.assertFalse(self.db.in_transaction)

    def test_undo_once_per_commit(self) -> None:
        store = self.store
        with self.assertRaises(ValueError):
            store.undo("a", 0)
        store.commit("a", 0, "r", "f", "[1]")
        self.assertEqual(store.undo("a", 1), 2)
        self.assertEqual(store.load("a"), (2, ""))
        with self.assertRaises(ValueError):
            store.undo("a", 2)
        self.assertEqual(store.commit("a", 2, "s", "g", "[2]"), 3)
        self.assertEqual(store.undo("a", 3), 4)
        self.assertEqual(store.load("a"), (4, ""))

    def test_replay_after_undo_and_database_restore(self) -> None:
        self.store.commit("a", 0, "r", "f", "[1]")
        self.store.commit("a", 1, "s", "g", "[2]")
        self.store.undo("a", 2)
        self.assertFalse(self.db.in_transaction)
        with closing(sqlite3.connect(":memory:")) as restored:
            self.db.backup(restored)
            store = OrganizeStore(restored)
            self.assertEqual(store.lookup("a", "s", "g"), 2)
            self.assertEqual(store.commit("a", 1, "s", "g", "[2]"), 2)
            self.assertEqual(store.load("a"), (3, "[1]"))
            with self.assertRaises(ValueError):
                store.undo("a", 3)

    def test_failed_write_rolls_back_request_and_revision(self) -> None:
        self.db.execute(
            """CREATE TEMP TRIGGER fail_write AFTER INSERT ON organize_revisions
               BEGIN SELECT RAISE(FAIL, 'injected failure'); END"""
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.commit("a", 0, "r", "f", "[1]")
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(self.store.load("a"), (0, ""))
        self.assertIsNone(self.store.lookup("a", "r", "f"))

    def test_caller_transaction_is_untouched(self) -> None:
        self.db.execute("CREATE TABLE unrelated (value INTEGER)")
        self.db.execute("INSERT INTO unrelated VALUES (1)")
        store = OrganizeStore(self.db)
        with self.assertRaises(ValueError):
            store.commit("a", 0, "r", "f", "[1]")
        with self.assertRaises(ValueError):
            store.undo("a", 0)
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute("SELECT * FROM unrelated").fetchall(), [(1,)])
        self.db.rollback()
        self.assertEqual(self.db.execute("SELECT * FROM unrelated").fetchall(), [])
        self.assertEqual(store.load("a"), (0, ""))

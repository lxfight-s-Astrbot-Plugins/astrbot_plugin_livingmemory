"""Only synthetic fragments and a temporary database, no plugin runtime."""

import sqlite3
from contextlib import closing
from threading import RLock

import pytest

from astrbot_plugin_livingmemory.core.organize_service import (
    Access,
    OrganizeService,
    Source,
)
from astrbot_plugin_livingmemory.storage.organize_store import OrganizeStore

ARGS = ("organizer", "private-a")
GROUPS = [[None, [[1, 0], [2, 0]]], ["standalone", [[1, 1]]]]


class Host:
    def __init__(self):
        self.sources = [
            Source(1, "a", ("订了蓝杯。", "明天去看展。")),
            Source(2, "b", ("蓝杯到货。",)),
        ]
        self.automatic = True
        self.allowed = True

    def __call__(self, grant, origin):
        if (grant, origin) != ARGS or not self.allowed:
            raise PermissionError
        return Access("owner-a", tuple(self.sources), self.automatic)


@pytest.fixture
def example():
    host = Host()
    with closing(sqlite3.connect(":memory:")) as db:
        yield host, OrganizeService(OrganizeStore(db), host, RLock())


def test_publish_continue_restart_and_undo(tmp_path):
    path = tmp_path / "example.sqlite"
    host = Host()
    with closing(sqlite3.connect(path)) as db:
        service = OrganizeService(OrganizeStore(db), host, RLock())
        rev = service.pending(*ARGS)["revision"]
        batch = service.publish(*ARGS, rev, "r1", GROUPS)
        assert service.publish(*ARGS, rev, "r1", GROUPS) == batch
        with pytest.raises(ValueError):
            service.publish(*ARGS, rev, "r1", GROUPS[:1])
        assert not service.pending(*ARGS)["items"]
        assert "蓝杯" not in service.store.load("owner-a")[1]
    with closing(sqlite3.connect(path)) as db:
        service = OrganizeService(OrganizeStore(db), host, RLock())
        initial = service.recall(*ARGS)
        assert not initial["raw"]
        assert set(initial["events"].values()) == {
            "订了蓝杯。蓝杯到货。",
            "明天去看展。",
        }
        host.sources.append(Source(3, "c", ("蓝杯退货。",)))
        assert service.recall(*ARGS)["raw"] == {3: "蓝杯退货。"}
        candidates = service.candidates(*ARGS, 3, 0)
        target = candidates["items"][0]["event"]
        groups = [[target, [[3, 0]]]]
        b = service.publish(*ARGS, candidates["revision"], "r2", groups)
        after = service.recall(*ARGS)
        assert after["events"][target] == "订了蓝杯。蓝杯到货。蓝杯退货。"
        assert len(after["events"]) == 2 and not after["raw"]
        service.undo(*ARGS, after["revision"], b)
        assert service.recall(*ARGS)["events"] == initial["events"]
        assert service.publish(*ARGS, candidates["revision"], "r2", groups) == b
        assert service.recall(*ARGS)["raw"] == {3: "蓝杯退货。"}


def test_no_switch_on_uncovered_or_duplicate_fragments(example):
    _, service = example
    start = service.recall(*ARGS)
    for bad in (GROUPS[:1], GROUPS * 2, [[None, [[True, 0]]]], [["fake", [[2, 0]]]]):
        with pytest.raises(ValueError):
            service.publish(*ARGS, start["revision"], "invalid", bad)
        assert service.recall(*ARGS) == start


def test_paging_and_permission_change(example, monkeypatch):
    host, service = example
    host.sources.extend(Source(i, str(i), ("独立记录",)) for i in range(3, 22))
    page = service.pending(*ARGS)
    assert len(page["items"]) == 20
    assert service.pending(*ARGS, page["next"])["items"][0]["id"] == 21
    with pytest.raises(PermissionError):
        service.pending("read-only", ARGS[1])
    with pytest.raises(PermissionError):
        service.pending(ARGS[0], "private-b")
    host.automatic = False
    with pytest.raises(PermissionError):
        service.publish(*ARGS, page["revision"], "r", GROUPS)
    host.automatic = True
    host.sources.pop()
    with pytest.raises(ValueError):
        service.pending(*ARGS, page["next"])
    rev = service.pending(*ARGS)["revision"]

    def revoke(*args):
        host.allowed = False

    monkeypatch.setattr(service, "_render", revoke)
    with pytest.raises(PermissionError):
        service.publish(*ARGS, rev, "r", GROUPS)
    assert service.store.load("owner-a") == (0, "")


def test_mixed_source_withdrawal_and_undo(example):
    host, service = example
    batch = service.publish(*ARGS, service.pending(*ARGS)["revision"], "a", GROUPS)
    previous = service.recall(*ARGS)
    host.sources.pop(0)
    current = service.recall(*ARGS)
    assert not current["events"] and current["raw"] == {2: "蓝杯到货。"}
    with pytest.raises(ValueError):
        service.undo(*ARGS, previous["revision"], batch)
    service.undo(*ARGS, current["revision"], batch)
    assert service.recall(*ARGS)["raw"] == current["raw"]


def test_standalone_clause_order_and_reused_document_id(example):
    host, service = example
    rev = service.pending(*ARGS)["revision"]
    with pytest.raises(ValueError):
        service.publish(*ARGS, rev, "bad", [["standalone", [[1, 1], [1, 0]]]])
    service.publish(*ARGS, rev, "ok", GROUPS)
    host.sources[0] = Source(1, "a", ("不同的内容。",))
    restored = service.recall(*ARGS)
    assert not restored["events"]
    assert restored["raw"] == {1: "不同的内容。", 2: "蓝杯到货。"}

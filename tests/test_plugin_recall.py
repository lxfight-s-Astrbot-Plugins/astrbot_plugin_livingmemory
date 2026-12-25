"""Plugin service contract with a real registry, FAISS and SQLite."""

import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio

from astrbot.api.star import ServiceUnavailableError
from astrbot.core.platform.astr_message_event import (
    AstrBotMessage,
    AstrMessageEvent,
    MessageType,
    PlatformMetadata,
    event_context,
)
from astrbot.core.star.plugin_service import PluginServiceRegistry
from astrbot.core.star.star import StarMetadata
from astrbot.core.utils.plugin_scope import plugin_scope
from astrbot_plugin_livingmemory.core.memory_scope import GLOBAL_MEMORY_SCOPE
from tests.test_external_api_routes import _patch_request, _request
from tests.test_plugin_blackbox import _boot_plugin, _HostContext

ORIGIN = "host:FriendMessage:alice"
OTHER = "host:FriendMessage:bob"


@pytest_asyncio.fixture
async def service(monkeypatch, tmp_path):
    registry = PluginServiceRegistry()
    owner = StarMetadata(author="lxfight", name="astrbot_plugin_livingmemory")
    monkeypatch.setattr(_HostContext, "service", registry, raising=False)
    with plugin_scope(owner.plugin_id), registry._lifecycle(owner):
        plugin, host = await _boot_plugin(monkeypatch, tmp_path)
    host.get_config = lambda **kw: {
        "agent": {"runtime": "astrbot", "config": {"persona": {"persona_id": "tea"}}}
    }
    host.get_platform_inst = lambda name: SimpleNamespace(
        meta=lambda: PlatformMetadata("test", "", name)
    )
    client = await registry.require(owner.plugin_id, "memory-recall", timeout=0)
    try:
        yield plugin, client
    finally:
        registry._remove(owner)
        await plugin.terminate()
        with pytest.raises(ServiceUnavailableError):
            await client.recent(grant="unused")


async def create_grant(plugin, **options):
    with _patch_request(
        _request(json_body={"name": "demo", "mode": "plugin", **options})
    ):
        data = await plugin.page_api.external_create_key()
        assert data["status"] == "ok", data
        return data["data"]


def message():
    msg = AstrBotMessage()
    msg.type = MessageType.FRIEND_MESSAGE
    msg.message = []
    return AstrMessageEvent("tea", msg, PlatformMetadata("test", "", "host"), "alice")


@pytest.mark.asyncio
async def test_read_only_service_excludes_other_origins_private_and_retired(service):
    plugin, client = service
    grant = (await create_grant(plugin))["token"]
    engine = plugin.initializer.memory_engine
    ids = []
    for label, metadata in [
        ("green", {}),
        ("other", {"source_session_id": OTHER}),
        ("hidden", {"visibility": "private"}),
        ("old", {"superseded_by": 1}),
        ("gone", {"status": "archived"}),
        ("expired", {"atom_types": ["factual"]}),
        ("combined", {"consolidated_from": [1, 2]}),
        ("merged", {"dedup_merge_count": 1}),
        ("another", {"adapter_id": "other"}),
        ("wrong", {"persona_id": "other"}),
    ]:
        doc_id = await engine.add_memory(
            "tea " + label,
            GLOBAL_MEMORY_SCOPE,
            persona_id="tea",
            metadata={"source_session_id": ORIGIN, **metadata},
        )
        ids.append(doc_id)
    with event_context(message()):
        recent = await client.recent(grant=grant)
        hits = await client.search("tea", grant=grant)
        assert await client.resolve(ids, grant=grant) == recent
        with pytest.raises(PermissionError):
            await client.recent(grant=grant, origin=OTHER)
    assert [row["text"] for row in recent] == ["tea green"]
    assert [row["text"] for row in hits] == ["tea green"]
    assert recent[0]["score"] is None and isinstance(hits[0]["score"], float)
    assert set(hits[0]["metadata"]) == {"importance", "create_time"}


@pytest.mark.asyncio
async def test_resolve_by_id_ignores_recency_and_omits_missing(service):
    plugin, client = service
    grant = (await create_grant(plugin))["token"]
    engine = plugin.initializer.memory_engine
    ids = [
        await engine.add_memory(
            f"note {i}",
            GLOBAL_MEMORY_SCOPE,
            persona_id="tea",
            metadata={"source_session_id": ORIGIN},
        )
        for i in range(21)
    ]
    with event_context(message()):
        selected = [ids[0], ids[-1], ids[1]]
        rows = await client.resolve([*selected, 2**63 - 1], grant=grant)
        assert [row["id"] for row in rows] == selected
        assert all(row["score"] is None for row in rows)
        assert len(await client.resolve(ids[:20], grant=grant)) == 20
        for invalid in ([], ids, [1, 1], [-1], [0], [True], [1.0], ["1"], [2**63]):
            with pytest.raises(ValueError):
                await client.resolve(invalid, grant=grant)


@pytest.mark.asyncio
async def test_background_grant_binds_origin_and_obeys_live_policy(service):
    plugin, client = service
    grant = (
        await create_grant(
            plugin, mode="background", allowed_scopes=[ORIGIN], allowed_personas=["tea"]
        )
    )["token"]
    await plugin.initializer.memory_engine.add_memory(
        "hello",
        GLOBAL_MEMORY_SCOPE,
        persona_id="tea",
        metadata={"source_session_id": ORIGIN},
    )
    recent = await client.recent(grant=grant, origin=ORIGIN)
    assert recent[0]["text"] == "hello"
    ids = [recent[0]["id"]]
    assert await client.resolve(ids, grant=grant, origin=ORIGIN) == recent
    with pytest.raises(PermissionError):
        await client.resolve(ids, grant=grant, origin=OTHER)
    with pytest.raises(PermissionError):
        await client.recent(grant=grant, origin=OTHER)
    with event_context(message()), pytest.raises(PermissionError):
        await client.recent(grant=grant, origin=ORIGIN)
    plugin.config_manager.get_section("filtering_settings")["group_blacklist"] = ORIGIN
    with pytest.raises(PermissionError):
        await client.resolve(ids, grant=grant, origin=ORIGIN)
    with pytest.raises(PermissionError):
        await client.recent(grant=grant, origin=ORIGIN)


@pytest.mark.asyncio
async def test_grant_is_independent_of_http_and_revocable(service):
    plugin, client = service
    api = plugin.page_api.external_handler.get_service()
    assert not api.enabled
    data = await create_grant(plugin)
    grant = data["token"]
    with pytest.raises(PermissionError):
        await client.recent(grant=grant, origin=ORIGIN)
    _, http = await api.create_key("http", scopes=["read"])
    with _patch_request(_request(json_body={"id": data["key"]["id"]})):
        result = await plugin.page_api.external_list_keys()
        assert [k["name"] for k in result["data"]["keys"]] == ["demo"]
    plugin.config_manager.get_section("external_api")["enabled"] = True
    response = await api.dispatch(
        "health", headers={"Authorization": "Bearer " + grant}
    )
    assert response.status_code == 403
    with event_context(message()):
        with pytest.raises(PermissionError):
            await client.recent(grant=http)
        assert await client.recent(grant=grant) == []
        await api.revoke_key(data["key"]["id"])
        with pytest.raises(PermissionError):
            await client.resolve([1], grant=grant)
        with pytest.raises(PermissionError):
            await client.recent(grant=grant)


@pytest.mark.asyncio
async def test_unload_during_recall_releases_reader_not_consumer(tmp_path, monkeypatch):
    registry = PluginServiceRegistry()
    owner = StarMetadata(author="lxfight", name="astrbot_plugin_livingmemory")
    monkeypatch.setattr(_HostContext, "service", registry, raising=False)

    async def load():
        with plugin_scope(owner.plugin_id), registry._lifecycle(owner):
            plugin, host = await _boot_plugin(monkeypatch, tmp_path)
        host.get_config = lambda **kw: {"agent": {"config": {"persona_id": "tea"}}}
        return (
            plugin,
            host,
            await registry.require(owner.plugin_id, "memory-recall", timeout=0),
        )

    plugin, host, client = await load()
    grant = (await create_grant(plugin))["token"]
    await plugin.initializer.memory_engine.add_memory(
        "tea green",
        GLOBAL_MEMORY_SCOPE,
        persona_id="tea",
        metadata={"source_session_id": ORIGIN},
    )
    started = asyncio.Event()
    release = asyncio.Event()
    original = host.embedding.get_embedding

    async def wait_embedding(text):
        started.set()
        await release.wait()
        return await original(text)

    async def consume():
        try:
            await client.search("tea", grant=grant)
        except ServiceUnavailableError:
            return "unloaded"

    monkeypatch.setattr(host.embedding, "get_embedding", wait_embedding)
    with event_context(message()):
        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            registry._remove(owner)
            await plugin.terminate()
            assert task.done()
            assert await task == "unloaded"
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
        fresh, _, second = await load()
        try:
            with pytest.raises(ServiceUnavailableError):
                await client.recent(grant=grant)
            assert (await second.recent(grant=grant))[0]["text"] == "tea green"
        finally:
            registry._remove(owner)
            await fresh.terminate()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["recent", "search"])
async def test_origin_filter_precedes_candidate_limit(service, method):
    plugin, client = service
    grant = (await create_grant(plugin))["token"]
    engine = plugin.initializer.memory_engine
    target = await engine.add_memory(
        "tea green",
        GLOBAL_MEMORY_SCOPE,
        persona_id="tea",
        metadata={"source_session_id": ORIGIN},
    )
    for i in range(18):
        await engine.add_memory(
            "tea",
            GLOBAL_MEMORY_SCOPE,
            persona_id="tea",
            metadata={"source_session_id": OTHER},
        )
    for i in range(4):
        await engine.add_memory(
            "tea",
            GLOBAL_MEMORY_SCOPE,
            persona_id="tea",
            metadata={"source_session_id": ORIGIN, "consolidated_from": [1, 2]},
        )
    with event_context(message()):
        for limit in (1, 5, 20):
            args = ("tea",) if method == "search" else ()
            rows = await getattr(client, method)(*args, grant=grant, limit=limit)
            assert [row["id"] for row in rows] == [target]

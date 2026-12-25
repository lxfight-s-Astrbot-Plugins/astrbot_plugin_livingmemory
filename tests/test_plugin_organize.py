"""Public registry, SQLite/FAISS and real injection with deterministic providers."""

from types import SimpleNamespace

import pytest

from astrbot_plugin_livingmemory.core.memory_scope import GLOBAL_MEMORY_SCOPE
from tests.test_plugin_blackbox import _Event
from tests.test_plugin_recall import ORIGIN, OTHER, create_grant
from tests import test_plugin_recall

service = test_plugin_recall.service


async def injected(plugin):
    event = _Event(ORIGIN)
    event.sender_id = "alice"
    req = SimpleNamespace(prompt="what tea do I like", extra_user_content_parts=[])
    await plugin.handle_memory_recall(event, req)
    return "".join(part.text for part in req.extra_user_content_parts)


@pytest.mark.asyncio
async def test_organize_changes_injection_and_can_be_undone(service):
    plugin, reader = service
    client = await plugin.context.service.require(
        "lxfight/astrbot_plugin_livingmemory", "memory-organize", timeout=0
    )
    engine = plugin.initializer.memory_engine

    async def add(text):
        return await engine.add_memory(
            text,
            GLOBAL_MEMORY_SCOPE,
            persona_id="tea",
            metadata={"source_session_id": ORIGIN},
        )

    a = await add("tea jasmine。tea spare mug。")
    b = await add("tea oolong。")
    before = await injected(plugin)
    assert before.count("记忆 #") == 2, before
    opts = dict(allowed_scopes=[ORIGIN], allowed_personas=["tea"])
    read = (await create_grant(plugin, mode="background", **opts))["token"]
    grant = await create_grant(plugin, mode="organize", name="organizer", **opts)
    args = dict(origin=ORIGIN, grant=grant["token"])
    with pytest.raises(PermissionError):
        await client.pending(grant=read, origin=ORIGIN)
    with pytest.raises(PermissionError):
        await reader.recent(**args)
    with pytest.raises(PermissionError):
        await reader.resolve([a, b], **args)
    read_args = dict(grant=read, origin=ORIGIN)
    originals = await reader.resolve([b, a], **read_args)
    assert [item["text"] for item in originals] == [
        "tea oolong。",
        "tea jasmine。tea spare mug。",
    ]
    with pytest.raises(PermissionError):
        await client.pending(grant=grant["token"], origin=OTHER)
    page = await client.pending(**args, limit=1)
    assert page["next"]
    assert len((await client.pending(**args, cursor=page["next"]))["items"]) == 1
    groups = [[None, [[a, 0], [b, 0]]], ["standalone", [[a, 1]]]]
    with pytest.raises(ValueError):
        await client.publish(page["revision"], "bad", groups[:1], **args)
    assert await injected(plugin) == before
    batch = await client.publish(page["revision"], "first", groups, **args)
    assert await client.publish(page["revision"], "first", groups, **args) == batch
    current = await client.pending(**args)
    assert current["items"] == []
    assert await reader.resolve([b, a], **read_args) == originals
    after = await injected(plugin)
    assert "tea jasmine。tea oolong。" in after, after
    assert after.count("tea spare mug。") == 1
    assert after.count("tea jasmine。") == 1
    assert after.count("tea oolong。") == 1
    assert await injected(plugin) == after
    await client.undo(current["revision"], batch, **args)
    assert await injected(plugin) == before
    assert await reader.resolve([b, a], **read_args) == originals
    rev = (await client.pending(**args))["revision"]
    await client.publish(rev, "again", groups, **args)
    c = await add("tea jasmine flowers。")
    assert "tea jasmine flowers。" in await injected(plugin)
    options = await client.candidates(c, 0, **args)
    eid = next(row["event"] for row in options["items"] if "oolong" in row["text"])
    await client.publish(options["revision"], "extend", [[eid, [[c, 0]]]], **args)
    extended = await injected(plugin)
    assert "tea jasmine。tea oolong。tea jasmine flowers。" in extended, extended
    assert extended.count("记忆 #") == 2
    await plugin.page_api.external_handler.get_service().revoke_key(grant["key"]["id"])
    with pytest.raises(PermissionError):
        await client.pending(**args)
    restored = await injected(plugin)
    assert await reader.resolve([b, a], **read_args) == originals
    assert restored.count("记忆 #") == 3
    assert "tea jasmine。tea spare mug。" in restored


@pytest.mark.asyncio
async def test_partial_hits_and_archive_never_expand_a_group(service):
    plugin, _ = service
    client = await plugin.context.service.require(
        "lxfight/astrbot_plugin_livingmemory", "memory-organize", timeout=0
    )
    engine = plugin.initializer.memory_engine
    key = await create_grant(
        plugin, mode="organize", allowed_scopes=[ORIGIN], allowed_personas=["tea"]
    )
    args = dict(origin=ORIGIN, grant=key["token"])

    async def add(text, **meta):
        return await engine.add_memory(
            text,
            GLOBAL_MEMORY_SCOPE,
            persona_id="tea",
            metadata={"source_session_id": ORIGIN, **meta},
        )

    a = await add("tea Monday。")
    b = await add("tea Tuesday。")
    await add("tea hidden。", visibility="private")
    await add("tea another。", source_session_id=OTHER)
    page = await client.pending(**args)
    assert [r["id"] for r in page["items"]] == [a, b]
    await client.publish(page["revision"], "sort", [[None, [[b, 0], [a, 0]]]], **args)
    assert "tea Monday。tea Tuesday。" in await injected(plugin)
    config = plugin.config_manager.get_section("recall_engine")
    config["top_k"] = 1
    partial = await injected(plugin)
    assert partial.count("记忆 #") == 1
    assert "tea Monday。tea Tuesday。" not in partial
    config["top_k"] = 5
    await engine.archive_memories([a])
    visible = await injected(plugin)
    assert "tea Monday" not in visible and "tea Tuesday" in visible
    pending = await client.pending(**args)
    assert [r["id"] for r in pending["items"]] == [b]
    await client.undo(pending["revision"], pending["batch"], **args)
    assert "tea Monday" not in await injected(plugin)

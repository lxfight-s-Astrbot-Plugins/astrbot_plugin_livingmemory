"""Organizer grants are private, independent of HTTP and revocable."""

import pytest

from .external_api_support import bearer
from .test_external_api_routes import _make_api, _patch_request, _request

ORIGIN = "host:FriendMessage:alice"


async def _create(api, **options):
    body = {
        "mode": "organize",
        "name": "organizer",
        "allowed_scopes": [ORIGIN],
        "allowed_personas": ["tea"],
        "write_limit_per_min": 1,
        **options,
    }
    with _patch_request(_request(json_body=body)):
        return await api.external_create_key()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options",
    [
        {"allowed_scopes": None},
        {"allowed_scopes": [ORIGIN, ORIGIN]},
        {"allowed_scopes": ["host:GroupMessage:alice"]},
        {"allowed_scopes": ["host:FriendMessage:"]},
        {"allowed_scopes": ["host:FriendMessage:*"]},
        {"allowed_personas": []},
        {"allowed_personas": ["tea", "coffee"]},
        {"allowed_personas": [None]},
        {"scopes": ["plugin:organize", "read"]},
    ],
)
async def test_reject_unbound_or_mixed_grants(tmp_path, options):
    api, plugin = _make_api(tmp_path, enabled=False)
    plugin.context.service = object()
    assert (await _create(api, **options))["code"] == "invalid_request"
    assert await api.external_handler.get_service().list_keys() == []


@pytest.mark.asyncio
async def test_organizer_grant_lifecycle(tmp_path):
    api, plugin = _make_api(tmp_path, enabled=False)
    plugin.context.service = object()
    service = api.external_handler.get_service()
    service.memory_engine.db_connection = None  # use the store's own SQLite reader
    http, http_token = await service.create_key("http", scopes=["write"])
    data = (await _create(api))["data"]
    grant = data["token"]
    key = data["key"]
    assert key["scopes"] == ["plugin:organize"]
    assert key["mode"] == "organize"
    with _patch_request(_request()):
        assert (await api.external_list_keys())["data"]["keys"] == [key]
        assert (await api.external_revoke_key(str(http.id)))["code"] == "not_found"

    _, reader = await service.create_key("reader", scopes=["plugin:read"])
    for token in (reader, http_token):
        with pytest.raises(PermissionError):
            await service.authorize_organizer(token, write=True)
    with pytest.raises(PermissionError):
        await service.authorize_plugin(grant)
    plugin.config_manager.get_section("external_api")["enabled"] = True
    for action in ("health", "write"):
        assert (
            await service.dispatch(action, headers=bearer(grant))
        ).status_code == 403
    plugin.config_manager.get_section("external_api")["enabled"] = False

    record = await service.authorize_organizer(grant, write=False)
    assert record.allowed_scopes == [ORIGIN] and record.allowed_personas == ["tea"]
    assert (await service.authorize_organizer(grant, write=True)).id == key["id"]
    with pytest.raises(PermissionError, match="rate limit"):
        await service.authorize_organizer(grant, write=True)
    with _patch_request(_request()):
        revoked = await api.external_revoke_key(str(key["id"]))
    assert revoked["data"]["key"]["revoked_at"] is not None
    with pytest.raises(PermissionError, match="revoked"):
        await service.authorize_organizer(grant, write=False)

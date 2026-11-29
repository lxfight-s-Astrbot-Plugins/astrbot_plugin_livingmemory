"""Black-box lifecycle tests for the external HTTP memory API listener."""

from __future__ import annotations

import asyncio

import pytest

from tests.test_plugin_blackbox import CONFIG, _boot_plugin


@pytest.mark.asyncio
async def test_listener_not_started_when_disabled(monkeypatch, tmp_path) -> None:
    cfg = {**CONFIG, "external_api": {"enabled": False, "listen_host": "127.0.0.1"}}
    plugin, _ = await _boot_plugin(monkeypatch, tmp_path, cfg)
    try:
        assert plugin._external_api_server is None
    finally:
        await plugin.terminate()


@pytest.mark.asyncio
async def test_listener_starts_serves_and_stops_on_terminate(
    monkeypatch, tmp_path
) -> None:
    cfg = {
        **CONFIG,
        "external_api": {
            "enabled": True,
            "listen_host": "127.0.0.1",
            "listen_port": 7801,
        },
    }
    # Use ephemeral port 0 so parallel test runs never collide on 7801.
    original_init = __import__(
        "astrbot_plugin_livingmemory.core.base.config_manager",
        fromlist=["ConfigManager"],
    ).ConfigManager.get

    def _ephemeral_port(self, key: str, default=None):
        if key == "external_api.listen_port":
            return 0
        return original_init(self, key, default)

    monkeypatch.setattr(
        "astrbot_plugin_livingmemory.core.base.config_manager.ConfigManager.get",
        _ephemeral_port,
    )

    plugin, _ = await _boot_plugin(monkeypatch, tmp_path, cfg)
    for _ in range(100):
        if plugin._external_api_server is not None:
            break
        await asyncio.sleep(0.02)
    server = plugin._external_api_server
    assert server is not None
    assert server.running is True
    assert server.bound_port > 0

    # Verify the bound TCP listener actually accepts connections.
    reader, writer = await asyncio.open_connection("127.0.0.1", server.bound_port)
    writer.write(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
    await writer.drain()
    response = await asyncio.wait_for(reader.read(4096), timeout=3.0)
    writer.close()
    await writer.wait_closed()
    assert b"LivingMemoryExternalAPI" in response

    await plugin.terminate()
    assert plugin._external_api_server is None
    assert server.running is False

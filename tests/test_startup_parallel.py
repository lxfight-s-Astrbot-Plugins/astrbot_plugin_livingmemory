"""Regression tests for parallel startup I/O in PluginInitializer."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from astrbot_plugin_livingmemory.core.astrbot_compat import Provider
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.plugin_initializer import PluginInitializer


class _DummyProvider(Provider):
    def __init__(self) -> None:
        pass

    def get_current_key(self) -> str:
        return ""

    def set_key(self, key: str) -> None:
        pass

    async def get_models(self):
        return []

    async def text_chat(self, *args, **kwargs):
        return None


@pytest.mark.asyncio
async def test_open_vector_storage_opens_main_and_graph_faiss_concurrently(
    tmp_path: Path, monkeypatch
):
    """主库与图谱向量库在启动期应并行打开，而非串行等待。"""
    from astrbot_plugin_livingmemory.core import plugin_initializer as init_mod

    config_mgr = ConfigManager({"graph_memory": {"enabled": True}})
    initializer = PluginInitializer(
        context=SimpleNamespace(),
        config_manager=config_mgr,
        data_dir=str(tmp_path),
    )
    initializer.embedding_provider = SimpleNamespace()
    initializer.llm_provider = _DummyProvider()

    seen_policies: list[str] = []

    async def fake_resolve_journal_mode(_path, *, preferred_mode="auto"):
        seen_policies.append(preferred_mode)
        return "WAL"

    monkeypatch.setattr(init_mod, "resolve_journal_mode", fake_resolve_journal_mode)
    monkeypatch.setattr(init_mod, "install_async_persist", lambda _storage: None)
    monkeypatch.setattr(initializer, "_load_faiss_vec_db_class", lambda: object)

    both_entered = asyncio.Event()
    entered_count = 0

    async def fake_open_faiss(_cls, doc_path, _index_path):
        nonlocal entered_count
        entered_count += 1
        if entered_count == 2:
            both_entered.set()
        await asyncio.wait_for(both_entered.wait(), timeout=2.0)
        return SimpleNamespace(path=doc_path, embedding_storage=None), False

    monkeypatch.setattr(initializer, "_open_faiss_db", fake_open_faiss)

    storage = await initializer._open_vector_storage()
    assert entered_count == 2
    assert initializer.db is not None
    assert initializer.graph_db is not None
    assert storage["graph_memory_enabled"] is True
    assert seen_policies == ["auto"]

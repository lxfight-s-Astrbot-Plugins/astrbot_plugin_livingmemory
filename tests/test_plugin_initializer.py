"""Black-box tests for PluginInitializer lifecycle, storage wiring, and FAISS guards."""

from __future__ import annotations

import asyncio
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import faiss
import numpy as np
import pytest
import astrbot_plugin_livingmemory.core.plugin_initializer_faiss as faiss_mod
from astrbot.core.provider.entities import LLMResponse, ProviderMeta
from astrbot.core.provider.provider import EmbeddingProvider, Provider
from astrbot_plugin_livingmemory.core.base.config_manager import ConfigManager
from astrbot_plugin_livingmemory.core.base.exceptions import InitializationError
from astrbot_plugin_livingmemory.core.plugin_initializer import PluginInitializer

from tests.integration.test_real_db_end_to_end import _DeterministicLLMProvider


class _RealDimEmbeddingProvider(EmbeddingProvider):
    """Deterministic EmbeddingProvider subclass with configurable vector dimension."""

    def __init__(self, provider_id: str = "emb", dim: int = 8) -> None:
        super().__init__({"id": provider_id, "type": "fake_emb"}, {})
        self._dim = dim

    async def get_embedding(self, text: str) -> list[float]:
        vec = [0.0] * self._dim
        for idx, b in enumerate(text.encode("utf-8")):
            vec[idx % self._dim] += ((b % 31) + 1) / 31.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]

    async def get_embeddings(self, text: list[str]) -> list[list[float]]:
        return [await self.get_embedding(item) for item in text]

    def get_dim(self) -> int:
        return self._dim


class _RealChatProvider(Provider):
    """Minimal Provider subclass delegating to the deterministic local LLM double."""

    def __init__(self, provider_id: str = "llm") -> None:
        super().__init__({"id": provider_id, "type": "fake_chat"}, {})
        self._inner = _DeterministicLLMProvider()

    def meta(self) -> ProviderMeta:
        return ProviderMeta(id=self.provider_config["id"], model="fake", type="fake_chat")

    def get_current_key(self) -> str:
        return "test-key"

    def set_key(self, key: str) -> None:
        self.provider_config["key"] = key

    async def get_models(self) -> list[str]:
        return ["fake"]

    def get_model(self) -> str:
        return "fake"

    async def text_chat(self, *args, **kwargs) -> LLMResponse:
        return await self._inner.text_chat(*args, **kwargs)


class _HostContext:
    """Stub AstrBot Context hosting configurable embedding/chat providers."""

    def __init__(
        self,
        *,
        embeddings: list[EmbeddingProvider] | None = None,
        llms: list[Provider] | None = None,
        by_id: dict[str, object] | None = None,
        using_llm: Provider | None = None,
    ) -> None:
        self._embeddings = list(embeddings or [])
        self._llms = list(llms or [])
        self._by_id = dict(by_id or {})
        self._using_llm = using_llm
        self.platform_manager = SimpleNamespace(get_insts=lambda: [])
        self.provider_manager = SimpleNamespace(inst_map=dict(by_id or {}))

    def get_config(self) -> dict:
        return {"platform": []}

    def get_provider_by_id(self, provider_id: str):
        return self._by_id.get(provider_id)

    def get_all_embedding_providers(self) -> list:
        return list(self._embeddings)

    def get_all_providers(self) -> list:
        return list(self._llms)

    async def get_using_provider_async(self, umo=None):
        del umo
        return self._using_llm


async def _shutdown_initializer(init: PluginInitializer) -> None:
    await init.stop_background_tasks()
    await init.close_storage()


def test_initializer_default_state(tmp_path) -> None:
    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    assert init.is_initialized is False
    assert init.is_failed is False
    assert init.error_message is None


@pytest.mark.asyncio
async def test_ensure_initialized_times_out_without_providers(tmp_path) -> None:
    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    assert await init.ensure_initialized(timeout=0.05) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("backup_enabled", [True, False])
async def test_daily_backup_without_other_scheduled_tasks(tmp_path, backup_enabled):
    llm = _RealChatProvider()
    host = _HostContext(
        embeddings=[_RealDimEmbeddingProvider()], llms=[llm], using_llm=llm
    )
    config = ConfigManager(
        {
            "migration_settings": {"auto_migrate": False},
            "importance_decay": {"decay_rate": 0},
            "forgetting_agent": {"auto_cleanup_enabled": False},
            "memory_consolidation": {"enabled": False},
            "backup_settings": {"enabled": backup_enabled},
            "graph_memory": {"enabled": False},
        }
    )
    init = PluginInitializer(host, config, str(tmp_path))
    try:
        assert await init.initialize()
        assert (init.decay_scheduler is not None) == backup_enabled
        backups = list((tmp_path / "backups").glob("livingmemory_backup_*.db"))
        assert len(backups) == int(backup_enabled)
        for backup in backups:
            with closing(sqlite3.connect(backup)) as db:
                assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        await _shutdown_initializer(init)


@pytest.mark.asyncio
async def test_initialize_adopts_fallback_llm_and_boots_real_engine(tmp_path) -> None:
    """When primary LLM is absent, initializer adopts configured fallback and boots real storage."""
    emb = _RealDimEmbeddingProvider("emb", dim=8)
    backup_llm = _RealChatProvider("backup")
    host = _HostContext(
        embeddings=[emb],
        llms=[backup_llm],
        by_id={"backup": backup_llm},
        using_llm=None,
    )
    cfg = ConfigManager(
        {
            "provider_settings": {"llm_fallback_provider_ids": ["missing", "backup"]},
            "migration_settings": {"auto_migrate": False},
            "importance_decay": {"decay_rate": 0},
            "forgetting_agent": {"auto_cleanup_enabled": False},
            "graph_memory": {"enabled": False},
        }
    )
    init = PluginInitializer(host, cfg, str(tmp_path))
    try:
        ok = await init.initialize()
        assert ok is True
        assert init.is_initialized is True
        assert init.llm_provider is backup_llm
        assert init.graph_db is None
        assert (tmp_path / "livingmemory.db").is_file()
        assert not (tmp_path / "livingmemory_graph_documents.db").exists()

        doc_id = await init.memory_engine.add_memory("User drinks green tea", session_id="s1")
        hits = await init.memory_engine.search_memories("green tea", k=3, session_id="s1")
        assert any(hit.doc_id == doc_id for hit in hits)
    finally:
        await _shutdown_initializer(init)


@pytest.mark.asyncio
async def test_initialize_with_graph_memory_and_reload_runtime_config(tmp_path) -> None:
    """Regression #494 + retriever key sync: real init with graph DB and live config hot-reload."""
    emb = _RealDimEmbeddingProvider("emb", dim=8)
    llm = _RealChatProvider("llm")
    host = _HostContext(
        embeddings=[emb],
        llms=[llm],
        by_id={"emb": emb, "llm": llm},
        using_llm=llm,
    )
    class _SaveableConfig(dict):
        def save_config(self) -> None:
            return None

    cfg = ConfigManager(
        _SaveableConfig(
            {
                "provider_settings": {
                    "embedding_provider_id": "emb",
                    "llm_provider_id": "llm",
                },
                "migration_settings": {"auto_migrate": False},
                "importance_decay": {"decay_rate": 0},
                "forgetting_agent": {"auto_cleanup_enabled": False},
                "graph_memory": {
                    "enabled": True,
                    "document_route_weight": 0.7,
                    "graph_route_weight": 0.3,
                    "cross_route_bonus": 0.12,
                    "expansion_limit": 12,
                    "expansion_hops": 1,
                    "second_hop_weight": 0.4,
                },
                "recall_engine": {
                    "retrieval_timeout_seconds": 4.5,
                    "fusion_bm25_weight": 0.4,
                    "fusion_agreement_bonus": 0.15,
                },
            }
        )
    )
    init = PluginInitializer(host, cfg, str(tmp_path))
    try:
        assert await init.initialize() is True
        assert init.graph_db is not None
        assert (tmp_path / "livingmemory_graph_documents.db").is_file()
        assert init.memory_engine.config["retrieval_timeout_seconds"] == 4.5

        doc_id = await init.memory_engine.add_memory(
            "Alice visited Kyoto in autumn",
            session_id="s1",
            metadata={"topics": ["Kyoto", "travel"], "participants": ["Alice"]},
        )
        # Prime the search cache before reloading runtime config.
        first_hits = await init.memory_engine.search_memories("Kyoto", k=3, session_id="s1")
        assert any(hit.doc_id == doc_id for hit in first_hits)

        # Mutate config as WebUI settings update does, then call reload_runtime_config().
        cfg.apply_updates(
            {
                "fusion_strategy.rrf_k": 42,
                "recall_engine.retrieval_timeout_seconds": 2.5,
                "recall_engine.fusion_mode": "rrf",
                "recall_engine.fusion_bm25_weight": 0.75,
                "recall_engine.fusion_agreement_bonus": 0.3,
                "recall_engine.recall_candidate_multiplier": 4,
                "recall_engine.rerank_candidates": 15,
                "graph_memory.document_route_weight": 0.55,
                "graph_memory.graph_route_weight": 0.45,
                "graph_memory.cross_route_bonus": 0.18,
                "graph_memory.dynamic_route_weighting": False,
                "graph_memory.expansion_hops": 2,
                "graph_memory.expansion_limit": 20,
                "graph_memory.second_hop_weight": 0.5,
                "access_control.identity_aliases": "qq:1001=Alice",
                "provider_settings.llm_call_timeout_seconds": 45,
            }
        )
        init.reload_runtime_config()

        engine = init.memory_engine
        assert init.conversation_manager.identity_aliases == "qq:1001=Alice"
        assert init.memory_processor.config["llm_call_timeout_seconds"] == 45
        assert engine.config["rrf_k"] == 42
        assert engine.config["retrieval_timeout_seconds"] == 2.5
        assert engine.config["graph_memory_enabled"] is True
        assert engine.hybrid_retriever.fusion_mode == "rrf"
        assert engine.hybrid_retriever.fusion_bm25_weight == pytest.approx(0.75)
        assert engine.hybrid_retriever.fusion_agreement_bonus == pytest.approx(0.3)
        assert engine.hybrid_retriever.candidate_multiplier == 4
        assert engine.hybrid_retriever.rerank_candidates == 15
        assert engine.hybrid_retriever.rrf_fusion.k == 42
        assert engine.dual_route_retriever.document_route_weight == pytest.approx(0.55)
        assert engine.dual_route_retriever.graph_route_weight == pytest.approx(0.45)
        assert engine.dual_route_retriever.cross_route_bonus == pytest.approx(0.18)
        assert engine.dual_route_retriever.dynamic_route_weighting is False
        assert engine.graph_keyword_retriever.expansion_hops == 2
        assert engine.graph_keyword_retriever.expansion_limit == 20
        assert engine.graph_keyword_retriever.second_hop_weight == pytest.approx(0.5)

        # Live queries keep working after hot-reload.
        second_hits = await engine.search_memories("Kyoto", k=3, session_id="s1")
        assert any(hit.doc_id == doc_id for hit in second_hits)
    finally:
        await _shutdown_initializer(init)


@pytest.mark.asyncio
async def test_initialize_rebuilds_stale_faiss_index_on_dimension_mismatch(
    tmp_path,
) -> None:
    """When an existing FAISS index has a different dimension, startup recreates it cleanly."""
    # Pre-seed a real 4-dim FAISS index on disk while provider reports dim=8.
    stale_index = faiss.IndexIDMap(faiss.IndexFlatL2(4))
    stale_index.add_with_ids(
        np.array([[1.0, 0.0, 0.0, 0.0]], dtype=np.float32),
        np.array([1], dtype=np.int64),
    )
    faiss.write_index(stale_index, str(tmp_path / "livingmemory.index"))

    emb = _RealDimEmbeddingProvider("emb", dim=8)
    llm = _RealChatProvider("llm")
    host = _HostContext(
        embeddings=[emb],
        llms=[llm],
        by_id={"emb": emb, "llm": llm},
        using_llm=llm,
    )
    cfg = ConfigManager(
        {
            "migration_settings": {"auto_migrate": False},
            "importance_decay": {"decay_rate": 0},
            "forgetting_agent": {"auto_cleanup_enabled": False},
            "graph_memory": {"enabled": False},
        }
    )
    init = PluginInitializer(host, cfg, str(tmp_path))
    try:
        assert await init.initialize() is True
        assert init.db.embedding_storage.index.d == 8
        doc_id = await init.memory_engine.add_memory("Fresh 8-dim vector", session_id="s1")
        hits = await init.memory_engine.search_memories("8-dim vector", k=3, session_id="s1")
        assert any(hit.doc_id == doc_id for hit in hits)
    finally:
        await _shutdown_initializer(init)


@pytest.mark.asyncio
async def test_retry_initialization_times_out_with_actionable_message(tmp_path) -> None:
    """When no providers appear within retry budget, initializer reports an actionable failure."""
    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    init._max_provider_attempts = 0
    init._provider_check_attempts = 0

    await init._retry_initialization()

    assert init.is_failed is True
    assert init.error_message is not None
    assert "Provider 初始化超时" in init.error_message
    assert "请检查 provider_settings 配置" in init.error_message


def test_check_faiss_runtime_raises_actionable_error(monkeypatch, tmp_path) -> None:
    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    result = subprocess.CompletedProcess(
        args=[], returncode=-4, stdout="", stderr="Illegal instruction"
    )
    monkeypatch.setattr(faiss_mod.subprocess, "run", lambda *a, **kw: result)

    with pytest.raises(InitializationError, match="CPU 或运行环境可能不兼容"):
        init._check_faiss_runtime()


def test_check_faiss_runtime_reports_binding_mismatch(monkeypatch, tmp_path) -> None:
    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    result = subprocess.CompletedProcess(
        args=[],
        returncode=1,
        stdout="",
        stderr="NameError: name 'SuperKMeans' is not defined. Did you mean: 'SuperKmeans'?",
    )
    calls = 0

    def _run(*args, **kwargs):
        nonlocal calls
        del args, kwargs
        calls += 1
        return result

    monkeypatch.setattr(faiss_mod.subprocess, "run", _run)
    monkeypatch.setattr(faiss_mod.metadata, "version", lambda _pkg: "1.14.2")

    with pytest.raises(InitializationError) as exc_info:
        init._check_faiss_runtime()

    message = str(exc_info.value)
    assert "faiss-cpu 1.14.2" in message
    assert "不是 Embedding Provider 配置问题" in message
    assert "AstrBot Desktop" in message
    assert "1.14.3" in message
    assert calls == 1


def test_check_faiss_runtime_falls_back_to_generic(monkeypatch, tmp_path) -> None:
    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    outcomes = [
        subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="optimized import failed"
        ),
        subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
    ]
    seen_envs: list[dict] = []

    def _run(*args, **kwargs):
        del args
        seen_envs.append(dict(kwargs.get("env") or {}))
        return outcomes.pop(0)

    monkeypatch.setattr(faiss_mod.subprocess, "run", _run)
    monkeypatch.delenv("FAISS_OPT_LEVEL", raising=False)

    init._check_faiss_runtime()

    assert faiss_mod.os.environ["FAISS_OPT_LEVEL"] == "generic"
    assert len(seen_envs) == 2
    assert seen_envs[1].get("FAISS_OPT_LEVEL") == "generic"


def test_requirements_do_not_pin_faiss_cpu() -> None:
    """faiss is supplied by AstrBot core; plugin requirements must not pin faiss-cpu (#247)."""
    requirements = (Path(__file__).parents[1] / "requirements.txt").read_text(
        encoding="utf-8"
    )
    pinned = [
        line.strip()
        for line in requirements.splitlines()
        if line.strip().startswith("faiss-cpu")
    ]
    assert not pinned, f"requirements.txt must not pin faiss-cpu: {pinned}"


def test_load_faiss_vec_db_class_installs_ascii_bridge_markers(
    monkeypatch, tmp_path
) -> None:
    """Regression #290: real loader installs ASCII path bridge markers on faiss I/O."""
    from astrbot_plugin_livingmemory.core.utils.faiss_path_bridge import (
        bridge_installed,
    )

    init = PluginInitializer(_HostContext(), ConfigManager(), str(tmp_path))
    monkeypatch.setattr(faiss, "read_index", faiss.read_index)
    monkeypatch.setattr(faiss, "write_index", faiss.write_index)
    monkeypatch.setattr(faiss_mod, "FaissVecDB", None)
    monkeypatch.setattr(
        faiss_mod.InitializerFaissMixin, "_check_faiss_runtime", lambda self: None
    )

    loaded = init._load_faiss_vec_db_class()

    assert loaded is faiss_mod.FaissVecDB
    assert getattr(faiss.read_index, "__lmem_ascii_bridge__", False) is True
    assert getattr(faiss.write_index, "__lmem_ascii_bridge__", False) is True
    assert bridge_installed() is True


@pytest.mark.asyncio
async def test_builtin_tokenizer_keeps_keyword_search_without_host_fts(tmp_path, monkeypatch):
    from astrbot.core.db.vec_db.faiss_impl import document_storage

    def host_tokenize(*args):
        raise AssertionError("unexpected host sparse indexing")

    monkeypatch.setattr(document_storage, "to_fts5_search_text", host_tokenize)
    llm = _RealChatProvider()
    host = _HostContext(embeddings=[_RealDimEmbeddingProvider()], llms=[llm], using_llm=llm)
    config = ConfigManager({
        "recall_engine": {"tokenizer": "builtin"},
        "graph_memory": {"enabled": True},
        "backup_settings": {"enabled": False},
    })
    init = PluginInitializer(host, config, str(tmp_path))
    try:
        assert await init.initialize()
        engine = init.memory_engine
        mid = await engine.add_memory("咖啡与茶", session_id="s", metadata={"topics": ["咖啡"]})
        hits = await engine.bm25_retriever.search("咖啡", session_id="s")
        assert [hit.doc_id for hit in hits] == [mid]
        await engine.delete_memory(mid)
        assert not await engine.bm25_retriever.search("咖啡", session_id="s")
    finally:
        await _shutdown_initializer(init)


@pytest.mark.asyncio
async def test_int8_converts_both_indexes_and_preserves_scoped_hits(tmp_path):
    emb = _RealDimEmbeddingProvider("emb", dim=32)
    llm = _RealChatProvider("llm")
    host = _HostContext(embeddings=[emb], llms=[llm], using_llm=llm)
    for stage, enabled in enumerate((False, True, True, False)):
        cfg = ConfigManager(
            {
                "migration_settings": {"auto_migrate": False},
                "graph_memory": {"enabled": True},
                "index_rebuild_settings": {"int8_enabled": enabled},
            }
        )
        init = PluginInitializer(host, cfg, str(tmp_path))
        try:
            assert await init.initialize()
            engine = init.memory_engine
            if stage == 0:
                first = await engine.add_memory(
                    "star bookshop", session_id="a", metadata={"topics": ["books"]}
                )
                await engine.add_memory("star bookshop", session_id="b")
            for db in (init.db, init.graph_db):
                inner = faiss.downcast_index(db.embedding_storage.index.index)
                assert inner.code_size == (32 if enabled else 128)
                assert inner.ntotal > 0
            hits = await engine.vector_retriever.search(
                "star bookshop", 5, session_id="a"
            )
            assert [hit.doc_id for hit in hits] == [first]
            assert hits[0].score == pytest.approx(1, abs=0.002)
            if stage == 1:
                extra = await engine.add_memory("other", session_id="a")
                assert await engine.delete_memory(extra)
            if stage == 2:
                stored = faiss.read_index(str(tmp_path / "livingmemory.index"))
                assert faiss.downcast_index(stored.index).code_size == 32
                assert first in faiss.vector_to_array(stored.id_map)
        finally:
            await _shutdown_initializer(init)


@pytest.mark.asyncio
async def test_int8_empty_store_trains_on_first_batch(tmp_path):
    from astrbot_plugin_livingmemory.core.faiss_precision import is_int8

    emb = _RealDimEmbeddingProvider("emb", dim=64)
    llm = _RealChatProvider("llm")
    host = _HostContext(embeddings=[emb], llms=[llm], using_llm=llm)
    cfg = ConfigManager(
        {
            "migration_settings": {"auto_migrate": False},
            "graph_memory": {"enabled": True},
            "index_rebuild_settings": {"int8_enabled": True},
        }
    )
    init = PluginInitializer(host, cfg, str(tmp_path))
    try:
        assert await init.initialize()
        doc_id = await init.memory_engine.add_memory(
            "Coffee at Star Books",
            session_id="s1",
            metadata={"topics": ["Coffee", "Star Books"]},
        )
        for db in (init.db, init.graph_db):
            index = db.embedding_storage.index
            assert is_int8(index)
            assert index.is_trained and index.ntotal
        hits = await init.memory_engine.vector_retriever.search(
            "Coffee at Star Books", k=1
        )
        assert hits[0].doc_id == doc_id
        assert hits[0].score == pytest.approx(1, abs=0.002)
    finally:
        await _shutdown_initializer(init)

"""Architecture boundary guards for AstrBot host compatibility and cache isolation."""

from __future__ import annotations

import ast
from pathlib import Path

from astrbot_plugin_livingmemory.core.managers.memory_engine_recall import (
    _clone_hybrid_results,
)
from astrbot_plugin_livingmemory.core.retrieval.hybrid_retriever import HybridResult

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
COMPAT_MODULE = (PLUGIN_ROOT / "core" / "astrbot_compat.py").resolve()


def _iter_production_python_files() -> list[Path]:
    files = [PLUGIN_ROOT / "main.py"]
    for directory in ("core", "storage"):
        files.extend(sorted((PLUGIN_ROOT / directory).rglob("*.py")))
    return [path.resolve() for path in files if path.is_file()]


def test_only_astrbot_compat_imports_astrbot_core() -> None:
    """Keep all AstrBot internal module imports isolated inside core/astrbot_compat.py."""
    violations: list[str] = []
    for path in _iter_production_python_files():
        if path == COMPAT_MODULE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "astrbot.core"
            ):
                rel = path.relative_to(PLUGIN_ROOT).as_posix()
                violations.append(f"{rel}:{node.lineno}: from {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("astrbot.core"):
                        rel = path.relative_to(PLUGIN_ROOT).as_posix()
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
    assert not violations, (
        "astrbot.core 内部模块导入必须收口到 core/astrbot_compat.py:\n"
        + "\n".join(violations)
    )


def test_clone_hybrid_results_isolates_nested_metadata_and_breakdown() -> None:
    """Cache cloning must prevent caller mutations from polluting cached entries."""
    original = [
        HybridResult(
            doc_id=7,
            final_score=0.91,
            rrf_score=0.04,
            bm25_score=0.8,
            vector_score=0.9,
            content="用户喜欢喝美式咖啡",
            metadata={"topics": ["饮食"], "nested": {"count": 1}},
            score_breakdown={"bm25": 0.8, "vector": 0.9},
        )
    ]

    cloned = _clone_hybrid_results(original)
    cloned[0].metadata["topics"].append("被污染")
    cloned[0].metadata["nested"]["count"] = 99
    assert cloned[0].score_breakdown is not None
    cloned[0].score_breakdown["bm25"] = 0.0

    assert original[0].metadata["topics"] == ["饮食"]
    assert original[0].metadata["nested"]["count"] == 1
    assert original[0].score_breakdown == {"bm25": 0.8, "vector": 0.9}


def test_memory_engine_uses_service_composition_instead_of_mixins(tmp_path) -> None:
    """MemoryEngine must compose domain services + RecallCache rather than inheriting mixins."""
    from astrbot_plugin_livingmemory.core.managers.engine_context import (
        EngineService,
        RecallCache,
    )
    from astrbot_plugin_livingmemory.core.managers.memory_engine import MemoryEngine

    assert MemoryEngine.__bases__ == (object,)

    engine = MemoryEngine(str(tmp_path / "engine.db"), faiss_db=None)
    assert isinstance(engine.recall_cache, RecallCache)
    for attr in (
        "recall_service",
        "query_service",
        "crud_service",
        "batch_service",
        "stats_service",
        "agentic_service",
    ):
        assert isinstance(getattr(engine, attr), EngineService), attr
    # 属性不存在时立即抛 AttributeError，不得陷入委托递归
    try:
        _ = engine.nonexistent_service_attribute_xyz
    except AttributeError:
        pass
    else:
        raise AssertionError("expected AttributeError for unknown engine attribute")

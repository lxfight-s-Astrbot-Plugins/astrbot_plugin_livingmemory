"""Explicit composition primitives for MemoryEngine services and recall cache."""

from __future__ import annotations

import copy
import time
from collections import OrderedDict
from dataclasses import replace
from typing import Any

from ..retrieval.hybrid_retriever import HybridResult


def clone_json_value(value: Any) -> Any:
    """Fast recursive clone for JSON-like metadata without copy.deepcopy overhead."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {k: clone_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clone_json_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(clone_json_value(item) for item in value)
    if isinstance(value, set):
        return {clone_json_value(item) for item in value}
    return copy.deepcopy(value)


def clone_hybrid_results(results: list[HybridResult]) -> list[HybridResult]:
    """Clone HybridResult lists for search cache isolation."""
    cloned: list[HybridResult] = []
    for item in results:
        cloned.append(
            replace(
                item,
                metadata=clone_json_value(item.metadata)
                if isinstance(item.metadata, dict)
                else item.metadata,
                score_breakdown=dict(item.score_breakdown)
                if isinstance(item.score_breakdown, dict)
                else item.score_breakdown,
            )
        )
    return cloned


class RecallCache:
    """TTL-bounded LRU cache for MemoryEngine recall results."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        ttl: float = 45.0,
        max_size: int = 256,
    ) -> None:
        self.enabled = bool(enabled)
        self.ttl = float(ttl)
        self.max_size = int(max_size)
        self.generation = 0
        self.entries: OrderedDict[tuple[Any, ...], tuple[float, list[HybridResult]]] = (
            OrderedDict()
        )

    def get(self, cache_key: tuple[Any, ...]) -> list[HybridResult] | None:
        if not self.enabled or self.ttl <= 0 or self.max_size <= 0:
            return None

        cached = self.entries.get(cache_key)
        if cached is None:
            return None

        cached_at, results = cached
        if time.time() - cached_at > self.ttl:
            self.entries.pop(cache_key, None)
            return None

        self.entries.move_to_end(cache_key)
        return clone_hybrid_results(results)

    def set(
        self,
        cache_key: tuple[Any, ...],
        results: list[HybridResult],
    ) -> None:
        if not self.enabled or self.ttl <= 0 or self.max_size <= 0:
            return

        self.entries[cache_key] = (time.time(), clone_hybrid_results(results))
        self.entries.move_to_end(cache_key)
        while len(self.entries) > self.max_size:
            self.entries.popitem(last=False)

    def invalidate(self) -> None:
        self.generation += 1
        self.entries.clear()


class EngineService:
    """Base class for composed MemoryEngine services backed by an engine context.

    When instantiated with an explicit ``ctx`` (production ``MemoryEngine``),
    attribute reads/writes delegate to ``ctx``. When subclassed directly without
    calling ``super().__init__(ctx)`` (legacy test harnesses), attribute access
    falls back to normal instance storage on ``self``.
    """

    def __init__(self, ctx: Any) -> None:
        object.__setattr__(self, "_ctx", ctx)

    def __getattribute__(self, name: str) -> Any:
        if name != "_ctx" and not (name.startswith("__") and name.endswith("__")):
            try:
                ctx = object.__getattribute__(self, "_ctx")
            except AttributeError:
                ctx = None
            if ctx is not None:
                ctx_dict = object.__getattribute__(ctx, "__dict__")
                if name in ctx_dict:
                    return ctx_dict[name]
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        try:
            ctx = object.__getattribute__(self, "_ctx")
        except AttributeError:
            raise AttributeError(
                f"'{type(self).__name__}' object has no attribute '{name}'"
            ) from None
        return getattr(ctx, name)

    def __setattr__(self, name: str, value: Any) -> None:
        try:
            ctx = object.__getattribute__(self, "_ctx")
        except AttributeError:
            object.__setattr__(self, name, value)
            return
        setattr(ctx, name, value)

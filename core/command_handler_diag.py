"""诊断与召回追踪子命令（``/lmem diag``、``/lmem trace``）。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import datetime
from typing import TYPE_CHECKING, Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult

from .i18n_backend import t, t_list

if TYPE_CHECKING:
    from .managers.memory_engine import MemoryEngine


class DiagnosticsCommandMixin:
    """``/lmem diag`` 与 ``/lmem trace`` 子命令处理。"""

    if TYPE_CHECKING:
        memory_engine: MemoryEngine | None

        @staticmethod
        def _format_error_message(
            action: str, error: Exception, suggestions: list[str] | None = None
        ) -> str: ...

    @staticmethod
    def _format_size_mb(value: int | None) -> str:
        """把字节数格式化为两位小数 MB；None 表示未知。"""
        if value is None:
            return t("common.unknown")
        return f"{value / (1024 * 1024):.2f}"

    @staticmethod
    def _format_timestamp(value: int | float | None) -> str:
        """把 epoch 秒格式化为本地时间；缺失/非法值显示 unknown。"""
        if not isinstance(value, (int, float)) or value <= 0:
            return t("common.unknown")
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")

    def _format_diag_report(self, diagnostics: dict) -> str:
        """把诊断字典渲染成多行文本（缺失字段显示 unknown）。"""
        unknown = t("common.unknown")
        documents = diagnostics.get("documents")
        if isinstance(documents, dict):
            doc_values = {
                key: documents.get(key, unknown)
                for key in ("total", "active", "archived", "deleted")
            }
        else:
            doc_values = dict.fromkeys(
                ("total", "active", "archived", "deleted"), unknown
            )

        graph = diagnostics.get("graph")
        graph_nodes = (
            graph.get("nodes", unknown) if isinstance(graph, dict) else unknown
        )
        graph_edges = (
            graph.get("edges", unknown) if isinstance(graph, dict) else unknown
        )

        faiss = diagnostics.get("faiss") or {}
        faiss_main = faiss.get("main") if faiss.get("main") is not None else unknown
        faiss_graph = faiss.get("graph") if faiss.get("graph") is not None else unknown

        migration = diagnostics.get("migration") or {}
        pending = migration.get("pending") or []
        pending_text = (
            ", ".join(str(item) for item in pending) if pending else t("common.none")
        )
        pending_documents = migration.get("pending_documents")
        if pending_documents is None:
            pending_documents = unknown
        legacy_markers = migration.get("legacy_session_markers", unknown)

        backups = diagnostics.get("backups") or {}
        backup_count = backups.get("count", unknown)
        backup_size = self._format_size_mb(backups.get("bytes"))
        backup_latest = self._format_timestamp(backups.get("latest_at"))

        last_decay = diagnostics.get("last_decay") or {}
        last_decay_text = last_decay.get("date") or self._format_timestamp(
            last_decay.get("timestamp")
        )

        db_version = diagnostics.get("db_version")
        if db_version is None:
            db_version = unknown

        return "\n".join(
            [
                t("diag.header"),
                t("diag.db_version", version=db_version),
                t("diag.quick_check", result=diagnostics.get("quick_check") or unknown),
                t(
                    "diag.migration",
                    pending=pending_text,
                    pending_documents=pending_documents,
                    legacy_markers=legacy_markers,
                ),
                t("diag.documents", **doc_values),
                t("diag.graph", nodes=graph_nodes, edges=graph_edges),
                t("diag.faiss", main=faiss_main, graph=faiss_graph),
                t(
                    "diag.storage",
                    db_size=self._format_size_mb(diagnostics.get("db_bytes")),
                    wal_size=self._format_size_mb(diagnostics.get("wal_bytes")),
                    data_dir=self._format_size_mb(diagnostics.get("data_dir_bytes")),
                ),
                t(
                    "diag.backups",
                    count=backup_count,
                    size=backup_size,
                    latest=backup_latest,
                ),
                t("diag.last_decay", last_decay=last_decay_text),
                t("diag.hint"),
            ]
        )

    async def handle_diag(
        self, event: AstrMessageEvent, mode: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem diag 命令：数据体检；``compact`` 模式执行 VACUUM 压缩。"""
        normalized = (mode or "").strip().casefold()
        try:
            engine = self.memory_engine
            if engine is None:
                raise RuntimeError("MemoryEngine 未初始化")
            if normalized in {"compact", "vacuum"}:
                yield event.plain_result(t("diag.compact.starting"))
                result = await engine.compact_storage()
                yield event.plain_result(
                    t(
                        "diag.compact.done",
                        db_before=self._format_size_mb(result.get("db_size_before")),
                        db_after=self._format_size_mb(result.get("db_size_after")),
                        wal_before=self._format_size_mb(result.get("wal_size_before")),
                        wal_after=self._format_size_mb(result.get("wal_size_after")),
                        reclaimed=self._format_size_mb(result.get("bytes_reclaimed")),
                    )
                )
                return

            if normalized in {"orphans", "orphan-vectors"}:
                graph_manager = getattr(
                    self.memory_engine, "graph_memory_manager", None
                )
                if graph_manager is None or not callable(
                    getattr(graph_manager, "preview_orphan_vectors", None)
                ):
                    yield event.plain_result(t("diag.orphans.disabled"))
                    return
                preview = await graph_manager.preview_orphan_vectors()
                if preview.get("rebuild_active"):
                    yield event.plain_result(t("diag.orphans.rebuild_active"))
                    return
                samples = ", ".join(
                    str(doc_id) for doc_id in (preview.get("sample_ids") or [])
                )
                yield event.plain_result(
                    t(
                        "diag.orphans.preview",
                        stored=preview.get("stored_count", 0),
                        referenced=preview.get("referenced_count", 0),
                        orphans=preview.get("orphan_count", 0),
                        samples=samples or "-",
                    )
                )
                return

            yield event.plain_result(t("diag.collecting"))
            diagnostics = await engine.get_diagnostics()
            yield event.plain_result(self._format_diag_report(diagnostics))
        except Exception as e:
            logger.error(f"数据体检失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("diag.action_name"),
                    e,
                    t_list("error.suggestions.diag"),
                )
            )

    async def handle_trace(
        self, event: AstrMessageEvent, arg: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /lmem trace 命令：查看最近召回追踪或单条追踪详情。"""
        recorder = getattr(self.memory_engine, "trace_recorder", None)
        if recorder is None or not recorder.enabled:
            yield event.plain_result(t("trace.disabled"))
            return

        argument = (arg or "").strip()
        try:
            if not argument:
                yield event.plain_result(self._format_trace_list(recorder, 5))
                return
            if argument.isdigit():
                count = max(1, min(int(argument), 50))
                yield event.plain_result(self._format_trace_list(recorder, count))
                return
            detail = recorder.get(argument)
            if detail is None:
                yield event.plain_result(t("trace.not_found", id=argument))
                return
            yield event.plain_result(self._format_trace_detail(detail))
        except Exception as e:
            logger.error(f"读取召回追踪失败: {e}", exc_info=True)
            yield event.plain_result(t("trace.error", error=e))

    @staticmethod
    def _format_trace_time(timestamp: Any) -> str:
        """把 unix 时间戳格式化成命令展示用的本地时间。"""
        try:
            return datetime.fromtimestamp(float(timestamp)).strftime("%m-%d %H:%M:%S")
        except (TypeError, ValueError, OSError):
            return "-"

    def _format_trace_list(self, recorder, count: int) -> str:
        """格式化最近召回追踪列表。"""
        rows = recorder.recent(count)
        if not rows:
            return t("trace.empty")
        lines = [t("trace.header", count=len(rows))]
        for index, row in enumerate(rows, 1):
            routes = row.get("routes") or {}
            route_text = ",".join(
                f"{name}:{int(info.get('candidates') or 0)}"
                for name, info in routes.items()
                if "." not in name
            )
            lines.append(
                t(
                    "trace.item",
                    index=index,
                    id=row.get("id"),
                    time=self._format_trace_time(row.get("ts")),
                    session=row.get("session_id") or "-",
                    query=row.get("query_hash") or "-",
                    cache=t("trace.cache_hit")
                    if row.get("cache_hit")
                    else t("trace.cache_miss"),
                    routes=route_text or "-",
                    candidates=int(row.get("candidates") or 0),
                    injected=int(row.get("injected") or 0),
                    chars=int(row.get("injected_chars") or 0),
                    duration=row.get("duration_ms") or 0,
                )
            )
        return "\n".join(lines)

    def _format_trace_detail(self, detail: dict[str, Any]) -> str:
        """格式化单条召回追踪详情：路由、过滤原因、候选与注入。"""
        lines = [
            t(
                "trace.detail_header",
                id=detail.get("id"),
                time=self._format_trace_time(detail.get("ts")),
                session=detail.get("session_id") or "-",
                query=detail.get("query_hash") or "-",
                cache=t("trace.cache_hit")
                if detail.get("cache_hit")
                else t("trace.cache_miss"),
                duration=detail.get("duration_ms") or 0,
                candidates=len(detail.get("candidates") or []),
            )
        ]
        for name, route in (detail.get("routes") or {}).items():
            error = route.get("error_type") or route.get("error")
            suffix = f" error={error}" if error else ""
            if "timeout_s" in route:
                suffix += f" timeout={route['timeout_s']:g}s"
            lines.append(
                t(
                    "trace.detail_route",
                    name=name,
                    candidates=int(route.get("candidates") or 0),
                    ok=bool(route.get("ok")),
                    ms=route.get("ms") or 0,
                    error=suffix,
                )
            )
            for stage, metrics in route.get("stages", {}).items():
                outcome = metrics.get("count", metrics.get("error_type", error))
                lines.append(f"  {stage} {metrics['ms']}ms ({outcome})")
        filters = detail.get("filters") or {}
        rejected = filters.get("rejected") or {}
        rejected_text = ",".join(
            f"{reason}:{int(value)}" for reason, value in rejected.items()
        )
        lines.append(
            t(
                "trace.detail_filters",
                min_similarity=filters.get("min_similarity", 0.0),
                min_importance=filters.get("min_importance", 0.0),
                rejected=rejected_text or "-",
            )
        )
        for candidate in (detail.get("candidates") or [])[:5]:
            lines.append(
                t(
                    "trace.detail_candidate",
                    doc_id=candidate.get("doc_id"),
                    score=candidate.get("final_score"),
                    bm25=candidate.get("bm25"),
                    vector=candidate.get("vector"),
                )
            )
        injected = detail.get("injected") or []
        lines.append(
            t(
                "trace.detail_injected",
                count=len(injected),
                chars=int(detail.get("injected_chars") or 0),
            )
        )
        notes = detail.get("notes") or []
        if notes:
            lines.append(t("trace.detail_notes", notes="; ".join(notes)))
        if detail.get("error"):
            lines.append(t("trace.error", error=detail.get("error")))
        return "\n".join(lines)

"""
记忆管理处理模块
"""

from typing import TYPE_CHECKING, Any

from quart import request

from astrbot.api import logger

from ..memory_source import restore_source_messages
from .memory_handler_io import MemoryHandlerIoMixin
from .memory_handler_update import MemoryHandlerUpdateMixin

if TYPE_CHECKING:
    from .utils import PageApiUtils


class MemoryHandler(MemoryHandlerUpdateMixin, MemoryHandlerIoMixin):
    """记忆管理处理器"""

    # 列表页只渲染摘要与少量元数据；完整正文/元数据由详情接口返回。
    LIST_SUMMARY_MAX_CHARS = 280
    LIST_METADATA_KEYS = (
        "memory_type",
        "importance",
        "status",
        "create_time",
        "updated_at",
        "memory_origin",
        "summary_quality",
        "session_id",
        "persona_id",
        "scope_kind",
        "channel_id",
    )

    def __init__(self, utils: "PageApiUtils"):
        """
        初始化记忆管理处理器

        Args:
            utils: PageApiUtils 工具实例
        """
        self.utils = utils

    @staticmethod
    def _normalize_importance_update(value: Any, value_scale: str = "auto") -> float:
        """Normalize WebUI/API importance input into the stored 0-1 scale."""
        try:
            parsed = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("重要性必须是数字") from exc

        scale = str(value_scale or "auto").strip().lower()
        if scale in {"display", "0-10", "ten"}:
            if not 0.0 <= parsed <= 10.0:
                raise ValueError("重要性必须在 0-10 范围内")
            return parsed / 10.0

        if scale in {"stored", "normalized", "0-1"}:
            if not 0.0 <= parsed <= 1.0:
                raise ValueError("重要性必须在 0-1 范围内")
            return parsed

        if 0.0 <= parsed <= 1.0:
            return parsed
        if 0.0 <= parsed <= 10.0:
            return parsed / 10.0

        raise ValueError("重要性必须在 0-1 或 0-10 范围内")

    @staticmethod
    def _normalize_edit_list(value: Any, field: str) -> list[str]:
        """Validate a manually edited topics/key_facts list."""
        if not isinstance(value, list):
            raise ValueError(f"{field} 必须是字符串列表")

        normalized: list[str] = []
        seen: set[str] = set()
        for item in value:
            if not isinstance(item, str):
                raise ValueError(f"{field} 必须是字符串列表")
            text = item.strip()
            if not text or text in seen:
                continue
            seen.add(text)
            normalized.append(text)

        if len(normalized) > 5:
            raise ValueError(f"{field} 最多允许 5 项")
        return normalized

    async def list_memories(self, memory_engine) -> dict[str, Any]:
        """
        获取记忆列表（带分页和过滤）

        查询参数:
            - session_id: 会话ID过滤
            - keyword: 关键词搜索（支持ID或文本）
            - status: 状态过滤（all/active/archived）
            - type: 记忆类型过滤（all/GENERAL/FACT/PREFERENCE/...）
            - sort: 排序方式（created_desc/created_asc/updated_desc/...）
            - page: 页码（默认1）
            - page_size: 每页数量（默认20，最大500）

        Returns:
            包含记忆列表和分页信息的字典
        """
        query = request.args
        session_id = self.utils.optional_text(query.get("session_id"))
        keyword = str(query.get("keyword", "")).strip()
        status_filter = str(query.get("status", "all")).strip().lower() or "all"
        type_filter = self.utils.optional_text(query.get("type"))
        if type_filter and type_filter.lower() == "all":
            type_filter = None
        scope_filter = self.utils.optional_text(query.get("scope"))
        channel_filter = self.utils.optional_text(query.get("channel_id"))
        persona_filter = self.utils.optional_text(query.get("persona_id"))
        if persona_filter and persona_filter.lower() == "all":
            persona_filter = None
        sort_key = str(query.get("sort", "created_desc")).strip().lower()

        try:
            page = max(1, int(query.get("page", 1)))
            page_size = min(500, max(1, int(query.get("page_size", 20))))
        except (TypeError, ValueError):
            return self.utils.error("分页参数无效")

        try:
            list_kwargs: dict[str, Any] = {
                "session_id": session_id,
                "keyword": keyword,
                "status": status_filter,
                "memory_type": type_filter,
                "scope": scope_filter,
                "channel_id": channel_filter,
                "sort_key": sort_key,
                "page": page,
                "page_size": page_size,
            }
            if persona_filter is not None:
                list_kwargs["persona_id"] = persona_filter
            page_data = await memory_engine.list_memories_page(**list_kwargs)
            personas = (
                await memory_engine.list_available_personas()
                if hasattr(memory_engine, "list_available_personas")
                else []
            )
        except Exception as exc:
            logger.error(f"[PageAPI] 获取记忆列表失败: {exc}", exc_info=True)
            return self.utils.error(str(exc))

        items: list[dict[str, Any]] = []
        for row in page_data["items"]:
            metadata = self.utils.normalize_metadata(row["metadata"])
            summary = str(
                metadata.get("persona_summary")
                or metadata.get("canonical_summary")
                or row["text"]
                or ""
            )
            if len(summary) > self.LIST_SUMMARY_MAX_CHARS:
                summary = summary[: self.LIST_SUMMARY_MAX_CHARS] + "…"
            consolidated_from = metadata.get("consolidated_from")
            items.append(
                {
                    "id": row["id"],
                    "doc_id": row["doc_id"],
                    "summary": summary,
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "consolidated_count": (
                        len(consolidated_from)
                        if isinstance(consolidated_from, list)
                        else 0
                    ),
                    # 列表只回 UI 需要的元数据；正文走详情接口，避免分页响应膨胀。
                    "metadata": {
                        key: metadata[key]
                        for key in self.LIST_METADATA_KEYS
                        if key in metadata
                    },
                }
            )

        return self.utils.ok(
            {
                "items": items,
                "total": page_data["total"],
                "page": page,
                "page_size": page_size,
                "has_more": page_data["has_more"],
                "personas": personas,
                "filters": {
                    "session_id": session_id,
                    "persona_id": persona_filter,
                    "scope": scope_filter,
                    "channel_id": channel_filter,
                    "keyword": keyword,
                    "status": status_filter,
                    "type": type_filter,
                },
                "sort": page_data["sort"],
            }
        )

    async def get_memory_detail(self, memory_engine) -> dict[str, Any]:
        """
        获取单个记忆的完整详情

        查询参数:
            - memory_id: 记忆ID（必需）

        Returns:
            包含记忆详情和相关图谱上下文的字典
        """
        from ..utils.number_utils import clamp_float

        query = request.args
        try:
            memory_id = int(query.get("memory_id", ""))
        except (TypeError, ValueError):
            return self.utils.error("memory_id 必须是整数")

        memory = await memory_engine.get_memory_record(memory_id)
        if not memory:
            return self.utils.error("记忆不存在")

        metadata = self.utils.normalize_metadata(memory.get("metadata"))

        # 构建完整的详情数据
        source_messages = await memory_engine.get_memory_source(memory_id)
        detail = {
            "memory_id": memory.get("id"),
            "doc_id": memory.get("doc_id"),
            "text": memory.get("text"),
            "summary": (
                metadata.get("persona_summary")
                or metadata.get("canonical_summary")
                or memory.get("text", "")
            ),
            "created_at": memory.get("created_at"),
            "updated_at": memory.get("updated_at"),
            "metadata": metadata,
            "memory_type": metadata.get("memory_type", "GENERAL"),
            "importance": clamp_float(metadata.get("importance"), default=0.5),
            "status": metadata.get("status", "active"),
            "session_id": metadata.get("session_id"),
            "persona_id": metadata.get("persona_id"),
            "key_facts": metadata.get("key_facts", []),
            "topics": metadata.get("topics", []),
            "create_time": metadata.get("create_time"),
            "last_access_time": metadata.get("last_access_time"),
            "update_history": metadata.get("update_history", []),
            "source_messages": source_messages,
            "consolidated_from": metadata.get("consolidated_from", []),
            "consolidated_at": metadata.get("consolidated_at"),
        }

        # 附加相关的图谱子图
        graph_store = self.utils.get_graph_store(memory_engine)
        if graph_store is not None:
            try:
                subgraph = await graph_store.get_subgraph_for_memories(
                    [memory_id],
                    limit_entries=20,
                    limit_nodes=20,
                    limit_edges=30,
                )
                detail["graph_context"] = {
                    "nodes": subgraph.get("nodes", []),
                    "edges": subgraph.get("edges", []),
                    "entries": subgraph.get("entries", []),
                }
            except Exception:
                detail["graph_context"] = None
        else:
            detail["graph_context"] = None

        return self.utils.ok(detail)

    async def resummarize_memory(
        self, memory_engine, memory_processor
    ) -> dict[str, Any]:
        payload = await request.get_json(silent=True) or {}
        try:
            raw_memory_id = payload.get("memory_id")
            if raw_memory_id is None:
                raise TypeError("missing memory_id")
            memory_id = int(raw_memory_id)
        except (TypeError, ValueError):
            return self.utils.error("memory_id 必须是整数")
        if memory_processor is None:
            return self.utils.error("记忆处理器未初始化")

        memory = await memory_engine.get_memory_record(memory_id)
        if not memory:
            return self.utils.error("记忆不存在")
        source = await memory_engine.get_memory_source(memory_id)
        if len(source) < 2:
            return self.utils.error("该记忆没有可重新总结的完整原文")

        messages = restore_source_messages(source)
        current_metadata = self.utils.normalize_metadata(memory.get("metadata"))
        is_group_chat = bool(messages[0].group_id if messages else False)
        try:
            content, metadata, importance = await memory_processor.process_conversation(
                messages=messages,
                is_group_chat=is_group_chat,
                persona_id=current_metadata.get("persona_id"),
            )
            metadata["source_window"] = {
                **(current_metadata.get("source_window") or {}),
                "resummarized_from": memory_id,
                "message_count": len(messages),
            }
            metadata["memory_origin"] = "source_resummarization"
            new_memory_id = await memory_engine.replace_memory(
                memory_id,
                content=content,
                importance=importance,
                metadata={**current_metadata, **metadata},
            )
        except Exception as exc:
            logger.error(f"[PageAPI] 重新总结记忆失败: {exc}", exc_info=True)
            return self.utils.error(str(exc))

        return self.utils.ok(
            {
                "message": "记忆已根据原文重新总结",
                "old_memory_id": memory_id,
                "new_memory_id": new_memory_id,
            }
        )

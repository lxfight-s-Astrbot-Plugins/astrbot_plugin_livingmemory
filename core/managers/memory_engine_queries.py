"""记忆读取、分页列表、相似度查重与导入导出查询。"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import aiosqlite

from astrbot.api import logger

from ..memory_scope import adapter_sql, adapter_visible, current_adapter_access
from ..memory_transfer import memory_import_key
from ..retrieval.vector_search import query_embeddings, retrieve_documents
from ..utils.json_utils import safe_json_dict
from ..utils.number_utils import clamp_float
from .engine_context import EngineService

_NEGATED_PREFERENCE = re.compile(
    r"(?:现在|已经)?(?:不再|不|没再)(?=喜欢|爱吃|爱喝|偏好|想要|吃|喝|需要|接受)"
)


def _opposite_preference(left: str, right: str) -> bool:
    """Compare individual statements in the summary and its appended key facts."""
    if left == right or not (
        _NEGATED_PREFERENCE.search(left) or _NEGATED_PREFERENCE.search(right)
    ):
        return False
    a = {part.strip() for part in re.split(r"[|。！？!?；;\n]", left)}
    b = {part.strip() for part in re.split(r"[|。！？!?；;\n]", right)}
    for statements, others in ((a, b), (b, a)):
        for statement in statements - others:
            positive = _NEGATED_PREFERENCE.sub("", statement, count=1)
            if positive != statement and positive.removesuffix("了") in others:
                return True
    return False


class MemoryQueryService(EngineService):
    """MemoryEngine 的读取、分页、相似查重与导出查询服务。"""

    db_connection: aiosqlite.Connection | None
    config: dict[str, Any]
    db_path: str
    faiss_db: Any
    vector_retriever: Any | None

    async def get_memory(self, memory_id: int) -> dict[str, Any] | None:
        """
        根据ID获取记忆

        Args:
            memory_id: 记忆ID

        Returns:
            Optional[Dict]: 记忆数据,包含text和metadata
        """
        docs = await retrieve_documents(
            self.faiss_db, metadata_filters={}, ids=[memory_id], limit=1
        )
        if not docs:
            return None
        doc = docs[0]
        return {
            "id": doc["id"],
            "text": doc["text"],
            "metadata": doc["metadata"],
        }

    async def get_memory_record(self, memory_id: int) -> dict[str, Any] | None:
        """
        读取记忆的原始文档记录（供管理页面展示/编辑前快照使用）。

        与 get_memory() 不同，本方法直接读取 documents 表，
        返回 doc_id/created_at/updated_at 等原始列，metadata 保持原始字符串。

        Args:
            memory_id: 记忆ID(documents.id)

        Returns:
            Optional[Dict]: 原始记录字典，不存在时返回 None
        """
        if self.db_connection is None:
            logger.warning("[MemoryEngine] 数据库连接未初始化，无法读取记忆记录")
            return None
        try:
            cursor = await self.db_connection.execute(
                """
                SELECT id, doc_id, text, metadata, created_at, updated_at
                FROM documents
                WHERE id = ?
                """,
                (memory_id,),
            )
            row = await cursor.fetchone()
            if not row or not adapter_visible(safe_json_dict(row["metadata"])):
                return None
            return {
                "id": row["id"],
                "doc_id": row["doc_id"],
                "text": row["text"],
                "metadata": row["metadata"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("[MemoryEngine] 读取记忆记录失败", exc_info=True)
            return None

    async def list_memories_page(
        self,
        *,
        session_id: str | None = None,
        persona_id: str | None = None,
        keyword: str = "",
        status: str = "all",
        memory_type: str | None = None,
        scope: str | None = None,
        channel_id: str | None = None,
        sort_key: str = "created_desc",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """
        分页列出记忆（供管理页面使用），支持会话/状态/类型/关键词过滤与排序。

        过滤/排序表达式必须与 documents 上的表达式索引逐字匹配
        （idx_doc_memory_type / idx_doc_status / idx_doc_create_time），
        不得用 CASE WHEN json_valid 包装，否则索引失效退化为全表扫描。

        Args:
            session_id: 会话ID过滤
            keyword: 关键词过滤（纯数字时同时匹配记忆ID）
            status: 状态过滤（all/active/archived）
            memory_type: 记忆类型过滤（GENERAL/FACT/...）
            sort_key: 排序键，不在白名单内时回退为 created_desc
            page: 页码（从1开始）
            page_size: 每页数量

        Returns:
            Dict: 包含 items/total/page/page_size/has_more/sort 的字典

        Raises:
            RuntimeError: 数据库连接未初始化时抛出
        """
        if self.db_connection is None:
            raise RuntimeError("数据库连接未初始化")

        offset = (max(1, page) - 1) * page_size
        ownership, ownership_params = adapter_sql("metadata")
        where_clauses: list[str] = [ownership]
        params: list[Any] = list(ownership_params)
        type_expr = (
            "UPPER(COALESCE(json_extract(metadata, '$.memory_type'), 'GENERAL'))"
        )

        if session_id:
            where_clauses.append("json_extract(metadata, '$.session_id') = ?")
            params.append(session_id)

        if persona_id and persona_id.lower() != "all":
            if persona_id == "default":
                where_clauses.append(
                    "("
                    "json_extract(metadata, '$.persona_id') = 'default' "
                    "OR json_extract(metadata, '$.persona_id') IS NULL "
                    "OR json_extract(metadata, '$.persona_id') = ''"
                    ")"
                )
            else:
                where_clauses.append("json_extract(metadata, '$.persona_id') = ?")
                params.append(persona_id)

        if status and status != "all":
            where_clauses.append(
                "COALESCE(json_extract(metadata, '$.status'), 'active') = ?"
            )
            params.append(status)

        if memory_type:
            where_clauses.append(f"{type_expr} = ?")
            params.append(memory_type.upper())

        if scope:
            scope_kind = scope.strip().casefold()
            if scope_kind == "channel":
                where_clauses.append(
                    "json_extract(metadata, '$.scope_kind') = 'channel'"
                )
            else:
                where_clauses.append("json_extract(metadata, '$.session_id') = ?")
                params.append(scope)

        if channel_id:
            where_clauses.append("json_extract(metadata, '$.channel_id') = ?")
            params.append(channel_id)

        if keyword:
            keyword_like = f"%{keyword}%"
            if keyword.isdigit():
                where_clauses.append(
                    "(CAST(id AS TEXT) = ? OR text LIKE ? COLLATE NOCASE)"
                )
                params.extend([keyword, keyword_like])
            else:
                where_clauses.append(
                    "("
                    "text LIKE ? COLLATE NOCASE "
                    "OR COALESCE(json_extract(metadata, '$.memory_type'), '') LIKE ? COLLATE NOCASE"
                    ")"
                )
                params.extend([keyword_like, keyword_like])

        where_clause = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        # 与 idx_doc_create_time 首列逐字匹配，created_desc/asc 可走索引排序
        created_expr = (
            "COALESCE(CAST(json_extract(metadata, '$.create_time') AS REAL), 0)"
        )
        updated_expr = (
            "COALESCE("
            "CAST(json_extract(metadata, '$.updated_at') AS REAL),"
            "COALESCE(CAST(json_extract(metadata, '$.create_time') AS REAL), 0),"
            "0)"
        )
        importance_raw_expr = (
            "COALESCE(CAST(json_extract(metadata, '$.importance') AS REAL), 0.5)"
        )
        importance_expr = (
            f"CASE WHEN {importance_raw_expr} <= 1.0 "
            f"THEN {importance_raw_expr} * 10.0 ELSE {importance_raw_expr} END"
        )
        sort_options = {
            "created_desc": f"{created_expr} DESC, id DESC",
            "created_asc": f"{created_expr} ASC, id ASC",
            "updated_desc": f"{updated_expr} DESC, id DESC",
            "updated_asc": f"{updated_expr} ASC, id ASC",
            "importance_desc": f"{importance_expr} DESC, id DESC",
            "importance_asc": f"{importance_expr} ASC, id ASC",
            "type_asc": f"{type_expr} ASC, id DESC",
            "type_desc": f"{type_expr} DESC, id DESC",
            "id_desc": "id DESC",
            "id_asc": "id ASC",
        }
        sort_expr = sort_options.get(sort_key)
        if sort_expr is None:
            sort_key = "created_desc"
            sort_expr = sort_options[sort_key]

        count_cursor = await self.db_connection.execute(
            f"SELECT COUNT(*) AS total FROM documents {where_clause}",
            params,
        )
        count_row = await count_cursor.fetchone()
        total = int(count_row["total"]) if count_row else 0

        cursor = await self.db_connection.execute(
            f"""
            SELECT id, doc_id, text, metadata, created_at, updated_at
            FROM documents
            {where_clause}
            ORDER BY {sort_expr}
            LIMIT ? OFFSET ?
            """,
            (*params, page_size, offset),
        )
        rows = await cursor.fetchall()

        items = [
            {
                "id": row["id"],
                "doc_id": row["doc_id"],
                "text": row["text"],
                "metadata": row["metadata"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": (offset + page_size) < total,
            "sort": sort_key,
        }

    async def list_available_personas(self) -> list[str]:
        """列出当前适配器可见范围内非删除记忆所包含的去重 persona_id 列表。"""
        if self.db_connection is None:
            raise RuntimeError("数据库连接未初始化")

        ownership, ownership_params = adapter_sql("metadata")
        cursor = await self.db_connection.execute(
            f"""
            SELECT DISTINCT json_extract(metadata, '$.persona_id') AS persona_id
            FROM documents
            WHERE {ownership}
              AND COALESCE(json_extract(metadata, '$.status'), 'active') != 'deleted'
            """,
            ownership_params,
        )
        rows = await cursor.fetchall()
        personas: set[str] = set()
        for row in rows:
            raw = row[0]
            cleaned = str(raw).strip() if raw is not None else ""
            personas.add(cleaned or "default")
        return sorted(personas)

    async def find_similar_pairs(
        self, memory_ids: list[int], threshold: float
    ) -> list[tuple[int, int, float]]:
        """
        批量查找语义相似的记忆对（供记忆整合的语义聚类使用）。

        Args:
            memory_ids: 候选记忆ID列表
            threshold: 相似度阈值

        Returns:
            List[Tuple[int, int, float]]: (id_a, id_b, similarity) 相似对列表

        Raises:
            RuntimeError: 向量检索器未就绪时抛出
        """
        if self.vector_retriever is None:
            raise RuntimeError("vector_retriever 未就绪")
        return await self.vector_retriever.find_similar_pairs(memory_ids, threshold)

    async def find_similar_memory(
        self,
        content: str,
        *,
        session_id: str | None = None,
        persona_id: str | None = None,
        threshold: float = 0.92,
        limit: int = 3,
        return_embedding: bool = False,
    ) -> dict[str, Any] | tuple[dict[str, Any] | None, list[float] | None] | None:
        """Return the most similar active memory in the same scope, if any.

        Args:
            content: Newly generated summary text.
            session_id: Memory scope to compare within.
            persona_id: Persona filter used by the vector retriever.
            threshold: Minimum cosine similarity to treat as a duplicate.
            limit: Number of candidates fetched from the vector index.
            return_embedding: 为 True 时返回 ``(duplicate, embedding)``，其中
                embedding 是本次检索已计算出的查询向量，供写入路径直接复用；
                索引为空、旧宿主适配器或文本超出检索截断预算时为 None。

        Returns:
            The best matching ``{"id", "similarity"}`` above the threshold, else
            None; ``return_embedding=True`` 时返回 ``(duplicate, embedding)``。
        """
        if not content or not content.strip() or self.vector_retriever is None:
            return (None, None) if return_embedding else None
        # 近重复检测同样要算查询向量；先跟随宿主切换到最新的 Provider 实例。
        self._sync_embedding_provider()
        # 复用 retrieve_vectors 的查询向量缓存：同一 (provider, query) 只计算一次，
        # 检索结束后取出该向量交给写入路径，避免同一文本二次调用 embedding。
        outer_cache = query_embeddings.get()
        cache = outer_cache if outer_cache is not None else {}
        token = query_embeddings.set(cache) if outer_cache is None else None
        try:
            try:
                results = await self.vector_retriever.search(
                    content,
                    max(1, min(int(limit), 20)),
                    session_id=session_id,
                    persona_id=persona_id,
                    document_query=True,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "[MemoryEngine] 近重复检测失败，按新记忆写入", exc_info=True
                )
                return (None, None) if return_embedding else None

            embedding: list[float] | None = None
            # 检索只对前 2000 字符做 embedding；超出时与写入输入不一致，不复用
            if return_embedding and len(content) <= 2000:
                faiss_db = getattr(self.vector_retriever, "faiss_db", None)
                provider = getattr(faiss_db, "embedding_provider", None)
                task = cache.get(
                    (
                        id(provider),
                        self.config.get("embedding_doc_prefix", "") + content,
                    )
                )
                if task is not None and task.done() and not task.cancelled():
                    try:
                        embedding = [float(value) for value in task.result()]
                    except Exception:
                        embedding = None
        finally:
            if token is not None:
                query_embeddings.reset(token)
                for pending in cache.values():
                    if not pending.done():
                        pending.cancel()
                if cache:
                    await asyncio.gather(*cache.values(), return_exceptions=True)

        best: dict[str, Any] | None = None
        for result in results:
            if result.score < threshold or (
                best and result.score <= best["similarity"]
            ):
                continue
            metadata = safe_json_dict(result.metadata)
            if metadata.get("superseded_by") is not None:
                continue
            if _opposite_preference(content, result.content):
                continue
            best = {"id": result.doc_id, "similarity": result.score}
        if return_embedding:
            return best, embedding
        return best

    async def get_memory_source(self, memory_id: int) -> list[dict[str, Any]]:
        """Return structured source messages for one memory."""
        if (
            current_adapter_access.get() is not None
            and await self.get_memory(memory_id) is None
        ):
            return []
        if self.db_connection is None:
            return []
        cursor = await self.db_connection.execute(
            "SELECT source_json FROM memory_sources WHERE memory_id = ?",
            (int(memory_id),),
        )
        row = await cursor.fetchone()
        if not row:
            return []
        try:
            value = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return []
        return value if isinstance(value, list) else []

    async def get_memory_transfer_records(
        self, memory_ids: list[int] | None = None
    ) -> list[dict[str, Any]]:
        """Return portable memory records without retrieval-index internals."""
        if self.db_connection is None:
            return []

        normalized_ids: list[int] | None = None
        if memory_ids is not None:
            normalized_ids = list(dict.fromkeys(int(item) for item in memory_ids))
            if not normalized_ids:
                return []

        async def _fetch_rows(batch: list[int] | None):
            db_connection = self.db_connection
            if db_connection is None:
                return []
            params: list[Any] = []
            ownership, ownership_params = adapter_sql("d.metadata")
            where_clause = f"WHERE {ownership}"
            params.extend(ownership_params)
            if batch is not None:
                placeholders = ",".join("?" * len(batch))
                where_clause += f" AND d.id IN ({placeholders})"
                params.extend(batch)
            cursor = await db_connection.execute(
                f"""
            SELECT d.id, d.text, d.metadata, d.created_at, d.updated_at,
                   s.source_json
            FROM documents AS d
            LEFT JOIN memory_sources AS s ON s.memory_id = d.id
            {where_clause}
            ORDER BY d.id ASC
            """,
                params,
            )
            return await cursor.fetchall()

        if normalized_ids is None:
            rows = await _fetch_rows(None)
        else:
            rows = []
            for offset in range(0, len(normalized_ids), 500):
                rows.extend(await _fetch_rows(normalized_ids[offset : offset + 500]))
            rows.sort(key=lambda row: int(row["id"]))
        records: list[dict[str, Any]] = []

        def _build_records() -> list[dict[str, Any]]:
            # 逐行 JSON 解析属于 CPU 密集工作，整体在 to_thread 中执行
            for row in rows:
                metadata = safe_json_dict(row["metadata"])
                source_messages: list[dict[str, Any]] = []
                if row["source_json"]:
                    try:
                        parsed_source = json.loads(row["source_json"])
                    except (json.JSONDecodeError, TypeError):
                        parsed_source = []
                    if isinstance(parsed_source, list):
                        source_messages = parsed_source
                records.append(
                    {
                        "original_id": int(row["id"]),
                        "content": str(row["text"] or ""),
                        "importance": clamp_float(
                            metadata.get("importance"), default=0.5
                        ),
                        "session_id": metadata.get("session_id"),
                        "persona_id": metadata.get("persona_id"),
                        "metadata": metadata,
                        "source_messages": source_messages,
                        "storage_created_at": row["created_at"],
                        "storage_updated_at": row["updated_at"],
                    }
                )
            return records

        await asyncio.to_thread(_build_records)
        return records

    async def get_memory_import_keys(self) -> set[tuple[str, str, str]]:
        """Return duplicate keys for existing memories."""
        if self.db_connection is None:
            return set()
        # 只取去重键所需的列，避免把整份 metadata 拉进内存
        cursor = await self.db_connection.execute(
            "SELECT text, "
            "CASE WHEN json_valid(metadata) "
            "THEN json_extract(metadata, '$.session_id') END AS session_id, "
            "CASE WHEN json_valid(metadata) "
            "THEN json_extract(metadata, '$.persona_id') END AS persona_id "
            "FROM documents"
        )
        rows = await cursor.fetchall()

        def _compute_keys() -> set[tuple[str, str, str]]:
            return {
                memory_import_key(
                    str(row["text"] or ""),
                    row["session_id"],
                    row["persona_id"],
                )
                for row in rows
            }

        return await asyncio.to_thread(_compute_keys)

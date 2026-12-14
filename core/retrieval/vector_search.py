"""Shared query embeddings and bounded, scope-aware vector candidate expansion."""

import asyncio
import json
from contextvars import ContextVar
from types import SimpleNamespace

from ..faiss_async_persist import get_async_persister
from ..group_personal import is_group_personal_scope
from ..memory_scope import (
    adapter_sql,
    adapter_visible,
    current_adapter_access,
    memory_scope_sql,
    memory_scope_visible,
    normalize_memory_scopes,
)
from ..utils.json_utils import safe_json_dict

query_embeddings = ContextVar("livingmemory_query_embeddings", default=None)


async def retrieve_documents(
    db, metadata_filters, ids=None, limit=100, offset=0, *, ids_only=False
):
    """Apply request ownership in SQL before limiting host document reads."""
    predicate, adapters = adapter_sql("metadata")
    multi_value_filters = any(
        isinstance(value, (list, tuple, set)) for value in metadata_filters.values()
    )
    access = current_adapter_access.get()
    scoped = normalize_memory_scopes(metadata_filters.get("session_id")) or []
    if (
        not ids_only
        and (access is None or access.adapter_ids is None)
        and not multi_value_filters
        and not any(is_group_personal_scope(scope) for scope in scoped)
    ):
        documents = await db.document_storage.get_documents(
            metadata_filters=metadata_filters, ids=ids, limit=limit, offset=offset
        )
        return [
            doc
            for doc in documents
            if adapter_visible(safe_json_dict(doc.get("metadata")))
        ]
    from sqlalchemy import text

    values = {f"adapter_{i}": value for i, value in enumerate(adapters)}
    for i in range(len(adapters)):
        predicate = predicate.replace("?", f":adapter_{i}", 1)
    conditions = [predicate]
    for key, value in metadata_filters.items():
        if key == "session_id":
            clause, scope_params = memory_scope_sql(
                "json_extract(metadata, '$.session_id')", value
            )
            for index, scope in enumerate(scope_params):
                name = f"session_scope_{index}"
                clause = clause.replace("?", f":{name}", 1)
                values[name] = scope
            if clause:
                conditions.append(clause)
            continue
        scopes = normalize_memory_scopes(value)
        if scopes is not None:
            placeholders = ",".join(
                f":filter_{key}_{index}" for index in range(len(scopes))
            )
            conditions.append(f"json_extract(metadata, '$.{key}') IN ({placeholders})")
            for index, scope in enumerate(scopes):
                values[f"filter_{key}_{index}"] = scope
        else:
            conditions.append(f"json_extract(metadata, '$.{key}') = :filter_{key}")
            values[f"filter_{key}"] = value
    if ids is not None:
        if not ids:
            return []
        conditions.append(
            "id IN (" + ",".join(f":id_{i}" for i in range(len(ids))) + ")"
        )
        values.update({f"id_{i}": value for i, value in enumerate(ids)})
    columns = "id" if ids_only else "id, doc_id, text, metadata"
    sql = f"SELECT {columns} FROM documents WHERE " + " AND ".join(conditions)
    if limit is not None:
        sql += " LIMIT :limit OFFSET :offset"
        values.update(limit=limit, offset=offset or 0)
    async with db.document_storage.get_session() as session:
        result = await session.execute(text(sql), values)
        if ids_only:
            import numpy as np

            return np.fromiter(result.scalars(), dtype=np.int64)
        return [
            dict(row, metadata=json.loads(row["metadata"] or "{}"))
            for row in result.mappings()
        ]


async def retrieve_vectors(db, query, k, filters, *, source_key="id", prefix=""):
    """Retrieve unique active candidates without repeating the embedding request.

    Args:
        db: AstrBot vector database.
        query: Query text; the same budget applies to both vector routes.
        k: Maximum number of results.
        filters: Session and persona restrictions.
        prefix: Model-specific input prefix, excluded from stored text.
        source_key: Document field used to deduplicate graph source memories.

    Returns:
        Ranked vector hits. 作用域候选不超过 8192 条时用 IDSelectorBatch 一次
        搜索；超过时才回退到扩窗重查，避免大作用域构造过大的选择器。
    """
    if k <= 0:
        return []
    query = prefix + query[:2000]
    storage = getattr(db, "embedding_storage", None)
    total = getattr(getattr(storage, "index", None), "ntotal", None)
    native = isinstance(total, int)
    cap = min(total, 8192) if native else 8192
    if native and not total:
        return []
    fetch_k = min(cap, max(k * (4 if filters else 2), k))

    search_options = {}
    if native:
        import numpy as np

        access = current_adapter_access.get()
        adapter_restricted = access is not None and access.adapter_ids is not None
        if filters or adapter_restricted:
            import faiss

            # 先把作用域内的文档 id 取出来，用 IDSelectorBatch 一次过滤。
            # 否则 ANN 只按相似度取候选，再在 Python 里丢弃其他会话的命中，
            # 稀疏作用域要翻倍重查 6-7 轮，每轮取回整行 text/metadata。
            allowed_ids = await retrieve_documents(
                db,
                filters,
                limit=None if adapter_restricted else cap + 1,
                ids_only=True,
            )
            if not allowed_ids.size:
                return []
            if adapter_restricted or len(allowed_ids) <= cap:
                search_options["params"] = faiss.SearchParameters(
                    sel=faiss.IDSelectorBatch(allowed_ids)
                )
                cap = min(len(allowed_ids), cap)
                fetch_k = min(fetch_k, cap)
            del allowed_ids

        provider = db.embedding_provider
        cache = query_embeddings.get()
        if cache is None:
            embedding = await provider.get_embedding(query)
        else:
            key = (id(provider), query)
            if key not in cache:
                cache[key] = asyncio.create_task(provider.get_embedding(query))
            embedding = await asyncio.shield(cache[key])
        vector = np.asarray(embedding, dtype=np.float32).ravel()
        if vector.size != storage.dimension or not np.isfinite(vector).all():
            raise ValueError("Invalid query embedding")

    # 作用域过滤值预先归一化，避免在候选循环里对每个命中重复解析。
    python_filters = [
        (key, normalize_memory_scopes(value), value) for key, value in filters.items()
    ]

    # 候选窗口翻倍重查时复用已取回的文档，避免每轮重复 SQL + JSON 解析；
    # 每轮只需查询新增的 kNN id。
    documents_by_id: dict[int, dict] = {}

    while True:
        if native:
            persister = get_async_persister(storage)
            if persister is not None:
                scores, indices = await persister.search(
                    vector, fetch_k, **search_options
                )
            elif search_options:
                scores, indices = storage.index.search(
                    vector.reshape(1, -1), fetch_k, **search_options
                )
            else:
                scores, indices = await storage.search(vector, fetch_k)
            ids = [int(value) for value in indices[0] if value >= 0]
            new_ids = [doc_id for doc_id in ids if doc_id not in documents_by_id]
            if new_ids:
                documents = await retrieve_documents(
                    db,
                    metadata_filters=filters,
                    ids=new_ids,
                    limit=len(new_ids),
                )
                documents_by_id.update(
                    {int(document["id"]): document for document in documents}
                )
            by_id = documents_by_id
            raw = [
                SimpleNamespace(
                    data=by_id[int(doc_id)], similarity=1.0 - float(score) / 2.0
                )
                for score, doc_id in zip(scores[0], indices[0])
                if int(doc_id) in by_id
            ]
            exhausted = len(ids) < fetch_k
        else:
            # Older host adapters expose only retrieve; preserve their public API.
            host_filters = {
                key: value
                for key, value in filters.items()
                if not isinstance(value, (list, tuple, set))
                and not (key == "session_id" and is_group_personal_scope(value))
            }
            raw = await db.retrieve(
                query=query,
                k=fetch_k,
                fetch_k=fetch_k,
                rerank=False,
                metadata_filters=host_filters or None,
            )
            exhausted = not filters and len(raw) < fetch_k

        results = []
        seen = set()
        for hit in raw:
            metadata = hit.data.get("metadata") or {}
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except (ValueError, TypeError):
                    continue
            if not isinstance(metadata, dict):
                continue
            if str(metadata.get("status") or "active") != "active":
                continue
            if not adapter_visible(metadata):
                continue
            if any(
                (
                    not memory_scope_visible(metadata, scopes)
                    if key == "session_id" and scopes is not None
                    else metadata.get(key) not in scopes
                    if scopes is not None
                    else metadata.get(key) != raw_value
                )
                for key, scopes, raw_value in python_filters
            ):
                continue
            identity = (
                hit.data.get("id") if source_key == "id" else metadata.get(source_key)
            )
            if identity is None or identity in seen:
                continue
            seen.add(identity)
            results.append(hit)
            if len(results) >= k:
                return results
        if exhausted or fetch_k >= cap:
            return results
        fetch_k = min(cap, fetch_k * 2)

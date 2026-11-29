"""
向量检索器 - 基于Faiss的向量密集检索
封装AstrBot的FaissVecDB,提供统一的检索接口
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..faiss_async_persist import get_async_persister
from ..memory_scope import normalize_memory_scopes
from .vector_search import retrieve_vectors

if TYPE_CHECKING:
    from astrbot.core.db.vec_db.faiss_impl.vec_db import FaissVecDB

_TRUNCATED_CONTENT_MARKER = "\n...[中间内容已截断]...\n"


@dataclass
class VectorResult:
    """向量检索结果"""

    doc_id: int
    score: float
    content: str
    metadata: dict[str, Any]


async def delete_faiss_documents_by_ids(
    faiss_db,
    doc_ids: list[int],
) -> list[int] | None:
    """Delete known FAISS document IDs with one index persistence operation.

    Returns ``None`` when the installed AstrBot storage does not expose the
    required bulk-capable primitives, allowing callers to use a compatibility
    fallback.
    """
    if not doc_ids:
        return []

    embedding_storage = getattr(faiss_db, "embedding_storage", None)
    document_storage = getattr(faiss_db, "document_storage", None)
    embedding_delete = getattr(embedding_storage, "delete", None)
    get_documents = getattr(document_storage, "get_documents", None)
    delete_by_uuid = getattr(document_storage, "delete_document_by_doc_id", None)
    if not (
        callable(embedding_delete)
        and callable(get_documents)
        and callable(delete_by_uuid)
    ):
        return None

    unique_ids = list(dict.fromkeys(int(doc_id) for doc_id in doc_ids))
    documents = await get_documents(
        metadata_filters={},
        ids=unique_ids,
        offset=0,
        limit=len(unique_ids),
    )
    deletable = [doc for doc in documents if doc.get("doc_id")]
    if not deletable:
        return []

    found_ids = [int(doc["id"]) for doc in deletable]
    await embedding_delete(found_ids)
    for document in deletable:
        await delete_by_uuid(document["doc_id"])
    return found_ids


class VectorRetriever:
    """
    向量密集检索器

    封装AstrBot的FaissVecDB,提供统一的向量相似度检索接口。
    主要特性:
    1. 保持查询文本原样检索，避免额外预处理带来的行为分叉
    2. 元数据包含:importance, create_time, last_access_time, session_id, persona_id
    3. 相似度分数已归一化到[0,1]区间
    4. 支持通过metadata过滤session_id和persona_id
    5. ID映射缓存优化UUID查询性能
    """

    def __init__(
        self,
        faiss_db: FaissVecDB,
        config: dict[str, Any] | None = None,
    ):
        """
        初始化向量检索器

        Args:
            faiss_db: FaissVecDB实例
            config: 配置字典(可选)
        """
        self.faiss_db = faiss_db
        self.config = config or {}

        # 优化3: ID映射缓存 (int_id -> uuid)
        self._id_cache: dict[int, str] = {}
        self._cache_max_size = self.config.get("id_cache_size", 1000)

    @staticmethod
    def _fit_content_for_embedding(content: str, max_chars: int) -> str:
        """Keep both the opening context and tail conclusion within a char budget."""
        if len(content) <= max_chars:
            return content

        if max_chars <= len(_TRUNCATED_CONTENT_MARKER):
            return content[:max_chars]

        available = max_chars - len(_TRUNCATED_CONTENT_MARKER)
        head_chars = available // 2
        tail_chars = available - head_chars
        return content[:head_chars] + _TRUNCATED_CONTENT_MARKER + content[-tail_chars:]

    async def add_document(
        self,
        content: str,
        metadata: dict[str, Any] | None = None,
        *,
        embedding: list[float] | None = None,
    ) -> int:
        """
        添加文档到向量库

        Args:
            content: 文档内容
            metadata: 文档元数据(必须包含:importance, create_time, last_access_time,
                     session_id, persona_id)
            embedding: 可选预计算向量（同一文本在做近重复检测时已算过 embedding 的
                场景直接复用，避免重复调用 Embedding Provider）；为 None 时按原路径
                由宿主向量库生成向量。

        Returns:
            int: 文档ID
        """
        # 确保metadata存在
        metadata = metadata or {}

        # 验证必需的元数据字段
        required_fields = [
            "importance",
            "create_time",
            "last_access_time",
            "session_id",
            "persona_id",
        ]
        for field in required_fields:
            if field not in metadata:
                # 提供默认值
                if field == "importance":
                    metadata[field] = 0.5
                elif field in ["create_time", "last_access_time"]:
                    import time

                    metadata[field] = time.time()
                else:  # session_id, persona_id
                    metadata[field] = None

        # 插入到Faiss向量库，同样截断过长内容防止 embedding token 超限
        _MAX_CONTENT_CHARS = 4000
        insert_content = content
        if len(insert_content) > _MAX_CONTENT_CHARS:
            from astrbot.api import logger as _logger

            _logger.warning(
                f"[VectorRetriever] 记忆内容过长 ({len(insert_content)} 字符)，"
                f"保留开头和结尾并压缩至 {_MAX_CONTENT_CHARS} 字符"
            )
            insert_content = self._fit_content_for_embedding(
                insert_content,
                _MAX_CONTENT_CHARS,
            )

        # 无预计算向量且无需截断时，沿用宿主向量库的完整插入路径
        if embedding is None and insert_content == content:
            return await self.faiss_db.insert(content=content, metadata=metadata)

        # The document is the source of truth; only the embedding input is bounded.
        import asyncio
        import uuid

        import numpy as np

        if embedding is None:
            embedding = await self.faiss_db.embedding_provider.get_embedding(
                insert_content
            )
        vector = np.asarray(embedding, dtype=np.float32)
        storage = self.faiss_db.embedding_storage
        if vector.ndim != 1 or vector.shape[0] != storage.dimension:
            raise ValueError("Embedding dimension does not match the vector index")
        if not np.isfinite(vector).all():
            raise ValueError("Embedding contains non-finite values")
        document_uuid = str(uuid.uuid4())
        doc_id = await self.faiss_db.document_storage.insert_document(
            document_uuid, content, metadata
        )
        try:
            await storage.insert(vector, doc_id)
        except BaseException:
            await asyncio.shield(self.faiss_db.delete(document_uuid))
            raise

        return doc_id

    async def search(
        self,
        query: str,
        k: int = 10,
        session_id: str | None = None,
        persona_id: str | None = None,
    ) -> list[VectorResult]:
        """
        执行向量相似度搜索

        Args:
            query: 查询字符串
            k: 返回的结果数量
            session_id: 会话ID过滤(可选)
            persona_id: 人格ID过滤(可选)

        Returns:
            List[VectorResult]: 向量检索结果,按相似度降序排列
        """
        if not query or not query.strip():
            return []

        processed_query = query

        # 防止 embedding API token 超限：截断过长的查询文本
        # 大多数 embedding 模型限制在 8192 tokens 以内，按字符数保守截断
        _MAX_QUERY_CHARS = 2000
        if len(processed_query) > _MAX_QUERY_CHARS:
            from astrbot.api import logger as _logger

            _logger.warning(
                f"[VectorRetriever] 查询文本过长 ({len(processed_query)} 字符)，"
                f"截断至 {_MAX_QUERY_CHARS} 字符以避免 token 超限"
            )
            processed_query = processed_query[:_MAX_QUERY_CHARS]

        # 构建元数据过滤器
        metadata_filters = {}
        scopes = normalize_memory_scopes(session_id)
        if scopes is not None:
            metadata_filters["session_id"] = scopes[0] if len(scopes) == 1 else scopes
        if persona_id is not None:
            metadata_filters["persona_id"] = persona_id

        faiss_results = await retrieve_vectors(
            self.faiss_db, processed_query, k, metadata_filters
        )

        # 转换为VectorResult格式
        results = []
        for result in faiss_results:
            # FaissVecDB返回的Result对象包含similarity和data
            # data是包含id, text, metadata的字典
            doc_data = result.data
            metadata = doc_data.get("metadata")
            if (
                isinstance(metadata, dict)
                and str(metadata.get("status") or "active") != "active"
            ):
                continue
            results.append(
                VectorResult(
                    doc_id=doc_data["id"],
                    score=result.similarity,  # FaissVecDB已经归一化到[0,1]
                    content=doc_data["text"],
                    metadata=doc_data["metadata"],
                )
            )

        return results[:k]

    async def _get_uuid_from_id(self, doc_id: int) -> str | None:
        """
        获取文档的UUID（带缓存优化）

        Args:
            doc_id: 整数文档ID

        Returns:
            Optional[str]: UUID字符串，如果不存在返回None
        """
        # 优化3: 先查缓存
        if doc_id in self._id_cache:
            return self._id_cache[doc_id]

        from astrbot.api import logger

        try:
            doc_storage = self.faiss_db.document_storage
            docs = await doc_storage.get_documents(
                metadata_filters={}, ids=[doc_id], limit=1
            )

            if not docs or len(docs) == 0:
                return None

            uuid_doc_id = docs[0].get("doc_id")

            # 更新缓存
            if uuid_doc_id and len(self._id_cache) < self._cache_max_size:
                self._id_cache[doc_id] = uuid_doc_id

            return uuid_doc_id

        except Exception as e:
            logger.error(f"[UUID查询] 失败 (doc_id={doc_id}): {e}")
            return None

    async def update_metadata(self, doc_id: int, metadata: dict[str, Any]) -> bool:
        """
        更新文档元数据（使用ORM方式）

        Args:
            doc_id: 文档ID (整数 id)
            metadata: 新的元数据字典

        Returns:
            bool: 是否成功更新
        """
        import json

        from astrbot.api import logger

        try:
            doc_storage = self.faiss_db.document_storage

            # 通过 id 获取文档
            docs = await doc_storage.get_documents(
                metadata_filters={}, ids=[doc_id], limit=1
            )

            if not docs or len(docs) == 0:
                logger.warning(f"[元数据更新] 文档不存在 (doc_id={doc_id})")
                return False

            doc = docs[0]

            # 获取当前元数据并更新
            current_metadata_str = doc.get("metadata", "{}")
            if isinstance(current_metadata_str, str):
                try:
                    current_metadata = json.loads(current_metadata_str)
                except (json.JSONDecodeError, TypeError):
                    current_metadata = {}
            else:
                current_metadata = current_metadata_str or {}

            # 合并新元数据
            current_metadata.update(metadata)

            # 优化2: 使用参数化查询确保SQL安全
            async with doc_storage.get_session() as session, session.begin():
                from sqlalchemy import text

                # 使用参数化查询，避免SQL注入
                stmt = text("UPDATE documents SET metadata = :metadata WHERE id = :id")
                await session.execute(
                    stmt,
                    {
                        "metadata": json.dumps(current_metadata, ensure_ascii=False),
                        "id": doc_id,
                    },
                )

            logger.debug(f"[元数据更新] 成功 (doc_id={doc_id})")
            return True

        except Exception as e:
            from astrbot.api import logger

            logger.error(f"[元数据更新] 失败 (doc_id={doc_id}): {e}", exc_info=True)
            return False

    async def delete_document(self, doc_id: int) -> bool:
        """
        删除文档（修复版：正确使用 FaissVecDB.delete API + 缓存优化）

        Args:
            doc_id: 文档ID (documents表中的整数id)

        Returns:
            bool: 是否成功删除
        """
        from astrbot.api import logger

        try:
            # 优化3: 使用缓存的UUID查询方法
            uuid_doc_id = await self._get_uuid_from_id(doc_id)

            if not uuid_doc_id:
                logger.warning(f"[向量删除] 文档不存在或缺少UUID (doc_id={doc_id})")
                return False

            # 使用 UUID 调用 FaissVecDB.delete()
            # 这会同时删除 document_storage 和 embedding_storage
            await self.faiss_db.delete(uuid_doc_id)

            # 从缓存中移除
            self._id_cache.pop(doc_id, None)

            logger.debug(f"[向量删除] 成功删除 (doc_id={doc_id}, uuid={uuid_doc_id})")
            return True

        except Exception as e:
            from astrbot.api import logger

            logger.error(f"[向量删除] 失败 (doc_id={doc_id}): {e}", exc_info=True)
            return False

    async def delete_documents(self, doc_ids: list[int]) -> list[int]:
        """Delete multiple vector documents with one index save when supported."""
        deleted_ids = await delete_faiss_documents_by_ids(self.faiss_db, doc_ids)
        if deleted_ids is None:
            deleted_ids = []
            for doc_id in dict.fromkeys(doc_ids):
                if await self.delete_document(doc_id):
                    deleted_ids.append(doc_id)
        if len(deleted_ids) != len(set(doc_ids)):
            missing = sorted(set(doc_ids) - set(deleted_ids))
            raise RuntimeError(f"批量向量删除未找到文档: {missing}")

        for doc_id in deleted_ids:
            self._id_cache.pop(doc_id, None)
        return deleted_ids

    async def find_similar_pairs(
        self,
        doc_ids: list[int],
        threshold: float,
        k: int = 5,
        batch_size: int = 1024,
    ) -> list[tuple[int, int, float]]:
        """在给定 doc_ids 之间批量查找相似对（供记忆整合的语义聚类使用）。

        直接复用索引中已存储的向量（index.reconstruct），不重复调用 Embedding API，
        并用 Faiss 的批量搜索在候选间找相似对，可扩展到上万条记忆。

        Args:
            doc_ids: 参与聚类的文档 id 列表。
            threshold: 相似度阈值（余弦近似，与 retrieve 归一化一致）。
            k: 每个向量查找的邻居数。
            batch_size: 每次批量搜索的查询向量数（控制内存峰值）。

        Returns:
            [(a, b, similarity), ...]，其中 a < b 且 similarity >= threshold，去重。
        """
        import numpy as np

        from astrbot.api import logger as _logger

        unique_ids = list(dict.fromkeys(int(doc_id) for doc_id in doc_ids))
        if len(unique_ids) < 2:
            return []

        storage = self.faiss_db.embedding_storage
        persister = get_async_persister(storage)
        # 与增删/换索引互斥：分析期间必须持有读者锁，否则可能读到半更新的索引。
        lock = (
            persister.read_index()
            if persister is not None
            else contextlib.nullcontext(storage.index)
        )

        async with lock as index:
            if index is None:
                return []

            vectors: list[np.ndarray] = []
            valid_ids: list[int] = []
            id_to_pos: dict[int, int] | None = None
            base_index: Any = None
            reconstruct_unsupported = False

            for doc_id in unique_ids:
                vec: np.ndarray | None = None
                if not reconstruct_unsupported:
                    try:
                        vec = index.reconstruct(doc_id)
                    except RuntimeError as exc:
                        if (
                            "not implemented" in str(exc).lower()
                            and hasattr(index, "id_map")
                            and hasattr(index, "index")
                        ):
                            import faiss

                            reconstruct_unsupported = True
                            id_map = faiss.vector_to_array(index.id_map)
                            id_to_pos = {
                                int(stored_id): pos
                                for pos, stored_id in enumerate(id_map)
                            }
                            base_index = faiss.downcast_index(index.index)
                        else:
                            continue
                    except Exception:
                        # Skip documents whose vectors are missing or deleted.
                        continue

                if reconstruct_unsupported:
                    pos = id_to_pos.get(doc_id) if id_to_pos is not None else None
                    if pos is None or base_index is None:
                        continue
                    try:
                        vec = base_index.reconstruct(pos)
                    except Exception:
                        continue

                if vec is not None:
                    vectors.append(vec)
                    valid_ids.append(doc_id)

            if not valid_ids:
                _logger.warning(
                    "[VectorRetriever] Semantic clustering reconstructed 0 vectors "
                    f"(candidates={len(unique_ids)}, index_type={type(index).__name__})"
                )
                return []

            if len(valid_ids) < 2:
                return []

            pairs: list[tuple[int, int, float]] = []
            seen: set[tuple[int, int]] = set()
            valid_id_set = set(valid_ids)

            for start in range(0, len(valid_ids), batch_size):
                chunk_ids = valid_ids[start : start + batch_size]
                matrix = np.stack(vectors[start : start + batch_size]).astype("float32")
                try:
                    scores, indices = index.search(matrix, k + 1)
                except Exception as e:
                    _logger.warning(f"[VectorRetriever] 批量向量检索失败: {e}")
                    continue
                similarities = 1.0 - scores / 2.0
                for i, doc_id in enumerate(chunk_ids):
                    for j in range(indices.shape[1]):
                        nb_id = int(indices[i][j])
                        if nb_id < 0 or nb_id == doc_id or nb_id not in valid_id_set:
                            continue
                        sim = float(similarities[i][j])
                        if sim < threshold:
                            continue
                        a, b = (doc_id, nb_id) if doc_id < nb_id else (nb_id, doc_id)
                        if (a, b) not in seen:
                            seen.add((a, b))
                            pairs.append((a, b, sim))

            return pairs

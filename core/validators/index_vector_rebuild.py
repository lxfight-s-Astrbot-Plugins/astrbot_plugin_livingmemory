"""向量索引重建与增量修复逻辑（从 ``IndexValidator`` 拆出）。"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, cast

from astrbot.api import logger

from ..faiss_async_persist import get_async_persister
from ..utils.faiss_path_bridge import read_index_safe, write_index_safe

if TYPE_CHECKING:
    import aiosqlite


class IndexVectorRebuildMixin:
    """负责 Embedding 批重试、缺失向量修复与全量向量索引重建。"""

    if TYPE_CHECKING:

        def get_provider_fingerprint(self) -> str: ...

        async def _get_document_ids(self) -> set[int]: ...

        def _get_vector_ids(self) -> set[int] | None: ...

        def _get_vector_count(self) -> int: ...

        @staticmethod
        def _get_ids_from_index(index: Any) -> set[int] | None: ...

        @staticmethod
        def _failure_ratio(errors: int, total: int) -> float: ...

        def _iter_document_batches(
            self,
            batch_size: int,
            document_ids: set[int] | None = None,
        ) -> AsyncIterator[list[aiosqlite.Row]]: ...

    async def _embed_batch_with_retry(
        self,
        provider: Any,
        contents: list[str],
        options: dict[str, Any],
    ) -> list[Any]:
        if not contents:
            return []

        max_retries = int(options["max_retries"])
        retry_base_delay = float(options["retry_base_delay"])
        embedding_batch_size = int(options["embedding_batch_size"])
        request_delay = float(options["request_delay"])
        tasks_limit = max(1, int(options.get("tasks_limit", 1)))
        vectors: list[Any] = []
        chunks = [
            contents[start : start + embedding_batch_size]
            for start in range(0, len(contents), embedding_batch_size)
        ]

        for wave_start in range(0, len(chunks), tasks_limit):
            wave = chunks[wave_start : wave_start + tasks_limit]
            logger.debug(
                "Embedding 并发窗口: "
                f"offset={wave_start}, requests={len(wave)}, total_requests={len(chunks)}"
            )
            wave_results = await asyncio.gather(
                *(
                    self._embed_request_with_retry(
                        provider,
                        chunk,
                        max_retries=max_retries,
                        retry_base_delay=retry_base_delay,
                    )
                    for chunk in wave
                )
            )
            for result in wave_results:
                vectors.extend(result)
            if request_delay > 0 and wave_start + tasks_limit < len(chunks):
                await asyncio.sleep(request_delay)

        return vectors

    async def _embed_request_with_retry(
        self,
        provider: Any,
        contents: list[str],
        *,
        max_retries: int,
        retry_base_delay: float,
    ) -> list[Any]:
        last_error: Exception | None = None

        for attempt in range(max_retries):
            try:
                get_embeddings = getattr(provider, "get_embeddings", None)
                if callable(get_embeddings):
                    return await cast(Any, get_embeddings)(contents)

                if hasattr(provider, "get_embeddings_batch"):
                    try:
                        return await provider.get_embeddings_batch(
                            contents,
                            batch_size=len(contents),
                            tasks_limit=1,
                            max_retries=1,
                        )
                    except TypeError:
                        return await provider.get_embeddings_batch(contents)

                vectors = []
                for content in contents:
                    vectors.append(await provider.get_embedding(content))
                return vectors
            except Exception as e:
                last_error = e
                if attempt >= max_retries - 1:
                    break
                wait_seconds = retry_base_delay * (2**attempt)
                logger.warning(
                    f"Embedding 批次失败，{wait_seconds:.1f}s 后重试 "
                    f"({attempt + 1}/{max_retries}): {e}"
                )
                if wait_seconds > 0:
                    await asyncio.sleep(wait_seconds)

        raise RuntimeError(f"Embedding 批次重试失败: {last_error}") from last_error

    async def _repair_missing_vectors(
        self,
        memory_engine: Any,
        missing_ids: set[int],
        options: dict[str, Any],
        progress_callback=None,
    ) -> dict[str, Any]:
        import numpy as np

        faiss_db = getattr(memory_engine, "faiss_db", None)
        embedding_storage = getattr(faiss_db, "embedding_storage", None)
        provider = getattr(faiss_db, "embedding_provider", None)
        if embedding_storage is None or provider is None:
            raise RuntimeError("无法修复向量索引：Embedding 组件未初始化")

        total = len(missing_ids)
        processed = 0
        failed_ids: set[int] = set()
        batch_delay = float(options["batch_delay"])
        max_failure_ratio = float(options["max_failure_ratio"])
        batch_index = 0

        prefix = memory_engine.config.get("embedding_doc_prefix", "")
        async for batch in self._iter_document_batches(
            int(options["batch_size"]), missing_ids
        ):
            batch_index += 1
            ids = [int(row[0]) for row in batch]
            contents = [prefix + (row[2] or "") for row in batch]
            logger.info(
                "向量补写批次开始: "
                f"batch={batch_index}, size={len(ids)}, "
                f"id_range={ids[0]}-{ids[-1]}, processed={processed}/{total}, "
                f"failed={len(failed_ids)}"
            )
            try:
                vectors = await self._embed_batch_with_retry(
                    provider, contents, options
                )
                vectors_array = np.asarray(vectors, dtype=np.float32)
                if vectors_array.ndim != 2 or len(vectors_array) != len(ids):
                    raise ValueError(
                        f"Embedding 返回数量不匹配: 期望 {len(ids)}，实际 {len(vectors_array)}"
                    )
                await embedding_storage.insert_batch(vectors_array, ids)
                processed += len(ids)
            except Exception as e:
                failed_ids.update(ids)
                logger.error(f"向量补写批次失败 ids={ids[:3]}...: {e}", exc_info=True)

            if progress_callback:
                await progress_callback(
                    processed,
                    total,
                    f"向量补写已处理 {processed}/{total} 条",
                )

            logger.info(
                "向量补写进度: "
                f"processed={processed}/{total}, failed={len(failed_ids)}, "
                f"failure_ratio={self._failure_ratio(len(failed_ids), total):.2%}"
            )

            if self._failure_ratio(len(failed_ids), total) > max_failure_ratio:
                break
            if batch_delay > 0:
                await asyncio.sleep(batch_delay)

        return {
            "mode": "repair",
            "processed": processed,
            "errors": len(failed_ids),
            "failed_ids": failed_ids,
            "switched": False,
            "partial": len(failed_ids) > 0,
        }

    async def _rebuild_vector_index_full(
        self,
        memory_engine: Any,
        total: int,
        options: dict[str, Any],
        progress_callback=None,
    ) -> dict[str, Any]:
        import faiss
        import numpy as np

        faiss_db = getattr(memory_engine, "faiss_db", None)
        embedding_storage = getattr(faiss_db, "embedding_storage", None)
        provider = getattr(faiss_db, "embedding_provider", None)
        if embedding_storage is None or provider is None:
            raise RuntimeError("无法重建向量索引：Embedding 组件未初始化")

        dimension = int(getattr(embedding_storage, "dimension", 0) or 0)
        if dimension <= 0:
            raise RuntimeError("无法重建向量索引：索引维度无效")

        index_path = getattr(embedding_storage, "path", None)
        temp_path = f"{index_path}.rebuild.tmp" if index_path else None
        metadata_path = f"{temp_path}.json" if temp_path else None
        # Resuming a batch encoded with another document prefix mixes vector spaces.
        prefix = memory_engine.config.get("embedding_doc_prefix", "")
        provider_fingerprint = self.get_provider_fingerprint() + prefix
        remaining_ids = await self._get_document_ids()

        temp_index = None
        if temp_path and metadata_path and os.path.exists(temp_path):
            try:
                with open(metadata_path, encoding="utf-8") as metadata_file:
                    checkpoint_metadata = json.load(metadata_file)
                if (
                    checkpoint_metadata.get("provider_fingerprint")
                    == provider_fingerprint
                    and int(checkpoint_metadata.get("dimension", 0)) == dimension
                ):
                    candidate = await asyncio.to_thread(read_index_safe, temp_path)
                    if int(getattr(candidate, "d", 0)) == dimension:
                        temp_index = candidate
                        logger.info(f"恢复向量重建检查点: vectors={candidate.ntotal}")
            except Exception as e:
                logger.warning(f"忽略无法恢复的向量重建检查点: {e}")

        processed = 0
        if temp_index is not None:
            active_count = len(remaining_ids)
            remaining_ids.difference_update(self._get_ids_from_index(temp_index) or ())
            processed = active_count - len(remaining_ids)
        else:

            def allocate_shadow():
                # FAISS exposes resize, but not reserve, for the flat code buffer.
                # Shrink only the empty shadow so growth never copies a live index.
                flat = faiss.IndexFlatL2(dimension)
                flat.codes.resize(len(remaining_ids) * flat.code_size)
                flat.codes.resize(0)
                return faiss.IndexIDMap(flat)

            temp_index = await asyncio.to_thread(allocate_shadow)
            for stale_path in (temp_path, metadata_path):
                if stale_path and os.path.exists(stale_path):
                    try:
                        os.remove(stale_path)
                    except OSError:
                        pass

        failed_ids: set[int] = set()
        batch_delay = float(options["batch_delay"])
        max_failure_ratio = float(options["max_failure_ratio"])
        batch_index = 0

        async def persist_checkpoint() -> None:
            if not temp_path or not metadata_path:
                return
            writing_path = f"{temp_path}.writing"
            await asyncio.to_thread(write_index_safe, temp_index, writing_path)
            os.replace(writing_path, temp_path)
            checkpoint_metadata = {
                "provider_fingerprint": provider_fingerprint,
                "dimension": dimension,
                "processed": int(temp_index.ntotal),
                "updated_at": time.time(),
            }
            metadata_writing_path = f"{metadata_path}.writing"
            with open(metadata_writing_path, "w", encoding="utf-8") as metadata_file:
                json.dump(checkpoint_metadata, metadata_file, ensure_ascii=True)
            os.replace(metadata_writing_path, metadata_path)

        try:
            async for batch in self._iter_document_batches(
                int(options["batch_size"]), remaining_ids
            ):
                batch_index += 1
                ids = [int(row[0]) for row in batch]
                contents = [prefix + (row[2] or "") for row in batch]
                logger.info(
                    "向量重建批次开始: "
                    f"batch={batch_index}, size={len(ids)}, "
                    f"id_range={ids[0]}-{ids[-1]}, processed={processed}/{total}, "
                    f"failed={len(failed_ids)}"
                )
                try:
                    vectors_array: np.ndarray[Any, Any] = np.asarray(
                        await self._embed_batch_with_retry(provider, contents, options),
                        dtype=np.float32,
                    )
                    if vectors_array.ndim != 2 or len(vectors_array) != len(ids):
                        raise ValueError(
                            f"Embedding 返回数量不匹配: 期望 {len(ids)}，实际 {len(vectors_array)}"
                        )
                    if vectors_array.shape[1] != dimension:
                        raise ValueError(
                            f"Embedding 维度不匹配: 期望 {dimension}，实际 {vectors_array.shape[1]}"
                        )
                    temp_index.add_with_ids(
                        vectors_array, np.asarray(ids, dtype=np.int64)
                    )
                    processed += len(ids)
                except Exception as e:
                    failed_ids.update(ids)
                    logger.error(
                        f"向量重建批次失败 ids={ids[:3]}...: {e}", exc_info=True
                    )

                if progress_callback:
                    await progress_callback(
                        processed,
                        total,
                        f"向量索引已处理 {processed}/{total} 条",
                    )

                logger.info(
                    "向量重建进度: "
                    f"processed={processed}/{total}, failed={len(failed_ids)}, "
                    f"failure_ratio={self._failure_ratio(len(failed_ids), total):.2%}"
                )

                if batch_index % 10 == 0 and processed + len(failed_ids) < total:
                    await persist_checkpoint()

                if self._failure_ratio(len(failed_ids), total) > max_failure_ratio:
                    logger.error(
                        f"向量重建失败率过高: {len(failed_ids)}/{total}，不会切换新索引"
                    )
                    await persist_checkpoint()
                    return {
                        "mode": "full",
                        "processed": processed,
                        "errors": len(failed_ids),
                        "failed_ids": failed_ids,
                        "switched": False,
                        "partial": True,
                    }
                if batch_delay > 0:
                    await asyncio.sleep(batch_delay)
        except asyncio.CancelledError:
            await asyncio.shield(persist_checkpoint())
            raise

        if total > 0 and processed == 0:
            return {
                "mode": "full",
                "processed": 0,
                "errors": max(total, len(failed_ids)),
                "failed_ids": failed_ids,
                "switched": False,
                "partial": True,
            }

        if index_path:
            await persist_checkpoint()
            # 排空异步落盘器：飞行中的落盘写的是换文件之前的索引对象，
            # 若在 os.replace 之后才落地，会覆盖刚换入的重建文件。
            # flush_now 与 os.replace 之间不得有 await，否则窗口会重新打开。
            persister = get_async_persister(embedding_storage)
            if persister is not None:
                try:
                    await persister.flush_now()
                except Exception:
                    logger.warning("重建前落盘旧索引失败，继续重建流程", exc_info=True)
            if temp_path:
                os.replace(temp_path, index_path)
            if metadata_path and os.path.exists(metadata_path):
                os.remove(metadata_path)

        embedding_storage.index = temp_index
        return {
            "mode": "full",
            "processed": processed,
            "errors": len(failed_ids),
            "failed_ids": failed_ids,
            "switched": True,
            "partial": len(failed_ids) > 0,
        }

    async def _rebuild_or_repair_vector_index(
        self,
        memory_engine: Any,
        total: int,
        options: dict[str, Any],
        progress_callback=None,
        force_full: bool = False,
    ) -> dict[str, Any]:
        if force_full:
            logger.info("Embedding Provider 指纹已变化，执行安全全量向量重建")
            return await self._rebuild_vector_index_full(
                memory_engine, total, options, progress_callback
            )

        document_ids = await self._get_document_ids()
        if not document_ids:
            return {
                "mode": "skip",
                "processed": 0,
                "errors": 0,
                "failed_ids": set(),
                "switched": False,
                "partial": False,
            }

        vector_ids = self._get_vector_ids()
        vector_count = self._get_vector_count()
        if vector_ids is not None:
            missing_ids = document_ids - vector_ids
            if not missing_ids:
                return {
                    "mode": "skip",
                    "processed": 0,
                    "errors": 0,
                    "failed_ids": set(),
                    "switched": False,
                    "partial": False,
                }
            if vector_ids:
                logger.info(f"检测到 {len(missing_ids)} 条向量缺失，执行增量补写")
                return await self._repair_missing_vectors(
                    memory_engine, missing_ids, options, progress_callback
                )

        if vector_ids is None and vector_count >= total:
            logger.info("向量索引计数不小于 documents 数量，跳过全量向量重建")
            return {
                "mode": "skip",
                "processed": 0,
                "errors": 0,
                "failed_ids": set(),
                "switched": False,
                "partial": False,
            }

        logger.info("向量索引缺失或为空，执行安全全量重建")
        return await self._rebuild_vector_index_full(
            memory_engine, total, options, progress_callback
        )

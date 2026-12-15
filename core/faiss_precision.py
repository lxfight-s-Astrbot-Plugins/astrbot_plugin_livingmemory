"""Native FAISS indexes with FP32 queries and optional centered 8-bit codes."""

from __future__ import annotations

from typing import Any

_BLOCK = 2048


def is_int8(index: Any) -> bool:
    """Identify an SQ8 index, including one restored from disk."""
    import faiss

    if not isinstance(index, faiss.IndexIDMap):
        return False
    base = faiss.downcast_index(index.index)
    return (
        isinstance(base, faiss.IndexScalarQuantizer)
        and base.sq.qtype == faiss.ScalarQuantizer.QT_8bit
    )


def new_index(dimension: int, int8: bool, capacity: int = 0) -> Any:
    """Allocate an empty ID-mapped L2 index without copying a live code buffer."""
    import faiss

    if int8:
        base = faiss.IndexScalarQuantizer(
            dimension, faiss.ScalarQuantizer.QT_8bit, faiss.METRIC_L2
        )
    else:
        base = faiss.IndexFlatL2(dimension)
    if capacity:
        # FAISS exposes resize but not reserve. Only shrink a new empty index.
        base.codes.resize(capacity * base.code_size)
        base.codes.resize(0)
    return faiss.IndexIDMap(base)


def calibrate(index: Any, vectors: Any) -> None:
    """Calibrate a fresh SQ8 index from the first batch of dense embeddings."""
    import numpy as np

    sample = np.asarray(vectors, dtype=np.float32).reshape(-1, index.d)[:_BLOCK]
    if not len(sample):
        return
    # Leave headroom for unseen vectors. For unit vectors a typical component
    # has RMS 1/sqrt(d), even if the first sample has a zero at that position.
    bound = np.maximum(np.abs(sample).max(axis=0) * 1.2, 5.0 / np.sqrt(index.d))
    step = bound / 127
    # FAISS decodes bin centers. Offset binary stores signed levels -128..127
    # as bytes 0..255, with byte 128 representing zero.
    index.train(np.asarray([-128.5 * step, 126.5 * step], dtype=np.float32))


def convert_index(index: Any, int8: bool) -> Any:
    """Re-encode an ID-mapped index in bounded batches without calling a provider."""
    import faiss

    source = faiss.downcast_index(index.index)
    ids = faiss.vector_to_array(index.id_map)
    target = new_index(index.d, int8, len(ids))
    for start in range(0, len(ids), _BLOCK):
        batch = ids[start : start + _BLOCK]
        vectors = source.reconstruct_n(start, len(batch))
        if not target.is_trained:
            calibrate(target, vectors)
        target.add_with_ids(vectors, batch)
    return target

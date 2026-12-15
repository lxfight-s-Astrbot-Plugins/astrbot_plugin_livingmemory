"""
FAISS 索引异步落盘（core/faiss_async_persist.py）测试。
"""

import asyncio
import os
import threading
import time
from pathlib import Path

import faiss
import numpy as np
import pytest
from astrbot_plugin_livingmemory.core import faiss_async_persist
from astrbot_plugin_livingmemory.core.faiss_async_persist import (
    get_async_persister,
    install_async_persist,
)
from astrbot_plugin_livingmemory.core.utils import faiss_path_bridge


class _AsciiOnlyFaissIO:
    """模拟 Windows FAISS：非 ASCII 路径 I/O 直接失败（#290 复现条件）。"""

    def __init__(self, monkeypatch):
        self._real_read = faiss.read_index
        self._real_write = faiss.write_index
        self.write_paths: list[str] = []
        monkeypatch.setattr(faiss, "read_index", self._read)
        monkeypatch.setattr(faiss, "write_index", self._write)

    def _read(self, path, *args, **kwargs):
        path_str = os.fspath(path)
        if not path_str.isascii():
            raise RuntimeError(f"could not open {path_str} for reading")
        return self._real_read(path_str, *args, **kwargs)

    def _write(self, index, path, *args, **kwargs):
        path_str = os.fspath(path)
        self.write_paths.append(path_str)
        if not path_str.isascii():
            raise RuntimeError(f"could not open {path_str} for writing")
        return self._real_write(index, path_str, *args, **kwargs)


class _DummyEmbeddingStorage:
    """最小化模拟 AstrBot EmbeddingStorage：真实 faiss 索引 + 真实文件路径。"""

    def __init__(self, index_path: Path, dimension: int = 8):
        self.dimension = dimension
        self.path = str(index_path)
        self.index = faiss.IndexIDMap(faiss.IndexFlatL2(dimension))

    @staticmethod
    def _write_index(index, path) -> None:
        faiss.write_index(index, path)

    async def save_index(self) -> None:
        # 与 AstrBot 一致的原始行为：同步整文件写
        if self.index is None or not self.path:
            return
        self._write_index(self.index, self.path)

    async def insert_batch(self, vectors: np.ndarray, ids: list[int]) -> None:
        # 与 AstrBot 一致：先改索引再触发 save_index
        self.index.add_with_ids(vectors, np.asarray(ids, dtype=np.int64))
        await self.save_index()


def _add_vectors(storage: _DummyEmbeddingStorage, start_id: int, count: int) -> None:
    vectors = np.random.rand(count, storage.dimension).astype(np.float32)
    ids = np.arange(start_id, start_id + count, dtype=np.int64)
    storage.index.add_with_ids(vectors, ids)


def _make_storage(tmp_path: Path, name: str = "test.index") -> _DummyEmbeddingStorage:
    return _DummyEmbeddingStorage(tmp_path / name)


@pytest.mark.asyncio
async def test_cancelled_search_keeps_mutations_locked_until_worker_finishes(
    tmp_path, monkeypatch
):
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 1)
    persister = install_async_persist(storage, debounce_seconds=600)
    started = threading.Event()
    release = threading.Event()
    original = storage.index.search

    def blocking_search(vector, k):
        started.set()
        assert release.wait(3)
        return original(vector, k)

    monkeypatch.setattr(storage.index, "search", blocking_search)
    search = asyncio.create_task(persister.search(np.zeros(8, dtype=np.float32), 1))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        search.cancel()
        mutation = asyncio.create_task(
            storage.insert_batch(np.zeros((1, 8), dtype=np.float32), [2])
        )
        await asyncio.sleep(0.01)
        assert not mutation.done()
        assert storage.index.ntotal == 1
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await search
        await mutation
        assert storage.index.ntotal == 2
    finally:
        release.set()
        await persister.aclose()


@pytest.mark.asyncio
async def test_save_index_debounces_into_single_write(tmp_path, monkeypatch):
    """防抖窗口内的多次 save_index 只落盘一次。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0.05)

    write_count = 0
    real_write = faiss_async_persist._write_index_atomic

    def counting_write(index, path):
        nonlocal write_count
        write_count += 1
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", counting_write)

    previous_tasks = asyncio.all_tasks()
    for _ in range(5):
        await storage.save_index()
    assert len(asyncio.all_tasks() - previous_tasks) <= 1
    # 防抖窗口未结束，不应有任何写盘
    assert write_count == 0

    await asyncio.sleep(0.3)
    assert write_count == 1

    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10
    await persister.aclose()


@pytest.mark.asyncio
async def test_flush_now_writes_pending_immediately(tmp_path):
    """长防抖窗口下 flush_now 立即落盘且文件可读回。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 20)
    persister = install_async_persist(storage, debounce_seconds=600)

    await storage.save_index()
    await asyncio.sleep(0)  # Let the worker enter the long quiet period.
    assert not Path(storage.path).exists()

    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 20
    await asyncio.wait_for(persister.aclose(), timeout=2)


@pytest.mark.asyncio
async def test_mutation_during_inflight_flush(tmp_path):
    """落盘进行中的并发写入不崩溃，最终文件内容与内存索引一致。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 500)
    persister = install_async_persist(storage, debounce_seconds=0)

    await storage.save_index()
    # 让第一次落盘先开始（写盘在 executor 线程）
    await asyncio.sleep(0.05)
    # 走被变更锁包裹的 insert_batch：排在进行中的写盘之后，不与其并发改索引
    vectors = np.random.rand(500, storage.dimension).astype(np.float32)
    await storage.insert_batch(vectors, list(range(500, 1000)))

    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == storage.index.ntotal == 1000
    await persister.aclose()


@pytest.mark.asyncio
async def test_search_runs_during_inflight_flush(tmp_path, monkeypatch):
    """落盘阻塞期间查询仍能完成；增删仍然等待落盘（读者/写者分离）。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0)

    write_started = threading.Event()
    release_write = threading.Event()
    real_write = faiss_async_persist._write_index_atomic

    def blocking_write(index, path):
        write_started.set()
        assert release_write.wait(5)
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", blocking_write)

    await storage.save_index()
    mutation = None
    try:
        assert await asyncio.to_thread(write_started.wait, 2)
        distances, ids = await asyncio.wait_for(
            persister.search(np.zeros(storage.dimension, dtype=np.float32), 1),
            timeout=1.0,
        )
        assert len(ids[0]) == 1
        # 写盘进行中，增删仍被写者锁挡住
        mutation = asyncio.create_task(
            storage.insert_batch(
                np.zeros((1, storage.dimension), dtype=np.float32), [999]
            )
        )
        await asyncio.sleep(0.01)
        assert not mutation.done()
    finally:
        release_write.set()
    if mutation is not None:
        await mutation

    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == storage.index.ntotal == 11
    await persister.aclose()


@pytest.mark.asyncio
async def test_aclose_flushes_pending_and_is_idempotent(tmp_path):
    """aclose 落盘未写变更、关闭线程池，且可重复调用。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=600)

    await storage.save_index()
    assert not Path(storage.path).exists()

    await persister.aclose()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10

    # 关闭后 save_index 静默忽略，aclose 幂等
    _add_vectors(storage, 10, 5)
    await storage.save_index()
    await persister.aclose()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10


@pytest.mark.asyncio
async def test_zero_debounce_persists_without_delay(tmp_path):
    """debounce=0 时每次变更立即安排异步落盘。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0)

    await storage.save_index()
    await persister.flush_now()
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10
    await persister.aclose()


@pytest.mark.asyncio
async def test_flush_now_guards_rebuild_file_swap(tmp_path, monkeypatch):
    """索引重建换文件前必须先 flush_now 排空飞行中的落盘。

    锁定 core/validators/index_maintenance.py 中 flush_now 调用的必要性：
    去掉它时，飞行中的旧索引落盘会在 os.replace 之后落地，覆盖重建结果。
    """
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 2000)
    persister = install_async_persist(storage, debounce_seconds=0)

    real_write = faiss_async_persist._write_index_atomic

    def slow_write(index, path):
        # 放慢写盘，制造「换文件时落盘仍在飞行中」的真实窗口
        time.sleep(0.3)
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", slow_write)

    # 重建产物：只含 50 条向量的新索引
    rebuilt = faiss.IndexIDMap(faiss.IndexFlatL2(storage.dimension))
    rebuilt.add_with_ids(
        np.random.rand(50, storage.dimension).astype(np.float32),
        np.arange(10_000, 10_050, dtype=np.int64),
    )
    temp_path = f"{storage.path}.rebuild.tmp"
    faiss.write_index(rebuilt, temp_path)

    await storage.save_index()
    await asyncio.sleep(0.05)  # 旧索引落盘已进入飞行
    await persister.flush_now()
    os.replace(temp_path, storage.path)
    storage.index = rebuilt
    await asyncio.sleep(0.5)  # 给漏网的落盘留出落地时间

    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 50, "重建结果被飞行中的旧索引落盘覆盖"
    await persister.aclose()


def test_install_is_per_instance_and_idempotent(tmp_path):
    """实例级替换：不影响其他实例；重复安装复用同一 persister。"""
    storage_a = _make_storage(tmp_path, "a.index")
    storage_b = _make_storage(tmp_path, "b.index")

    persister_a = install_async_persist(storage_a, debounce_seconds=1.0)
    assert persister_a is not None
    assert get_async_persister(storage_a) is persister_a
    assert get_async_persister(storage_b) is None
    # storage_b 的 save_index 仍是类方法，未被替换
    assert "save_index" not in storage_b.__dict__

    assert install_async_persist(storage_a, debounce_seconds=9.0) is persister_a


def test_install_skips_storage_without_path(tmp_path):
    """纯内存模式（无索引路径）不安装，与原 save_index 空操作语义一致。"""

    class _MemoryOnlyStorage:
        path = None
        index = None

    assert install_async_persist(_MemoryOnlyStorage(), 1.0) is None


def test_write_index_atomic_bridges_non_ascii_path_without_monkey_patch(
    tmp_path, monkeypatch
):
    """#290：非 ASCII 路径落盘走显式 ASCII 兜底，不依赖全局 monkey-patch。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 5)
    target = str(tmp_path / "中文目录" / "index.faiss")
    fake = _AsciiOnlyFaissIO(monkeypatch)
    # 跨平台强制桥接分支：真实 needs_bridge 仅在 Windows + 非 ASCII 时为 True
    monkeypatch.setattr(faiss_async_persist, "needs_bridge", lambda _path: True)
    monkeypatch.setattr(faiss_path_bridge, "needs_bridge", lambda _path: True)

    faiss_async_persist._write_index_atomic(storage.index, target)

    assert Path(target).exists()
    assert fake.write_paths and all(path.isascii() for path in fake.write_paths)
    loaded = faiss_path_bridge.read_index_safe(target)
    assert loaded.ntotal == storage.index.ntotal


@pytest.mark.asyncio
async def test_write_failure_keeps_dirty_for_retry(tmp_path, monkeypatch):
    """写盘失败保持 dirty，下次 flush_now 可重试成功。"""
    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 10)
    persister = install_async_persist(storage, debounce_seconds=0)

    real_write = faiss_async_persist._write_index_atomic
    state = {"fail": True}

    def flaky_write(index, path):
        if state["fail"]:
            raise OSError("disk full")
        real_write(index, path)

    monkeypatch.setattr(faiss_async_persist, "_write_index_atomic", flaky_write)

    await storage.save_index()
    with pytest.raises(OSError):
        await persister.flush_now()
    assert persister._dirty

    state["fail"] = False
    await persister.flush_now()
    assert not persister._dirty
    loaded = faiss.read_index(storage.path)
    assert loaded.ntotal == 10
    await persister.aclose()


@pytest.mark.asyncio
async def test_search_uses_bounded_executor_with_single_openmp_thread(tmp_path):
    """单向量召回应落在有界专用查询池中，且每个工作线程将 FAISS OpenMP 限为 1（#531）。"""
    import threading

    storage = _make_storage(tmp_path)
    _add_vectors(storage, 0, 16)
    real_index = storage.index
    observed_threads: list[str] = []
    observed_omp: list[int] = []
    guard = threading.Lock()

    class _ObservedIndex:
        def search(self, x, k, **kwargs):
            with guard:
                observed_threads.append(threading.current_thread().name)
                observed_omp.append(int(faiss.omp_get_max_threads()))
            return real_index.search(x, k, **kwargs)

    storage.index = _ObservedIndex()
    persister = install_async_persist(storage, debounce_seconds=0)
    try:
        query = np.ones(8, dtype=np.float32)
        results = await asyncio.gather(*[persister.search(query, 4) for _ in range(6)])
        assert len(results) == 6
        for distances, ids in results:
            assert distances.shape == (1, 4)
            assert ids.shape == (1, 4)

        assert len(observed_threads) == 6
        assert all(name.startswith("lmem-faiss-search") for name in observed_threads)
        assert len(set(observed_threads)) <= faiss_async_persist.DEFAULT_SEARCH_WORKERS
        assert observed_omp == [1] * 6
    finally:
        storage.index = real_index
        await persister.aclose()

    assert persister._search_executor._shutdown is True


@pytest.mark.asyncio
async def test_int8_batch_preserves_signed_vectors_and_nonsequential_ids(tmp_path):
    from astrbot_plugin_livingmemory.core.faiss_precision import convert_index, new_index

    storage = _make_storage(tmp_path)
    storage.index = new_index(storage.dimension, True)
    persister = install_async_persist(storage, debounce_seconds=600)
    vectors = np.eye(storage.dimension, dtype=np.float32)[:2]
    vectors[1] *= -1
    try:
        await storage.insert_batch(vectors, [41, 7])
        await persister.flush_now()
        loaded = faiss.read_index(storage.path)
        restored = convert_index(loaded, False)
        distances, ids = restored.search(vectors, 1)
        assert list(ids[:, 0]) == [41, 7]
        assert max(distances[:, 0]) < 0.001
    finally:
        await persister.aclose()

"""
Tests for TextProcessor behaviors.
"""

from pathlib import Path

import astrbot_plugin_livingmemory.core.processors.text_processor as text_processor_mod
import pytest
from astrbot_plugin_livingmemory.core.processors.text_processor import TextProcessor
from astrbot_plugin_livingmemory.core.utils.stopwords_manager import StopwordsManager


def test_tokenize_handles_empty_and_basic_cleaning():
    processor = TextProcessor()
    assert processor.tokenize("") == []
    assert processor.tokenize("   ") == []

    tokens = processor.tokenize("Visit https://example.com now!!!")
    # URL/punctuation should be cleaned; keep meaningful tokens.
    assert "Visit" in tokens or "visit" in [t.lower() for t in tokens]


def test_tokenize_removes_common_stopwords():
    processor = TextProcessor()
    # 先加载停用词，否则 remove_stopwords 无效果
    processor.add_stopwords(["我"])

    tokens = processor.tokenize("我 今天 去 图书馆", remove_stopwords=True)
    # "我" 是停用词，应被移除
    assert "我" not in tokens
    assert len(tokens) >= 1


@pytest.mark.asyncio
async def test_load_stopwords_and_custom_words(tmp_path: Path):
    processor = TextProcessor()
    path = tmp_path / "stopwords.txt"
    path.write_text("# comment\nalpha\nbeta\n", encoding="utf-8")

    loaded = await processor.load_stopwords(str(path))
    assert "alpha" in loaded
    assert processor.is_stopword("alpha")

    processor.add_stopwords(["gamma"])
    assert processor.is_stopword("gamma")
    processor.remove_stopwords_from_list(["gamma"])
    assert not processor.is_stopword("gamma")


def test_preprocess_for_bm25_and_word_freq():
    processor = TextProcessor()
    processed = processor.preprocess_for_bm25("编程 很 有趣，编程 真 快乐")
    assert isinstance(processed, str)
    assert len(processed) > 0

    freq = processor.get_word_freq(["我 爱 编程", "编程 很 有趣"])
    assert isinstance(freq, dict)
    assert len(freq) > 0


def test_tokenize_falls_back_when_jieba_runtime_fails(monkeypatch):
    class BrokenJieba:
        @staticmethod
        def cut_for_search(text):
            raise AttributeError(
                "module 'pkg_resources' has no attribute 'resource_stream'"
            )

    monkeypatch.setattr(text_processor_mod, "JIEBA_AVAILABLE", True)
    monkeypatch.setattr(text_processor_mod, "JIEBA_RUNTIME_DISABLED", False)
    monkeypatch.setattr(text_processor_mod, "jieba", BrokenJieba)

    processor = TextProcessor()
    with pytest.warns(UserWarning, match="jieba 分词初始化失败"):
        tokens = processor.tokenize("编程快乐")

    assert tokens
    assert "编" in tokens
    assert text_processor_mod.JIEBA_RUNTIME_DISABLED is True


@pytest.mark.asyncio
async def test_stopwords_manager_materializes_fallback_when_builtin_missing(
    tmp_path: Path,
):
    manager = StopwordsManager(str(tmp_path))
    manager.builtin_stopwords_dir = tmp_path / "missing"

    stopwords_path = await manager.get_stopwords()
    loaded = await manager.load_stopwords()

    assert stopwords_path is not None
    assert Path(stopwords_path).exists()
    assert "的" in loaded


@pytest.mark.asyncio
async def test_tokenize_async_reuses_cache_until_stopwords_change(monkeypatch):
    """同一次召回重复查询只分词一次；停用词变化后缓存失效。"""
    processor = TextProcessor()
    calls = {"n": 0}
    real_tokenize = processor.tokenize

    def counting_tokenize(text, remove_stopwords=True):
        calls["n"] += 1
        return real_tokenize(text, remove_stopwords)

    monkeypatch.setattr(processor, "tokenize", counting_tokenize)

    first = await processor.tokenize_async("项目 进度 讨论")
    second = await processor.tokenize_async("项目 进度 讨论")
    assert first == second
    assert calls["n"] == 1

    await processor.tokenize_async("另一个 查询")
    assert calls["n"] == 2

    processor.add_stopwords(["项目"])
    await processor.tokenize_async("项目 进度 讨论")
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_text_processor_async_init_loads_builtin_stopwords(tmp_path: Path):
    processor = TextProcessor(str(tmp_path))

    await processor.async_init()

    assert processor.is_stopword("的")
    assert not (tmp_path / "stopwords_hit.txt").exists()


def test_builtin_tokenizer_avoids_importing_jieba():
    """builtin 分词器不导入 jieba（省约 55 MB 常驻内存），中文退化为单字词元。"""
    import subprocess
    import sys

    plugin_root = Path(__file__).resolve().parents[1]
    code = (
        "import sys, types;"
        "root = sys.argv[1];"
        "pkg = types.ModuleType('astrbot_plugin_livingmemory');"
        "pkg.__path__ = [root]; sys.modules['astrbot_plugin_livingmemory'] = pkg;"
        "from astrbot_plugin_livingmemory.core.processors.text_processor import TextProcessor;"
        "p = TextProcessor(tokenizer='builtin');"
        "tokens = p.tokenize('我喜欢吃火锅');"
        "assert p.tokenizer == 'builtin', p.tokenizer;"
        "assert '火锅' not in tokens;"
        "assert 'jieba' not in sys.modules, 'jieba must not be imported';"
        "print('ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(plugin_root)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout


def test_builtin_tokenizer_still_segments_ascii_words():
    processor = TextProcessor(tokenizer="builtin")
    assert processor.tokenize("project deadline tomorrow") == [
        "project",
        "deadline",
        "tomorrow",
    ]


@pytest.mark.asyncio
async def test_async_init_warms_up_jieba_only_for_jieba_tokenizer(monkeypatch):
    from types import SimpleNamespace

    from astrbot_plugin_livingmemory.core.processors import text_processor as tp_mod

    init_calls = []
    fake_jieba = SimpleNamespace(
        dt=SimpleNamespace(initialized=False),
        initialize=lambda: init_calls.append("init"),
    )
    monkeypatch.setattr(tp_mod, "jieba", fake_jieba)
    monkeypatch.setattr(tp_mod, "JIEBA_AVAILABLE", True)
    monkeypatch.setattr(tp_mod, "JIEBA_RUNTIME_DISABLED", False)

    builtin_tp = TextProcessor(tokenizer="builtin")
    await builtin_tp.async_init()
    assert init_calls == []

    jieba_tp = TextProcessor(tokenizer="jieba")
    await jieba_tp.async_init()
    assert init_calls == ["init"]

    # 词典已初始化后不再重复触发
    fake_jieba.dt.initialized = True
    await jieba_tp.async_init()
    assert init_calls == ["init"]

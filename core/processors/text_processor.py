"""
文本处理器 - 提供统一的分词和文本预处理功能
用于支持 BM25 稀疏检索和记忆内容处理
"""

import re
import string
import warnings
from collections import Counter, OrderedDict
from pathlib import Path

from ..models.default_stopwords import DEFAULT_STOPWORDS as FALLBACK_STOPWORDS

# 标点翻译表是常量，避免每次清洗文本时重新构建
_EN_PUNCT_TABLE = str.maketrans("", "", string.punctuation)
_CN_PUNCT_TABLE = str.maketrans(
    "",
    "",
    (
        "！？｡。＂＃＄％＆＇（）＊＋，－／：；＜＝＞＠［＼］＾＿｀｛｜｝～"
        "｟｠｢｣､、〃《》「」『』【】〔〕〖〗〘〙〚〛〜〝〞〟〰〾〿–—"
        '‛""„‟…‧﹏'
        "·・•●○◎◇◆□■△▲▽▼⊙⊕⊗⊘⊙⊚⊛⊝⊞⊟⊠⊡⊢⊣"
    ),
)

jieba = None
JIEBA_AVAILABLE: bool | None = None
JIEBA_RUNTIME_DISABLED = False


def _load_jieba() -> bool:
    """按需导入 jieba；内置分词器配置下永远不会触发导入。"""
    global jieba, JIEBA_AVAILABLE
    if JIEBA_AVAILABLE is not None:
        return JIEBA_AVAILABLE
    try:
        import jieba as _jieba

        jieba = _jieba
        JIEBA_AVAILABLE = True
    except ImportError:
        JIEBA_AVAILABLE = False
    return JIEBA_AVAILABLE


class TextProcessor:
    """
    文本处理器

    提供统一的文本分词、清洗、停用词过滤等功能。
    主要用于:
    1. 记忆存储时的内容分词
    2. 用户查询时的查询分词
    3. BM25 算法的词频统计
    """

    # Built-in fallback stopwords shared with StopwordsManager.
    DEFAULT_STOPWORDS = FALLBACK_STOPWORDS

    def __init__(
        self,
        stopwords_dir: str | None = None,
        tokenizer: str = "jieba",
    ):
        """
        初始化文本处理器

        Args:
            stopwords_dir: 停用词目录路径(将被传递给StopwordsManager),
                          如果为None则使用默认停用词
            tokenizer: ``jieba``（默认，词级中文分词）或 ``builtin``
                （内置单字/英文词元，不导入 jieba，省约 55 MB 常驻内存；
                切换分词器后需要 /lmem rebuild-index 重建 BM25/原子索引）
        """
        self.stopwords: set[str] = set()
        self.custom_words: set[str] = set()
        self.stopwords_dir = stopwords_dir  # 保存目录路径
        self.tokenizer = tokenizer if tokenizer in ("jieba", "builtin") else "jieba"

        # 仅在词级分词器下检查/加载 jieba；builtin 模式保持零导入
        if self.tokenizer == "jieba" and not _load_jieba():
            warnings.warn(
                "jieba 库未安装,中文分词将受限。建议安装: pip install jieba",
                UserWarning,
            )

        # 使用默认停用词(StopwordsManager 将在需要时异步加载)
        self.stopwords = set(self.DEFAULT_STOPWORDS)

        # 查询分词缓存：同一次召回里 BM25 路与图关键词路会对同一 query 各分词一次，
        # 重复请求也会复用；停用词/自定义词变化时整体失效。
        self._token_cache: OrderedDict[tuple[str, bool], tuple[str, ...]] = (
            OrderedDict()
        )
        self._token_cache_limit = 128

    def _invalidate_token_cache(self) -> None:
        self._token_cache.clear()

    async def warmup_async(self) -> None:
        """在后台线程预热 jieba 前缀词典，避免首条消息召回时阻塞事件循环。"""
        if (
            self.tokenizer != "jieba"
            or JIEBA_RUNTIME_DISABLED
            or not _load_jieba()
            or jieba is None
        ):
            return
        if getattr(getattr(jieba, "dt", None), "initialized", False):
            return
        import asyncio

        try:
            await asyncio.to_thread(jieba.initialize)
        except Exception:
            # 预热失败不阻断初始化；真正分词时仍按既有降级路径处理。
            pass

    async def async_init(self) -> None:
        """
        异步初始化，加载停用词文件并预热分词词典

        如果提供了 stopwords_dir，则使用 StopwordsManager 下载停用词
        """
        if self.stopwords_dir:
            from ..utils.stopwords_manager import StopwordsManager

            manager = StopwordsManager(self.stopwords_dir)
            stopwords = await manager.load_stopwords()
            if stopwords:
                self.stopwords.update(stopwords)
                self._invalidate_token_cache()

        await self.warmup_async()

    def tokenize(self, text: str, remove_stopwords: bool = True) -> list[str]:
        """
        对单个文本进行分词

        处理流程:
        1. 文本清洗 (去除URL、标点、多余空格)
        2. 分词 (使用jieba或简单空格分词)
        3. 停用词过滤 (可选)

        Args:
            text: 待分词的文本
            remove_stopwords: 是否移除停用词

        Returns:
            分词结果列表

        Examples:
            >>> processor = TextProcessor()
            >>> processor.tokenize("我今天去图书馆看了一本很有趣的书")
            ['今天', '图书馆', '看', '本', '有趣', '书']
        """
        if not text or not text.strip():
            return []

        # 1. 清洗文本
        cleaned_text = self._clean_text(text)

        if not cleaned_text:
            return []

        # 2. 分词
        tokens = self._segment(cleaned_text)

        # 3. 过滤停用词和无效token
        filtered_tokens = []
        for token in tokens:
            # 跳过空token
            if not token or token.isspace():
                continue

            # 跳过纯标点
            if all(not c.isalnum() for c in token):
                continue

            # 跳过单字符的数字或字母（保留单字符的中文）
            if len(token) == 1 and token.isascii():
                continue

            # 停用词过滤
            if remove_stopwords and token in self.stopwords:
                continue

            filtered_tokens.append(token)

        return filtered_tokens

    def tokenize_batch(
        self, texts: list[str], remove_stopwords: bool = True
    ) -> list[list[str]]:
        """
        批量分词

        Args:
            texts: 文本列表
            remove_stopwords: 是否移除停用词

        Returns:
            分词结果列表的列表

        Examples:
            >>> processor = TextProcessor()
            >>> texts = ["文本1", "文本2", "文本3"]
            >>> results = processor.tokenize_batch(texts)
        """
        return [self.tokenize(text, remove_stopwords) for text in texts]

    async def tokenize_async(
        self, text: str, remove_stopwords: bool = True
    ) -> list[str]:
        """异步分词：将 CPU 密集型 jieba 分词卸载到线程池，避免阻塞事件循环。

        查询分词结果按 (text, remove_stopwords) 做 LRU 缓存：同一次召回里
        BM25 路与图关键词路使用同一 query，第二次直接命中，省一次线程池任务。
        """
        import asyncio

        # Long context-expanded queries rarely repeat and can displace short queries.
        if len(text) > 2000:
            return await asyncio.to_thread(self.tokenize, text, remove_stopwords)
        key = (text, remove_stopwords)
        cached = self._token_cache.get(key)
        if cached is not None:
            self._token_cache.move_to_end(key)
            return list(cached)

        tokens = await asyncio.to_thread(self.tokenize, text, remove_stopwords)
        self._token_cache[key] = tuple(tokens)
        self._token_cache.move_to_end(key)
        if len(self._token_cache) > self._token_cache_limit:
            self._token_cache.popitem(last=False)
        return tokens

    async def load_stopwords(self, stopwords_path: str) -> set[str]:
        """
        加载停用词表

        文件格式: 每行一个停用词,支持 # 开头的注释行

        Args:
            stopwords_path: 停用词文件路径

        Returns:
            停用词集合

        Raises:
            FileNotFoundError: 文件不存在
            IOError: 文件读取错误
        """
        import aiofiles

        path = Path(stopwords_path)

        if not path.exists():
            raise FileNotFoundError(f"停用词文件不存在: {stopwords_path}")

        try:
            stopwords = set()
            async with aiofiles.open(path, encoding="utf-8") as f:
                async for line in f:
                    word = line.strip()
                    if word and not word.startswith("#"):
                        stopwords.add(word)

            self.stopwords.update(stopwords)
            self._invalidate_token_cache()
            return stopwords

        except Exception as e:
            raise OSError(f"读取停用词文件失败: {e}")

    def add_custom_words(self, words: list[str]):
        """
        添加自定义词汇到jieba词典

        用于添加领域特定词汇,提高分词准确性

        Args:
            words: 自定义词汇列表

        Examples:
            >>> processor = TextProcessor()
            >>> processor.add_custom_words(["LivingMemory", "AstrBot"])
        """
        clean_words = [word for word in words if isinstance(word, str) and word.strip()]
        if self.tokenizer == "builtin":
            # 内置分词器没有词典，仅记录自定义词供统计/展示使用
            self.custom_words.update(clean_words)
            self._invalidate_token_cache()
            return
        if not _load_jieba() or jieba is None:
            warnings.warn("jieba 未安装,无法添加自定义词汇", UserWarning)
            return

        failed_words = []
        for word in clean_words:
            try:
                jieba.add_word(word)
            except Exception as e:
                failed_words.append(word)
                warnings.warn(
                    f"jieba 添加自定义词失败，已跳过词语 {word!r}: {e}",
                    UserWarning,
                )
                continue
            self.custom_words.add(word)

        if failed_words:
            warnings.warn(
                f"已跳过 {len(failed_words)} 个无法添加到 jieba 的自定义词",
                UserWarning,
            )
        self._invalidate_token_cache()

    def add_stopwords(self, words: list[str]):
        """
        添加自定义停用词

        Args:
            words: 停用词列表
        """
        self.stopwords.update(words)
        self._invalidate_token_cache()

    def remove_stopwords_from_list(self, words: list[str]):
        """
        从停用词表中移除指定词

        Args:
            words: 要移除的词列表
        """
        for word in words:
            self.stopwords.discard(word)
        self._invalidate_token_cache()

    def get_word_freq(self, texts: list[str]) -> dict[str, int]:
        """
        统计词频

        Args:
            texts: 文本列表

        Returns:
            {词: 频次} 字典,按频次降序排列

        Examples:
            >>> processor = TextProcessor()
            >>> texts = ["我爱编程", "编程很有趣", "我也爱学习"]
            >>> freq = processor.get_word_freq(texts)
            >>> print(freq)
            {'编程': 2, '爱': 2, '有趣': 1, '学习': 1}
        """
        all_tokens = []

        # 对所有文本分词
        for text in texts:
            tokens = self.tokenize(text, remove_stopwords=True)
            all_tokens.extend(tokens)

        # 统计词频
        word_freq = Counter(all_tokens)

        # 转换为字典并按频次降序排列
        return dict(word_freq.most_common())

    def _clean_text(self, text: str) -> str:
        """
        清洗文本

        处理步骤:
        1. 移除 URL
        2. 移除英文标点
        3. 移除中文标点
        4. 移除多余空格

        Args:
            text: 原始文本

        Returns:
            清洗后的文本
        """
        # 1. 移除 URL
        text = re.sub(r"http[s]?://\S+", "", text)
        text = re.sub(r"www\.\S+", "", text)

        # 2. 移除 @mentions 和 #hashtags (常见于社交媒体)
        text = re.sub(r"@\w+", "", text)
        text = re.sub(r"#\w+", "", text)

        # 3. 移除英文标点
        text = text.translate(_EN_PUNCT_TABLE)

        # 4. 移除中文标点
        text = text.translate(_CN_PUNCT_TABLE)

        # 5. 移除多余空格,保留单个空格
        text = " ".join(text.split())

        return text.strip()

    def _segment(self, text: str) -> list[str]:
        """
        对文本进行分词

        根据文本内容自动选择分词策略:
        - 包含中文: 使用 jieba 分词
        - 纯英文/数字: 按空格分词

        Args:
            text: 待分词文本

        Returns:
            分词列表
        """
        if not text:
            return []

        # 检查是否包含中文
        has_chinese = any("\u4e00" <= char <= "\u9fff" for char in text)

        use_jieba = (
            has_chinese
            and self.tokenizer == "jieba"
            and not JIEBA_RUNTIME_DISABLED
            and _load_jieba()
        )
        if use_jieba and jieba is not None:
            # 使用 jieba 分词 (搜索模式,适合检索)
            try:
                tokens = list(jieba.cut_for_search(text))
            except Exception as e:
                warnings.warn(
                    f"jieba 分词初始化失败，已降级为内置中文分词: {e}",
                    UserWarning,
                )
                self._disable_jieba_runtime()
                tokens = self._fallback_segment(text)
        else:
            # 按空格分词 (适用于英文或 jieba 不可用时)
            tokens = self._fallback_segment(text)

        return tokens

    @staticmethod
    def _disable_jieba_runtime() -> None:
        global JIEBA_RUNTIME_DISABLED
        JIEBA_RUNTIME_DISABLED = True

    @staticmethod
    def _fallback_segment(text: str) -> list[str]:
        tokens: list[str] = []
        buffer: list[str] = []

        def flush_buffer():
            if buffer:
                tokens.append("".join(buffer))
                buffer.clear()

        for char in text:
            if "\u4e00" <= char <= "\u9fff":
                flush_buffer()
                tokens.append(char)
                continue
            if char.isspace():
                flush_buffer()
                continue
            buffer.append(char)

        flush_buffer()
        return tokens

    def is_stopword(self, word: str) -> bool:
        """
        检查词是否为停用词

        Args:
            word: 待检查的词

        Returns:
            是否为停用词
        """
        return word in self.stopwords

    def filter_stopwords(self, tokens: list[str]) -> list[str]:
        """
        从分词列表中过滤停用词

        Args:
            tokens: 分词列表

        Returns:
            过滤后的分词列表
        """
        return [token for token in tokens if token not in self.stopwords]

    def preprocess_for_bm25(self, text: str) -> str:
        """Preprocess text for BM25 FTS5 indexing with CJK bigrams.

        Args:
            text: Raw text to tokenize and expand.

        Returns:
            Space-separated tokens including CJK character bigrams.
        """
        from ..retrieval.bm25_retriever import with_cjk_bigrams

        tokens = self.tokenize(text, remove_stopwords=True)
        return " ".join(with_cjk_bigrams(tokens, text))


# 便捷函数
def create_text_processor(
    stopwords_path: str | None = None,
    custom_words: list[str] | None = None,
    additional_stopwords: list[str] | None = None,
) -> TextProcessor:
    """
    创建文本处理器的便捷函数

    Args:
        stopwords_path: 停用词文件路径
        custom_words: 自定义词汇列表 (添加到jieba词典)
        additional_stopwords: 额外的停用词列表

    Returns:
        配置好的 TextProcessor 实例

    Examples:
        >>> processor = create_text_processor(
        ...     stopwords_path="data/stopwords.txt",
        ...     custom_words=["LivingMemory", "AstrBot"],
        ...     additional_stopwords=["测试", "示例"]
        ... )
    """
    processor = TextProcessor(stopwords_path)

    if custom_words:
        processor.add_custom_words(custom_words)

    if additional_stopwords:
        processor.add_stopwords(additional_stopwords)

    return processor

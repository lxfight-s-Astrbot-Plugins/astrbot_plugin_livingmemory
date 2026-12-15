"""中文短查询/实体匹配：字符二元组补齐 jieba 切分差异。"""

from __future__ import annotations

import json

import pytest

from astrbot_plugin_livingmemory.core.processors.text_processor import TextProcessor
from astrbot_plugin_livingmemory.core.retrieval.bm25_retriever import (
    BM25Retriever,
    with_cjk_bigrams,
)


def test_bigrams_cover_cjk_runs():
    merged = with_cjk_bigrams(["杭州", "咖啡"], "杭州喝咖啡 Project Alpha")

    assert "杭州" in merged and "咖啡" in merged
    assert "州喝" in merged and "喝咖" in merged


@pytest.mark.asyncio
async def test_short_entity_query_matches_by_bigram(tmp_path):
    retriever = BM25Retriever(str(tmp_path / "bm25.db"), TextProcessor())
    await retriever.initialize()
    text = "我喜欢在耶加雪菲产区的豆子里挑浅烘焙"
    async with retriever._connect() as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY,"
            " doc_id VARCHAR UNIQUE, text VARCHAR, metadata TEXT)"
        )
        await db.execute(
            "INSERT INTO documents (id, doc_id, text, metadata) VALUES (1, 'd1', ?, ?)",
            (text, json.dumps({"status": "active"}, ensure_ascii=False)),
        )
        await db.commit()
    await retriever.add_document(1, text)

    results = await retriever.search("雪菲")

    assert [result.doc_id for result in results] == [1]

    updated_text = "我改成了在曼特宁产区的豆子里挑深烘焙"
    async with retriever._connect() as db:
        await db.execute(
            "UPDATE documents SET text = ? WHERE id = 1",
            (updated_text,),
        )
        await db.commit()
    assert await retriever.update_document(1, updated_text) is True

    updated_results = await retriever.search("特宁")
    assert [result.doc_id for result in updated_results] == [1]


def test_preprocess_for_bm25_includes_cjk_bigrams():
    processor = TextProcessor()
    processed = processor.preprocess_for_bm25("我喜欢在耶加雪菲产区喝咖啡")
    assert "雪菲" in processed.split()


@pytest.mark.asyncio
async def test_single_han_query_finds_existing_compound_without_reindex(tmp_path):
    from scripts.eval_recall import LocalEmbedding, _insert_memories
    from tests.real_engine_support import close_engine, make_engine

    memories = [
        {"id": "tea", "content": "喝茶喜欢龙井"},
        {"id": "car", "content": "汽车需要保养"},
    ]
    engine, db = await make_engine(
        tmp_path,
        config={"min_similarity_for_retrieval": 0.45},
        embedding_provider=LocalEmbedding([m["content"] for m in memories]),
    )
    try:
        ids = await _insert_memories(engine, memories)
        results = await engine.search_memories("茶", 5, "s1", None)
        assert [r.doc_id for r in results] == [ids["tea"]]
    finally:
        await close_engine(engine, db)


@pytest.mark.asyncio
async def test_builtin_phrase_avoids_unrelated_single_character_matches(tmp_path):
    retriever = BM25Retriever(
        str(tmp_path / "words.db"), TextProcessor(tokenizer="builtin")
    )
    await retriever.initialize()
    async with retriever._connect() as db:
        await db.execute(
            "CREATE TABLE documents(id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.executemany(
            "INSERT INTO documents VALUES (?, ?, '{}')",
            [(1, "杭州书店"), (2, "苏州园林")],
        )
        await db.commit()
    for i, text in enumerate(("杭州书店", "苏州园林"), 1):
        await retriever.add_document(i, text)
    results = await retriever.search("杭州")
    assert [r.doc_id for r in results] == [1]
    await retriever.close()

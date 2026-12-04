"""Regression tests for literal backslashes in model-generated summaries."""

import json

import pytest
from astrbot_plugin_livingmemory.core.processors.memory_processor_parse import (
    parse_llm_response,
    try_fix_json,
)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(r"C:\Models\weights", id="windows-path"),
        pytest.param(r"Use \*bold\* and \_emphasis\_", id="markdown"),
        pytest.param(r"\u", id="unicode-without-digits"),
        pytest.param(r"\u12", id="short-unicode"),
        pytest.param(r"\u12xz", id="non-hex-unicode"),
        pytest.param(r"\u１２３４", id="non-ascii-unicode-digits"),
    ],
)
def test_summary_parser_preserves_invalid_escapes_as_literal_text(text: str) -> None:
    response = f'{{"summary":"Keep {text}","key_facts":["Fact remains intact"]}}'
    with pytest.raises(json.JSONDecodeError):
        json.loads(response)

    data = parse_llm_response(response, is_group_chat=False)

    assert data["summary"] == f"Keep {text}"
    assert data["key_facts"] == ["Fact remains intact"]


@pytest.mark.parametrize(
    ("suffix", "repaired_suffix"),
    [("", ""), (r"\_", r"\\_")],
    ids=["valid-json", "mixed-escapes"],
)
def test_repair_preserves_all_legal_escapes(suffix: str, repaired_suffix: str) -> None:
    legal_escapes = r"\"\\\/\b\f\n\r\t\u4E2d\uD83D\uDE00\\u12"
    response = f'{{"summary":"{legal_escapes}{suffix}"}}'
    fixed = try_fix_json(response)

    assert fixed == f'{{"summary":"{legal_escapes}{repaired_suffix}"}}'
    assert json.loads(fixed)["summary"] == '"\\/\b\f\n\r\t中😀\\u12' + suffix
    assert try_fix_json(fixed) == fixed

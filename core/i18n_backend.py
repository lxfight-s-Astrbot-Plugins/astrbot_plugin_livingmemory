"""
Backend i18n module for bot command responses.
Loads JSON translation files from core/i18n/ directory.
"""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from astrbot.api import logger

_SUPPORTED_LANGS = ("zh", "en", "ru", "ja")
_fallback: dict = {}
_translations: dict = {}
_lang_cache: dict[str, dict] = {}
_current_lang: str = "zh"
_auto_mode: bool = False
_request_lang: ContextVar[str | None] = ContextVar(
    "livingmemory_request_lang", default=None
)


def normalize_astrbot_locale(locale: str | None) -> str:
    """Map an AstrBot session locale (e.g. ``zh-CN``, ``en-US``) to a backend language."""
    if not isinstance(locale, str) or not locale.strip():
        return "zh"
    prefix = locale.strip().lower().replace("_", "-").split("-", 1)[0]
    if prefix in _SUPPORTED_LANGS:
        return prefix
    return "zh"


def _load_lang_dict(language: str) -> dict:
    """Load and cache a backend translation dictionary."""
    if language in _lang_cache:
        return _lang_cache[language]

    base = Path(__file__).parent / "i18n"
    target_path = base / f"{language}.json"
    if target_path.exists():
        try:
            with open(target_path, encoding="utf-8") as f:
                data = json.load(f)
            _lang_cache[language] = data
            return data
        except Exception as exc:
            logger.error(f"Failed to load i18n {language}.json: {exc}")
            return _fallback
    logger.warning(f"i18n file not found for {language}, falling back to zh")
    return _fallback


def init(language: str = "zh"):
    """Initialize translations. Fallback always loaded as zh."""
    global _fallback, _translations, _current_lang, _auto_mode
    _lang_cache.clear()
    _auto_mode = language == "auto"
    if _auto_mode or not language or language not in _SUPPORTED_LANGS:
        language = "zh"
    _current_lang = language
    base = Path(__file__).parent / "i18n"

    # Load fallback (zh)
    fallback_path = base / "zh.json"
    try:
        with open(fallback_path, encoding="utf-8") as f:
            _fallback = json.load(f)
        _lang_cache["zh"] = _fallback
    except Exception as exc:
        logger.error(f"Failed to load fallback i18n zh.json: {exc}")
        _fallback = {}

    # Load target language
    _translations = _fallback if language == "zh" else _load_lang_dict(language)


def current_language() -> str:
    """Return the request language or the configured bot language."""
    return _request_lang.get() or _current_lang


def is_auto_mode() -> bool:
    """Return whether backend replies should follow AstrBot's session locale."""
    return _auto_mode


@contextmanager
def language_scope(language: str | None):
    """Temporarily override backend reply language for the current async task."""
    if not language:
        yield
        return
    normalized = normalize_astrbot_locale(language)
    if not _fallback:
        init("zh")
    _load_lang_dict(normalized)
    token = _request_lang.set(normalized)
    try:
        yield
    finally:
        _request_lang.reset(token)


def _active_translations() -> dict:
    scoped = _request_lang.get()
    if scoped is not None:
        return _load_lang_dict(scoped)
    return _translations


def _get(data: dict, key: str):
    parts = key.split(".")
    for part in parts:
        if isinstance(data, dict) and part in data:
            data = data[part]
        else:
            return None
    return data


def t(key: str, **kwargs) -> str:
    """Get translated string by dot-notation key."""
    value = _get(_active_translations(), key)
    if value is None:
        value = _get(_fallback, key)
    if value is None:
        logger.warning(f"i18n key missing: {key}")
        return key
    if not isinstance(value, str):
        return str(value)
    try:
        return value.format(**kwargs)
    except Exception as exc:
        logger.warning(f"i18n format error for key '{key}': {exc}")
        return value


def t_list(key: str) -> list[str]:
    """Get translated list of strings by dot-notation key."""
    value = _get(_active_translations(), key)
    if value is None:
        value = _get(_fallback, key)
    if value is None:
        logger.warning(f"i18n list key missing: {key}")
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    return []

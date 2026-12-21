"""Runtime adapters for AstrBot APIs that changed across supported versions."""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astrbot.core.db.vec_db.faiss_impl.vec_db import FaissVecDB as FaissVecDB

# Public API imports introduced in AstrBot 4.30, with fallback to internal paths
# for AstrBot 4.24.2 - 4.29.x compatibility.
try:
    from astrbot.api import FunctionTool, ToolExecResult
except ImportError:  # pragma: no cover - AstrBot < 4.30
    from astrbot.core.agent.tool import FunctionTool, ToolExecResult

try:
    from astrbot.api.agents import AstrAgentContext, ContextWrapper, TextPart
except ImportError:  # pragma: no cover - AstrBot < 4.30
    from astrbot.core.agent.message import TextPart
    from astrbot.core.agent.run_context import ContextWrapper
    from astrbot.core.astr_agent_context import AstrAgentContext


try:
    from astrbot.api.provider import Provider
except ImportError:  # pragma: no cover - AstrBot < 4.30
    from astrbot.core.provider.provider import Provider

from astrbot.core.provider.provider import EmbeddingProvider


def load_faiss_vec_db() -> Any:
    """Lazily load AstrBot's internal FaissVecDB implementation.

    Kept lazy so importing this module does not trigger ``faiss`` C++ extension
    loading before the Windows ASCII path bridge is installed.
    """
    from astrbot.core.db.vec_db.faiss_impl.vec_db import FaissVecDB

    return FaissVecDB


def get_astrbot_module_version() -> str | None:
    """Read AstrBot's VERSION constant from host config modules when package metadata is absent."""
    for module_name in ("astrbot.core.config.default", "astrbot.core.config"):
        try:
            module = __import__(module_name, fromlist=["VERSION"])
            version_value = getattr(module, "VERSION", None)
        except Exception:
            continue
        if version_value:
            return str(version_value)
    return None


async def get_using_provider(context: Any, umo: str | None = None):
    """Resolve the active chat provider with the host's preferred API."""
    getter = getattr(context, "get_using_provider_async", None)
    if inspect.iscoroutinefunction(getter):
        return await getter(umo)
    return context.get_using_provider(umo)


def get_conversations_manager(context: Any) -> Any:
    """Return AstrBot's conversation manager across 4.30+ and older hosts."""
    if context is None:
        return None
    try:
        own_attrs = vars(context)
    except TypeError:
        own_attrs = None
    if own_attrs is not None:
        if "conversations" in own_attrs and own_attrs["conversations"] is not None:
            return own_attrs["conversations"]
        if (
            "conversation_manager" in own_attrs
            and own_attrs["conversation_manager"] is not None
        ):
            return own_attrs["conversation_manager"]
    return getattr(context, "conversations", None) or getattr(
        context, "conversation_manager", None
    )


def get_session_config(context: Any, umo: str | None = None) -> dict[str, Any]:
    """Read effective session configuration safely across AstrBot versions."""
    if context is None:
        return {}
    getter = getattr(context, "get_config", None)
    if not callable(getter):
        return {}
    try:
        cfg = getter(umo=umo) if umo else getter()
    except TypeError:
        try:
            cfg = getter(umo) if umo else getter()
        except Exception:
            return {}
    except Exception:
        return {}
    return cfg if isinstance(cfg, dict) else {}


def active_message() -> Any:
    """Read the host event only while its scheduler scope is active."""
    from astrbot.core.platform.astr_message_event import current_message_event

    event = current_message_event.get()
    return event if event is not None and event._execution_active else None


def is_synthetic_wakeup_event(event: Any) -> bool:
    """Return True for framework-synthesized wakeup/cron events, not user turns."""
    platform = (
        event.get_platform_name()
        if hasattr(event, "get_platform_name") and callable(event.get_platform_name)
        else "unknown"
    )
    return getattr(event, "event_kind", "") == "agent_wakeup" or platform == "cron"


def get_event_turn_checkpoint(event: Any) -> tuple[str | None, str]:
    """Extract WebChat turn/checkpoint identifier and its source key.

    AstrBot < 4.30 attaches ``llm_checkpoint_id`` to WebChat events and writes
    ``_checkpoint`` markers into ``req.contexts``. AstrBot 4.30 replaces it
    with ``turn_id`` on WebChat events and active-branch history rows.

    Checking ``llm_checkpoint_id`` before ``turn_id`` preserves compatibility
    with older hosts and test doubles whose ``get_extra`` ignores the key name,
    while AstrBot 4.30 WebChat sets only ``turn_id``.
    """
    get_extra = getattr(event, "get_extra", None)
    if not callable(get_extra):
        return None, ""
    try:
        legacy_cp = get_extra("llm_checkpoint_id")
    except Exception:
        legacy_cp = None
    if isinstance(legacy_cp, str) and legacy_cp:
        return legacy_cp, "llm_checkpoint_id"
    try:
        turn_id = get_extra("turn_id")
    except Exception:
        turn_id = None
    if isinstance(turn_id, str) and turn_id:
        return turn_id, "turn_id"
    return None, ""


async def resolve_session_persona_id(
    context: Any, event: Any
) -> tuple[bool, str | None]:
    """Resolve persona ID under AstrBot 4.30 unified session configuration.

    Returns ``(handled, persona_id)``. When ``handled`` is False, the host does
    not use the 4.30 ``agent`` config structure and the caller should fall back
    to the legacy three-tier resolution.
    """
    umo = getattr(event, "unified_msg_origin", None)
    if not umo:
        return False, None

    cfg = get_session_config(context, umo)
    agent_cfg = cfg.get("agent")
    if not isinstance(agent_cfg, dict):
        return False, None

    runner_cfg = agent_cfg.get("config")
    if not isinstance(runner_cfg, dict):
        runner_cfg = {}

    if agent_cfg.get("runtime") == "astrbot":
        persona_section = runner_cfg.get("persona")
        persona_id = (
            persona_section.get("persona_id")
            if isinstance(persona_section, dict)
            else None
        )
    else:
        persona_id = runner_cfg.get("persona_id")

    if persona_id == "[%None]":
        return True, None
    if isinstance(persona_id, str) and persona_id.strip():
        return True, persona_id.strip()

    persona_manager = getattr(context, "persona_manager", None)
    if persona_manager is not None:
        get_default = getattr(persona_manager, "get_default_persona_v3", None)
        if callable(get_default):
            default_persona = get_default(umo=umo)
            if inspect.isawaitable(default_persona):
                default_persona = await default_persona
            if isinstance(default_persona, dict) and default_persona.get("name"):
                return True, str(default_persona["name"])
    return True, None


async def resolve_session_locale(context: Any, umo: str | None = None) -> str | None:
    """Resolve the session's bot reply locale on AstrBot 4.30+ hosts."""
    if context is None:
        return None
    for attr in ("get_locale", "locale"):
        getter = getattr(context, attr, None)
        if not callable(getter):
            continue
        try:
            result = getter(umo) if umo is not None else getter()
            if inspect.isawaitable(result):
                result = await result
            if isinstance(result, str) and result.strip():
                return result.strip()
        except Exception:
            continue
    return None


__all__ = [
    "AstrAgentContext",
    "ContextWrapper",
    "EmbeddingProvider",
    "FunctionTool",
    "Provider",
    "TextPart",
    "ToolExecResult",
    "get_astrbot_module_version",
    "get_conversations_manager",
    "get_event_turn_checkpoint",
    "get_session_config",
    "get_using_provider",
    "is_synthetic_wakeup_event",
    "load_faiss_vec_db",
    "resolve_session_locale",
    "resolve_session_persona_id",
]

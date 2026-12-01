"""Passive group capture helpers for LivingMemory."""

import weakref
from typing import Any

from astrbot.api import logger, sp
from astrbot.api.event import AstrMessageEvent
from astrbot.api.event.filter import CustomFilter
from astrbot.api.platform import MessageType

from .astrbot_compat import get_session_config
from .memory_scope import is_event_memory_allowed

SESSION_PLUGIN_NAMES = ("LivingMemory", "astrbot_plugin_livingmemory")
_ACTIVE_PLUGIN_REF: weakref.ReferenceType | None = None


def set_active_plugin(plugin: Any) -> None:
    """Track the active plugin instance for passive filter side effects."""
    global _ACTIVE_PLUGIN_REF
    _ACTIVE_PLUGIN_REF = weakref.ref(plugin) if plugin is not None else None


def get_active_plugin() -> Any:
    if _ACTIVE_PLUGIN_REF is None:
        return None
    return _ACTIVE_PLUGIN_REF()


def _is_session_blacklisted_in_config(
    cfg: Any, session_id: str, group_id: str = ""
) -> bool:
    """Check AstrBot 4.30+ platform_settings.id_blacklist for a disabled session."""
    if not isinstance(cfg, dict):
        return False
    platform_settings = cfg.get("platform_settings")
    if not isinstance(platform_settings, dict):
        return False
    raw_blacklist = platform_settings.get("id_blacklist")
    if not isinstance(raw_blacklist, list) or not raw_blacklist:
        return False
    blacklist = {str(item).strip() for item in raw_blacklist if str(item).strip()}
    if session_id and session_id in blacklist:
        return True
    normalized_group = str(group_id).strip()
    return bool(normalized_group and normalized_group in blacklist)


def _is_plugin_disabled_in_config(cfg: Any) -> bool:
    """Check AstrBot 4.30+ effective config disabled_plugins and plugin_set."""
    if not isinstance(cfg, dict):
        return False
    disabled_plugins = cfg.get("disabled_plugins")
    if isinstance(disabled_plugins, list) and any(
        name in disabled_plugins for name in SESSION_PLUGIN_NAMES
    ):
        return True
    plugin_set = cfg.get("plugin_set")
    if isinstance(plugin_set, list) and "*" not in plugin_set:
        if not any(name in plugin_set for name in SESSION_PLUGIN_NAMES):
            return True
    return False


async def is_session_enabled(
    session_id: str,
    *,
    context: Any = None,
    cfg: Any = None,
    group_id: str = "",
) -> bool:
    """Mirror AstrBot's session-level shutdown check for passive capture."""
    effective_cfg = (
        cfg
        if isinstance(cfg, dict)
        else (get_session_config(context, session_id) if context is not None else {})
    )
    if _is_session_blacklisted_in_config(effective_cfg, session_id, group_id):
        return False

    try:
        session_services = await sp.get_async(
            scope="umo",
            scope_id=session_id,
            key="session_service_config",
            default={},
        )
    except Exception as exc:
        logger.debug(f"[{session_id}] 读取会话总开关失败，默认允许捕获: {exc}")
        return True

    if not isinstance(session_services, dict):
        return True
    session_enabled = session_services.get("session_enabled")
    return True if session_enabled is None else bool(session_enabled)


async def is_plugin_enabled_for_session(
    session_id: str,
    *,
    context: Any = None,
    cfg: Any = None,
) -> bool:
    """Mirror AstrBot session-level plugin disable checks for passive capture."""
    effective_cfg = (
        cfg
        if isinstance(cfg, dict)
        else (get_session_config(context, session_id) if context is not None else {})
    )
    if _is_plugin_disabled_in_config(effective_cfg):
        return False

    try:
        session_plugin_config = await sp.get_async(
            scope="umo",
            scope_id=session_id,
            key="session_plugin_config",
            default={},
        )
    except Exception as exc:
        logger.debug(f"[{session_id}] 读取会话插件开关失败，默认允许捕获: {exc}")
        return True

    if not isinstance(session_plugin_config, dict):
        return True
    session_config = session_plugin_config.get(session_id, {})
    if not isinstance(session_config, dict):
        return True
    disabled_plugins = session_config.get("disabled_plugins", [])
    if not isinstance(disabled_plugins, list):
        return True
    return not any(name in disabled_plugins for name in SESSION_PLUGIN_NAMES)


class PassiveGroupCaptureFilter(CustomFilter):
    """Schedule group-message capture without waking AstrBot's message pipeline."""

    def __init__(self, raise_error: bool = True, plugin=None, **kwargs) -> None:
        if not isinstance(raise_error, bool) and plugin is None:
            plugin = raise_error
            raise_error = True
        super().__init__(raise_error=raise_error, **kwargs)
        self._plugin_ref = weakref.ref(plugin) if plugin is not None else None

    def _get_plugin(self):
        if self._plugin_ref is not None:
            return self._plugin_ref()
        return get_active_plugin()

    @staticmethod
    def _passes_global_whitelist(event: AstrMessageEvent, cfg) -> bool:
        platform_settings = (
            cfg.get("platform_settings", {}) if isinstance(cfg, dict) else {}
        )
        if not platform_settings.get("enable_id_white_list", False):
            return True

        whitelist = [
            str(item).strip()
            for item in platform_settings.get("id_whitelist", [])
            if str(item).strip()
        ]
        if not whitelist or event.get_platform_name() == "webchat":
            return True

        if platform_settings.get("wl_ignore_admin_on_group", False):
            try:
                if (
                    getattr(event, "role", None) == "admin"
                    and event.get_message_type() == MessageType.GROUP_MESSAGE
                ):
                    return True
            except Exception:
                pass

        try:
            group_id = str(event.get_group_id()).strip()
        except Exception:
            group_id = ""

        return event.unified_msg_origin in whitelist or group_id in whitelist

    def filter(self, event: AstrMessageEvent, cfg) -> bool:
        plugin = self._get_plugin()
        if not plugin or getattr(plugin, "_terminating", False) is True:
            return False
        if not plugin.initializer.is_initialized:
            return False
        if not plugin.config_manager.get(
            "session_manager.enable_full_group_capture", True
        ):
            return False
        try:
            if event.get_message_type() != MessageType.GROUP_MESSAGE:
                return False
        except Exception as exc:
            logger.debug(f"LivingMemory 被动群消息捕获类型检查失败: {exc}")
            return False

        if not self._passes_global_whitelist(event, cfg):
            return False

        try:
            group_id = str(event.get_group_id()).strip()
        except Exception:
            group_id = ""
        if _is_session_blacklisted_in_config(cfg, event.unified_msg_origin, group_id):
            return False
        if _is_plugin_disabled_in_config(cfg):
            return False

        if not is_event_memory_allowed(plugin.config_manager, event):
            return False

        plugin._schedule_passive_group_capture(event)
        return False

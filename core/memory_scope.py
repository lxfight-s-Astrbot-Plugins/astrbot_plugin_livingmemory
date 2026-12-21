"""Resolve access control, user aliases, and memory isolation scopes."""

from __future__ import annotations

import re
from collections.abc import Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

GLOBAL_MEMORY_SCOPE = "livingmemory:global"
CHANNEL_SCOPE_PREFIX = "livingmemory:channel"
PLATFORM_SCOPE_PREFIX = "livingmemory:user:"

# 一个检索请求可携带单个作用域，或「个人 + 频道」等多个作用域的并集。
MemoryScopeFilter = str | Sequence[str] | None


@dataclass(frozen=True)
class AdapterAccess:
    """Adapter ownership and allowed instances for one request."""

    adapter_id: str
    adapter_ids: tuple[str, ...] | None


current_adapter_access: ContextVar[AdapterAccess | None] = ContextVar(
    "livingmemory_adapter_access", default=None
)


@contextmanager
def adapter_access(config: Any, event: Any, *, write: bool = False):
    """Apply adapter policy to this task and reset it when the request finishes.

    An empty ``shared_adapter_ids`` list is treated as "not configured": a saved
    empty list previously selected the single-instance branch, so every memory
    written by another adapter became invisible (#442).
    """
    adapter_id = (
        event if isinstance(event, str) else _event_value(event, "get_platform_id")
    )
    if not adapter_id:
        adapter_id = _event_value(event, "unified_msg_origin").partition(":")[0]
    shared = _config_get(config, "filtering_settings.shared_adapter_ids")
    allowed = None
    if write:
        allowed = (adapter_id,)
    elif shared is not None:
        members = parse_value_list(shared)
        if members:
            allowed = tuple(sorted(members)) if adapter_id in members else (adapter_id,)
    token = current_adapter_access.set(AdapterAccess(adapter_id, allowed))
    try:
        yield
    finally:
        current_adapter_access.reset(token)


def adapter_sql(metadata: str) -> tuple[str, list[str]]:
    """Build a parameterized ownership predicate for an internal SQL expression."""
    access = current_adapter_access.get()
    if access is None or access.adapter_ids is None:
        return "1", []
    values = list(access.adapter_ids)
    return (
        f"json_extract({metadata}, '$.adapter_id') IN ({','.join('?' for _ in values)})",
        values,
    )


def adapter_visible(metadata: dict[str, Any]) -> bool:
    """Apply the current adapter boundary to a loaded memory."""
    access = current_adapter_access.get()
    return (
        access is None
        or access.adapter_ids is None
        or metadata.get("adapter_id") in access.adapter_ids
    )


def adapter_cache_key() -> tuple[str, ...] | None:
    """Return the adapter dimension for request-independent retrieval caches."""
    access = current_adapter_access.get()
    return access.adapter_ids if access is not None else None


def infer_adapter_id(
    metadata: dict[str, Any], sources=(), instances=None
) -> str | None:
    """Recover ownership from structured provenance without matching user IDs."""
    if metadata.get("adapter_id"):
        return str(metadata["adapter_id"])
    raw_sources = [item.get("session_id") for item in sources if isinstance(item, dict)]
    if not raw_sources:
        window = metadata.get("source_window") or {}
        raw_sources = [metadata.get("source_session_id") or window.get("session_id")]
    if not any(raw_sources):
        raw_sources = [metadata.get("old_session_id") or metadata.get("session_id")]
    owners = set()
    for value in raw_sources:
        parts = str(value or "").split(":", 2)
        if len(parts) != 3 or parts[0] == "livingmemory":
            continue
        prefix = parts[0]
        if instances and prefix not in instances:
            matching = [key for key, kind in instances.items() if kind == prefix]
            if len(matching) > 1:
                return None
            if matching:
                prefix = matching[0]
        owners.add(prefix)
    return owners.pop() if len(owners) == 1 else None


def _config_get(config: Any, key: str, default: Any = None) -> Any:
    if isinstance(config, dict):
        current: Any = config
        for part in key.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    getter = getattr(config, "get", None)
    if callable(getter):
        try:
            return getter(key, default)
        except TypeError:
            pass
    return default


def parse_value_list(value: Any) -> list[str]:
    """Parse comma, semicolon, or newline separated configuration values."""
    if isinstance(value, list):
        items = value
    else:
        items = re.split(r"[,;\n]", str(value or ""))
    return list(dict.fromkeys(str(item).strip() for item in items if str(item).strip()))


def parse_identity_aliases(value: Any) -> dict[str, str]:
    """Parse one ``source=canonical name`` mapping per line."""
    aliases: dict[str, str] = {}
    for line in str(value or "").splitlines():
        source, separator, target = line.partition("=")
        if not separator:
            continue
        source = source.strip()
        target = target.strip()
        if source and target:
            aliases[source.casefold()] = target
    return aliases


def parse_scope_platform_aliases(value: Any) -> dict[str, str]:
    """Parse one ``source_platform=target_platform`` mapping per line.

    Malformed sides are skipped instead of being written into the scope: a
    platform name never contains ``:`` (``cron=foo:bar`` would add a fourth
    segment), and a target with embedded whitespace cannot resolve to an
    adapter platform.
    """
    aliases: dict[str, str] = {}
    for line in str(value or "").splitlines():
        source, separator, target = line.partition("=")
        if not separator:
            continue
        source = source.strip().casefold()
        target = target.strip().casefold()
        if (
            source
            and target
            and ":" not in source
            and ":" not in target
            and not any(ch.isspace() for ch in target)
        ):
            aliases[source] = target
    return aliases


def _event_value(event: Any, method_name: str, attribute_name: str = "") -> str:
    method = getattr(event, method_name, None)
    if callable(method):
        try:
            value = method()
            return str(value).strip() if value is not None else ""
        except Exception:
            return ""
    value = getattr(event, attribute_name or method_name, "")
    return str(value).strip() if value is not None else ""


def resolve_event_identity(config: Any, event: Any) -> str:
    """Return the configured canonical identity for the event sender."""
    sender_id = _event_value(event, "get_sender_id", "sender_id")
    sender_name = _event_value(event, "get_sender_name", "sender_name")
    platform = _event_value(event, "get_platform_name", "platform").casefold()
    aliases = parse_identity_aliases(
        _config_get(config, "access_control.identity_aliases", "")
    )
    candidates = (
        f"{platform}:{sender_id}" if platform and sender_id else "",
        sender_id,
        sender_name,
    )
    for candidate in candidates:
        if candidate and candidate.casefold() in aliases:
            return aliases[candidate.casefold()]
    return (
        sender_id
        or sender_name
        or _event_value(event, "unified_msg_origin", "unified_msg_origin")
    )


def resolve_sender_alias(
    aliases_value: Any,
    platform: str,
    sender_id: str,
    sender_name: str | None,
) -> str | None:
    aliases = parse_identity_aliases(aliases_value)
    for candidate in (f"{platform}:{sender_id}", sender_id, sender_name or ""):
        if candidate and candidate.casefold() in aliases:
            return aliases[candidate.casefold()]
    return sender_name


def global_profile_scope(
    session_id: str, sender_id: str, *, channel: bool = False
) -> str | None:
    """Partition shared profiles by speaker, retaining the origin for channels."""
    if not sender_id or sender_id == session_id:
        return None
    if channel:
        return f"livingmemory:channel-profile:{session_id}:{sender_id}"
    adapter_id = session_id.partition(":")[0]
    return f"livingmemory:profile:{adapter_id}:{sender_id}"


@dataclass(frozen=True, slots=True)
class EventMemoryAccess:
    """一次事件请求内解析出的白名单、人格与记忆作用域。

    ``persona_id`` 始终是事件当前人格，供写入、档案与提示词选择使用；
    ``recall_persona_id`` 只在 ``use_persona_filtering`` 开启时等于它，关闭时为
    None，表示检索不按人格过滤（跨人格共享召回）。

    ``legacy_scopes`` 仅在 ``user_scope_ignore_platform`` 开启时非空：写入使用
    不含平台段的新作用域，检索额外并联旧格式作用域，历史记忆无需迁移也能召回。
    """

    allowed: bool
    persona_id: str | None
    scope: str | None
    channel_scope: str | None = None
    recall_persona_id: str | None = None
    legacy_scopes: tuple[str, ...] = ()

    def profile_scope(self, event: Any) -> str | None:
        """Keep shared memory retrieval separate from personal profile access."""
        if not self.allowed:
            return None
        if self.scope == GLOBAL_MEMORY_SCOPE or self.channel_scope:
            return global_profile_scope(
                event.unified_msg_origin,
                _event_value(event, "get_sender_id", "sender_id"),
                channel=bool(self.channel_scope),
            )
        # Unfiltered legacy recall still stores profiles under the message origin.
        return self.scope or event.unified_msg_origin

    @property
    def extra_read_scopes(self) -> list[str]:
        """检索时并联的附加作用域（频道公共记忆 + 旧格式用户作用域）。"""
        scopes = [self.channel_scope] if self.channel_scope else []
        scopes.extend(self.legacy_scopes)
        return scopes


async def resolve_event_memory_access(
    config: Any, context: Any, event: Any
) -> EventMemoryAccess:
    """一次解析事件的白名单、人格与记忆作用域。

    ``filtering_settings.use_persona_filtering`` 只控制检索过滤：写入链路始终解析
    真实人格，避免关闭开关后新记忆全部丢失 persona_id（#438）。

    Args:
        config: ConfigManager 或宿主配置。
        context: 插件 Context；人格解析依赖其 conversation/persona manager。
        event: 当前消息事件。

    Returns:
        白名单不通过时 ``allowed=False``，其余字段为 None。
    """
    if not is_event_memory_allowed(config, event):
        return EventMemoryAccess(allowed=False, persona_id=None, scope=None)
    from .utils import get_persona_id

    persona_id = await get_persona_id(context, event)
    persona_filtering = bool(
        _config_get(config, "filtering_settings.use_persona_filtering", True)
    )
    return EventMemoryAccess(
        allowed=True,
        persona_id=persona_id,
        scope=resolve_memory_scope(config, event),
        channel_scope=resolve_channel_memory_scope(config, event),
        recall_persona_id=persona_id if persona_filtering else None,
        # 解耦模式下并联检索旧格式用户作用域，历史记忆不迁移也能召回（#442）。
        legacy_scopes=(
            legacy_user_scopes(config, event, known_platform_names(context))
            if user_scope_ignores_platform(config)
            else ()
        ),
    )


def is_channel_scope(scope: Any) -> bool:
    """Return True when *scope* is a shared channel memory scope."""
    return isinstance(scope, str) and scope.startswith(f"{CHANNEL_SCOPE_PREFIX}:")


def channel_scope_parts(scope: Any) -> tuple[str | None, str | None]:
    """Split a channel scope into ``(platform, group_id)``.

    Args:
        scope: Candidate channel scope.

    Returns:
        ``(platform, group_id)``; both are None when *scope* is not a channel.
    """
    if not is_channel_scope(scope):
        return None, None
    parts = str(scope).split(":", 3)
    if len(parts) != 4:
        return None, None
    return parts[2] or None, parts[3] or None


def _is_group_event(event: Any) -> bool:
    group_id = _event_value(event, "get_group_id", "group_id")
    if group_id:
        return True
    message_type = getattr(event, "get_message_type", None)
    if callable(message_type):
        try:
            value = message_type()
        except Exception:
            value = None
        if str(getattr(value, "value", value) or "").casefold() == "group_message":
            return True
    origin = _event_value(event, "unified_msg_origin", "unified_msg_origin")
    return "groupmessage" in origin.casefold()


def resolve_channel_memory_scope(config: Any, event: Any) -> str | None:
    """Resolve the shared group channel scope when channel memory is enabled.

    Args:
        config: ConfigManager or host config.
        event: Current message event.

    Returns:
        ``livingmemory:channel:<platform>:<group_id>`` for group events with a
        resolvable group id, otherwise None.
    """
    if not _config_get(config, "channel_memory.enabled", False):
        return None
    if not _is_group_event(event):
        return None
    group_id = _event_value(event, "get_group_id", "group_id")
    if not group_id:
        origin = _event_value(event, "unified_msg_origin", "unified_msg_origin")
        if "GroupMessage" in origin:
            group_id = origin.rsplit(":", 1)[-1]
        elif "groupmessage" in origin.casefold():
            group_id = origin.rsplit(":", 1)[-1]
    if not group_id:
        return None
    if _scope_mode(config) == "global":
        return None
    session_id = _event_value(event, "unified_msg_origin", "unified_msg_origin")
    isolated = set(
        parse_value_list(
            _config_get(config, "filtering_settings.isolated_sessions", "")
        )
    )
    if session_id and session_id in isolated:
        return None
    platform = _event_value(event, "get_platform_name", "platform").casefold()
    return f"{CHANNEL_SCOPE_PREFIX}:{platform or 'unknown'}:{group_id}"


def _scope_mode(config: Any) -> str:
    return str(
        _config_get(config, "filtering_settings.memory_scope_mode", "legacy")
    ).casefold()


def normalize_memory_scopes(scopes: MemoryScopeFilter) -> list[str] | None:
    """Normalize one scope or a scope sequence into a unique ordered list.

    Args:
        scopes: A single scope string, a sequence of scopes, or None.

    Returns:
        Ordered unique scopes, or None when the filter is empty.
    """
    if scopes is None:
        return None
    if isinstance(scopes, str):
        values = [scopes.strip()] if scopes.strip() else []
    else:
        values = [str(value).strip() for value in scopes if value]
    unique = list(dict.fromkeys(value for value in values if value))
    return unique or None


def merge_memory_scopes(*scopes: MemoryScopeFilter) -> str | list[str] | None:
    """Merge scope filters, preserving order and collapsing a single scope.

    Args:
        *scopes: Scope filters to merge (each may itself be a sequence).

    Returns:
        A single scope string, a non-empty scope list, or None.
    """
    merged: list[str] = []
    for scope in scopes:
        for value in normalize_memory_scopes(scope) or []:
            if value not in merged:
                merged.append(value)
    if not merged:
        return None
    return merged[0] if len(merged) == 1 else merged


def memory_scope_sql(
    column: str, scope_filter: MemoryScopeFilter
) -> tuple[str, list[str]]:
    """Build a SQL predicate for one or more memory scopes.

    Args:
        column: SQL expression holding the stored scope (e.g. ``ge.session_id``).
        scope_filter: Single scope or scope sequence.

    Returns:
        ``(predicate, params)``; predicate is empty when no scope filter is set.
    """
    scopes = normalize_memory_scopes(scope_filter)
    if not scopes:
        return "", []
    if len(scopes) == 1:
        return f"{column} = ?", scopes
    placeholders = ",".join("?" for _ in scopes)
    return f"{column} IN ({placeholders})", scopes


def plugin_origin_sql(column: str, origin: str) -> tuple[str, list[str]]:
    """Restrict public plugin candidates before ranking a shared memory pool."""
    return (
        f"COALESCE(json_extract({column}, '$.source_session_id'), json_extract({column}, '$.session_id')) = ?"
        f" AND (json_extract({column}, '$.adapter_id') IS NULL OR json_extract({column}, '$.adapter_id') = ?)"
        f" AND COALESCE(json_extract({column}, '$.visibility'), 'public') = 'public'"
        f" AND COALESCE(json_extract({column}, '$.status'), 'active') = 'active'"
        f" AND json_extract({column}, '$.superseded_by') IS NULL"
        f" AND COALESCE(json_array_length({column}, '$.source_windows'), 0) = 0"
        f" AND COALESCE(json_array_length({column}, '$.consolidated_from'), 0) = 0"
        f" AND COALESCE(json_extract({column}, '$.dedup_merge_count'), 0) = 0",
        [origin, origin.partition(":")[0]],
    )


def memory_scope_visible(
    metadata: dict[str, Any], scope_filter: MemoryScopeFilter
) -> bool:
    """Check loaded metadata against a scope filter."""
    scopes = normalize_memory_scopes(scope_filter)
    return scopes is None or metadata.get("session_id") in scopes


def is_group_blacklisted(config: Any, event: Any) -> bool:
    """Whether this event's group or session is on the memory blacklist.

    A blacklisted group skips capture, reflection, recall and the agent memory
    tools entirely; it does not affect normal conversation. Entries match a
    group id, a full session id, a session prefix (``<entry>:``) or a trailing
    segment (``:<entry>``), so both "paste the group id" and "paste the UMO"
    work across adapters (#440).
    """
    blocked = {
        value.casefold()
        for value in parse_value_list(
            _config_get(config, "filtering_settings.group_blacklist", "")
        )
    }
    if not blocked:
        return False
    group_id = _event_value(event, "get_group_id", "group_id").casefold()
    session_id = _event_value(
        event, "unified_msg_origin", "unified_msg_origin"
    ).casefold()
    if group_id and group_id in blocked:
        return True
    if not session_id:
        return False
    if session_id in blocked:
        return True
    return any(
        session_id.startswith(f"{entry}:") or session_id.endswith(f":{entry}")
        for entry in blocked
    )


def is_event_memory_allowed(config: Any, event: Any) -> bool:
    """Apply the plugin-level blacklist and allowlist to every entry point."""
    # 黑名单优先：命中即拒绝，与白名单是否开启无关
    if is_group_blacklisted(config, event):
        return False
    if not _config_get(config, "access_control.whitelist_enabled", False):
        return True
    allowed = {
        value.casefold()
        for value in parse_value_list(
            _config_get(config, "access_control.allowed_ids", "")
        )
    }
    if not allowed:
        return False

    sender_id = _event_value(event, "get_sender_id", "sender_id")
    platform = _event_value(event, "get_platform_name", "platform")
    session_id = _event_value(event, "unified_msg_origin", "unified_msg_origin")
    group_id = _event_value(event, "get_group_id", "group_id")
    identity = resolve_event_identity(config, event)
    candidates = {
        sender_id,
        identity,
        session_id,
        group_id,
        f"{platform}:{sender_id}" if platform and sender_id else "",
    }
    return any(
        candidate and candidate.casefold() in allowed for candidate in candidates
    )


def user_scope_ignores_platform(config: Any) -> bool:
    """Whether user scopes drop the platform segment (cross-adapter sharing)."""
    return bool(
        _config_get(config, "filtering_settings.user_scope_ignore_platform", False)
    )


def resolve_user_memory_scope(config: Any, event: Any) -> str:
    """构造用户级作用域；身份别名与运行时读写共用同一份配置。

    开启 ``user_scope_ignore_platform`` 后不再写入平台段，同一个人在不同适配器
    之间共享同一份记忆（#442）。旧格式作用域由 ``legacy_user_scopes`` 并联召回。

    ``scope_platform_aliases`` 只在未开启 ``user_scope_ignore_platform`` 时生效，
    仅替换命中的平台段；身份段仍由 ``resolve_event_identity`` 决定（#390）。
    """
    platform = _event_value(event, "get_platform_name", "platform").casefold()
    identity = resolve_event_identity(config, event).casefold()
    if user_scope_ignores_platform(config):
        return f"{PLATFORM_SCOPE_PREFIX}{identity}"
    aliases = parse_scope_platform_aliases(
        _config_get(config, "filtering_settings.scope_platform_aliases", "")
    )
    platform = aliases.get(platform, platform)
    return f"{PLATFORM_SCOPE_PREFIX}{platform or 'unknown'}:{identity}"


def legacy_user_scopes(
    config: Any,
    event: Any,
    platforms: Sequence[str] = (),
) -> tuple[str, ...]:
    """在解耦模式下，返回需要并联检索的旧格式用户作用域。

    只枚举确实出现过的平台名（宿主平台实例 + 配置里的平台类型），因此作用域
    数量有界，可以直接走既有的 ``IN (...)`` 过滤，不需要 LIKE 扫描。

    Args:
        config: ConfigManager 或宿主配置。
        event: 当前消息事件。
        platforms: 已知平台名（平台类型，如 ``aiocqhttp``）。

    Returns:
        旧格式作用域元组；未启用解耦或无法解析身份时为空。
    """
    if not user_scope_ignores_platform(config):
        return ()
    identity = resolve_event_identity(config, event).casefold()
    if not identity:
        return ()
    names = {
        str(name or "").strip().casefold()
        for name in platforms
        if str(name or "").strip()
    }
    names.add(_event_value(event, "get_platform_name", "platform").casefold())
    scopes: list[str] = []
    for name in sorted(names):
        scope = f"{PLATFORM_SCOPE_PREFIX}{name}:{identity}" if name else ""
        if scope and scope not in scopes:
            scopes.append(scope)
    return tuple(scopes)


def known_platform_names(context: Any) -> tuple[str, ...]:
    """收集当前部署中已知的平台名，用于枚举旧格式用户作用域。

    Args:
        context: 插件 Context；缺失或结构不符时返回空元组。

    Returns:
        平台名元组（去重、保持发现顺序）。
    """
    names: list[str] = []
    manager = getattr(context, "platform_manager", None)
    get_insts = getattr(manager, "get_insts", None)
    if callable(get_insts):
        try:
            raw_insts: Any = get_insts()
            insts = list(raw_insts or [])
        except Exception:
            insts = []
        for inst in insts:
            meta = getattr(inst, "meta", None)
            name = ""
            if callable(meta):
                try:
                    name = str(getattr(meta(), "name", "") or "")
                except Exception:
                    name = ""
            if name and name not in names:
                names.append(name)
    get_config = getattr(context, "get_config", None)
    if callable(get_config):
        try:
            raw_cfg: Any = get_config()
            entries = (
                list(raw_cfg.get("platform", []) or [])
                if isinstance(raw_cfg, dict)
                else []
            )
        except Exception:
            entries = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("type") or "")
            if name and name not in names:
                names.append(name)
    return tuple(names)


def resolve_memory_scope(config: Any, event: Any) -> str | None:
    """Resolve the retrieval/storage scope while preserving legacy defaults."""
    session_id = _event_value(event, "unified_msg_origin", "unified_msg_origin")
    isolated_sessions = set(
        parse_value_list(
            _config_get(config, "filtering_settings.isolated_sessions", "")
        )
    )
    if session_id in isolated_sessions:
        return session_id

    mode = str(
        _config_get(config, "filtering_settings.memory_scope_mode", "legacy")
    ).casefold()
    if mode == "session":
        return session_id
    if mode == "global":
        return GLOBAL_MEMORY_SCOPE
    if mode == "user":
        return resolve_user_memory_scope(config, event)

    use_session = bool(
        _config_get(config, "filtering_settings.use_session_filtering", True)
    )
    if use_session:
        return session_id
    return GLOBAL_MEMORY_SCOPE if isolated_sessions else None


def is_suspicious_session_id(session_id: str | None) -> bool:
    """Detect error strings leaked into unified_msg_origin.

    Some platform adapters surface initialization errors through the message
    origin; memory writes/recalls tagged with such an id would be unreachable
    in later sessions, so entry points log a warning when they see one.

    Args:
        session_id: unified_msg_origin of the current event.

    Returns:
        bool: True when the id looks like a leaked error string.
    """
    return bool(session_id) and "error:" in str(session_id).lower()


__all__ = [
    "CHANNEL_SCOPE_PREFIX",
    "EventMemoryAccess",
    "GLOBAL_MEMORY_SCOPE",
    "global_profile_scope",
    "MemoryScopeFilter",
    "channel_scope_parts",
    "is_channel_scope",
    "memory_scope_sql",
    "memory_scope_visible",
    "merge_memory_scopes",
    "normalize_memory_scopes",
    "resolve_channel_memory_scope",
    "resolve_event_memory_access",
    "is_event_memory_allowed",
    "is_group_blacklisted",
    "is_suspicious_session_id",
    "parse_identity_aliases",
    "parse_scope_platform_aliases",
    "PLATFORM_SCOPE_PREFIX",
    "parse_value_list",
    "resolve_event_identity",
    "resolve_memory_scope",
    "resolve_user_memory_scope",
    "resolve_sender_alias",
]

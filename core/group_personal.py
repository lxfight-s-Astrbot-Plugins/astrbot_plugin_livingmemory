"""Identity and evidence helpers for personal memories derived from groups."""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

GROUP_PERSONAL_SCOPE = "livingmemory:group-personal:"
GROUP_PERSONAL_SOURCE = "livingmemory:group-personal-source:"

_SELF_REPORT = re.compile(
    r"^(?:我(?:喜欢|不喜欢|偏好|习惯|通常|经常|最喜欢|更喜欢)|"
    r"I\s+(?:like|dislike|prefer|love|enjoy|usually|often|always)\b)",
    re.IGNORECASE,
)
_QUOTED_OR_SENSITIVE = re.compile(
    r'["“”「」『』<>\r\n]|https?://|\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b'
    r"|(?:\d[ .+()-]*){7,}|密码|口令|验证码|身份证|护照|住址|手机号|病历|"
    r"\b(?:password|passcode|pin code|secret|address|diagnos\w*|medication)\b",
    re.IGNORECASE,
)


class NoPersonalEvidence(Exception):
    """The model did not select a verbatim statement from the speaker."""


@dataclass(frozen=True, slots=True)
class GroupPersonalWindow:
    origin_session_id: str
    key: str
    event: Any


def stable_group_key(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def is_personal_statement(text: str) -> bool:
    """Keep only short, direct self-reports suitable as personal evidence."""
    return (
        4 <= len(text) <= 280
        and bool(_SELF_REPORT.match(text))
        and not bool(_QUOTED_OR_SENSITIVE.search(text))
    )


def is_group_personal_scope(scope: object) -> bool:
    return isinstance(scope, str) and scope.startswith(GROUP_PERSONAL_SCOPE)


def personal_scope_matches(scope: str, selector: str | None) -> bool:
    if selector is None:
        return False
    return (
        scope.startswith(selector[:-1]) if selector.endswith("*") else scope == selector
    )

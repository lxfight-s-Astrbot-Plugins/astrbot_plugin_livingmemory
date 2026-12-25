"""LivingMemory services for AstrBot 4.30.4 and later."""

from typing import Protocol, TypedDict

from astrbot.api.star import service_contract


class MemoryInfo(TypedDict):
    """Public time in Unix seconds and importance, if recorded."""

    create_time: float | None
    importance: float | None


class MemoryHit(TypedDict):
    """An eligible document. Score is None for recent and resolve."""

    id: int
    text: str
    metadata: MemoryInfo
    score: float | None


@service_contract("memory-organize")
class MemoryOrganizeService(Protocol):
    """Separate, opt-in background capability for one private conversation."""

    async def pending(
        self, *, grant: str, origin: str, cursor: list | None = None, limit: int = 20
    ) -> dict: ...

    async def candidates(
        self, source_id: int, part: int, *, grant: str, origin: str, limit: int = 5
    ) -> dict: ...

    async def publish(
        self, revision: str, request_id: str, groups: list, *, grant: str, origin: str
    ) -> int: ...

    async def undo(
        self, revision: str, batch: int, *, grant: str, origin: str
    ) -> int: ...


@service_contract("memory-recall")
class MemoryRecallService(Protocol):
    """Read published, active memories without updating access statistics."""

    async def recent(
        self, *, grant: str, origin: str | None = None, limit: int = 10
    ) -> list[MemoryHit]:
        """Return at most limit (1–20) items newest first, or [] if none are visible.

        grant is an administrator-issued read grant. Omit origin for the
        active message. Background jobs need an explicitly granted UMO.
        Raises ValueError for invalid input, PermissionError for denied access,
        and ServiceUnavailableError while the provider is unavailable.
        """
        ...

    async def search(
        self, query: str, *, grant: str, origin: str | None = None, limit: int = 5
    ) -> list[MemoryHit]:
        """Return at most limit (1–20) ranked hits for nonempty query, or [] on no match.

        grant is an administrator-issued read grant. Omit origin for the
        active message. Background jobs need an explicitly granted UMO.
        Retrieval can use the configured embedding provider.
        Raises ValueError for invalid input, PermissionError for denied access,
        and ServiceUnavailableError while the provider is unavailable.
        """
        ...

    async def resolve(
        self, ids: list[int], *, grant: str, origin: str | None = None
    ) -> list[MemoryHit]:
        """Return visible hits in request order, skipping missing or hidden IDs.

        Provide 1–20 distinct integers from 1 to 2**63 - 1 in a list.
        Booleans are invalid. Scores are None. Grant and origin follow recent.
        Raises ValueError for invalid IDs, PermissionError for denied access,
        and ServiceUnavailableError while the provider is unavailable.
        """
        ...

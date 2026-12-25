from typing import Protocol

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

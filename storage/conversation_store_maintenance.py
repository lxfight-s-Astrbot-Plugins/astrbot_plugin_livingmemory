"""会话总结游标、裁剪、回滚与元数据原子更新（从 ``ConversationStore`` 拆出）。"""

from __future__ import annotations

import asyncio
import json
from time import time
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from ..core.models.conversation_models import Message, SummaryCommittedCancelled

if TYPE_CHECKING:
    import aiosqlite


class ConversationStoreMaintenanceMixin:
    """负责会话游标提交、消息裁剪、按位回滚删除及元数据原子更新。"""

    if TYPE_CHECKING:
        _write_lock: asyncio.Lock

        @property
        def _conn(self) -> aiosqlite.Connection: ...

        @staticmethod
        def _row_to_message(row: aiosqlite.Row) -> Message: ...

        async def get_message_count(self, session_id: str) -> int: ...

    async def commit_summary_cursor(
        self,
        session_id: str,
        timestamp: float,
        message_id: int,
        *,
        retry_count: int = 0,
        require_progress: bool = False,
    ) -> bool:
        """Commit or record a retry by the snapshot's stable last-message position."""
        async with self._write_lock:
            row = await (
                await self._conn.execute(
                    "SELECT s.metadata, COUNT(CASE WHEN m.timestamp < ? OR (m.timestamp = ? AND m.id <= ?) THEN m.id END), s.message_count "
                    "FROM sessions s LEFT JOIN messages m ON m.session_id = s.session_id "
                    "WHERE s.session_id = ? GROUP BY s.session_id",
                    (timestamp, timestamp, message_id, session_id),
                )
            ).fetchone()
            if row is None:
                return False
            metadata = json.loads(row[0] or "{}")
            cursor = int(metadata.get("last_summarized_index", 0) or 0)
            end = int(row[1])
            if end <= cursor:
                # Explicit recent-N summaries may revisit old messages without
                # consuming a newer failed window or its cooldown.
                return not require_progress
            if not retry_count:
                metadata["last_summarized_index"] = end
                pending = metadata.get("pending_summary")
                if (
                    pending
                    and pending["start_index"] == cursor
                    and pending["end_index"] - end >= 2
                ):
                    pending["start_index"] = end
                else:
                    metadata["pending_summary"] = None
                # A newer turn may have requested its own idle summary.
                if end == row[2]:
                    metadata.pop("idle_summary_pending", None)
            elif end - cursor >= 2:
                metadata["pending_summary"] = {
                    "start_index": cursor,
                    "end_index": end,
                    "retry_count": retry_count,
                    "failed_at": time(),
                }
            try:
                await self._conn.execute(
                    "UPDATE sessions SET metadata = ? WHERE session_id = ?",
                    (json.dumps(metadata, ensure_ascii=False), session_id),
                )
                # SQLite continues a queued COMMIT even if its waiter is cancelled.
                commit = asyncio.create_task(self._conn.commit())
                cancelled = False
                while not commit.done():
                    try:
                        await asyncio.shield(commit)
                    except asyncio.CancelledError:
                        cancelled = True
                commit.result()
            except BaseException:
                await self._conn.rollback()
                raise
            if cancelled:
                raise SummaryCommittedCancelled()
            return True

    async def trim_session_messages(
        self,
        session_id: str,
        delete_count: int,
        *,
        delete_unsummarized: bool = False,
    ) -> int:
        """Trim oldest messages, optionally including unprocessed history at the hard cap."""
        if delete_count <= 0:
            return 0

        # 整个读-改-写都在写锁内完成，避免与 add_message 交错导致
        # message_count / last_summarized_index 漂移（TOCTOU）。
        async with self._write_lock:
            async with self._conn.execute(
                """
                SELECT
                    s.metadata,
                    COUNT(m.id) AS actual_count
                FROM sessions s
                LEFT JOIN messages m ON m.session_id = s.session_id
                WHERE s.session_id = ?
                GROUP BY s.session_id
                """,
                (session_id,),
            ) as cursor:
                row = await cursor.fetchone()

            if not row:
                return 0

            try:
                metadata = json.loads(row["metadata"] or "{}")
            except (json.JSONDecodeError, TypeError):
                metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}

            try:
                last_summarized_index = int(
                    metadata.get("last_summarized_index", 0) or 0
                )
            except (TypeError, ValueError):
                last_summarized_index = 0
            last_summarized_index = max(0, last_summarized_index)

            actual_count = int(row["actual_count"] or 0)

            if last_summarized_index > actual_count and not delete_unsummarized:
                metadata["last_summarized_index"] = 0
                await self._conn.execute(
                    """
                    UPDATE sessions
                    SET metadata = ?,
                        message_count = ?
                    WHERE session_id = ?
                    """,
                    (
                        json.dumps(metadata, ensure_ascii=False),
                        actual_count,
                        session_id,
                    ),
                )
                await self._conn.commit()
                logger.warning(
                    f"[ConversationStore] 阻止清理未总结消息并重置 last_summarized_index: "
                    f"{session_id} ({last_summarized_index} > {actual_count})"
                )
                return 0

            if last_summarized_index > actual_count:
                last_summarized_index = 0
            safe_delete_count = min(
                delete_count,
                actual_count if delete_unsummarized else last_summarized_index,
            )
            if safe_delete_count <= 0:
                return 0

            cursor = await self._conn.execute(
                """
                DELETE FROM messages
                WHERE id IN (
                    SELECT id FROM messages
                    WHERE session_id = ?
                    ORDER BY timestamp ASC, id ASC
                    LIMIT ?
                )
                """,
                (session_id, safe_delete_count),
            )
            deleted_count = max(0, cursor.rowcount)
            if deleted_count <= 0:
                return 0

            metadata["last_summarized_index"] = max(
                0, last_summarized_index - deleted_count
            )
            # pending_summary 存的是**绝对下标**：滑动窗口从头部删除后必须整体前移，
            # 否则下一轮会从旧下标起步，跳过 [新游标, 旧 pending_start) 区间
            pending = metadata.get("pending_summary")
            if isinstance(pending, dict):
                try:
                    pending_start = int(pending.get("start_index", 0) or 0)
                    pending_end = int(pending.get("end_index", 0) or 0)
                except (TypeError, ValueError):
                    metadata.pop("pending_summary", None)
                else:
                    shifted = dict(pending)
                    shifted["start_index"] = max(0, pending_start - deleted_count)
                    shifted["end_index"] = max(0, pending_end - deleted_count)
                    metadata["pending_summary"] = shifted
            kept_count = max(0, actual_count - deleted_count)
            self._clamp_summary_metadata(metadata, kept_count)
            await self._conn.execute(
                """
                UPDATE sessions
                SET message_count = ?,
                    metadata = ?
                WHERE session_id = ?
                """,
                (
                    kept_count,
                    json.dumps(metadata, ensure_ascii=False),
                    session_id,
                ),
            )
            await self._conn.commit()
        return deleted_count

    async def delete_session_messages(self, session_id: str) -> int:
        """
        删除会话的所有消息

        Args:
            session_id: 会话ID

        Returns:
            int: 删除的消息数量
        """
        async with self._write_lock:
            cursor = await self._conn.execute(
                """
                DELETE FROM messages
                WHERE session_id = ?
            """,
                (session_id,),
            )

            deleted_count = cursor.rowcount

            await self._conn.execute(
                """
                UPDATE sessions
                SET message_count = 0
                WHERE session_id = ?
            """,
                (session_id,),
            )
            await self._conn.commit()

        logger.info(
            f"[ConversationStore] 删除会话消息: session={session_id}, count={deleted_count}"
        )
        return deleted_count

    async def get_session_messages_asc(
        self, session_id: str, limit: int | None = None
    ) -> list[Message]:
        """按会话顺序返回消息，含完整 metadata。

        排序键为 ``timestamp ASC, id ASC``，与滑动窗口/游标语义
        （get_messages_range 的 timestamp 序，trim 的 timestamp,id 序）保持一致；
        常规情况下与插入顺序（id 升序）等价，时钟跳变时以时间序为准。

        Args:
            session_id: 会话ID
            limit: 限制数量，None 表示不限制

        Returns:
            List[Message]: 消息列表（升序）
        """
        query = """
            SELECT id, session_id, role, content, sender_id, sender_name,
                   group_id, platform, timestamp, metadata
            FROM messages
            WHERE session_id = ?
            ORDER BY timestamp ASC, id ASC
        """
        params: tuple = (session_id,)
        if limit is not None:
            query += " LIMIT ?"
            params = (session_id, limit)

        async with self._conn.execute(query, params) as cursor:
            rows = await cursor.fetchall()

        messages = []
        for row in rows:
            messages.append(self._row_to_message(row))
        return messages

    async def get_session_message_refs_asc(
        self, session_id: str
    ) -> list[dict[str, Any]]:
        """按会话顺序返回对账所需的最小字段（id/role/metadata）。

        供对话历史对账使用，避免构造完整 Message 对象（跳过 content 等大字段）。
        排序键与 get_session_messages_asc 一致（``timestamp ASC, id ASC``）。

        Args:
            session_id: 会话ID

        Returns:
            List[dict]: [{"id", "role", "metadata"}]（metadata 已解析为 dict）
        """
        query = """
            SELECT id, role, metadata
            FROM messages
            WHERE session_id = ?
            ORDER BY timestamp ASC, id ASC
        """
        refs: list[dict[str, Any]] = []
        async with self._conn.execute(query, (session_id,)) as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            metadata = row["metadata"] or "{}"
            try:
                metadata = json.loads(metadata)
            except (json.JSONDecodeError, TypeError):
                metadata = {}
            refs.append(
                {
                    "id": row["id"],
                    "role": row["role"],
                    "metadata": metadata if isinstance(metadata, dict) else {},
                }
            )
        return refs

    async def get_last_message(self, session_id: str) -> Message | None:
        """获取会话最后一条消息（按会话顺序）。

        Args:
            session_id: 会话ID

        Returns:
            Message 或 None
        """
        async with self._conn.execute(
            """
            SELECT id, session_id, role, content, sender_id, sender_name,
                   group_id, platform, timestamp, metadata
            FROM messages
            WHERE session_id = ?
            ORDER BY timestamp DESC, id DESC
            LIMIT 1
        """,
            (session_id,),
        ) as cursor:
            row = await cursor.fetchone()

        if not row:
            return None
        return self._row_to_message(row)

    @staticmethod
    def _clamp_summary_metadata(metadata: dict, kept_count: int) -> dict:
        """把总结游标与待处理范围钳制到 ``kept_count`` 条消息以内。

        规则（滑动窗口、按位置删除、按 id 删除、元数据写入共用一套，避免语义分叉）：

        - ``last_summarized_index`` 收敛到 ``min(cursor, kept_count)``；
        - ``pending_summary`` 起点越过末尾则整条清除；终点越界则收敛；
          收敛后不足一轮（< 2 条）则清除。

        Args:
            metadata: 会话元数据（原地修改）
            kept_count: 保留的消息条数

        Returns:
            dict: 实际被修正的键（被清除的键值为 ``None``）
        """
        if (
            "last_summarized_index" not in metadata
            and "pending_summary" not in metadata
        ):
            return {}
        repaired: dict = {}
        try:
            cursor = int(metadata.get("last_summarized_index", 0) or 0)
        except (TypeError, ValueError):
            cursor = 0
        cursor = max(0, cursor)
        clamped_cursor = min(cursor, kept_count)
        metadata["last_summarized_index"] = clamped_cursor
        if clamped_cursor != cursor:
            repaired["last_summarized_index"] = clamped_cursor

        pending = metadata.get("pending_summary")
        if isinstance(pending, dict):
            try:
                start = int(pending.get("start_index", 0) or 0)
                end = min(int(pending.get("end_index", 0) or 0), kept_count)
            except (TypeError, ValueError):
                start = end = 0
            if end - start < 2:
                metadata.pop("pending_summary")
                repaired["pending_summary"] = None
            elif pending.get("end_index") != end:
                # Replace only the modified range so readers can share other values.
                updated = {**pending, "end_index": end}
                metadata["pending_summary"] = updated
                repaired["pending_summary"] = updated
        return repaired

    async def update_session_metadata_atomic(
        self, session_id: str, metadata: dict
    ) -> dict:
        """原子写入会话元数据，并在同一临界区内钳制总结游标。

        与滑动窗口清理、对账删除共用 ``_write_lock``，因此"读消息数 -> 钳制 ->
        写入"不会被 trim/delete 穿插，避免把越界游标写回（进而使新一轮被跳过总结）。

        Args:
            session_id: 会话ID
            metadata: 完整的元数据字典（会被钳制后写入）

        Returns:
            dict: 实际被修正的键（无修正时为空字典）
        """
        async with self._write_lock:
            kept_count = await self.get_message_count(session_id)
            repaired = self._clamp_summary_metadata(metadata, kept_count)
            await self._conn.execute(
                """
                UPDATE sessions
                SET metadata = ?
                WHERE session_id = ?
                """,
                (json.dumps(metadata, ensure_ascii=False), session_id),
            )
            await self._conn.commit()
        return repaired

    async def delete_messages_from_position(
        self, session_id: str, position: int, message_ids: list[int] | None = None
    ) -> int:
        """从指定位置（0-based，按会话顺序）开始删除会话消息，并同步计数与总结游标。

        用于对话历史对账：WebUI 编辑/重试会截断 LLM 历史，本方法原子地删除
        插件会话库中对应的被撤销消息，同时修正 message_count、
        last_summarized_index 与 pending_summary，避免游标漂移。

        位置排序键为 ``timestamp ASC, id ASC``，与滑动窗口/游标语义保持一致
        （常规下等价于插入顺序；时钟跳变时以时间序为准）。

        Args:
            session_id: 会话ID
            position: 0-based 起始位置（该位置及之后的消息被删除，等于保留条数）；
                      position < 0 时不执行任何删除
            message_ids: 可选。给出时**只删除这些 id**（对账快照里确认失效的消息）。
                按位置/时间边界删除会连带删掉"快照之后并发新增的合法消息"，并在库中
                留下永久缺口，因此对账应传入快照 id 集合；此时 position 不参与删除条件

        Returns:
            int: 删除的消息数量
        """
        ids = [int(i) for i in (message_ids or []) if i is not None]
        if not ids and position < 0:
            return 0

        async with self._write_lock:
            if ids:
                # 精确按 id 删除：并发新增的消息不受影响
                placeholders = ",".join("?" for _ in ids)
                cursor = await self._conn.execute(
                    f"""
                    DELETE FROM messages
                    WHERE session_id = ? AND id IN ({placeholders})
                    """,
                    (session_id, *ids),
                )
                deleted_count = max(0, cursor.rowcount)
                if deleted_count <= 0:
                    return 0
                kept_count = await self.get_message_count(session_id)
            else:
                # 定位起始消息（按会话顺序），position == 0 表示从第一条删除
                async with self._conn.execute(
                    """
                    SELECT id, timestamp FROM messages
                    WHERE session_id = ?
                    ORDER BY timestamp ASC, id ASC
                    LIMIT 1 OFFSET ?
                    """,
                    (session_id, position),
                ) as cursor:
                    row = await cursor.fetchone()

                if not row:
                    return 0
                start_id = row["id"]
                start_timestamp = row["timestamp"]

                cursor = await self._conn.execute(
                    """
                    DELETE FROM messages
                    WHERE session_id = ?
                      AND (timestamp > ? OR (timestamp = ? AND id >= ?))
                    """,
                    (session_id, start_timestamp, start_timestamp, start_id),
                )
                deleted_count = max(0, cursor.rowcount)
                if deleted_count <= 0:
                    return 0

                kept_count = position

            # 读取会话行以同步 message_count 与总结游标
            async with self._conn.execute(
                """
                SELECT metadata, message_count
                FROM sessions
                WHERE session_id = ?
                """,
                (session_id,),
            ) as cursor:
                session_row = await cursor.fetchone()

            if not session_row:
                await self._conn.commit()
                return deleted_count

            try:
                metadata = json.loads(session_row["metadata"] or "{}")
            except (json.JSONDecodeError, TypeError):
                metadata = {}
            if not isinstance(metadata, dict):
                metadata = {}

            # 游标/待处理范围钳制：与按 id 删除、元数据原子写入共用同一套规则
            self._clamp_summary_metadata(metadata, kept_count)

            await self._conn.execute(
                """
                UPDATE sessions
                SET message_count = ?,
                    metadata = ?
                WHERE session_id = ?
                """,
                (
                    kept_count,
                    json.dumps(metadata, ensure_ascii=False),
                    session_id,
                ),
            )
            await self._conn.commit()

            logger.info(
                f"[ConversationStore] 删除会话消息（对账回滚）: session={session_id}, "
                f"position={position}, count={deleted_count}"
            )
            return deleted_count

    # ==================== 高级查询 ====================

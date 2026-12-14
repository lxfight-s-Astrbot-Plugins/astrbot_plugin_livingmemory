"""
会话存储层 - ConversationStore
负责管理会话和消息的持久化存储,使用 SQLite 数据库
"""

import asyncio
import json
import sqlite3
import time
from pathlib import Path

import aiosqlite

from astrbot.api import logger

from ..core.models.conversation_models import Message, Session, serialize_to_json
from .conversation_store_maintenance import ConversationStoreMaintenanceMixin
from .sqlite_connection import open_connection

_SUPPORTS_RETURNING = sqlite3.sqlite_version_info >= (3, 35, 0)


class ConversationStore(ConversationStoreMaintenanceMixin):
    """
    会话存储管理器

    职责:
    - 管理会话和消息的持久化存储
    - 提供 CRUD 操作接口
    - 支持群聊场景的数据查询
    """

    def __init__(self, db_path: str):
        """
        初始化存储层

        Args:
            db_path: 数据库文件路径
        """
        self.db_path = db_path
        self.connection: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

        # 确保数据库目录存在
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    async def initialize(self) -> None:
        """初始化数据库连接并创建表结构"""
        self.connection = await open_connection(self.db_path, apply_journal_mode=True)
        self.connection.row_factory = aiosqlite.Row
        await self._create_tables()
        await self._create_indexes()

        logger.info(f"[ConversationStore] 数据库初始化完成: {self.db_path}")

    async def close(self) -> None:
        """关闭数据库连接"""
        if self.connection:
            await self.connection.close()
            self.connection = None
            logger.info("[ConversationStore] 数据库连接已关闭")

    async def reserve_group_personal_call(self, hour: int, limit: int) -> bool:
        """Reserve one additional model request across reloads and restarts."""
        if limit <= 0:
            return False
        async with self._write_lock:
            try:
                await self.connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS group_personal_call_budget (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        hour INTEGER NOT NULL,
                        calls INTEGER NOT NULL
                    )
                    """
                )
                async with self.connection.execute(
                    """
                    INSERT INTO group_personal_call_budget (id, hour, calls)
                    VALUES (1, ?, 1)
                    ON CONFLICT(id) DO UPDATE SET
                        calls = CASE WHEN excluded.hour > hour THEN 1 ELSE calls + 1 END,
                        hour = excluded.hour
                    WHERE excluded.hour > hour OR (excluded.hour = hour AND calls < ?)
                    """,
                    (hour, limit),
                ) as cursor:
                    reserved = cursor.rowcount == 1
                await self.connection.commit()
                return reserved
            except BaseException:
                await self.connection.rollback()
                raise

    async def count_group_personal_sources(self, pattern: str) -> int:
        async with self.connection.execute(
            "SELECT COUNT(*) FROM sessions WHERE session_id GLOB ?", (pattern,)
        ) as cursor:
            return (await cursor.fetchone())[0]

    async def _create_tables(self) -> None:
        """创建数据库表结构"""
        # sessions 表 - 会话元数据
        await self.connection.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT UNIQUE NOT NULL,
                platform TEXT NOT NULL,
                created_at REAL NOT NULL,
                last_active_at REAL NOT NULL,
                message_count INTEGER DEFAULT 0,
                participants TEXT DEFAULT '[]',
                metadata TEXT DEFAULT '{}'
            )
        """)

        # messages 表 - 消息记录
        await self.connection.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sender_id TEXT NOT NULL,
                sender_name TEXT,
                group_id TEXT,
                platform TEXT,
                timestamp REAL NOT NULL,
                metadata TEXT DEFAULT '{}',
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            )
        """)

        await self.connection.commit()

    async def _create_indexes(self) -> None:
        """创建索引以优化查询性能"""
        # sessions 表索引
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_id ON sessions(session_id)"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_last_active ON sessions(last_active_at DESC)"
        )

        # messages 表索引
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, timestamp DESC)"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_msg_sender ON messages(session_id, sender_id, timestamp DESC)"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_msg_timestamp ON messages(timestamp DESC)"
        )
        await self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_msg_session_id ON messages(session_id, id)"
        )

        await self.connection.commit()

    # ==================== 会话管理 ====================

    async def create_session(self, session_id: str, platform: str) -> Session:
        """
        创建新会话

        Args:
            session_id: 会话唯一标识
            platform: 平台类型

        Returns:
            Session: 创建的会话对象
        """
        now = time.time()

        # 确保 platform 是字符串类型
        if not isinstance(platform, str):
            # 如果是 PlatformMetadata 对象，提取 name 属性
            platform = getattr(platform, "name", str(platform))
            logger.warning(
                f"[create_session] platform 参数不是字符串类型，已自动转换为: {platform}"
            )

        async with self._write_lock:
            await self.connection.execute(
                """
                INSERT INTO sessions (session_id, platform, created_at, last_active_at, message_count, participants, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO NOTHING
            """,
                (session_id, platform, now, now, 0, "[]", "{}"),
            )
            await self.connection.commit()

        session = await self.get_session(session_id)
        if session is not None:
            logger.debug(f"[ConversationStore] 会话已存在: {session_id}")
            return session

        session = Session(
            id=0,
            session_id=session_id,
            platform=platform,
            created_at=now,
            last_active_at=now,
            message_count=0,
            participants=[],
            metadata={},
        )

        logger.debug(f"[ConversationStore] 创建会话: {session_id}")
        return session

    async def get_session(self, session_id: str) -> Session | None:
        """
        获取会话信息

        Args:
            session_id: 会话ID

        Returns:
            Optional[Session]: 会话对象,不存在则返回 None
        """
        async with self.connection.execute(
            """
            SELECT id, session_id, platform, created_at, last_active_at,
                   message_count, participants, metadata
            FROM sessions
            WHERE session_id = ?
        """,
            (session_id,),
        ) as cursor:
            row = await cursor.fetchone()

        if not row:
            return None

        return Session.from_dict(
            {
                "id": row["id"],
                "session_id": row["session_id"],
                "platform": row["platform"],
                "created_at": row["created_at"],
                "last_active_at": row["last_active_at"],
                "message_count": row["message_count"],
                "participants": row["participants"],
                "metadata": row["metadata"],
            }
        )

    async def update_session_activity(self, session_id: str) -> None:
        """
        更新会话最后活跃时间

        Args:
            session_id: 会话ID
        """
        now = time.time()

        async with self._write_lock:
            await self.connection.execute(
                """
                UPDATE sessions
                SET last_active_at = ?
                WHERE session_id = ?
            """,
                (now, session_id),
            )
            await self.connection.commit()

    async def get_idle_summary_scan_page(
        self, *, after_id: int, limit: int, cutoff: float, retry_before: float
    ) -> list[aiosqlite.Row]:
        """Read one bounded page and the latest reply ID for eligible sessions."""
        async with self.connection.execute(
            """
            SELECT s.id, s.session_id,
              CASE WHEN s.last_active_at <= :cutoff
                AND s.message_count - COALESCE(json_extract(s.metadata, '$.last_summarized_index'), 0) >= 2
                AND COALESCE(json_extract(s.metadata, '$.pending_summary.failed_at'), 0) <= :retry_before
              THEN (
                SELECT CASE WHEN m.role = 'assistant'
                  AND json_extract(m.metadata, '$.idle_summary_origin.completed_at') <= :cutoff
                  THEN m.id END
                FROM messages m WHERE m.session_id = s.session_id
                ORDER BY m.timestamp DESC, m.id DESC LIMIT 1
              ) END AS reply_id
            FROM sessions s WHERE s.id > :after_id ORDER BY s.id LIMIT :limit
            """,
            {
                "after_id": after_id,
                "limit": limit,
                "cutoff": cutoff,
                "retry_before": retry_before,
            },
        ) as cursor:
            return await cursor.fetchall()

    async def get_recent_sessions(self, limit: int = 10) -> list[Session]:
        """
        获取最近活跃的会话

        Args:
            limit: 返回数量限制

        Returns:
            List[Session]: 会话列表
        """
        async with self.connection.execute(
            """
            SELECT id, session_id, platform, created_at, last_active_at,
                   message_count, participants, metadata
            FROM sessions
            ORDER BY last_active_at DESC
            LIMIT ?
        """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()

        sessions = []
        for row in rows:
            sessions.append(
                Session.from_dict(
                    {
                        "id": row["id"],
                        "session_id": row["session_id"],
                        "platform": row["platform"],
                        "created_at": row["created_at"],
                        "last_active_at": row["last_active_at"],
                        "message_count": row["message_count"],
                        "participants": row["participants"],
                        "metadata": row["metadata"],
                    }
                )
            )

        return sessions

    # ==================== 消息管理 ====================

    @staticmethod
    def _row_to_message(row: aiosqlite.Row) -> Message:
        """把 messages 表行转换为 Message 对象。"""
        return Message.from_dict(
            {
                "id": row["id"],
                "session_id": row["session_id"],
                "role": row["role"],
                "content": row["content"],
                "sender_id": row["sender_id"],
                "sender_name": row["sender_name"],
                "group_id": row["group_id"],
                "platform": row["platform"],
                "timestamp": row["timestamp"],
                "metadata": row["metadata"],
            }
        )

    async def list_session_ids(self) -> list[str]:
        """Return every known session id for import session-id remapping."""
        async with self.connection.execute("SELECT session_id FROM sessions") as cursor:
            rows = await cursor.fetchall()
        return [str(row["session_id"]) for row in rows if row["session_id"]]

    async def add_message(
        self, message: Message, *, return_count: bool = False
    ) -> int | tuple[int, int]:
        """
        添加消息到数据库

        Args:
            message: 消息对象

        Returns:
            int: 消息ID
        """
        platform = message.platform or "unknown"
        if not isinstance(platform, str):
            platform = getattr(platform, "name", str(platform))
            logger.warning(
                f"[add_message] platform 参数不是字符串类型，已自动转换为: {platform}"
            )

        sender_id = message.sender_id or message.session_id
        content = Message.content_to_text(message.content)
        now = time.time()
        async with self._write_lock:
            try:
                await self.connection.execute(
                    """
                    INSERT INTO sessions (
                        session_id, platform, created_at, last_active_at,
                        message_count, participants, metadata
                    )
                    VALUES (?, ?, ?, ?, 0, '[]', '{}')
                    ON CONFLICT(session_id) DO NOTHING
                    """,
                    (message.session_id, platform, now, message.timestamp),
                )

                cursor = await self.connection.execute(
                    """
                    INSERT INTO messages (
                        session_id, role, content, sender_id, sender_name,
                        group_id, platform, timestamp, metadata
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        message.session_id,
                        message.role,
                        content,
                        sender_id,
                        message.sender_name,
                        message.group_id,
                        platform,
                        message.timestamp,
                        serialize_to_json(message.metadata),
                    ),
                )

                message_id = cursor.lastrowid if cursor.lastrowid else 0
                message_count = await self._update_session_after_insert(
                    message.session_id,
                    message.timestamp,
                    sender_id,
                    return_count=return_count,
                )
                await self.connection.commit()
            except BaseException:
                await self.connection.rollback()
                raise

        logger.debug(
            f"[ConversationStore] 添加消息: session={message.session_id}, role={message.role}"
        )
        return (message_id, message_count or 0) if return_count else message_id

    async def _update_session_after_insert(
        self,
        session_id: str,
        timestamp: float,
        sender_id: str,
        *,
        return_count: bool,
    ) -> int | None:
        """Update session counters/participants, falling back when RETURNING is absent."""
        use_returning = return_count and _SUPPORTS_RETURNING
        returning_clause = (
            "\n                RETURNING message_count" if use_returning else ""
        )
        cursor = await self.connection.execute(
            f"""
            UPDATE sessions
            SET message_count = message_count + 1,
                last_active_at = ?,
                participants = CASE
                    WHEN ? = '' THEN participants
                    WHEN EXISTS (
                        SELECT 1
                        FROM json_each(COALESCE(NULLIF(participants, ''), '[]'))
                        WHERE value = ?
                    ) THEN participants
                    ELSE json_insert(
                        COALESCE(NULLIF(participants, ''), '[]'),
                        '$[#]',
                        ?
                    )
                END
            WHERE session_id = ?{returning_clause}
            """,
            (timestamp, sender_id, sender_id, sender_id, session_id),
        )
        message_count: int | None = None
        if use_returning:
            row = await cursor.fetchone()
            message_count = int(row[0]) if row else 0
        await cursor.close()

        if return_count and not use_returning:
            async with self.connection.execute(
                "SELECT message_count FROM sessions WHERE session_id = ?",
                (session_id,),
            ) as count_cursor:
                row = await count_cursor.fetchone()
            message_count = int(row[0]) if row else 0
        return message_count

    async def get_messages(
        self, session_id: str, limit: int = 50, sender_id: str | None = None
    ) -> list[Message]:
        """
        获取会话消息 (支持按发送者过滤)

        Args:
            session_id: 会话ID
            limit: 限制数量
            sender_id: 可选,按发送者ID过滤

        Returns:
            List[Message]: 消息列表 (按时间升序)
        """
        if sender_id:
            # 按发送者过滤
            query = """
                SELECT id, session_id, role, content, sender_id, sender_name,
                       group_id, platform, timestamp, metadata
                FROM messages
                WHERE session_id = ? AND sender_id = ?
                ORDER BY timestamp DESC, id DESC
                LIMIT ?
            """
            params = (session_id, sender_id, limit)
        else:
            # 获取所有消息
            query = """
                SELECT id, session_id, role, content, sender_id, sender_name,
                       group_id, platform, timestamp, metadata
                FROM messages
                WHERE session_id = ?
                ORDER BY timestamp DESC, id DESC
                LIMIT ?
            """
            params = (session_id, limit)

        async with self.connection.execute(query, params) as cursor:
            rows = await cursor.fetchall()

        messages = []
        for row in rows:
            messages.append(self._row_to_message(row))

        # 反转列表,返回时间升序
        messages.reverse()
        return messages

    async def get_message_count(self, session_id: str) -> int:
        """
        获取会话的消息总数

        Args:
            session_id: 会话ID

        Returns:
            int: 消息数量
        """
        async with self.connection.execute(
            """
            SELECT COUNT(*) as count
            FROM messages
            WHERE session_id = ?
        """,
            (session_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["count"])

    async def get_user_message_stats(self, session_id: str) -> dict[str, int]:
        """
        获取会话中各用户的消息统计 (群聊场景)

        Args:
            session_id: 会话ID

        Returns:
            Dict[str, int]: {sender_id: message_count}
        """
        async with self.connection.execute(
            """
            SELECT sender_id, COUNT(*) as count
            FROM messages
            WHERE session_id = ? AND role = 'user'
            GROUP BY sender_id
        """,
            (session_id,),
        ) as cursor:
            rows = await cursor.fetchall()

        stats = {}
        for row in rows:
            stats[row["sender_id"]] = row["count"]

        return stats

    async def update_message_metadata(self, message_id: int, metadata: dict) -> bool:
        """
        更新消息的metadata

        Args:
            message_id: 消息ID
            metadata: 新的metadata字典

        Returns:
            bool: 是否更新成功
        """
        try:
            async with self._write_lock:
                await self.connection.execute(
                    """
                    UPDATE messages
                    SET metadata = ?
                    WHERE id = ?
                    """,
                    (json.dumps(metadata, ensure_ascii=False), message_id),
                )
                await self.connection.commit()
            logger.debug(f"[ConversationStore] 更新消息metadata: id={message_id}")
            return True
        except Exception as e:
            logger.error(f"更新消息metadata失败: {e}", exc_info=True)
            return False

    async def search_messages(
        self, session_id: str, keyword: str, limit: int = 20
    ) -> list[Message]:
        """
        搜索会话中包含关键词的消息

        Args:
            session_id: 会话ID
            keyword: 搜索关键词
            limit: 限制数量

        Returns:
            List[Message]: 匹配的消息列表
        """
        async with self.connection.execute(
            """
            SELECT id, session_id, role, content, sender_id, sender_name,
                   group_id, platform, timestamp, metadata
            FROM messages
            WHERE session_id = ? AND content LIKE ?
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
        """,
            (session_id, f"%{keyword}%", limit),
        ) as cursor:
            rows = await cursor.fetchall()

        messages = []
        for row in rows:
            messages.append(self._row_to_message(row))

        return messages

    async def get_messages_range(
        self, session_id: str, offset: int = 0, limit: int = 50
    ) -> list[Message]:
        """
        按范围获取会话消息（使用 SQL OFFSET/LIMIT）

        Args:
            session_id: 会话ID
            offset: 跳过的消息数量（从最旧的开始计算）
            limit: 获取的消息数量

        Returns:
            List[Message]: 消息列表（按时间升序）
        """
        # 使用子查询确保按时间升序后再应用 OFFSET/LIMIT
        query = """
            SELECT id, session_id, role, content, sender_id, sender_name,
                   group_id, platform, timestamp, metadata
            FROM messages
            WHERE session_id = ?
            ORDER BY timestamp ASC, id ASC
            LIMIT ? OFFSET ?
        """

        async with self.connection.execute(
            query, (session_id, limit, offset)
        ) as cursor:
            rows = await cursor.fetchall()

        messages = []
        for row in rows:
            messages.append(self._row_to_message(row))

        logger.debug(
            f"[get_messages_range] session={session_id}, offset={offset}, "
            f"limit={limit}, 实际获取={len(messages)}条"
        )

        return messages

    async def sync_message_counts(self) -> dict[str, int]:
        """
        同步所有会话的 message_count 与实际消息数量

        用于修复 message_count 不一致的问题（如删除消息后未更新计数）

        Returns:
            Dict[str, int]: {session_id: 修正后的count}
        """
        fixed_sessions = {}

        try:
            async with self._write_lock:
                async with self.connection.execute(
                    """
                    SELECT s.session_id,
                           s.message_count AS recorded_count,
                           COUNT(m.id) AS actual_count
                    FROM sessions s
                    LEFT JOIN messages m ON m.session_id = s.session_id
                    GROUP BY s.session_id
                    HAVING s.message_count != COUNT(m.id)
                    """
                ) as cursor:
                    rows = await cursor.fetchall()

                for row in rows:
                    session_id = row["session_id"]
                    recorded_count = row["recorded_count"]
                    actual_count = int(row["actual_count"] or 0)
                    await self.connection.execute(
                        """
                        UPDATE sessions
                        SET message_count = ?
                        WHERE session_id = ?
                        """,
                        (actual_count, session_id),
                    )
                    fixed_sessions[session_id] = actual_count
                    logger.info(
                        f"[ConversationStore] 修复会话 message_count: "
                        f"{session_id} ({recorded_count} -> {actual_count})"
                    )

                if fixed_sessions:
                    await self.connection.commit()
                    logger.info(
                        f"[ConversationStore] 共修复 {len(fixed_sessions)} 个会话的 message_count"
                    )
                else:
                    logger.info(
                        "[ConversationStore] 所有会话的 message_count 均正确，无需修复"
                    )

            return fixed_sessions

        except Exception as e:
            logger.error(f"同步 message_count 失败: {e}", exc_info=True)
            return {}

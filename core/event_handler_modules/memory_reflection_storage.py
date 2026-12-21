"""记忆反思的后台存储任务：LLM 总结、游标提交、回滚补偿与修订号校验。"""

import asyncio
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, cast

from astrbot.api import logger

from ..base.exceptions import LowQualityMemoryError, MemoryParseError
from ..memory_scope import channel_scope_parts, is_channel_scope
from ..memory_source import serialize_source_messages
from ..models.conversation_models import Message, SummaryCommittedCancelled

if TYPE_CHECKING:
    from ..base.config_manager import ConfigManager
    from ..managers.conversation_manager import ConversationManager
    from ..managers.memory_engine import MemoryEngine
    from ..processors.memory_processor import MemoryProcessor

_DEFAULT_MEMORY_SCOPE = object()


class MemoryReflectionStorageMixin:
    """后台总结任务与提交补偿；宿主状态由 MemoryReflection 持有。"""

    if TYPE_CHECKING:
        config_manager: ConfigManager
        memory_engine: MemoryEngine
        memory_processor: MemoryProcessor | None
        conversation_manager: ConversationManager
        consolidation_manager: Any
        _storage_tasks: set[asyncio.Task[Any]]
        _storage_sessions_inflight: set[str]
        _storage_session_tasks: dict[str, asyncio.Task[Any]]

    async def _persist_summary_memory(
        self,
        *,
        session_id: str,
        memory_scope: str | None,
        persona_id: Any,
        content: str,
        metadata: dict[str, Any],
        importance: float,
        atoms: list,
        source_messages: list[dict[str, Any]] | None,
    ) -> tuple[int | None, bool, float | None]:
        """Store a summary memory, merging into a near-duplicate when configured.

        Args:
            session_id: Raw conversation session id (for logging/compensation).
            memory_scope: Resolved memory scope stored in metadata.
            persona_id: Persona id for the summary.
            content: Generated summary text.
            metadata: Structured summary metadata.
            importance: Summary importance.
            atoms: Classified memory atoms.
            source_messages: Optional retained source messages.

        Returns:
            ``(memory_id, created, similarity)``. ``created`` is False when the
            summary was merged into an existing memory, so rollback compensation
            must not delete that pre-existing memory.
        """
        lock = (
            self.consolidation_manager.write_lock
            if self.consolidation_manager is not None
            else nullcontext()
        )
        async with lock:
            engine = self.memory_engine
            if engine is None:
                return None, False, None

            dedup = self.config_manager.get_section("memory_dedup")
            corrections = metadata.get("superseded_memory_ids")
            if corrections:
                # The old memory must stay visible until this window commits.
                metadata = dict(metadata)
                del metadata["superseded_memory_ids"]

            # 去重检测算过的查询向量直接复用给写入路径，避免同一文本二次 embedding
            embedding: list[float] | None = None
            if not corrections and dedup["enabled"]:
                duplicate, embedding = await engine.find_similar_memory(
                    content,
                    session_id=memory_scope,
                    persona_id=persona_id,
                    threshold=dedup["similarity_threshold"],
                    limit=dedup["max_candidates"],
                    return_embedding=True,
                )
                if duplicate is not None:
                    merged_id = await engine.merge_duplicate_memory(
                        int(duplicate["id"]),
                        content=content,
                        importance=importance,
                        metadata=metadata,
                        atoms=atoms,
                        source_messages=source_messages,
                    )
                    if merged_id is not None:
                        return (
                            int(merged_id),
                            False,
                            float(duplicate.get("similarity") or 0.0),
                        )
                    logger.warning(f"[{session_id}] 近重复记忆合并失败，改为新增记忆")

            memory_id = await engine.add_memory(
                content=content,
                session_id=memory_scope,
                persona_id=persona_id,
                importance=importance,
                metadata=metadata,
                atoms=atoms,
                source_messages=source_messages,
                embedding=embedding,
            )
            return memory_id, True, None

    async def _read_session_revision(self, session_id: str) -> int | None:
        """读取会话修订号；不可用（老版本/Mock）时返回 None，退化为不校验。"""
        manager = self.conversation_manager
        reader = getattr(manager, "get_session_revision", None) if manager else None
        if not callable(reader):
            return None
        try:
            value = await cast(Any, reader)(session_id)
        except Exception:
            return None
        return value if isinstance(value, int) else None

    async def _revision_still_valid(
        self, session_id: str, expected_revision: int | None
    ) -> bool:
        """本任务是否仍然有效（会话未被回滚/清空）。"""
        if expected_revision is None:
            return True
        current = await self._read_session_revision(session_id)
        return current is not None and current == expected_revision

    async def _compensate_rolled_back_memory(
        self, session_id: str, memory_id: int
    ) -> None:
        """回滚后补偿删除刚落库的记忆（关闭"校验通过 -> 写入完成"之间的窗口）。

        游标更新会被修订号校验正确拒绝，但内容此时已经 durable；仅靠"写入前校验"
        无法撤回，因此这里做补偿删除，避免已撤销内容留在长期记忆里。
        """
        lock = (
            self.consolidation_manager.write_lock
            if self.consolidation_manager is not None
            else nullcontext()
        )
        async with lock:
            if not self.memory_engine:
                return
            try:
                removed = await self.memory_engine.delete_memory(memory_id)
            except Exception as exc:
                logger.error(
                    f"[{session_id}] 回滚补偿删除记忆 {memory_id} 失败: {exc}",
                    exc_info=True,
                )
                return
            if not removed:
                logger.error(
                    f"[{session_id}] 回滚补偿删除记忆 {memory_id} 未生效"
                    f"（removed={removed}），已撤销内容可能仍可被检索"
                )
                return
            logger.warning(
                f"[{session_id}] 会话已回滚，已补偿删除刚落库的记忆 {memory_id}"
                f"，避免已撤销内容污染长期记忆"
            )

    async def _storage_task(
        self,
        session_id: str,
        history_messages: list[Message],
        persona_id: str,
        start_index: int,
        end_index: int,
        retry_count: int,
        memory_scope: str | None | object = _DEFAULT_MEMORY_SCOPE,
        expected_revision: int | None = None,
    ) -> bool:
        """总结并提交一个窗口片段；返回是否成功推进总结游标。"""
        from ..utils import OperationContext

        resolved_scope: str | None = (
            session_id
            if memory_scope is _DEFAULT_MEMORY_SCOPE
            else cast(str | None, memory_scope)
        )

        # 会话修订号：WebUI 编辑/重试回滚或清空会话会推进修订号，使本任务
        # （持有回滚前的 history_messages 与总结范围）失效。
        # 调用方应在读取总结范围前捕获并传入；未传入时在此处补读。
        # 修订号不可用时（老版本会话管理器/测试替身）退化为不校验。
        if expected_revision is None:
            expected_revision = await self._read_session_revision(session_id)

        # 记忆 id 在 try 外初始化：取消可能发生在赋值之前，异常分支需要它
        memory_id: int | None = None
        memory_created = False
        cancelled_after_commit = False
        metadata: dict[str, Any] = {}
        # 档案增量更新：先与 documents metadata 分离，提交成功后再生效
        profile_updates: list[dict[str, Any]] = []
        async with OperationContext("记忆存储", session_id):
            try:
                # 如果其他任务已经推进了总结进度，本任务可能已过期，直接跳过
                current_summarized = (
                    await self.conversation_manager.get_session_metadata(
                        session_id, "last_summarized_index", 0
                    )
                )
                try:
                    summarized_index = int(current_summarized)
                except (TypeError, ValueError):
                    summarized_index = 0

                if summarized_index >= end_index:
                    logger.info(
                        f"[{session_id}] 检测到过期总结任务，跳过: "
                        f"current={summarized_index}, target_end={end_index}"
                    )
                    return False

                if not await self._revision_still_valid(session_id, expected_revision):
                    logger.info(
                        f"[{session_id}] 会话已回滚（修订号变化），跳过过期总结 "
                        f"范围=[{start_index}:{end_index}]"
                    )
                    return False

                # 判断是否为群聊
                is_group_chat = bool(
                    history_messages[0].group_id if history_messages else False
                )
                # 备用判断：从 session_id 解析（防御性编程）
                if not is_group_chat and "GroupMessage" in session_id:
                    is_group_chat = True

                logger.info(
                    f"[{session_id}] 开始处理记忆，类型={'群聊' if is_group_chat else '私聊'}, "
                    f"范围=[{start_index}:{end_index}], 重试次数={retry_count}, "
                    f"当前人格={persona_id or '未设置'}"
                )

                # 使用 MemoryProcessor 处理对话历史
                if not self.memory_processor:
                    logger.error(f"[{session_id}] MemoryProcessor 未初始化，记录待重试")
                    await self._record_pending_summary(
                        session_id,
                        history_messages[-1],
                        retry_count,
                        expected_revision,
                    )
                    return False

                try:
                    logger.info(
                        f"[{session_id}] 调用 MemoryProcessor 处理 {len(history_messages)} 条消息"
                    )
                    (
                        content,
                        metadata,
                        importance,
                    ) = await self.memory_processor.process_conversation(
                        messages=history_messages,
                        is_group_chat=is_group_chat,
                        persona_id=persona_id,
                    )

                    atoms = self.memory_processor.classify_atoms_from_metadata(
                        metadata=metadata,
                        parent_importance=importance,
                        session_id=resolved_scope,
                        persona_id=persona_id,
                    )

                    # 补充 source_window 元数据，记录本次总结的消息范围
                    metadata["source_window"] = {
                        "session_id": session_id,
                        "start_index": start_index,
                        "end_index": end_index,
                        "message_count": end_index - start_index,
                    }
                    metadata["source_session_id"] = session_id
                    if is_channel_scope(resolved_scope):
                        channel_platform, channel_id = channel_scope_parts(
                            resolved_scope
                        )
                        metadata["scope_kind"] = "channel"
                        metadata["channel_id"] = channel_id
                        metadata["channel_platform"] = channel_platform
                    profile_updates = metadata.pop("profile_updates", []) or []

                    logger.info(
                        f"[{session_id}] 已使用LLM生成结构化记忆, "
                        f"主题={metadata.get('topics', [])}, "
                        f"重要性={importance:.2f}"
                    )

                except (MemoryParseError, LowQualityMemoryError) as e:
                    # 解析失败/低质量总结：不落库，保留窗口按现有 pending retry
                    # 机制重试；达到上限后由 _build_reflection_plan_for_cursor
                    # 放弃该范围，不会无限重试。
                    logger.warning(
                        f"[{session_id}] 记忆总结被拒绝（可重试）: "
                        f"reason={type(e).__name__}, "
                        f"range=[{start_index}:{end_index}], "
                        f"retry={retry_count + 1}/3, error={e}"
                    )
                    await self._record_pending_summary(
                        session_id,
                        history_messages[-1],
                        retry_count,
                        expected_revision,
                    )
                    return False
                except Exception as e:
                    # LLM处理失败，记录待重试信息
                    logger.error(
                        f"[{session_id}] LLM处理失败 (重试 {retry_count + 1}/3): {e}",
                        exc_info=True,
                    )
                    await self._record_pending_summary(
                        session_id,
                        history_messages[-1],
                        retry_count,
                        expected_revision,
                    )
                    return False

                # 回滚会推进会话修订号：等待 LLM 期间若发生编辑/重试回滚，
                # 本任务的消息范围已失效，不得把被撤销内容写入长期记忆
                if not await self._revision_still_valid(session_id, expected_revision):
                    logger.info(
                        f"[{session_id}] 会话已回滚（修订号变化），放弃写入过期总结 "
                        f"范围=[{start_index}:{end_index}]"
                    )
                    return False

                # 正常流程：写入记忆引擎；近重复检测命中时合并到已有记忆
                if self.memory_engine:
                    source_threshold = float(
                        self.config_manager.get(
                            "reflection_engine.source_retention_importance_threshold",
                            0.8,
                        )
                    )
                    source_messages = (
                        serialize_source_messages(history_messages)
                        if importance >= source_threshold
                        else None
                    )
                    (
                        memory_id,
                        memory_created,
                        dedup_similarity,
                    ) = await self._persist_summary_memory(
                        session_id=session_id,
                        memory_scope=resolved_scope,
                        persona_id=persona_id,
                        content=content,
                        metadata=metadata,
                        importance=importance,
                        atoms=atoms,
                        source_messages=source_messages,
                    )
                    if memory_id is not None and not memory_created:
                        logger.info(
                            f"[{session_id}] 检测到近重复记忆，已合并到 #{memory_id}"
                            f"（相似度={dedup_similarity:.3f}），未新增记忆"
                        )
                    else:
                        logger.info(
                            f"[{session_id}] 成功存储对话记忆（{len(history_messages)}条消息，重要性={importance:.2f}）"
                        )

                committed = await self.conversation_manager.commit_summary_cursor(
                    session_id, history_messages[-1], expected_revision
                )
            except SummaryCommittedCancelled:
                committed = True
                cancelled_after_commit = True
            except asyncio.CancelledError:
                if memory_id is not None and memory_created:
                    await asyncio.shield(
                        self._compensate_rolled_back_memory(session_id, memory_id)
                    )
                raise
            except Exception as e:
                logger.error(f"[{session_id}] 存储记忆失败: {e}", exc_info=True)
                await self._record_pending_summary(
                    session_id,
                    history_messages[-1],
                    retry_count,
                    expected_revision,
                )
                return False

            if not committed:
                if memory_id is not None and memory_created:
                    await self._compensate_rolled_back_memory(session_id, memory_id)
                return False

            if memory_id is not None and metadata.get("superseded_memory_ids"):
                await self.memory_engine.mark_memories_superseded(
                    metadata["superseded_memory_ids"], memory_id
                )

            if cancelled_after_commit:
                raise SummaryCommittedCancelled()

            # Profile work cannot undo a durable summary or reschedule its window.
            if (
                memory_id is not None
                and profile_updates
                and self.memory_engine.profile_manager is not None
            ):
                await self.memory_engine.profile_manager.apply_summary_updates(
                    resolved_scope or session_id,
                    persona_id,
                    history_messages,
                    profile_updates,
                    memory_id,
                    "reflection",
                )
            return True

    async def _record_pending_summary(
        self,
        session_id: str,
        last_message: Message,
        current_retry_count: int,
        expected_revision: int | None = None,
    ) -> None:
        """Record a failed summary using its last message to account for head trims."""
        committed = await self.conversation_manager.commit_summary_cursor(
            session_id,
            last_message,
            expected_revision,
            retry_count=current_retry_count + 1,
        )
        if not committed:
            logger.info(
                f"[{session_id}] Session revised before recording summary retry"
            )

    def _on_storage_task_done(self, task: asyncio.Task, session_id: str):
        """存储任务完成回调"""
        self._storage_tasks.discard(task)
        self._storage_sessions_inflight.discard(session_id)
        if self._storage_session_tasks.get(session_id) is task:
            self._storage_session_tasks.pop(session_id, None)

        if task.cancelled():
            logger.info(f"[{session_id}] 存储任务已取消")
            return

        exc = task.exception()
        if exc:
            logger.error(f"[{session_id}] 存储任务异常: {exc}", exc_info=exc)

"""
记忆召回模块
负责长期记忆的检索和注入
"""

import asyncio
import re
import time
from collections import OrderedDict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from astrbot.api.platform import MessageType
from astrbot.api.provider import ProviderRequest

from ..astrbot_compat import TextPart, get_event_turn_checkpoint
from ..memory_scope import (
    is_event_memory_allowed,
    is_suspicious_session_id,
    resolve_event_memory_access,
)
from ..retrieval.recall_trace import trace_request_context
from ..utils import (
    OperationContext,
    attach_profile_to_memory_injection,
    format_memories_for_injection,
    format_profile_block_for_injection,
    format_profile_for_injection,
)
from .memory_reflection import cancel_session_storage_task
from .message_utils import recall_image_captions

if TYPE_CHECKING:
    from ..base.config_manager import ConfigManager
    from ..managers.conversation_manager import ConversationManager
    from ..managers.memory_engine import MemoryEngine
    from .message_utils import MessageUtils


_FOLLOW_UP = re.compile(
    r"^(?:那(?:个|么|时|次|款|它|他|她|些|后来|之前)|这(?:个|件事|些)|刚才|然后|还有呢|后来呢|继续|[它他她]呢|"
    r"what about\b|how about\b|and then\b|what else\b|それ|その時|а потом\b|а что\b)",
    re.IGNORECASE,
)


class MemoryRecall:
    """记忆召回类"""

    def __init__(
        self,
        context,
        config_manager: "ConfigManager",
        memory_engine: "MemoryEngine",
        conversation_manager: "ConversationManager",
        message_utils: "MessageUtils",
        storage_session_tasks: dict[str, asyncio.Task] | None = None,
    ):
        """
        初始化记忆召回模块

        Args:
            context: AstrBot上下文
            config_manager: 配置管理器
            memory_engine: 记忆引擎
            conversation_manager: 会话管理器
            message_utils: 消息处理工具
            storage_session_tasks: 会话 -> 进行中总结任务映射（共享状态），
                用于在检测到 WebUI 编辑/重试回滚后取消过期总结任务
        """
        self._previous_hits = OrderedDict()
        self.organizer: Any = None
        self.context = context
        self.config_manager = config_manager
        self.memory_engine = memory_engine
        self.conversation_manager = conversation_manager
        self.message_utils = message_utils
        self._storage_session_tasks: dict[str, asyncio.Task] = (
            storage_session_tasks if storage_session_tasks is not None else {}
        )

    def _private_memory_notice(self) -> str | None:
        """返回私密记忆提示覆盖值：``None`` 用默认提示，空串关闭提示。"""
        if self.config_manager.get("recall_engine.private_memory_notice_enabled", True):
            return None
        return ""

    @staticmethod
    def _message_timestamp_seconds(value) -> float | None:
        if isinstance(value, (int, float)):
            timestamp = float(value)
        elif isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            try:
                timestamp = float(stripped)
            except ValueError:
                try:
                    timestamp = datetime.fromisoformat(
                        stripped.replace("Z", "+00:00")
                    ).timestamp()
                except ValueError:
                    return None
        else:
            return None

        if timestamp > 100_000_000_000:
            timestamp /= 1000.0
        return timestamp if timestamp > 0 else None

    async def handle_memory_recall(self, event: AstrMessageEvent, req: ProviderRequest):
        """Query and inject long-term memory before LLM request"""
        try:
            if not is_event_memory_allowed(self.config_manager, event):
                logger.debug("当前事件不在记忆白名单中，跳过记忆召回")
                return
            session_id = event.unified_msg_origin
            logger.debug(f"[DEBUG-Recall] 获取到 unified_msg_origin: {session_id}")

            # 检测异常session_id
            if is_suspicious_session_id(session_id):
                logger.warning(
                    f"[{session_id}] 检测到异常的session_id，这可能导致记忆功能异常。"
                )

            async with OperationContext("记忆召回", session_id):
                prompt_text = getattr(req, "prompt", "")
                extra_parts = getattr(req, "extra_user_content_parts", [])
                has_prompt_text = isinstance(prompt_text, str) and bool(
                    prompt_text.strip()
                )
                has_extra_parts = bool(extra_parts)

                if not has_prompt_text and not has_extra_parts:
                    logger.debug(f"[{session_id}] 请求中无可用用户内容，跳过记忆召回")
                    return

                # 自动删除旧的注入记忆
                if self.config_manager.get("recall_engine.auto_remove_injected", True):
                    removed = self._remove_injected_memories_from_context(
                        req, session_id
                    )
                    removed += self._remove_fake_tool_call_from_context(req, session_id)
                    if removed > 0:
                        logger.info(
                            f"[{session_id}] 已清理 {removed} 处历史记忆注入片段"
                        )
                # 新规则的临时片段只携带本插件专用标记，去重独立于旧清理开关，
                # 重复执行钩子也不会叠加。
                self._remove_agent_recall_policy_from_context(req)

                # 先提取用户消息（消息存储和召回都需要）
                actual_query = await self.message_utils.get_event_message_str(event)

                request_query = (
                    prompt_text.strip() if isinstance(prompt_text, str) else ""
                )

                # 存储用户消息（仅私聊），无论是否启用召回都需要
                is_group = event.get_message_type() == MessageType.GROUP_MESSAGE

                # 与 AstrBot LLM 历史对账：WebUI 编辑/重试会截断 LLM 历史，
                # 插件会话库需同步清理被撤销的尾部轮次（仅私聊；群聊被动
                # 捕获的消息不在 LLM 历史中，无法对账；内部会先校验事件
                # 是否携带 webchat 的 llm_checkpoint_id 标记）
                if not is_group:
                    await self._reconcile_with_llm_context(event, session_id, req)

                if not is_group and actual_query:
                    message_to_store = request_query
                    if not message_to_store:
                        message_to_store = (
                            await self.message_utils.extract_message_content(event, req)
                        )
                    if not message_to_store:
                        message_to_store = actual_query.strip()
                    if not await self._should_skip_duplicate_user_turn(
                        event, session_id, message_to_store
                    ):
                        stored_msg = (
                            await self.conversation_manager.add_message_from_event(
                                event=event,
                                role="user",
                                content=message_to_store,
                            )
                        )
                        if stored_msg is not None:
                            try:
                                setattr(
                                    event, "_lm_stored_user_content", message_to_store
                                )
                            except Exception:
                                pass
                        await self.message_utils.enforce_message_limit(session_id)

                # Beta 自主回忆规则：独立于自动召回是否命中；即使 top_k=0
                # 也可为当前请求可用的主动工具提供规则说明。
                self._maybe_inject_agent_recall_policy(req, session_id)

                # 若 top_k <= 0，跳过记忆检索和注入，但上述清理和消息存储已执行
                previous = self._previous_hits.pop(session_id, None)
                top_k = self.config_manager.get("recall_engine.top_k", 5)
                if top_k <= 0:
                    logger.debug(
                        f"[{session_id}] top_k={top_k} <= 0，跳过记忆检索和注入"
                    )
                    return

                query_for_search = actual_query
                if has_extra_parts:
                    captions = recall_image_captions(event, extra_parts)
                    if captions:
                        query_for_search = "\n".join([actual_query, *captions]).strip()
                if not query_for_search:
                    return

                # on_llm_request 钩子在 _ensure_persona_and_skills 之前触发，
                # 因此人格需按三级优先级自行解析；召回与写入共用同一解析入口。
                recall_access = await resolve_event_memory_access(
                    self.config_manager, self.context, event
                )
                recall_session_id = recall_access.scope
                # 检索过滤受 use_persona_filtering 控制；写入/档案仍用真实人格。
                recall_persona_id = recall_access.recall_persona_id

                # 上下文扩展：拼接最近2轮对话作为查询，提升检索精准度
                expand = self.config_manager.get(
                    "recall_engine.inject_with_recent_context", False
                )
                anchor = None
                sender: Any = None
                identity: Any = None
                if expand:
                    sender = event.get_sender_id()
                    revision = await self.conversation_manager.get_session_revision(
                        session_id
                    )
                    identity = (
                        sender,
                        recall_access.persona_id,
                        recall_session_id,
                        revision,
                    )
                    max_age_seconds = self.config_manager.get(
                        "recall_engine.recent_context_max_age_seconds", 7200
                    )
                    if (
                        previous
                        and previous[0] == identity
                        and sender
                        and (
                            not max_age_seconds
                            or time.monotonic() - previous[1] <= max_age_seconds
                        )
                        and len(actual_query) <= 64
                        and _FOLLOW_UP.search(actual_query.strip())
                    ):
                        anchor = previous[2]
                    try:
                        recent_messages = await self.conversation_manager.get_context(
                            session_id,
                            max_messages=5,
                            format_for_llm=False,
                        )
                        if recent_messages:
                            # get_context returns messages in chronological order (oldest -> newest).
                            # Drop the trailing item when it is the current turn stored above.
                            history_messages = (
                                recent_messages[:-1]
                                if not is_group
                                or str(recent_messages[-1].get("content", "")).strip()
                                == actual_query.strip()
                                else recent_messages
                            )
                            context_parts = []
                            now = time.time()
                            skipped_by_age = 0
                            for msg in history_messages:
                                if (
                                    is_group
                                    and msg.get("role") == "user"
                                    and msg.get("sender_id") != sender
                                ):
                                    continue
                                if max_age_seconds > 0:
                                    timestamp = self._message_timestamp_seconds(
                                        msg.get("timestamp")
                                    )
                                    if (
                                        timestamp is None
                                        or now - timestamp > max_age_seconds
                                    ):
                                        skipped_by_age += 1
                                        continue
                                content = msg.get("content", "")
                                if content and content.strip():
                                    context_parts.append(content.strip())
                            if context_parts:
                                expanded = " | ".join(context_parts)
                                query_for_search = expanded + " " + query_for_search
                                logger.debug(
                                    f"[{session_id}] Expanded query with context: "
                                    f"{len(context_parts)} history messages + current message, "
                                    f"skipped_by_age={skipped_by_age}"
                                )
                    except Exception as e:
                        logger.warning(f"[{session_id}] 获取上下文扩展失败: {e}")

                # 执行记忆召回
                logger.debug(
                    f"[{session_id}] 开始记忆召回，查询='{query_for_search[:80]}...'"
                )

                with trace_request_context(
                    session_id=session_id,
                    scope=recall_session_id,
                    persona_id=recall_persona_id,
                ) as request_trace:
                    try:
                        recalled_memories = await self.memory_engine.search_memories(
                            query=query_for_search,
                            k=top_k,
                            session_id=recall_session_id,
                            persona_id=recall_persona_id,
                            # 频道公共记忆 + 旧格式用户作用域（解耦模式下）
                            extra_scopes=recall_access.extra_read_scopes or None,
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # 记忆检索失败不影响用户档案注入与主流程。
                        logger.warning(
                            f"[{session_id}] 记忆检索失败（跳过记忆注入）",
                            exc_info=True,
                        )
                        recalled_memories = []
                if (
                    anchor
                    and len(recalled_memories) < top_k
                    and all(m.doc_id != anchor for m in recalled_memories)
                ):
                    carried = await self.memory_engine.recall_previous_hit(
                        anchor,
                        recall_session_id,
                        recall_access.extra_read_scopes,
                        recall_persona_id,
                    )
                    recalled_memories = recalled_memories + carried

                # 用户档案是固定短块：不占 top_k 名额，只计入追加的注入字符预算。
                # 档案按人格分区存储，读取用真实人格，不受检索开关影响（#438）。
                profile_text = await self._load_profile_injection_text(
                    recall_access.profile_scope(event), recall_access.persona_id
                )

                memory_str = ""
                if recalled_memories:
                    logger.debug(
                        f"[{session_id}] 检索到 {len(recalled_memories)} 条记忆"
                    )

                    # 格式化并注入记忆
                    memory_list = [
                        {
                            "id": getattr(mem, "doc_id", None),
                            "content": mem.content,
                            "score": mem.final_score,
                            "metadata": mem.metadata,
                            "timestamp": mem.metadata.get("create_time"),
                        }
                        for mem in recalled_memories
                    ]

                    try:
                        if self.organizer is not None and not is_group:
                            memory_list = await self.organizer.project(
                                session_id, recall_access.persona_id, memory_list
                            )
                        memory_str = format_memories_for_injection(
                            memory_list,
                            private_notice=self._private_memory_notice(),
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning(
                            f"[{session_id}] 记忆注入格式化失败（保留用户档案）",
                            exc_info=True,
                        )
                        memory_str = ""

                if memory_str and profile_text:
                    injection_text = attach_profile_to_memory_injection(
                        memory_str, profile_text
                    )
                elif memory_str:
                    injection_text = memory_str
                elif profile_text:
                    injection_text = format_profile_block_for_injection(profile_text)
                else:
                    injection_text = ""

                if injection_text:
                    # 唯一注入方式（add-only）：将记忆/档案作为临时片段追加到
                    # 当前用户消息末尾。mark_as_temp 标记的 part 由 AstrBot
                    # 在保存对话历史时过滤，注入不会写入 AstrBot 的历史，
                    # 也不影响前缀缓存；档案与记忆共用同一对定界标记，
                    # 因此现有上下文清理逻辑可以整体移除该片段。
                    req.extra_user_content_parts.append(
                        TextPart(text=injection_text).mark_as_temp()
                    )
                    if expand and memory_str and sender and recalled_memories:
                        first = recalled_memories[0]
                        # Do not keep carrying a fallback across unrelated turns.
                        if "previous_turn" not in (first.score_breakdown or {}):
                            self._previous_hits[session_id] = (
                                identity,
                                time.monotonic(),
                                first.doc_id,
                            )
                            if (
                                len(self._previous_hits)
                                > self.conversation_manager.max_cache_size
                            ):
                                self._previous_hits.popitem(last=False)
                    self._record_injected_trace(
                        request_trace, recalled_memories, memory_str
                    )
                    logger.debug(
                        f"[{session_id}] 成功向用户消息末尾注入 "
                        f"{len(recalled_memories) if recalled_memories else 0} 条记忆"
                        f"；用户档案={'有' if profile_text else '无'}"
                    )
                else:
                    self._record_trace_note(request_trace, "no_results")
                    logger.debug(f"[{session_id}] 未找到相关记忆或用户档案")

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"处理 on_llm_request 钩子时发生错误: {e}", exc_info=True)

    @staticmethod
    def _get_profile_manager(memory_engine):
        """返回真实 ProfileManager；Mock/测试替身返回 None。"""
        from ..managers.profile_manager import ProfileManager

        manager = getattr(memory_engine, "profile_manager", None)
        return manager if isinstance(manager, ProfileManager) else None

    async def _load_profile_injection_text(self, scope, persona_id) -> str:
        """读取当前 scope+persona 的用户档案并渲染为注入文本。

        Args:
            scope: 解析后的记忆作用域。
            persona_id: 事件当前真实人格（不受人格检索开关影响）。

        Returns:
            紧凑档案文本；无档案/未启用/读取失败时返回空字符串。
        """
        manager = self._get_profile_manager(self.memory_engine)
        if manager is None or not manager.enabled:
            return ""
        try:
            profile = await manager.get_profile(scope, persona_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("读取用户档案失败（跳过档案注入）", exc_info=True)
            return ""
        if not profile:
            return ""
        return format_profile_for_injection(
            profile.get("profile"), max_chars=manager.max_chars
        )

    def _record_injected_trace(self, request_trace, memories, injected_text) -> None:
        """把最终注入的记忆条数/字符数写回本次召回的 trace。"""
        recorder = getattr(self.memory_engine, "trace_recorder", None)
        trace_id = getattr(request_trace, "trace_id", None)
        if recorder is None or not trace_id:
            return
        injected = [
            {
                "doc_id": getattr(memory, "doc_id", None),
                "score": getattr(memory, "final_score", None),
                "chars": len(str(getattr(memory, "content", "") or "")),
            }
            for memory in memories
        ]
        recorder.update_injected(trace_id, injected, len(injected_text or ""))

    def _record_trace_note(self, request_trace, note: str) -> None:
        """给本次召回的 trace 追加一条说明（无结果/未就绪等）。"""
        recorder = getattr(self.memory_engine, "trace_recorder", None)
        trace_id = getattr(request_trace, "trace_id", None)
        if recorder is not None and trace_id:
            recorder.add_note(trace_id, note)

    def _remove_agent_recall_policy_from_context(self, req: ProviderRequest) -> int:
        """移除本插件上一轮注入的自主回忆规则临时片段（重复钩子去重）。

        只识别带本插件专用边界标记的临时片段，不动记忆注入片段、
        真实工具结果或其他插件的临时内容。
        """
        from ..base.constants import (
            AGENT_RECALL_POLICY_FOOTER,
            AGENT_RECALL_POLICY_HEADER,
        )

        parts = getattr(req, "extra_user_content_parts", None)
        if not parts:
            return 0
        kept = [
            part
            for part in parts
            if not self._is_agent_recall_policy_part(
                part, AGENT_RECALL_POLICY_HEADER, AGENT_RECALL_POLICY_FOOTER
            )
        ]
        removed = len(parts) - len(kept)
        if removed:
            req.extra_user_content_parts = kept
        return removed

    @staticmethod
    def _is_agent_recall_policy_part(part, header: str, footer: str) -> bool:
        text = getattr(part, "text", "")
        return (
            getattr(part, "_no_save", False)
            and isinstance(text, str)
            and header in text
            and footer in text
        )

    def _load_agent_recall_policy(self) -> str | None:
        """按 自定义覆盖 > 内置默认文件 顺序读取自主回忆规则。"""
        try:
            from ..prompts.prompt_manager import get_prompt_manager

            manager = get_prompt_manager()
            if manager is not None:
                content = manager.get_prompt("agent_recall_policy")
                if content and content.strip():
                    return content
        except Exception:
            pass
        try:
            from pathlib import Path

            builtin = (
                Path(__file__).resolve().parents[1]
                / "prompts"
                / "agent_recall_policy.txt"
            )
            if builtin.exists():
                content = builtin.read_text(encoding="utf-8")
                if content.strip():
                    return content
        except Exception:
            pass
        return None

    def _maybe_inject_agent_recall_policy(
        self, req: ProviderRequest, session_id: str
    ) -> None:
        """Beta：按需注入自主回忆规则（add-only 临时片段，先清后加可去重）。

        仅在主动回忆工具与 Beta 开关同时开启、插件就绪、事件已放行、且当前
        请求实际提供 recall_long_term_memory 工具时注入；能力说明严格以
        当前请求的 func_tool 集合为准。
        """
        from ..base.constants import (
            AGENT_RECALL_POLICY_FOOTER,
            AGENT_RECALL_POLICY_HEADER,
        )

        try:
            if not self.config_manager.get("agent_tools.enable_recall_tool", True):
                return
            if not self.config_manager.get(
                "agent_tools.enable_agentic_recall_beta", False
            ):
                return
            if self.memory_engine is None:
                return
            func_tool = getattr(req, "func_tool", None)
            get_names = getattr(func_tool, "names", None)
            names: list[str] = []
            if callable(get_names):
                try:
                    raw_names: Any = get_names()
                    names = list(raw_names)
                except Exception:
                    names = []
            if "recall_long_term_memory" not in names:
                return
            policy = self._load_agent_recall_policy()
            if not policy:
                return
            available = [
                "- recall_long_term_memory: search long-term memory by topic "
                "keywords, or browse the current speaker's past experiences with "
                'target="current_speaker" (query may be empty) when the question '
                "has no usable keywords; refine follow-up searches with "
                "exclude_ids / start_time / end_time / search_offset."
            ]
            if "read_memory_evidence" in names:
                available.append(
                    "- read_memory_evidence: deep-read one memory by its integer "
                    "memory_id for exact facts or retained original messages "
                    "(permission and lifecycle re-checked); pass the returned "
                    "next_cursor unchanged as cursor to continue long evidence. "
                    "For original-message pages, keep include_source=true."
                )
            policy_text = policy.replace("{available_tools}", "\n".join(available))
            wrapped = (
                f"{AGENT_RECALL_POLICY_HEADER}\n"
                f"{policy_text.strip()}\n"
                f"{AGENT_RECALL_POLICY_FOOTER}"
            )
            req.extra_user_content_parts.append(TextPart(text=wrapped).mark_as_temp())
            logger.info(f"[{session_id}] 已注入自主回忆规则（Beta）")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"[{session_id}] 注入自主回忆规则失败: {e}")

    async def _should_skip_duplicate_user_turn(
        self, event: AstrMessageEvent, session_id: str, message_to_store: str
    ) -> bool:
        """避免 AstrBot 4.30 Steering 重试同一轮请求时重复写入相同的用户消息。"""
        if getattr(event, "_lm_stored_user_content", None) == message_to_store:
            logger.debug(
                f"[{session_id}] 检测到同一事件重复召回（Steering/重试），跳过重复入库"
            )
            return True

        checkpoint_id, _ = get_event_turn_checkpoint(event)
        if not checkpoint_id:
            return False
        try:
            last_message = await self.conversation_manager.get_last_message(session_id)
        except Exception:
            return False
        if last_message is None or last_message.role != "user":
            return False
        last_metadata = last_message.metadata or {}
        last_checkpoint = last_metadata.get("llm_checkpoint_id") or last_metadata.get(
            "turn_id"
        )
        if (
            last_checkpoint == checkpoint_id
            and (last_message.content or "").strip() == message_to_store.strip()
        ):
            logger.debug(
                f"[{session_id}] 检测到同轮次重复用户消息（turn={checkpoint_id}），跳过重复入库"
            )
            return True
        return False

    async def _extract_active_turn_ids(
        self, event: AstrMessageEvent, current_turn_id: str, last_turn_id: str | None
    ) -> list[str] | None:
        """Read the active WebChat branch through the current turn.

        A normal append only needs the previous and current turns. Expand the
        history window before deciding that an older turn was rolled back.
        """
        history = getattr(self.context, "message_history_manager", None)
        if history is None:
            return None
        # The event session is qualified with the user, history uses the raw chat ID.
        session_key = event.get_extra("view_session_id") or event.get_session_id()
        bucket = event.get_extra("view_history_platform_id")
        if bucket:
            buckets = [bucket]
        else:
            platform = event.get_platform_id() or "webchat"
            buckets = [platform]
            if platform != "webchat_thread" and event.get_platform_name() == "webchat":
                buckets.append("webchat_thread")

        for bucket in buckets:
            for size in (4, 200):
                try:
                    rows = await history.get(
                        bucket, session_key, page=1, page_size=size
                    )
                except Exception as exc:
                    logger.debug("WebChat history unavailable for %s: %s", bucket, exc)
                    break
                turns = {}
                for row in rows:
                    turn_id = row.turn_id
                    if turn_id:
                        turns[turn_id] = None
                    if turn_id == current_turn_id:
                        break
                complete = len(rows) < size or size == 200
                if current_turn_id in turns and (complete or last_turn_id in turns):
                    return list(turns)
                if complete:
                    break
        return None

    async def _reconcile_with_llm_context(
        self, event: AstrMessageEvent, session_id: str, req: ProviderRequest
    ) -> None:
        """以 LLM 请求上下文或 4.30 活跃历史为锚点，对账插件会话库的尾部轮次。

        WebUI 的「编辑上一条消息并重新请求」「换模型重试上一条对话」只作用于
        AstrBot 侧会话历史，插件无感知；
        - AstrBot <4.30：事件携带 ``llm_checkpoint_id``，从 ``req.contexts`` 提取
          ``_checkpoint`` 段；
        - AstrBot 4.30+：事件携带 ``turn_id``，从 ``message_history_manager`` 活跃
          历史提取截至当前轮次的 ``turn_id`` 序列。
        任何异常都不影响召回主流程。
        """
        checkpoint_id, checkpoint_source = get_event_turn_checkpoint(event)
        if not checkpoint_id:
            return
        if getattr(event, "_lm_reconciled_turn_id", None) == checkpoint_id:
            return

        ctx_checkpoints: list[str] | None = None
        if checkpoint_source == "turn_id":
            last = await self.conversation_manager.get_last_message(session_id)
            if last is None:
                return
            last_turn_id = last.metadata.get("llm_checkpoint_id")
            ctx_checkpoints = await self._extract_active_turn_ids(
                event, checkpoint_id, last_turn_id
            )
            if ctx_checkpoints is None:
                return
            if last_turn_id in ctx_checkpoints:
                setattr(event, "_lm_reconciled_turn_id", checkpoint_id)
                return
        else:
            contexts = getattr(req, "contexts", None)
            if not isinstance(contexts, list):
                return
            ctx_checkpoints = []
            for message in contexts:
                if not isinstance(message, dict):
                    continue
                if message.get("role") != "_checkpoint":
                    continue
                content = message.get("content")
                cp_id = content.get("id") if isinstance(content, dict) else None
                if isinstance(cp_id, str) and cp_id:
                    ctx_checkpoints.append(cp_id)

        try:
            deleted = await self.conversation_manager.reconcile_session_tail(
                session_id, ctx_checkpoints
            )
        except Exception as exc:
            logger.warning(f"[{session_id}] 对话历史对账调用失败（已跳过）: {exc}")
            return
        try:
            setattr(event, "_lm_reconciled_turn_id", checkpoint_id)
        except Exception:
            pass
        if deleted > 0:
            # 已确认发生回滚：取消进行中的总结任务，避免它继续用旧范围调用 LLM
            # 并写入过期内容（修订号校验是最终防线，取消负责尽早止损）
            cancel_session_storage_task(self._storage_session_tasks, session_id)

    def _remove_injected_memories_from_context(
        self, req: ProviderRequest, session_id: str
    ) -> int:
        """从请求上下文中移除临时注入的记忆片段"""

        from ..base.constants import MEMORY_INJECTION_FOOTER, MEMORY_INJECTION_HEADER

        removed = 0

        # 清理 system_prompt（兼容旧版本注入残留）
        if hasattr(req, "system_prompt") and req.system_prompt:
            if isinstance(req.system_prompt, str):
                original_prompt = req.system_prompt
                if (
                    MEMORY_INJECTION_HEADER in original_prompt
                    and MEMORY_INJECTION_FOOTER in original_prompt
                ):
                    # 使用正则清理记忆片段
                    pattern = re.compile(
                        re.escape(MEMORY_INJECTION_HEADER)
                        + r".*?"
                        + re.escape(MEMORY_INJECTION_FOOTER),
                        re.DOTALL,
                    )
                    cleaned_prompt = pattern.sub("", original_prompt)
                    cleaned_prompt = re.sub(r"\n{3,}", "\n\n", cleaned_prompt).strip()
                    req.system_prompt = cleaned_prompt
                    if cleaned_prompt != original_prompt:
                        removed += 1

        # 清理 extra_user_content_parts（通过 mark_as_temp/_no_save 标记）
        parts_before = len(getattr(req, "extra_user_content_parts", []))
        if parts_before > 0:
            req.extra_user_content_parts = [
                part
                for part in req.extra_user_content_parts
                if not self._is_livingmemory_temp_part(part)
            ]
            parts_after = len(req.extra_user_content_parts)
            removed += parts_before - parts_after

        return removed

    def _is_livingmemory_temp_part(self, part) -> bool:
        """判断是否为 LivingMemory 本轮临时注入的 extra_user_content part"""
        from ..base.constants import MEMORY_INJECTION_FOOTER, MEMORY_INJECTION_HEADER

        text = getattr(part, "text", "")
        return (
            getattr(part, "_no_save", False)
            and isinstance(text, str)
            and MEMORY_INJECTION_HEADER in text
            and MEMORY_INJECTION_FOOTER in text
        )

    def _remove_fake_tool_call_from_context(
        self, req: ProviderRequest, session_id: str
    ) -> int:
        """从请求上下文中移除伪造的工具调用记忆（legacy 兼容清理）

        老版本 fake_tool_call 注入方式会把伪造的
        assistant(tool_calls) + tool(result) 消息对持久化进 AstrBot 历史。
        该注入方式已废弃、不再产生新消息，此方法仅在请求视图里识别并
        移除以 FAKE_TOOL_CALL_ID_PREFIX 为 ID 前缀的历史残留消息对，
        不改写用户自身的任何历史消息。
        """
        from ..base.constants import FAKE_TOOL_CALL_ID_PREFIX

        if not hasattr(req, "contexts") or not req.contexts:
            return 0

        removed = 0
        indices_to_remove: set[int] = set()
        fake_call_ids: set[str] = set()

        try:
            # 单轮扫描：同时收集伪造 assistant(tool_calls) 和对应 tool(result) 消息
            for i, msg in enumerate(req.contexts):
                if not isinstance(msg, dict):
                    continue
                role = msg.get("role")
                if role == "assistant" and msg.get("tool_calls"):
                    for tc in msg["tool_calls"]:
                        tc_id = (
                            tc.get("id", "")
                            if isinstance(tc, dict)
                            else getattr(tc, "id", "")
                        )
                        if tc_id.startswith(FAKE_TOOL_CALL_ID_PREFIX):
                            fake_call_ids.add(tc_id)
                            indices_to_remove.add(i)
                elif role == "tool":
                    tc_id = msg.get("tool_call_id", "")
                    if tc_id in fake_call_ids:
                        indices_to_remove.add(i)

            # 从后往前删除，避免索引偏移
            for i in sorted(indices_to_remove, reverse=True):
                req.contexts.pop(i)
                removed += 1

        except Exception:
            pass

        return removed

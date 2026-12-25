"""
main.py - LivingMemory 插件主文件
负责插件注册、初始化和生命周期管理
"""

import asyncio
import re
import sys
from collections.abc import AsyncGenerator
from importlib import metadata as importlib_metadata
from importlib import util as importlib_util
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.api.event.filter import PermissionType, permission_type
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .core.astrbot_compat import resolve_session_locale
from .core.base.config_manager import ConfigManager
from .core.command_handler import CommandHandler
from .core.event_handler import EventHandler
from .core.i18n_backend import init as i18n_init
from .core.i18n_backend import language_scope, normalize_astrbot_locale, t
from .core.managers.backup_manager import BackupManager
from .core.memory_scope import adapter_access
from .core.page_api import PluginPageApi
from .core.passive_group_capture import (
    PassiveGroupCaptureFilter,
    get_active_plugin,
    is_plugin_enabled_for_session,
    is_session_enabled,
    set_active_plugin,
)
from .core.plugin_initializer import PluginInitializer
from .core.tools import (
    AgenticMemorySearchTool,
    MemoryForgetTool,
    MemoryMemorizeTool,
    MemoryReadTool,
    MemorySearchTool,
    UpdateUserProfileTool,
)

_MIN_ASTRBOT_VERSION = "4.24.2"
_ASTRBOT_DISTRIBUTION_NAMES = ("AstrBot", "astrbot")


def _probe_lazy_dependencies() -> None:
    """Fail fast at plugin import if lazy-loaded runtime packages are absent.

    Using ``find_spec`` avoids loading ``networkx`` into ``sys.modules`` during
    startup while still letting AstrBot's plugin loader detect missing packages
    and run automatic dependency recovery.
    """
    if "networkx" not in sys.modules and importlib_util.find_spec("networkx") is None:
        raise ModuleNotFoundError("No module named 'networkx'", name="networkx")


_probe_lazy_dependencies()


def _parse_version(v: str) -> tuple[int, ...]:
    m = re.match(r"v?(\d+(?:\.\d+)*)", v.strip(), re.IGNORECASE)
    if not m:
        return ()
    return tuple(int(x) for x in m.group(1).split("."))


def _version_lt(current: str, minimum: str) -> bool:
    current_parts = _parse_version(current)
    minimum_parts = _parse_version(minimum)
    if not current_parts or not minimum_parts:
        return False
    width = max(len(current_parts), len(minimum_parts))
    return current_parts + (0,) * (width - len(current_parts)) < minimum_parts + (
        0,
    ) * (width - len(minimum_parts))


def _detect_astrbot_version() -> str | None:
    for distribution_name in _ASTRBOT_DISTRIBUTION_NAMES:
        try:
            return importlib_metadata.version(distribution_name)
        except importlib_metadata.PackageNotFoundError:
            continue
        except Exception as exc:
            logger.debug(f"读取 AstrBot 分发版本失败 ({distribution_name}): {exc}")

    from .core.astrbot_compat import get_astrbot_module_version

    return get_astrbot_module_version()


_CURRENT_ASTRBOT_VERSION = _detect_astrbot_version()

if _CURRENT_ASTRBOT_VERSION is None:
    logger.debug("未能检测到 AstrBot 版本，跳过 LivingMemory 版本兼容提示")
elif _version_lt(_CURRENT_ASTRBOT_VERSION, _MIN_ASTRBOT_VERSION):
    logger.warning(
        f"AstrBot 版本 {_CURRENT_ASTRBOT_VERSION} 低于推荐版本 {_MIN_ASTRBOT_VERSION}。"
        f"插件视图 / WebUI 功能可能不可用。建议升级 AstrBot 以获得完整体验。"
    )


# 插件元数据由 metadata.yaml 提供。AstrBot 3.5.19+ 会自动识别继承 Star 的插件类，
# 已废弃的 @register 装饰器不再使用，避免宿主未来移除它时插件无法加载。
class LivingMemoryPlugin(Star):
    """LivingMemory 插件主类"""

    def __init__(self, context: Context, config: dict[str, Any]):
        super().__init__(context)
        self.context = context

        # 获取插件数据目录
        data_dir = str(StarTools.get_data_dir("astrbot_plugin_livingmemory"))

        # 版本变更时自动备份数据（延迟到异步初始化阶段执行，避免 __init__ 中同步 I/O 阻塞）
        self._backup_manager = BackupManager(data_dir)

        # 初始化配置管理器
        self.config_manager = ConfigManager(config)

        # 初始化后端 i18n
        i18n_init(config.get("bot_language", "zh"))

        # 初始化插件初始化器
        self.initializer = PluginInitializer(context, self.config_manager, data_dir)

        # 事件处理器和命令处理器（初始化后创建）
        self.event_handler: EventHandler | None = None
        self.command_handler: CommandHandler | None = None
        self._delivery_recorder = None

        # 后台任务跟踪集合
        self._background_tasks: set[asyncio.Task] = set()
        self._component_init_lock = asyncio.Lock()
        self._llm_tools_registered = False
        self._init_started = False
        self._terminating = False
        self._external_api_server = None
        self._plugin_recall = None

        self.page_api = PluginPageApi(self)

    async def initialize(self) -> None:
        """AstrBot 插件异步激活钩子：注册路由、激活引用并拉起非阻塞初始化。"""
        if self._terminating or self._init_started:
            return
        self._init_started = True
        registry = getattr(self.context, "service", None)
        if registry is not None:
            from .core.plugin_recall import PluginRecall
            from .service_protocol import MemoryRecallService

            self._plugin_recall = PluginRecall(self)
            registry.provide((MemoryRecallService, self._plugin_recall))
        self.page_api.register_routes()
        set_active_plugin(self)

        # 仍通过后台任务异步初始化，避免阻塞宿主串行加载其他插件，
        # 也避免在 provider_manager.initialize() 完成前产生时序依赖。
        self._create_tracked_task(self._initialize_plugin())

    def _create_tracked_task(self, coro) -> asyncio.Task:
        """创建并跟踪后台任务"""
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._on_background_task_done)
        return task

    def _on_background_task_done(self, task: asyncio.Task) -> None:
        """取回后台任务异常并记录，避免静默失败。"""
        self._background_tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(f"Background task failed: {exc}", exc_info=exc)

    async def _initialize_plugin(self):
        """初始化插件"""
        try:
            # 版本变更时自动备份数据（在任何数据库操作之前，通过线程池避免阻塞事件循环）
            # 备份失败时 BackupManager 会事务中止并保留旧备份与 .plugin_version 以便下次重试，
            # 此处记录错误后继续插件初始化，避免备份故障直接阻断启动。
            try:
                await self._backup_manager.backup_if_needed_async()
            except Exception as e:
                logger.error(
                    f"[BackupManager] 版本备份失败，已保留旧备份与版本标记并继续初始化: {e}"
                )

            # 启动时清理历史备份（版本/适配器/作用域迁移/每日备份）；失败不阻断初始化
            try:
                await self._backup_manager.prune_async(
                    keep_days=self.config_manager.get("backup_settings.keep_days", 7)
                )
            except Exception as e:
                logger.warning(f"[BackupManager] 备份清理失败: {e}")

            # 执行初始化
            success = await self.initializer.initialize()

            if success:
                await self._ensure_runtime_components()

        except Exception as e:
            logger.error(f"插件初始化失败: {e}", exc_info=True)

    async def _ensure_runtime_components(self) -> bool:
        """确保运行期组件（事件/命令处理器、WebUI）已就绪"""
        if self._terminating:
            return False
        if not self.initializer.is_initialized:
            return False

        async with self._component_init_lock:
            if self._terminating:
                return False
            # 检查必要组件是否初始化成功
            if not all(
                [
                    self.initializer.memory_engine,
                    self.initializer.memory_processor,
                    self.initializer.conversation_manager,
                ]
            ):
                logger.error("插件初始化不完整：部分核心组件未能初始化")
                return False

            # 创建事件处理器（幂等）
            if not self.event_handler:
                self.event_handler = EventHandler(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,  # type: ignore[arg-type]
                    memory_processor=self.initializer.memory_processor,  # type: ignore[arg-type]
                    conversation_manager=self.initializer.conversation_manager,  # type: ignore[arg-type]
                    consolidation_manager=self.initializer.consolidation_manager,
                )
                await self.event_handler.sync_idle_summary()

            # 创建命令处理器（幂等）
            if not self.command_handler:
                self.command_handler = CommandHandler(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                    conversation_manager=self.initializer.conversation_manager,
                    index_validator=self.initializer.index_validator,
                    memory_processor=self.initializer.memory_processor,
                    initialization_status_callback=self._get_initialization_status_message,
                )

            self._register_agent_tools_if_needed()
            self._install_delivery_recorder()
            await self._ensure_external_api_server()

        return True

    def _install_delivery_recorder(self) -> None:
        """Capture messages delivered through Context.send_message."""
        if self._delivery_recorder is not None or self.event_handler is None:
            return
        conversation_manager = self.initializer.conversation_manager
        if conversation_manager is None:
            return
        from .core.proactive_delivery import ProactiveDeliveryRecorder

        self._delivery_recorder = ProactiveDeliveryRecorder(
            self.context,
            self.config_manager,
            conversation_manager,
            message_limit=self.event_handler._message_utils.enforce_message_limit,
        )
        self._delivery_recorder.install()

    async def _ensure_external_api_server(self) -> None:
        """Start the standalone external API listener once when it is enabled."""
        if self._external_api_server is not None:
            return
        if not self.config_manager.get("external_api.enabled", False):
            return
        engine = self.initializer.memory_engine if self.initializer else None
        if engine is None:
            return
        from .core.external_api import ExternalApiService
        from .core.external_api_server import ExternalApiServer

        data_dir = getattr(self.initializer, "data_dir", None) or "."
        service = ExternalApiService(self.config_manager, engine, data_dir)
        try:
            await service.ensure_initialized()
        except Exception as exc:
            logger.error("[ExternalAPI] 初始化失败: %s", exc, exc_info=True)
            return
        server = ExternalApiServer(
            service,
            host=str(self.config_manager.get("external_api.listen_host", "127.0.0.1")),
            port=int(self.config_manager.get("external_api.listen_port", 7801)),
        )
        if server.start():
            self._external_api_server = server

    async def _stop_external_api_server(self) -> None:
        """Stop the external API listener if it is running."""
        server = self._external_api_server
        self._external_api_server = None
        if server is not None:
            server.stop()

    def _register_agent_tools_if_needed(self) -> None:
        """在核心组件就绪后注册 Agent 工具（回忆/写入）。

        Beta 自主多轮回忆开启时，用增强版搜索工具替代基线工具（同名
        recall_long_term_memory，注册时二选一），并额外注册深读工具；
        Beta 关闭时保持 f054c82 基线的工具集合与行为不变。开关经宿主
        重载插件后生效。
        """
        if self._llm_tools_registered:
            return
        if not self.initializer.memory_engine or not self.initializer.memory_processor:
            return

        recall_enabled = bool(
            self.config_manager.get("agent_tools.enable_recall_tool", True)
        )
        beta_enabled = recall_enabled and bool(
            self.config_manager.get("agent_tools.enable_agentic_recall_beta", False)
        )

        tools = []
        if recall_enabled:
            search_tool_cls = (
                AgenticMemorySearchTool if beta_enabled else MemorySearchTool
            )
            tools.append(
                search_tool_cls(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                )
            )
        if beta_enabled:
            tools.append(
                MemoryReadTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                )
            )
        if self.config_manager.get("agent_tools.enable_memorize_tool", False):
            tools.append(
                MemoryMemorizeTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                    memory_processor=self.initializer.memory_processor,
                )
            )
        if self.config_manager.get("agent_tools.enable_forget_tool", False):
            tools.append(
                MemoryForgetTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                )
            )
        if self.config_manager.get("agent_tools.enable_profile_tool", False):
            tools.append(
                UpdateUserProfileTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                )
            )

        if tools:
            self.context.add_llm_tools(*tools)
        # 标记注册流程完成，后续不再重复检查。
        # 若用户中途修改 agent_tools 开关，需要重载插件才能生效。
        self._llm_tools_registered = True

    def _schedule_passive_group_capture(self, event: AstrMessageEvent) -> None:
        """Schedule full group capture from a filter without waking the message."""
        if self._terminating or not self.initializer.is_initialized:
            return
        self._create_tracked_task(self._run_passive_group_capture(event))

    async def _run_passive_group_capture(self, event: AstrMessageEvent) -> None:
        try:
            try:
                group_id = str(event.get_group_id()).strip()
            except Exception:
                group_id = ""
            if not await is_session_enabled(
                event.unified_msg_origin,
                context=self.context,
                group_id=group_id,
            ):
                logger.debug(
                    f"[{event.unified_msg_origin}] 当前会话已关闭，跳过被动群聊消息捕获"
                )
                return
            if not await is_plugin_enabled_for_session(
                event.unified_msg_origin,
                context=self.context,
            ):
                logger.debug(
                    f"[{event.unified_msg_origin}] LivingMemory 已在当前会话禁用，"
                    "跳过被动群聊消息捕获"
                )
                return
            if not await self._ensure_runtime_components():
                logger.debug("插件组件未就绪，跳过被动群聊消息捕获")
                return
            if not self.event_handler:
                return
            await self.event_handler.handle_all_group_messages(event)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"被动群聊消息捕获失败: {e}", exc_info=True)

    async def _ensure_plugin_ready(self, *, wait: bool = True) -> tuple[bool, str]:
        """确保插件已完成初始化并且运行期组件可用。

        Args:
            wait: True 时等待后台初始化完成（命令/WebUI 请求）；False 时只检查
                当前状态，用于 LLM 请求钩子，避免初始化期间每个请求轮询等待。
        """
        if wait:
            if not await self.initializer.ensure_initialized():
                return False, self._get_initialization_status_message()
        elif not self.initializer.is_initialized:
            return False, self._get_initialization_status_message()

        if not await self._ensure_runtime_components():
            return (
                False,
                t("command.core_not_ready"),
            )

        return True, ""

    def _get_initialization_status_message(self) -> str:
        """获取初始化状态的用户友好消息"""
        if self.initializer.is_initialized:
            return t("init.ready")
        elif self.initializer.is_failed:
            return t(
                "init.failed",
                error=self.initializer.error_message or t("common.unknown_error"),
            )
        else:
            return t(
                "init.in_progress",
                attempts=self.initializer._provider_check_attempts,
            )

    @staticmethod
    def _command_handler_not_ready_message() -> str:
        """命令处理器未就绪时的提示"""
        return t("command.not_ready")

    async def _run_command(
        self,
        event: AstrMessageEvent,
        handler_name: str,
        *args,
        write: bool = False,
        **kwargs,
    ) -> AsyncGenerator[MessageEventResult, None]:
        """统一命令入口：就绪检查 + 委托 command_handler。

        命令函数自身的参数签名保持不变（AstrBot 依赖签名解析命令参数），
        这里只收敛重复的门禁与迭代样板。

        Args:
            event: 命令事件。
            handler_name: CommandHandler 上的处理方法名。
            *args: 传给处理方法的额外位置参数。
            write: 命令是否会写入记忆，决定适配器访问作用域的写权限。
            **kwargs: 传给处理方法的额外关键字参数。

        Yields:
            处理方法产生的消息结果；未就绪时产生提示消息。
        """
        scoped_lang: str | None = None
        if self.config_manager.get("bot_language", "zh") == "auto":
            host_locale = await resolve_session_locale(
                self.context, getattr(event, "unified_msg_origin", None)
            )
            if host_locale:
                scoped_lang = normalize_astrbot_locale(host_locale)

        with language_scope(scoped_lang):
            ready, message = await self._ensure_plugin_ready()
            if not ready:
                yield event.plain_result(message)
                return
            if not self.command_handler:
                yield event.plain_result(self._command_handler_not_ready_message())
                return
            handler = getattr(self.command_handler, handler_name)
            messages = handler(event, *args, **kwargs)
            try:
                while True:
                    with adapter_access(self.config_manager, event, write=write):
                        try:
                            item = await anext(messages)
                        except StopAsyncIteration:
                            return
                    yield item
            finally:
                with adapter_access(self.config_manager, event, write=write):
                    await messages.aclose()

    # ==================== 事件钩子 ====================

    @filter.custom_filter(PassiveGroupCaptureFilter, False)
    async def handle_all_group_messages(self, event: AstrMessageEvent):
        """[Passive Filter Hook] Capture group messages without waking AstrBot."""
        # PassiveGroupCaptureFilter schedules the capture task and always returns
        # False, so AstrBot will not invoke this handler or mark the event as wake.
        return

    @filter.on_llm_request()
    async def handle_memory_recall(self, event: AstrMessageEvent, req: ProviderRequest):
        """[Event Hook] Query and inject long-term memory before LLM request"""
        ready, _ = await self._ensure_plugin_ready(wait=False)
        if not ready:
            logger.debug("插件未完成初始化，跳过记忆召回")
            return

        if not self.event_handler:
            return

        locale = None
        if self.config_manager.get("bot_language") == "auto":
            locale = await resolve_session_locale(
                self.context, event.unified_msg_origin
            )
        with language_scope(locale):
            await self.event_handler.handle_memory_recall(event, req)

    @filter.on_llm_response()
    async def handle_memory_reflection(
        self, event: AstrMessageEvent, resp: LLMResponse
    ):
        """[Event Hook] Check if reflection and memory storage is needed after LLM response"""
        ready, _ = await self._ensure_plugin_ready(wait=False)
        if not ready:
            logger.debug("插件未完成初始化，跳过记忆反思")
            return

        if not self.event_handler:
            return

        await self.event_handler.handle_memory_reflection(event, resp)

    @filter.after_message_sent()
    async def handle_session_reset(self, event: AstrMessageEvent, *_args):
        """[Event Hook] After message sent, check if plugin session context needs clearing (/reset or /new)"""
        if not (
            event.get_extra("_clean_group_context_session", False)
            or event.get_extra("_clean_ltm_session", False)
        ):
            return

        ready, _ = await self._ensure_plugin_ready(wait=False)
        if not ready:
            return

        if not self.event_handler:
            return

        await self.event_handler.handle_session_reset(event)

    # ==================== 命令处理 ====================

    @filter.command_group("lmem")
    def lmem(self):
        """Long-term memory management command group /lmem"""
        pass

    @permission_type(PermissionType.ADMIN)
    @lmem.command("status", priority=10)
    async def status(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show memory system status"""
        async for message in self._run_command(event, "handle_status"):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("diag")
    async def diag(
        self, event: AstrMessageEvent, mode: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show data diagnostics; `compact` runs VACUUM"""
        async for message in self._run_command(event, "handle_diag", mode):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("trace")
    async def trace(
        self, event: AstrMessageEvent, arg: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Inspect recall traces: `trace [n]` or `trace <id>`"""
        async for message in self._run_command(event, "handle_trace", arg):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("search", priority=10)
    async def search(
        self, event: AstrMessageEvent, query: str, k: int = 5
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Search memories"""
        async for message in self._run_command(event, "handle_search", query, k):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("forget")
    async def forget(
        self, event: AstrMessageEvent, doc_id: int
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Delete specified memory"""
        async for message in self._run_command(event, "handle_forget", doc_id):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("rebuild-index")
    async def rebuild_index(
        self, event: AstrMessageEvent, mode: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Manually rebuild index"""
        async for message in self._run_command(event, "handle_rebuild_index", mode):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("rebuild-graph")
    async def rebuild_graph(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Manually rebuild graph memory index"""
        async for message in self._run_command(event, "handle_rebuild_graph"):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("migrate-scope")
    async def migrate_scope(
        self,
        event: AstrMessageEvent,
        target: str = "",
        action: str = "",
        source: str = "",
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Migrate existing memories to the given memory scope"""
        async for message in self._run_command(
            event, "handle_migrate_scope", target, action, source
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("apikey")
    async def apikey(
        self,
        event: AstrMessageEvent,
        action: str = "list",
        name: str = "",
        mode: str = "read",
        personas: str = "",
        scopes: str = "",
        rate: int = 0,
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Manage external memory API keys (create/list/revoke)"""
        async for message in self._run_command(
            event,
            "handle_apikey",
            action,
            name,
            mode,
            personas,
            scopes,
            rate,
            write=True,
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("webui")
    async def webui(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show WebUI access information"""
        async for message in self._run_command(event, "handle_webui"):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("summarize")
    async def summarize(
        self, event: AstrMessageEvent, message_count: int | None = None
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Immediately trigger memory summarization for current session"""
        async for message in self._run_command(
            event,
            "handle_summarize",
            message_count,
            write=True,
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("reset")
    async def reset(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Reset long-term memory context for current session"""
        async for message in self._run_command(event, "handle_reset"):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("cleanup")
    async def cleanup(
        self, event: AstrMessageEvent, mode: str = "preview"
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Clean up memory injection fragments from historical messages

        Args:
            mode: Execution mode, "preview" (default) for rehearsal, "exec" for actual cleanup
        """
        # 判断是否为执行模式
        dry_run = mode.lower() != "exec"

        async for message in self._run_command(
            event, "handle_cleanup", dry_run=dry_run
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @lmem.command("help")
    async def help(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show help information"""
        async for message in self._run_command(event, "handle_help"):
            yield message

    # ==================== 生命周期管理 ====================

    async def terminate(self):
        """Cleanup logic when plugin stops"""
        logger.info("LivingMemory 插件正在停止...")
        self._terminating = True
        if get_active_plugin() is self:
            set_active_plugin(None)

        if self._plugin_recall is not None:
            await self._plugin_recall.shutdown()

        # 取消所有后台任务
        if self._background_tasks:
            logger.info(f"正在取消 {len(self._background_tasks)} 个后台任务...")
            for task in self._background_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()

        # 关闭外部记忆 API 监听
        await self._stop_external_api_server()

        # 停止初始化后台任务（如Provider重试）
        await self.initializer.stop_background_tasks()

        if self._delivery_recorder is not None:
            self._delivery_recorder.uninstall()
            self._delivery_recorder = None

        # 通知EventHandler停止（如果有正在运行的存储任务）
        if self.event_handler:
            await self.event_handler.shutdown()

        await self.initializer.close_storage()
        logger.info("LivingMemory 插件已成功停止。")

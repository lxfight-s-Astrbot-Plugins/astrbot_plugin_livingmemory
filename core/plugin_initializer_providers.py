"""Provider 等待、重试与解析逻辑（从 ``PluginInitializer`` 拆出）。"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from .astrbot_compat import EmbeddingProvider, Provider, get_using_provider

if TYPE_CHECKING:
    from astrbot.api.star import Context

    from .base.config_manager import ConfigManager


class InitializerProvidersMixin:
    """负责启动期 Provider 就绪等待、后台重试与按 ID 解析。"""

    if TYPE_CHECKING:
        context: Context
        config_manager: ConfigManager
        embedding_provider: EmbeddingProvider | None
        llm_provider: Provider | None
        _initialization_complete: bool
        _initialization_failed: bool
        _initialization_error: str | None
        _initialization_lock: asyncio.Lock
        _providers_ready: bool
        _provider_check_attempts: int
        _max_provider_attempts: int
        _retry_task: asyncio.Task[Any] | None

        async def _complete_initialization(self) -> None: ...

        async def close_storage(self) -> None: ...

    def _start_retry_task_if_needed(self) -> None:
        """启动后台重试任务（避免重复启动）"""
        if self._retry_task and not self._retry_task.done():
            return

        self._retry_task = asyncio.create_task(self._retry_initialization())
        self._retry_task.add_done_callback(self._on_retry_task_done)

    def _on_retry_task_done(self, task: asyncio.Task) -> None:
        """重试任务完成回调，回收状态并记录异常"""
        self._retry_task = None
        if task.cancelled():
            return
        try:
            exc = task.exception()
            if exc:
                logger.error(f"Provider 重试任务异常退出: {exc}")
        except Exception:
            # 防御性处理：读取 task.exception() 时不应阻断主流程
            pass

    async def _wait_for_providers_non_blocking(self, max_wait: float = 5.0) -> bool:
        """非阻塞地检查 Provider 是否可用"""
        deadline = time.monotonic() + max_wait
        check_interval = 1.0

        while True:
            # 宿主可能在最后一次休眠期间注册 Provider，醒来后先检查再判断超时。
            await self._initialize_providers(silent=True)

            if self.embedding_provider and self.llm_provider:
                logger.info(
                    "Provider check passed: embedding and llm providers are ready."
                )
                self._providers_ready = True
                return True

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(check_interval, remaining))
            self._provider_check_attempts += 1

        logger.debug(
            f"Provider 在 {max_wait}秒内未就绪（已尝试 {self._provider_check_attempts} 次）"
            f"：embedding={'ready' if self.embedding_provider else 'not ready'}, "
            f"llm={'ready' if self.llm_provider else 'not ready'}"
        )
        return False

    async def _retry_initialization(self):
        """后台重试初始化任务（指数退避策略）"""
        base_interval = 2.0
        max_interval = 30.0
        current_interval = base_interval
        log_interval = 5

        while (
            not self._initialization_complete
            and not self._initialization_failed
            and self._provider_check_attempts < self._max_provider_attempts
        ):
            await asyncio.sleep(current_interval)

            await self._initialize_providers(silent=True)
            self._provider_check_attempts += 1

            if self._provider_check_attempts % log_interval == 0:
                missing = []
                if not self.embedding_provider:
                    missing.append("Embedding Provider")
                if not self.llm_provider:
                    missing.append("LLM Provider")
                logger.info(
                    f"等待 Provider 就绪（未就绪: {', '.join(missing)}）..."
                    f"（已尝试 {self._provider_check_attempts}/{self._max_provider_attempts} 次，"
                    f"下次重试间隔 {current_interval:.1f}s）"
                )

            if self.embedding_provider and self.llm_provider:
                logger.info(
                    f"Provider 在第 {self._provider_check_attempts} 次尝试后就绪，继续初始化。"
                )
                self._providers_ready = True

                try:
                    async with self._initialization_lock:
                        if not self._initialization_complete:
                            await self._complete_initialization()
                except Exception as e:
                    logger.error(f"重试初始化失败: {e}", exc_info=True)
                    self._initialization_error = str(e)
                    # 清理半初始化资源后继续重试，避免瞬态错误永久禁用插件。
                    await self.close_storage()
                else:
                    break

            # 指数退避，最大30秒
            current_interval = min(current_interval * 1.5, max_interval)

        if not self._initialization_complete:
            missing = []
            if not self.embedding_provider:
                missing.append(
                    "Embedding Provider（请先在 AstrBot 后台「LLM 配置」中创建并启用 "
                    "Embedding Provider，再在插件配置 provider_settings.embedding_provider_id 中填写其 ID）"
                )
            if not self.llm_provider:
                missing.append("LLM Provider（请配置语言模型）")
            if missing:
                logger.error(
                    f"以下 Provider 在 {self._provider_check_attempts} 次尝试后仍未就绪，初始化失败: "
                    f"{', '.join(missing)}"
                )
                self._initialization_error = (
                    "Provider 初始化超时。"
                    f"未就绪 Provider: {', '.join(missing)}。"
                    "请检查 provider_settings 配置和 AstrBot 默认 Provider。"
                )
            else:
                logger.error(f"初始化在 {self._provider_check_attempts} 次尝试后仍失败")
            self._initialization_failed = True

    async def _initialize_providers(self, silent: bool = False):
        """初始化 Embedding 和 LLM provider"""
        # 初始化 Embedding Provider
        emb_id = self.config_manager.get("provider_settings.embedding_provider_id")
        if emb_id:
            provider = self._get_provider_by_id(emb_id, silent=silent)
            if provider and isinstance(provider, EmbeddingProvider):
                self.embedding_provider = provider
                if not silent:
                    logger.info(f"成功从配置加载 Embedding Provider: {emb_id}")
            elif provider and not silent:
                logger.warning(f"Provider {emb_id} 不是 EmbeddingProvider 类型")

        if not self.embedding_provider:
            embedding_providers = self.context.get_all_embedding_providers()
            if embedding_providers:
                provider = embedding_providers[0]
                self.embedding_provider = provider
                if not silent:
                    provider_id = getattr(
                        provider.provider_config,
                        "id",
                        provider.provider_config.get("id", "unknown"),
                    )
                    logger.warning(
                        "未显式配置 provider_settings.embedding_provider_id，"
                        f"已回退到 AstrBot 第一个 Embedding Provider: {provider_id}。"
                        "若有多个 Provider 或非预期模型，请在插件配置中填写正确 ID，"
                        "否则可能出现维度不匹配、向量索引或图索引写入失败。"
                    )
            else:
                self.embedding_provider = None
                if not silent:
                    logger.debug("没有可用的 Embedding Provider")

        # 初始化 LLM Provider
        self.llm_provider = None
        llm_id = self.config_manager.get("provider_settings.llm_provider_id")
        if llm_id:
            provider = self._get_provider_by_id(llm_id, silent=silent)
            if provider and isinstance(provider, Provider):
                self.llm_provider = provider
                if not silent:
                    logger.info(f"成功从配置加载 LLM Provider: {llm_id}")
            elif provider and not silent:
                logger.warning(
                    f"Provider {llm_id} 不是聊天 Provider 类型，已忽略该配置。"
                )

        if not self.llm_provider:
            try:
                if silent and not self.context.get_all_providers():
                    self.llm_provider = None
                    return
                default_provider = await get_using_provider(self.context)
                if default_provider and not isinstance(default_provider, Provider):
                    if not silent:
                        logger.warning(
                            "AstrBot 默认 Provider 类型不正确，期望聊天 Provider。"
                        )
                    self.llm_provider = None
                else:
                    self.llm_provider = default_provider
                if not silent and self.llm_provider:
                    logger.info("使用 AstrBot 当前默认的 LLM Provider。")
            except Exception as e:
                if not silent:
                    logger.debug(f"获取默认 LLM Provider 失败: {e}")
                self.llm_provider = None

        # 主 Provider 与宿主默认均不可用时，初始化阶段先采用第一个可解析的
        # 备用 Provider，避免配置了回退仍无法启动；运行期仍按完整回退链调用。
        if not self.llm_provider:
            fallback_ids = (
                self.config_manager.get(
                    "provider_settings.llm_fallback_provider_ids", []
                )
                or []
            )
            for fallback_id in fallback_ids:
                if not isinstance(fallback_id, str) or not fallback_id.strip():
                    continue
                provider = self._get_provider_by_id(fallback_id.strip(), silent=silent)
                if provider and isinstance(provider, Provider):
                    self.llm_provider = provider
                    if not silent:
                        logger.warning(
                            "主 LLM Provider 不可用，初始化阶段暂用备用 Provider: "
                            f"{fallback_id.strip()}"
                        )
                    break

    def _get_provider_by_id(self, provider_id: str, *, silent: bool):
        """静默检查阶段绕过会打印 warning 的 AstrBot 查询接口。"""
        if not provider_id:
            return None
        if not silent:
            return self.context.get_provider_by_id(provider_id)
        provider_manager = getattr(self.context, "provider_manager", None)
        inst_map = getattr(provider_manager, "inst_map", None)
        if isinstance(inst_map, dict):
            return inst_map.get(provider_id)
        return None

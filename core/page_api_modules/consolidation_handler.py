"""记忆整合相关的 Page API 处理器。"""

from typing import TYPE_CHECKING, Any

from quart import request

from astrbot.api import logger

if TYPE_CHECKING:
    from .utils import PageApiUtils


class ConsolidationHandler:
    """记忆整合状态查询与手动触发。"""

    def __init__(self, utils: "PageApiUtils"):
        self.utils = utils

    async def get_status(
        self, memory_engine, consolidation_manager, config_manager
    ) -> dict[str, Any]:
        """返回整合配置与已整合/已归档统计。"""
        config = (
            config_manager.get_section("memory_consolidation") if config_manager else {}
        )
        counts = {"consolidated_count": 0, "archived_count": 0}
        if memory_engine is not None:
            try:
                counts = await memory_engine.get_consolidation_stats()
            except Exception as e:
                logger.warning(f"[PageAPI] 获取整合统计失败: {e}")

        return self.utils.ok(
            {
                "config": config,
                **counts,
            }
        )

    async def merge_selected(self, consolidation_manager) -> dict[str, Any]:
        """Merge the selected records in chronological order."""
        payload = await request.get_json(silent=True)
        ids = payload.get("memory_ids") if isinstance(payload, dict) else None
        if not isinstance(ids, list) or any(type(i) is not int or i < 1 for i in ids):
            return self.utils.error("需要提供记忆 ID 列表")
        ids = list(dict.fromkeys(ids))
        if len(ids) < 2:
            return self.utils.error("请至少选择两条记忆")
        try:
            return self.utils.ok(await consolidation_manager.merge_selected(ids))
        except ValueError as exc:
            return self.utils.error(str(exc))
        except Exception:
            logger.exception("Failed to merge selected memories")
            return self.utils.error("合并失败，请查看插件日志")

    async def run(self, consolidation_manager) -> dict[str, Any]:
        """手动触发一轮记忆整合（强制，忽略冷却）。"""
        if consolidation_manager is None:
            return self.utils.error("记忆整合组件未就绪")
        try:
            result = await consolidation_manager.run_consolidation(force=True)
            return self.utils.ok(result)
        except Exception as e:
            logger.error(f"[PageAPI] 手动整合失败: {e}", exc_info=True)
            return self.utils.error(str(e))

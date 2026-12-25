# 插件间只读调用

需要在私聊中自动整理事件时，另见[实验性整理服务](./organize-service.md)。现有只读授权不含整理权限。

从 2.17.0 起，LivingMemory 在 AstrBot 4.30.4 及以上提供 `memory-recall`。适合群聊辅助和主动消息插件。使用同一实例内的[插件服务](https://docs.astrbot.app/dev/star/guides/plugin-services.html)，无需开启 HTTP。旧宿主继续使用已有记忆功能。

## 管理员授权

在「诊断 → 插件联动与 API」给每个消费插件单独创建授权。默认没有访问权限。将仅显示一次的凭证填入对应插件的私有配置。凭证持有人能在授权范围内读取记忆，名称只供识别，同一进程内的插件仍需可信。可在原页面吊销。

| 模式 | 使用场景 | 填写内容 |
| --- | --- | --- |
| 插件 · 当前消息只读 | 响应当前对话 | 名称，可选人格白名单。宿主提供会话和发言者 |
| 插件 · 指定会话只读 | 独立后台任务 | 名称、一个完整会话 UMO（如 `qq:FriendMessage:12345`）及一个实际人格 ID |

![插件授权页面](/images/plugin-grants-zh.png)

插件凭证与 HTTP Key 不能混用。后者只在开启 HTTP 时可创建。管理页请求 `POST /page/external/keys` 的 `mode` 使用 `plugin` 或 `background`。后台模式的 `allowed_scopes` 和 `allowed_personas` 各绑定一个值。两种授权均标记为 `plugin:read`。最近使用时间按分钟更新。

## 开发者接入

在当前消息处理中省略 `origin`。独立定时任务传入已授权的完整 UMO。参数均为可序列化数据，无需导入提供方插件或传递事件对象。类型存根见 [contract/memory-recall](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/tree/master/contract/memory-recall)。

```python
from astrbot.api.star import ServiceUnavailableError


async def read_memories(ctx, grant, query, *, origin=None):
    try:
        memory = await ctx.service.require(
            "lxfight/astrbot_plugin_livingmemory", "memory-recall", timeout=0
        )
        if origin is not None:
            return await memory.recent(grant=grant, origin=origin, limit=10)
        return await memory.search(query, grant=grant, limit=5)
    except ServiceUnavailableError:
        return []
```

`recent` 默认返回最近 10 条，按创建时间倒序，不调用模型。`search` 默认返回 5 条，使用关键词和向量混合检索，可能调用嵌入模型，不调用外部重排，不附加近期补位。两者的 `limit` 范围为 1 至 20，均不强化访问统计。结果只包含当前可见的文本和少量元数据。

```json
[{"id": 42, "text": "Oat latte", "score": null, "metadata": {"create_time": 1797000000, "importance": 0.7}}]
```

`id` 是整数文档编号，`create_time` 使用 Unix 秒，`score` 在近期读取时为 `null`。成功但没有命中返回 `[]`。无效参数抛 `ValueError`。授权失效、超出限额、会话或人格不匹配抛 `PermissionError`。服务未就绪或重载时抛 `ServiceUnavailableError`。示例仅在记忆属于可选功能时跳过本轮，下一轮重新获取句柄。

## 按编号复核

在展示之前引用过的记忆时，可以调用 `await memory.resolve([42, 17], grant=grant, origin=origin)`。传入 1 至 20 个互不重复的正整数文档编号，最大值为 `2**63 - 1`。当前消息处理时省略 `origin`。结果按请求顺序返回，`score` 为 `null`，不调用嵌入模型。

每次调用重新检查读取权限。不存在或当前不可见的编号一律跳过，请按返回的 `id` 匹配，不能按数组位置对应。缺项时不要展示缓存正文。编号不是版本号，引用具体片段前仍需核对当前正文。该调用可按编号读取授权范围内较早的记录，不限于最近 20 条。

## 读取边界

当前消息与后台授权不能交替使用。两者均遵守现有黑白名单、人格、作用域与来源会话限制。共享记忆池也只返回同一来源的公开有效内容。跳过私密、已归档、已替代、整合或去重合并的记录，以及已失效事实。无法确定人格时拒绝访问。后台任务没有发言者身份，用户级记忆模式下只能读取已开启的群频道公共记忆。原始对话、用户档案、写入和删除均不开放。

查询在候选排序和数量限制之前应用授权来源。插件重载时，在途读取会以 `ServiceUnavailableError` 结束，消费方可在下一次请求时重新获取句柄。

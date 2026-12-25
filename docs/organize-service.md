# 私聊事件整理服务（实验）

在具备插件服务的宿主上，管理员可单独授予可信插件整理权限。授权只绑定一个 `FriendMessage` 来源和一个人格。消费方可在后台自动提交和撤销事件关系，无需逐批确认。授权会开放该范围内符合条件的记忆正文，请只交给可信插件。生成、调度、手动触发及是否允许调用外部模型均由消费方负责。

## 接入

管理页的 `POST /page/external/keys` 接受 `mode=organize`，指定唯一名称、`allowed_scopes` 和 `allowed_personas`。凭证只显示一次，存入消费方私有配置。权限为独立的 `plugin:organize`。既有只读凭证和 HTTP 密钥不可代用。需要停止应用关系时可撤销该授权。不要在消息回调中直接调用后台接口。

```python
service = await ctx.service.require(
    "lxfight/astrbot_plugin_livingmemory", "memory-organize", timeout=0
)
opts = dict(grant=private_grant, origin=bound_umo)
page = await service.pending(**opts)
```

| 调用 | 行为 |
| --- | --- |
| `pending(cursor=None, limit=20, **opts)` | 返回 revision、batch、items 和 next。items 含 id、version 和 parts。按 next 翻页，每页 1–20 条。版本变化时从头开始。 |
| `candidates(source_id, part, limit=5, **opts)` | 按零基片段序号找已整理事件。返回版本、候选 ID 和摘句。仅按字符重合排序，不自动续接。 |
| `publish(revision, request_id, groups, **opts)` | 生成一个新的批次号。请求号需唯一且不含敏感信息。相同请求重试返回原批次号，不重新应用已撤销的批次。 |
| `undo(revision, batch, **opts)` | 使用最新 pending 的版本和批次号，撤销最近一次提交。撤销本身不可再次撤销。 |

若第 11 条有两句，第 12 条有一句，可以提交 `[[None, [[11, 0], [12, 0]]], ["standalone", [[11, 1]]]]`。将 None 改为候选事件 ID 即可续接。一个批次至多 20 份来源、256 个片段。每份被选中的原文必须完整覆盖，未关联段需显式独立保留。一个独立条目只能包含同一份来源的连续片段。未选中记录继续正常召回。

授权失效时停止处理。遇到过期版本或无效分组时重新拉取，不要盲目重放。宿主重载后需重新获取服务句柄并调用 pending 激活已保存的关系。每个来源和人格建议仅使用一个整理方。

## 对召回的影响

原生检索、排序、缓存和访问计数照常工作。仅在私聊自动注入格式化前，且同一事件及共享原文涉及的全部成员已命中、可见、正文版本一致时，才按事件整理当前命中。部分命中、过长或读取失败时保留原生格式。分组文本使用原文摘句，不套用单条来源的时间、话题和画像。受总字符预算约束，整理顺序可能影响截断。插件检索服务、搜索命令和工具仍按文档返回。

首版以小范围为目标，按近期候选窗口构建快照，超过 200 条候选时拒绝处理。仅支持已知人格的私聊。不支持依赖实时发言者的个人作用域、已整合、已去重、多来源、私密或带原子事实的记忆。关系写入独立的 SQLite 表 `organize_revisions`，不归档、删除或改写来源。当前按批保留完整关系快照，尚无历史压缩和清理任务。请先在隔离实例验证。

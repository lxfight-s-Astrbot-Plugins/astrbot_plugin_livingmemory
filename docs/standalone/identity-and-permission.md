# 身份与权限设计（Identity and Authorization）—— M0 冻结稿 v1

## 1. 模型总览

```
Agent ──(持)── Token ──(授予)── Grant ──(指向)── Space
  1           N                  N                  N：shared | private | session
```

| 概念 | 说明 | 关键字段 |
| --- | --- | --- |
| Agent | 受信任的调用方实体（OpenClaw 01/02、DSH、后续） | agent_id、name、status(active/disabled)、created_at |
| Token | Agent 的凭据 | token_id、key_hash(SHA-256)、agent_id、read/write、space 白名单、限流配置、created_at、revoked_at |
| Space | 记忆空间（scope_id 的服务端化） | space_id、name、type(shared/private/session)、owner_agent_id（private 时）、created_at |
| Grant | Agent × Space × 权限 | agent_id、space_id、can_read、can_write、granted_by、created_at |
| AuditLog | 每请求审计 | ts、agent_id、token_id、action、space、status、latency_ms（不记明文与内容） |

## 2. 兼容与迁移
- 上游 external_api_keys 表已有：key_hash、权限、人格/作用域白名单、限流、revoked_at、幂等表 → 直接演进为 tokens + grants 两张表（迁移脚本把白名单展开为显式 grants）。
- 上游 scope 语义 = 会话/人格（UMO 三段式）→ 新模型映射为 space（session 型 space 由 session_ref 派生，且仅对该 agent 可读）。

## 3. 强制点（服务端）
1. 入口（MCP/HTTP）→ AgentIdentityResolver.resolve(credential) → AgentIdentity{agent_id, grants, limits}；无凭据请求一律拒绝（本地 loopback 也不例外）。
2. 工具/路由层：请求中的 space/agent 参数只作意图；不在 grants 内 → 403（错误码沿用上游：400/401/403/404/429，见上游 docs/external-api.md）。
3. 数据层：所有读写 SQL 注入 space 过滤（复用上游 memory_scope_sql/adapter_sql 思路）；召回结果再过可见性过滤（上游 _memory_visible 思路）。
4. 写入归属：新记忆的 agent_id 一律取自身份上下文，不采用客户端自报值；provenance 字段记录来源 agent。
5. 限流：沿用每 token 双令牌桶（请求 60/min、写 20/min 默认）；管理端点另设配额。

## 4. 共享 / 隔离矩阵

| 场景 | 读 | 写 |
| --- | --- | --- |
| shared space 记忆 | 所有持有该 space grant 的 agent | 仅 can_write 的 agent |
| private space（agent 私有） | 仅 owner agent | 仅 owner agent |
| session space（会话级） | 该 agent 的该会话 | 该 agent 的该会话 |
| 跨 Agent 继承（共享层） | 由 shared grant 决定 | 反思固化写回时按策略选 space |

## 5. 审计与吊销
- 审计：每请求 JSONL（沿用上游格式，30 天保留、每 200 条修剪、不记明文/内容）。
- 吊销：token.revoked_at 置位即失效：grant 变更短 TTL 缓存内生效。
- 密钥轮换：支持同 agent 多 token 并行（无感轮换）。

## 6. 验收测试（M2 交付）
1. 无 token → 401；错 token → 401；吊销后 → 401。
2. agent A 读/写 agent B 的 private space → 403（读、写分别用例）。
3. shared space：A 写、B 读成功；B 无写 grant 时写 → 403。
4. 请求携带伪造 agent_id/space → 服务端以 token 解析为准（伪造值不生效）。
5. 限流 429 与 Retry-After；审计日志无明文与内容。
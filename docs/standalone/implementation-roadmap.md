# 实施路线图（M1–M5，草案 v1）

> 约束：保留算法；禁止大规模重写；每步有测试；每阶段交付可验证产物。

## M1 内核抽离（服务包骨架 + 存储自有化）
**交付**：livingmemory/ 包骨架 + Ports 定义 + 自有 documents 表与迁移器 + FTS 重建工具 + BM25-only 可运行内核 + 回归测试。
**并行工作流**：
- W1 存储自有化（storage → 新包；documents DDL + 迁移/校验脚本）
- W2 Ports 与引擎解耦（memory_engine* 注入 DocumentStore/VectorIndex/Provider 抽象；不改变算法）
- W3 测试环境与回归基线（venv、pytest、coverage；上游同步测试跑通）
**验收**：本机 pytest 通过率与上游基线一致（差异逐条解释）；BM25-only 模式下写入→检索闭环可用。

## M2 HTTP 权威服务 + 身份权限 + 迁移工具
**交付**：独立 HTTP 服务（复用 stdlib 监听器 + 上游业务层改造）、Identity（agents/tokens/spaces/grants）、审计与限流、老库→新库迁移工具（可用真实数据副本演练）。
**验收**：identity-and-permission.md §6 五条越权/限流用例全绿；迁移演练对拍通过。

## M3 MCP Server（协议 2026-07-28 + SDK 2.3.0）
**交付**：MCP Server（Streamable HTTP 直连服务；stdio 薄代理可选）、工具集（search_memory / save_memory / append_dialogue / run_reflection / list_memory_scope / health_check 分步实现）、端到端测试（用 MCP 官方客户端）。
**首件事**：SDK v2 集成 Spike（ADR-012 第 1 项）。
**验收**：两个不同 token 的客户端并发读写，权限过滤正确；协议协商兼容旧版本客户端。

## M4 Dialogue Ingestion + Reflection Worker + Lifecycle Manager
**交付**：append_dialogue 幂等落库、SQLite 反思队列（claim/lease/重试/恢复）、反思抽取与冲突取代写回、衰减/归档调度（持久状态）。
**验收**：崩溃注入测试（kill -9 后重启，未完成任务恢复且不重复产出记忆）；同一会话重复投喂不产生重复记忆。

## M5 多 Agent 接入 + 压测 + 部署
**交付**：OpenClaw x2 与 DSH 的接入配置与验收（跨 Agent 共享/私有隔离实测）、压力与并发写测试、Docker/systemd 部署、运维文档。
**验收**：十项验收清单（上游 10 条 + 多 Agent 版）逐条通过并留证据。

## 阶段间规则
1. 任何阶段不得跳步修改算法；参数变更必须走 ADR。
2. 每阶段结束产出一份阶段报告（含未验证事项）。
3. 子代理只做分配范围的只读审计或有界改动（见 subagent-work-allocation.md）。

---

## M0.1 修订：M1 工作契约与验收更新（2026-12-18 审查后）

### 1. 环境与依赖
- M1 开发/测试基线 = **Python 3.12 独立环境**（ADR-013）；本机 3.14 不再作为验收环境。
- M1 依赖新增：mcp==2.3.0、mcp-types==2.3.0、faiss-cpu（3.12 轮子）、httpx2、pyjwt[crypto]、opentelemetry-api、PyYAML（宿主依赖显式化）。

### 2. 验收增补（在 M1 原验收之上）
1. 召回对拍：**Recall@5 宏平均 ≥ 95%**，且 **分路统计** BM25 / Vector / Graph / Hybrid（ADR-015）。
2. **BM25-only 可运行**：未配置 Embedding Provider 时，写入→检索闭环可跑通，health 标记 vector=disabled（ADR-016）。
3. **索引代际元数据齐全**：embedding_model / dimension / version / fingerprint / generation / created_at（ADR-017）。
4. **反思成本闸门**：token 上限等数值用真实会话样本测算后写死，并有测试覆盖（ADR-018）。
5. **双时态**：写入路径同时维护 valid 与 tx 两组时间；迁移报告列出无法推断的条目数（ADR-019、database-migration §9）。

### 3. 禁止项复核（本轮审查强调）
- W1 不得移动/删除原 storage（copy-on-extract；原插件必须仍可导入）。
- W2 不得绕过 Port 直接访问 SQLite。
- 不允许不同模块拥有重复的业务存储实现（存储能力单点实现）。
- W3 先准备独立测试，再与 Worker 集成（不复用 worker 正在改的文件）。

### 4. M1 完成判据（DoD）
- 上述 5 项验收全部有证据（日志/测试/指标输出）；
- 未验证事项单列；不得把推断写成完成。
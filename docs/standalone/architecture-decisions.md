# 架构决策记录（ADR）—— M0 冻结稿 v1

> 每条 ADR：状态 / 背景 / 决定 / 后果 / 替代方案。M1 起凡与本文冲突的实现都应先改本文件。

## ADR-001 单实例 HTTP 服务为唯一权威
- **背景**：原设想曾考虑 stdio（每客户端一个进程）；多进程写同一 SQLite 与统一反思队列无法协调。
- **决定**：常驻单进程 HTTP 服务（默认 127.0.0.1，绑定可配）；stdio 仅作为薄代理转发到 HTTP。
- **后果**：写入路径单一；队列/幂等/锁语义简单；代价是需要常驻进程与端口管理。
- **替代**：多进程 WAL 直写（拒绝：反思 worker 竞争、索引一致性难保证）。

## ADR-002 MCP 协议 2026-07-28 + Python SDK v2（基线 2.3.0）
- **背景**：上游 bridge 停在 2024-11-05；2026-07-28 已移除协议级会话与 GET 流端点，服务端不得主动请求客户端（MRTR）。
- **决定**：新 MCP Server 目标 2026-07-28；SDK 锁 2.3.0；不使用任何服务端会话状态；工具设计保持无状态调用。
- **后果**：需要 SDK v2 集成 Spike（M3 第一件事）：验证 Streamable HTTP 挂载方式与 stdio 代理共存；旧客户端兼容交给 SDK 的版本协商。
- **未验证**：SDK 2.3.0 的具体 API 形态未在本机验证（M3 Spike 解决）。

## ADR-003 保留原内核算法与默认参数
- **决定**：BM25（FTS5+jieba+二字组）、RRF(k=60)、融合与终排权重、衰减 0.005、去重 0.92、整合 0.7、TTL 表、三阶段过期——原样保留；只允许通过配置改动。
- **后果**：迁移风险集中在依赖替换而非算法正确性；上游测试可作为回归基线（见 testing-baseline.md）。

## ADR-004 向量层：VectorIndex 端口 + FAISS 适配器 + BM25-only 降级
- **背景**：上游向量检索寄生宿主 FaissVecDB 与 embedding provider；requirements 无 faiss。
- **决定**：自建 FAISS 适配器（faiss-cpu）；维度与模型指纹入库（embedding_model/dimension/version）；保留索引重建能力；无 faiss/无 embedding 时服务以 BM25-only 模式启动（写入跳过向量、召回走 BM25+图谱）。
- **后果**：M1 需要索引重建工具；性能画像同上游（Flat/暴力量级，十万级需重新评估）。

## ADR-005 SQLite 单库 + WAL + 单写连接 + 版本化迁移
- **决定**：单库文件；启动探测 WAL（不支持回退 rollback journal）；busy_timeout=10000；写事务集中；新迁移器（version 表 + 顺序迁移 + 备份钩子）。禁止对原库原地做破坏性迁移（见 database-migration.md）。

## ADR-006 身份模型：token → agent → space → grant，服务端强制
- **决定**：沿用上游 external API 的 key 设计（SHA-256 只存哈希、一次性明文、限流、审计）并扩展 agent_id 与 space 白名单；所有入口统一经 AgentIdentityResolver；SQL 层强制 scope 过滤。
- **后果**：MCP 工具不再接受任意 scope_id 作为权限（仅作目标空间意图，必须落在 grant 内）。

## ADR-007 反思与生命周期任务：SQLite 持久队列（claim/lease/幂等）
- **决定**：反思任务落表（唯一键 = (session_id, window_end_message_id)）；worker 以 claim/lease 消费；失败退避重试；启动做恢复扫描。生命周期任务（衰减/归档）保留上游语义，但运行状态同样持久化。

## ADR-008 documents 自有化（脱离宿主 DocumentStorage）
- **决定**：M1 建立自有 documents 表（物理列 + metadata JSON 兼容）；原库只读导出；FTS/向量重建。json_extract 表达式索引可保留，但目标是把高频过滤字段提升为物理列（见 database-migration.md）。

## ADR-009 不实现 WebUI，page_api 全量保留为参考
- **决定**：page_api.py / page_api_modules/ / pages/ 不移植（D 级）；管理面先以 CLI 与最小 HTTP 管理端点承担。

## ADR-010 代码组织：上游路径保留，新建服务包
- **决定**：新服务包 livingmemory/（app / core / adapters / ports / mcp_server / identity / queue）；从上游移植的文件保持相对路径与文件名，降低同步成本。

## ADR-011 上游同步策略
- **决定**：fork 工作流；分支 standalone/mcp-service；上游每次 release 后评估同步；上游修复（如 2.18.1 图谱慢查询修复）优先并入内核文件。
- **后果**：新服务包与上游保持文件级映射；禁止在移植分支上顺手重构上游文件结构。

## ADR-012 未决事项（M1 前必须闭环）
1. MCP SDK v2 的 HTTP 挂载与 stdio 代理技术 Spike（未验证）。
2. embedding provider 选择（本地模型 vs 远端的默认与超时策略）。
3. 反思 worker 并发度与单任务 token 上限（成本闸门）——需要基线数据。

---

## M0.1 新增决策（2026-12-18 审查后；原 ADR 不覆盖，仅追加）

### ADR-013 Python 3.12 为 V1 正式基线
- **背景**：本机为 3.14；CI 为 3.12，ruff target py310，AstrBot 官方支持面 3.10–3.12。
- **决定**：V1 开发/测试/验收统一使用 **Python 3.12 独立环境**（`reference/python 3.12.16` standalone 或等价）；3.14 仅作可选快速验证，不作为验收依据。
- **后果**：新增/修改依赖必须声明 3.12 兼容；弃用 API（asyncio.iscoroutinefunction 等）按 3.12 语义评估。
- **二次修订（2026-12-18，依据实测；不覆盖上文）**：V1 开发与运行基线改为 **Python 3.14（本机）**，**3.12 为兼容下限**。依据：① 本机 3.14.2 装齐 AstrBot @ a5fc0af 全依赖后按 CI 方式跑完整套件：**1762 passed / 1 failed（仅 Node 资产用例）/ 0 errors**，eval 门禁 2 passed，覆盖率 **86%**（门禁 84%）；② faiss-cpu 1.16.1 提供 cp314 win_amd64 轮子且实装成功；③ AstrBot 声明 requires-python >=3.12 并含 3.13/3.14 条件依赖。向下兼容由 ADR-021（双版本 CI 矩阵 + 禁用清单）保证；3.12 侧本地未实跑。

### ADR-014 faiss-cpu 兼容性更新（修订旧描述）
- **旧描述作废**：此前记录的 faiss 在 Python 3.14 无 wheel / 不可用不成立。
- **实测（2026-12-18）**：PyPI faiss-cpu 最新 1.16.1（2026-12-04）提供 **cp314-cp314-win_amd64 轮子**，在本机 3.14 venv `pip install faiss-cpu` 成功（17.4 MB）。
- **决定**：V1 仍以 3.12 为基线安装 faiss-cpu（同版本号），VectorIndex 端口封装，禁止业务层直接 import faiss。

### ADR-015 召回质量门槛与分路统计
- **决定**：迁移对拍通过线 = **Recall@5 宏平均 ≥ 95%**；**分路统计** BM25 / Vector / Graph / Hybrid；同时记录 top-5 重叠率与 RRF 前后变化。任一路低于门槛即视为回归，需定位到具体模块。
- **后果**：M1 需要一套离线评测夹具（可复用上游 tests/eval + baseline.json 思路）。

### ADR-016 Embedding Provider 不指定厂商 + BM25-only 保证
- **决定**：配置层默认 provider = 空；无 provider 时：写入跳过向量、召回 BM25+图谱、health 报 vector=disabled；所有向量相关测试必须同时覆盖 disabled 分支。

### ADR-017 索引代际与 embedding 元数据
- **决定**：向量索引以 generation 管理（create/switch/cleanup），元数据：embedding_model、dimension、version、fingerprint、generation、created_at、vector_updated_at；模型或维度变化 → 新代际重建（延续上游影子代际语义）。

### ADR-018 反思成本闸门（显式化）
- **决定**：① 单任务 token 上限（默认按窗口消息数上限 + 截断策略）；② 单批窗口上限（沿用上游 max_segments_per_run=10）；③ 触发阈值（轮次 10 / 空闲 180 分钟，沿用上游默认）；④ 失败退避（指数退避 + 最大重试次数）；⑤ 幂等去重键 (session_id, window_end_message_id) 与内容哈希；⑥ 队列并发上限（worker 数可配，默认 1）。
- **未定**：具体 token 上限数值需要在 M1 用真实会话样本测算后写死（当前记为待实测）。

### ADR-019 双时态定义（valid time + transaction time）
- **valid time**：事实在现实中成立的区间（valid_from / valid_to），来源 = 上游 observed/superseded 语义扩展。
- **transaction time**：系统记录该事实的时间（tx_from = 写入时刻；tx_to = 被取代/失效的系统时刻）。
- **用法**：召回默认只看 valid（valid_to IS NULL 且未被 supersede）；冲突追溯与审计可按 tx 时间线回放。字段设计见 database-migration.md §9。

### ADR-020 MCP SDK 2.3.0 依赖声明核对结论
- **实测（PyPI JSON，2026-12-18）**：mcp 2.3.0 仅发布 py3-none-any wheel + sdist；requires_dist = anyio(≥4.10 当 Python≥3.14，否则 ≥4.9)、httpx2≥2.10.0、jsonschema≥4.20.0、mcp-types==2.3.0、opentelemetry-api≥1.28.0、pydantic≥2.12.0、pyjwt[crypto] 等。
- **决定**：锁 mcp==2.3.0 + mcp-types==2.3.0；新增 httpx2 / pyjwt[crypto] / opentelemetry-api 依赖声明；pydantic 下限提升到 >=2.12.0（高于当前 2.x 约束）。

### 修订记录（对既有 ADR 的影响）
- ADR-002：协议 2026-07-28 + SDK 2.3.0 维持；补依赖声明（ADR-020）。
- ADR-004：向量层维持；faiss 兼容描述更新（ADR-014）。
- ADR-012 未决事项：第 1 项（SDK Spike）仍在；第 3 项（成本闸门）由 ADR-018 部分闭环（数值待实测）；embedding provider 选择由 ADR-016 改为「不指定厂商」。

### ADR-021 向下兼容策略（3.14 开发 / 3.12 验收）
- **背景**：本机仅有 Python 3.14；上游 CI 与 AstrBot 开发目标是 3.12（`requires-python >=3.12`，且带 3.13/3.14 条件依赖）。3.14 上能跑的源码不自动等于 3.12 可运行。
- **决定**：采用「高版本开发、低版本验收」：
  1. 新服务声明 `requires-python = ">=3.12"`；
  2. **禁用 3.13/3.14 专属特性**：t-string（PEP 750，3.14）、compression.zstd（3.14）、annotationlib（3.14）、typing.TypeIs / warnings.deprecated（3.13）、asyncio.Queue.shutdown（3.13）等；
  3. 弃用 API 用跨版本可用写法替换（例：inspect.iscoroutinefunction 取代 asyncio.iscoroutinefunction；显式创建事件循环取代 get_event_loop_policy）；
  4. **CI 双版本矩阵**：3.12 与 3.14 都跑测试，任一失败即阻断（向下兼容由 CI 持续验证，本地无需安装 3.12）；
  5. 依赖用区间声明（沿用上游风格），不以 3.14 的解析结果做硬锁；ruff target-version 与上游保持一致（py310，移植文件）/新代码可 py312。
- **后果**：本机 3.14 即主开发环境；向下兼容责任转移到 CI 与声明。若 CI 不可用，回退本地 3.12 standalone（下载方案已备，未落地）。
- **未验证**：3.12 侧尚未实跑（CI 或本地 standalone 待执行）。
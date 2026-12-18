# LivingMemory 独立服务 —— 目标架构（M0 冻结稿 v1）

> 状态：M0 产出，待主项目负责人审查后冻结。｜日期：2026-12-18｜主架构师：MCode
> 上游基线：lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory @ 8864655（v2.18.1）｜移植分支：standalone/mcp-service
> 原则：**保留记忆内核与算法，只解除宿主依赖**；本文件定义模块边界与端口契约，M1 起按此实施。

## 1. 定位与边界

- **是什么**：独立进程运行的记忆服务；单实例权威；同时提供 MCP 与 HTTP 两个入口；SQLite 持久化；向量检索经适配器（优先 FAISS，可降级为 BM25-only）。
- **不是**：AstrBot 插件、宿主事件处理器、WebUI 平台、多实例/分布式系统。
- **不变量**：记忆算法与参数不改（衰减 0.005、去重 0.92、整合 0.7、RRF k=60、原子 TTL 表、代际重建等，见《阶段零-源码审计报告》§4/§5）。

## 2. 分层与数据流

```
[Agents: OpenClaw 01 / OpenClaw 02 / DSH / 未来客户端]
   │  MCP(Streamable HTTP, 协议 2026-07-28)      │  可选 stdio 薄代理(仅转发)
   ▼                                            ▼
[MCP Server 模块]                        [HTTP API 模块]        ← 两个入口，共用 Port 层
   └──────────────┬───────────────────────────┘
                  ▼
        [Identity and Authorization]   token → agent_id → space → grant 校验 + 结果过滤
                  ▼
        [Application / Memory Engine]   ← 原 core/managers/MemoryEngine* 语义保留
          ├─ Retrieval Engine   BM25(FTS5) / Vector(FAISS) / Graph / RRF / 重排 / 预算降级
          ├─ Dialogue Ingestion append_dialogue → 会话库 + 入队反思
          └─ Lifecycle Manager  衰减 / TTL / 归档 / 整合（后台任务，持久状态）
                  ▼
        [Adapter 层]  Storage(SQLite) ｜ VectorIndex(FAISS) ｜ Provider(LLM/Embedding)
                  ▼
        [SQLite 单库]  documents / atoms / graph / sessions / queue / identity / audit
```

## 3. 模块边界（11 个）

| 模块 | 职责 | 上游来源（复用基准） |
| --- | --- | --- |
| Application / Memory Engine | 记忆 CRUD、访问统计、衰减/整合编排、检索编排 | core/managers/memory_engine*.py、consolidation_manager、profile_manager |
| Storage Adapter | SQLite 连接/WAL、schema 与迁移、表访问对象、FTS5 | storage/*（schema/atom_store/graph_store*/conversation_store/db_migration/sqlite_connection） |
| Vector Index Adapter | 向量索引生命期（建/删/查/重建/持久化）与维度管理 | core/retrieval/vector_search.py、core/faiss_async_persist.py（替换宿主 FaissVecDB） |
| Retrieval Engine | 多路召回 + 融合 + 重排 + 预算/降级 + 追踪 | core/retrieval/*（bm25/hybrid/dual_route/graph_*/rrf_fusion/recall_trace） |
| Identity and Authorization | Agent/Token/Space/Grant、限流、审计 | 复用 core/external_api.py 鉴权段 + storage/external_api_store.py 模式 |
| MCP Server | 协议 2026-07-28、工具注册、参数校验、身份传递 | 新写（参考 scripts/memory_mcp_server.py 的工具映射） |
| HTTP API | 权威入口：/recall /memories /health /personas + 管理面 | core/external_api_server.py（stdlib，已验证零依赖）+ core/external_api.py 业务层 |
| Dialogue Ingestion | append_dialogue：会话/消息落库、幂等、入队 | 复用 core/managers/conversation_manager.py + 新入口 |
| Reflection Worker | 队列消费、LLM 抽取、冲突/取代、写回 | core/processors/memory_processor*.py、memory_reflection*（事件钩子替换为队列驱动） |
| Configuration | config.yaml 加载/校验/热更新 | core/base/config_manager.py + config_validator + _conf_schema.json（降级为参考） |
| Lifecycle Manager | 衰减/归档/清理/索引维护调度 | core/schedulers/decay_scheduler.py、core/managers/atom_lifecycle_manager.py |

## 4. 端口契约（冻结；M1 实施为 Python Protocol）

```python
class AgentIdentityResolver(Protocol):
    async def resolve(self, credential: str) -> AgentIdentity: ...   # token -> agent_id/spaces/grants/limits
class RecallPort(Protocol):     # 只读召回（对应原 recall 工具与外部 API /recall）
    async def recall(self, ctx: RequestContext, query: str, *, k: int = 5, space: str | None = None) -> list[MemoryHit]: ...
    async def recent(self, ctx: RequestContext, *, limit: int = 10) -> list[MemoryHit]: ...
class SearchPort(Protocol):     # 底层检索与扩展入口（agentic/深读）
    async def search(self, ctx: RequestContext, spec: SearchSpec) -> SearchResult: ...
class WritePort(Protocol):      # 写入（save_memory 与反思写回共用）
    async def write(self, ctx: RequestContext, atom: MemoryWrite, *, idempotency_key: str | None = None) -> WriteResult: ...
    async def supersede(self, ctx: RequestContext, old_id: int, new_id: int) -> None: ...
class DocumentStore(Protocol):  # 自有 documents 表（脱离宿主 DocumentStorage）
    async def upsert(self, doc: MemoryDoc) -> int: ...
    async def get(self, doc_id: int) -> MemoryDoc | None: ...
    async def rebuild_indexes(self, *, fts: bool = True, vector: bool = True) -> None: ...
class VectorIndex(Protocol):    # FAISS 适配器（可替换/可禁用）
    async def add(self, ids: Sequence[int], embeddings: Sequence[Sequence[float]]) -> None: ...
    async def remove(self, ids: Sequence[int]) -> None: ...
    async def search(self, query_vec: Sequence[float], *, k: int, allowed_ids: set[int] | None = None) -> list[VectorHit]: ...
    async def rebuild(self, source: Iterable[tuple[int, str]]) -> None: ...
class DialogueIngestionPort(Protocol):
    async def append(self, ctx: RequestContext, session: SessionRef, messages: Sequence[DialogueMessage], *, idempotency_key: str | None = None) -> IngestResult: ...
class ReflectionQueue(Protocol):
    async def enqueue(self, task: ReflectionTask) -> str: ...      # 幂等键 (session_id, window_end_message_id)
    async def claim(self, worker_id: str, *, lease_seconds: int) -> ReflectionTask | None: ...
    async def complete(self, task_id: str, result: ReflectionResult) -> None: ...
    async def fail(self, task_id: str, error: str, *, retry_after: int) -> None: ...
```

约束：**任何模块不得绕过 Port 直接依赖其他模块内部实现**；Port 定义文件由主架构师独占维护（见 subagent-work-allocation.md）。

## 5. 关键运行规则

1. **单实例权威**：HTTP 服务是唯一权威写入者；MCP 客户端以 HTTP 传输直连；stdio 仅作薄代理（不允许每客户端起完整实例）。
2. **身份在服务端绑定**：客户端提供的 agent_id/space 仅作请求意图，最终以 token 解析结果为准；所有 SQL 带 scope 过滤。
3. **后台任务持久化**：反思任务与生命周期任务全部落 SQLite（状态/租约/重试/幂等），崩溃后恢复。
4. **降级路线**：向量不可用时回退 BM25（保持与上游同级别的降级语义）。
5. **不改算法**：所有阈值/公式迁移时保持默认值，只允许配置化。

## 6. 非目标（M0–M5 不做）
- WebUI/图谱可视化（page_api 与 pages 整体保留为参考，不移植）
- 多租户/多用户账号体系、分布式存储、跨机同步
- MCP 全部工具一次性实现（M1–M3 分步：recall/search/write 先行）

---

## 7. M0.1 修订（2026-12-18 审查后；不覆盖上述原始设计）

1. **Python 基线**：V1 正式基线 = **Python 3.12**（CI 实测版本 + ruff target py310 的兼容面）。本机 3.14 仅作开发便利，验收与 CI 复现一律用 3.12 独立环境。
2. **Embedding Provider 策略**：**默认不指定厂商**（不硬编码任何云服务）；未配置 Provider 时服务必须能 **BM25-only 运行**：写入跳过向量步骤，召回走 BM25 + 图谱，health 明确标记 vector=disabled。
3. **索引代际元数据**：每次向量重建产生新 generation；元数据含 embedding_model / dimension / version / fingerprint / generation / created_at；代际切换原子，旧代际保留至切换成功。
4. **召回质量门槛**：迁移对拍以 **Recall@5 宏平均 ≥ 95%** 为通过线；统计**分路进行**：BM25 / Vector / Graph / Hybrid 四路分别出数（避免融合分掩盖单路退化）。
5. **反思成本闸门**（见 ADR-018）：单任务 token 上限、单批窗口上限、触发阈值、失败退避、幂等去重键。
6. **双时态**：valid time（事实在现实中成立区间）+ transaction time（系统记录该事实的时间），定义见 ADR-019 与 database-migration.md §9。
7. **MCP SDK 依赖声明已核对**：mcp==2.3.0 为纯 Python wheel，依赖 mcp-types==2.3.0、pydantic>=2.12、httpx2>=2.10、jsonschema>=4.20、opentelemetry-api>=1.28、pyjwt[crypto]；Python ≥3.14 时 anyio>=4.10（见 ADR-020）。
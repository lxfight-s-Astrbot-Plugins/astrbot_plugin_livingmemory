# 数据库与迁移设计 —— M0 冻结稿 v1

> 目标：自有 SQLite 单库；版本化迁移；对原库只读导出，禁止原地破坏性迁移。

## 1. 上游现状（迁移输入）

| 表/对象 | 归属 | 迁移处理 |
| --- | --- | --- |
| documents（长期记忆正文） | 上游由宿主 FAISS DocumentStorage（SQLAlchemy）管理 | **自有化**：新库自建，字段与元数据全量导入 |
| livingmemory_memories_fts | 插件 FTS5（unicode61，存 jieba+二字组预处理文本） | 重建（不迁移内部结构） |
| memory_sources（原文 JSON） | 插件表 | 整表导入（不参与检索） |
| memory_atoms / memory_atoms_fts | 插件表 | 整表导入 + FTS 重建 |
| graph_nodes / graph_edges / graph_entries / graph_entry_nodes / graph_entries_fts | 插件表（trigram） | 整表导入 + FTS 重建 |
| memory_profiles / memory_profile_history | 插件表 | 整表导入 |
| sessions / messages | 插件表（会话库，含总结游标/修订号） | 整表导入 |
| external_api_keys / external_api_idempotency | 插件表 | 映射为 tokens/grants（见 identity-and-permission.md） |
| db_version / migration_status | 插件版本机制 | 由新迁移器取代（旧值仅作参考） |
| 宿主导入的表（AstrBot 自身表） | 宿主 | 不迁移 |

## 2. 新库设计要点

1. **自有 documents**：id / doc_id / text / created_at / updated_at + **物理列**（importance、status、session_id、persona_id、access_count、last_access_time、superseded_by、superseded_at、origin、source_agent、confidence）+ metadata JSON（兼容读取）。
2. **双时态与来源**：新列 valid_from / valid_to（有效区间）、observed_at（观测时间）、origin（owner/agent/untrusted/system，对齐上游 provenance 语义）、source_agent（写入 agent）。
3. **原子/图谱/会话**：沿用上游表结构（字段不变），仅去除宿主 scope SQL 注入、改由新 scope 过滤器提供。
4. **队列与身份**：新增 reflection_tasks（含状态/租约/重试/幂等键）、agents、tokens、spaces、grants、audit_log。
5. **版本表**：lm_schema_version（version、applied_at、checksum）+ 迁移脚本目录 migrations/。

## 3. documents 迁移方案（三步，可回滚）

```
[原库（只读）] ──导出──▶ [staging JSONL/SQLite] ──导入──▶ [新库 documents]
                      │                                   │
                      └──校验（计数/抽样/元数据 diff）──────┘
```

1. **导出**：只读连接原库，导出 documents（含 metadata JSON）与 memory_sources 到 staging（JSONL 或 staging SQLite）；记录行数与 checksum。
2. **导入**：写入新库（保留原 doc_id）；metadata JSON 解析到物理列（importance/status/superseded_by/access_count/last_access_time/session_id/persona_id），无法解析的字段保留在 metadata。
3. **校验**：行数一致；抽样 1% 对比 text 与关键元数据；对活跃记忆做召回对拍（同一 query，新旧召回 top-k 重叠率记录为基线）。
4. **切换**：新库就绪后再让服务指向新库；原库保持只读备份，不删除、不修改。

## 4. FTS5 重建
- memories_fts：对 documents 逐行经 TextProcessor（jieba + 二字组）重新生成；分批（如 2000 行/批）写入，失败可续跑。
- atoms_fts / graph_entries_fts：随表导入重建；trigram 不可用的环境回退上游已有的子串搜索降级路径。

## 5. FAISS 索引迁移
- **不迁移二进制索引**（宿主内部类产物、维度依赖运行时 provider 且不可见）。
- **重建**：遍历活跃 documents → 调 embedding provider → 建新索引；写入 embedding_model/dimension/version/vector_updated_at；中断可续跑（沿用上游影子代际与检查点思路）。
- **降级**：无 faiss 或无 provider 时，服务以 BM25-only 启动并在 health 中标记 vector=disabled。

## 6. SQLite 并发写入设计
- 单进程单写连接（所有写经 MemoryEngine/队列）；读连接可用连接池（WAL 下读不阻塞写）。
- busy_timeout=10000；写事务尽可能短；反思任务批量写入分批提交，避免长事务。
- 启动探测 WAL 能力（上游已有该探测与回退逻辑，直接复用）。

## 7. 备份与回滚
- 迁移前：对原库做文件级备份（关闭 WAL 写入后复制或用 SQLite backup API），备份文件带时间戳与版本号。
- 迁移失败：新库丢弃，服务仍指向原库（原库全程只读，不存在半迁移状态）。
- 运行期：沿用上游 backup_manager 语义（定期备份 + 保留策略），备份目录独立于库文件。

## 8. 风险与未验证
1. documents→物理列的字段映射完整性未验证（需在 M1 用真实数据抽样核对）。
2. 召回对拍的接受阈值未定（建议 M2 前以 95% top-5 重叠为初值，需负责人确认）。
3. FAISS 重建耗时与成本取决于 provider（未测算）。

---

## 9. M0.1 修订：双时态与代际元数据（Schema 增补）

documents 增补字段（原有 valid_from/valid_to/observed_at 基础上补 transaction time）：

| 字段 | 定义 | 用途 |
| --- | --- | --- |
| valid_from / valid_to | **valid time**：事实在现实中成立区间（valid_to NULL = 当前有效） | 召回默认过滤 valid_to IS NULL |
| tx_from / tx_to | **transaction time**：系统记录/失效该事实的系统时刻（tx_to NULL = 当前版本） | 审计、历史回放、冲突追溯 |
| superseded_by / superseded_at | 兼容上游的取代链（保留原语义） | 与 tx_* 一一对应（superseded_at ≈ 旧版本 tx_to） |
| observed_at | 事实被观测的时间（来源时间） | 时效性排序 |
| origin / source_agent / confidence | 来源与可信度 | 权限与可信度治理 |

约束：写入路径必须**同时**维护 valid 与 tx 两组时间；迁移旧数据时 tx_from 取原 created_at、tx_to 取 superseded_at（若有）；无法推断的置 NULL 并在迁移报告中列出数量。

## 10. M0.1 修订：召回对拍与分路统计
- 通过线：**Recall@5 宏平均 ≥ 95%**；**分路统计** BM25 / Vector / Graph / Hybrid。
- 对拍方法：用同一批 query（≥200 条，覆盖中文/中英混排/会话内指代），在旧库（宿主环境）与新库（独立服务）各跑一次，记录每路 top-5 命中与融合结果；输出宏平均与每路召回率。
- 夹具复用：优先复用上游 tests/eval（离线召回质量回归，baseline.json）再扩展分路维度。
- 未验证：对拍夹具与 200 条 query 的具体来源需在 M1 明确（可用上游 eval 数据集 + 真实会话抽样）。
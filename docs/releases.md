# 版本与升级

## 2.18.1 · 2026-12-17

**LivingMemory 2.18.1 修复了图谱节点扩展慢查询，支持在召回追踪中定位超时阶段，并改进中文检索和偏好纠正。** [下载 2.18.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.18.1)

### 图谱召回

- 修复同一人格或会话下图谱条目较多时，节点扩展反复匹配无关条目导致的慢查询（[#583](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/583)）。沿用现有节点索引，无需重建图谱。
- `/lmem trace <id>` 分别显示图谱关键词和向量检索的耗时、候选数与超时上限。关键词检索中断时保留已完成阶段和中断位置。检索失败日志补充异常类型和超时上限。

### 记忆质量

- 单个汉字的文档查询优先匹配已有词元和相邻二字组的开头，未命中时再尝试向量检索。内置分词器减少连续中文词组中单个字造成的无关匹配。无需重建现有索引。
- 近重复判断会区分“用户喜欢喝茶”和“用户不再喜欢喝茶”等直接相反的偏好。自动总结明确指定取代关系时，提交成功后才标记同作用域、同人格、同适配器的旧记录。被取代的记忆仍可查看，不再用于近期补位和写入去重。

### 性能优化

- 文档、图谱和原子检索在一次 SQLite 调用内执行查询并取回候选，减少小型记忆库的异步调度开销。
- 从头全量重建向量索引时，按活跃文档数为新索引预分配空间，减少扩容造成的瞬时内存峰值。重建期间继续保留可用的旧索引，支持中断后续建。
- 保存设置只复制涉及的配置分支，复用一次校验的结果。隐藏仅剩一种有效取值的注入方式，保留旧配置读取和历史消息清理。
- 图谱检索利用现有状态索引排除非活跃记忆。自动召回只读取匹配节点的 ID 和必要排序字段，延后解析候选入口的元数据，减少高关联节点带来的额外开销。
- 手动、自动和空闲总结读取进度时跳过参与者名单，保留原有的会话修订与进度提交时点。
- 关闭原子检索时，启动阶段跳过原子全文索引回填，保留历史清理能力。重新启用后按需分批回填，降低旧库升级和索引修复的内存峰值。
- 扩大向量候选范围时，同一请求内不再重复读取缺失文档。图谱与文档融合复用候选内容和分数，减少临时对象分配。

### 升级说明

从 2.18.0 升级后重载插件即可，无需手动迁移数据库或重建索引。若仍有慢查询，运行 `/lmem trace 10`，再用对应的追踪 ID 查看详情。

## 2.18.0 · 2026-12-14

**LivingMemory 2.18.0 新增默认主题「粉色猫咪」和首次使用引导，支持利用已有图片描述召回记忆，并改进了会话总结与批量写入的可靠性。** [下载 2.18.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.18.0)

### 使用体验

- 管理页默认使用「粉色猫咪」，保留浏览器已保存的风格和自定义强调色。空库首次打开时可查看对话示例、进入设置或跳过引导。
- 召回测试优先展示记忆正文、日期和匹配原因，展开「查看评分」可查看分项得分与来源会话。详情页将关键事实和主题移到原始消息与编辑历史之前。
- 中、英、俄三语 README 按安装、验证与排查问题的顺序重写。中英文文档站新增对话示例、召回路径和记忆生命周期图解。

### 记忆与召回

- 自动召回可复用 AstrBot 为当前消息生成的图片描述，支持纯图片和图文查询，无需额外调用视觉模型。插件会跳过 QQ 平台标记的表情。若宿主将表情和照片合并描述，仅使用正文。感谢 [#503](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/503) 提供思路，精简实现见 [#562](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/562)。
- 手动和自动总结按实际处理窗口的最后一条消息更新进度。普通手动总结跳过已处理窗口，仍可用 `/lmem summarize 20` 重新总结最近 20 条消息。
- 大范围向量检索减少逐行对象传输。原子全文检索与文档、图谱检索并行，复用原有检索预算。启动与热更新采用一致的融合和重排配置。
- 2D 有限概览按需加载社区数据。切换到 3D 时保留筛选条件，并修复两处着色器编译错误。

### 可靠性

- 同一 FAISS 索引的连续写入共用一个延迟落盘任务，减少批量更新时的后台任务堆积。立即保存、重建和关闭仍会等待落盘完成。
- 会话编辑或重置后丢弃失效的手动总结。已提交的长期记忆不会因后续任务取消而误删。合并保存空闲标记和总结游标，减少重复查询。
- 修复共享记忆池中其他会话或已整合记录占满候选，导致 `memory-recall` 漏掉当前会话可读记忆的问题。插件重载时等待旧轮询及插件服务读取结束。

### 升级说明

从 2.17.0 升级无需手动迁移数据库或重建索引。更新后重载插件并重新打开管理页。已有插件授权和会话共享设置保持不变。

## 2.17.0 · 2026-12-14

**2.17.0 简化了首次配置，新增可选主题「Ink · 墨屿」，并为其他 AstrBot 插件提供按会话授权的只读记忆服务。** [下载 2.17.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.17.0)

### 升级须知

- 从 2.16.3 升级后重载插件即可，无需手动迁移数据库。原有主题、分词器和总结频率保持不变。插件仍支持 AstrBot `>=4.24.2,<5`，插件间调用需要 AstrBot 4.30.4 或更高版本。
- 嵌入前缀默认留空。仅在更改文档前缀后执行 `/lmem rebuild-index full`，启用图谱时还需执行 `/lmem rebuild-graph`。仅更改查询前缀无需重建。
- 开启频道记忆时，群聊总结仍然共享，个人档案按来源会话、发言者和人格区分。旧频道档案保留在管理页，不会自动分配给群成员。

### 设置与界面

- 常用设置聚焦 6 项。精简、均衡、详细三种预设仅调整召回条数和总结轮数，可预览后再保存。高级设置支持分组浏览、全局搜索和逐项恢复默认值。
- 在「外观与主题」选择「Ink · 墨屿」，可跟随系统切换浅色与深色。主题资源随插件提供。按 `Ctrl+K` 或 `⌘K` 可进入记忆搜索。
- 支持从宿主选择嵌入和重排序提供商，支持分别配置查询与文档前缀。

### 记忆管理与召回

- 支持手动合并同一会话的有效记忆，保留来源编号并归档原记录。
- 新增后台空闲总结，默认关闭。开启后，只处理以机器人完整回复结尾的待总结会话，可能增加模型调用。失败任务冷却五分钟，排队中的任务同样遵守该间隔。
- 启用跨轮上下文检索后，简短追问可沿用上一轮首条仍有权访问的记忆，不增加模型调用。
- 修复旧版模式关闭会话过滤且没有隔离会话时，用户档案无法注入或通过工具更新的问题。
- 修复 Windows 下可选 HTTP 监听器拒绝超限请求时，客户端偶尔在收到错误响应前断开连接的问题。

### 插件联动

- 在「诊断 → 插件联动与 API」为其他插件创建只读授权。可选择当前消息或指定后台会话，无需启用 HTTP。默认不授予任何插件读取权限。
- `memory-recall` 提供 `recent` 和 `search`。读取范围受会话来源、人格与可见性限制，不提供原始对话、用户档案或写入能力。[接入指南](/plugin-service)

### 性能与资源占用

- 适配器归属统计按需加载，避免打开设置时扫描全部记忆。长查询不再占用分词缓存。
- 插件专用向量库不再重复写入宿主全文索引，保留 LivingMemory 自身的关键词和图谱检索。

## 2.16.3 · 2026-12-12

**全局模式下，群成员继续共享长期记忆，个人档案按发言者分别保存。** 本版还修复了 WebChat 编辑、重试后可能保留已撤销消息的问题，并减少了长会话和大规模记忆库的检索开销。 [下载 2.16.3](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.16.3)

### 升级须知

更新后重载插件即可，无需迁移数据库或重建索引。AstrBot 兼容范围仍为 `>=4.24.2,<5`。

- 在 `global` 模式下，自动总结、手动总结和档案工具按适配器实例、发言者 ID 和人格区分个人档案。召回时只注入当前发言者在当前人格下的档案。旧全局档案仍可在 Dashboard 的「用户档案」中查看。插件不会自动拆分或注入这些旧档案。[#544](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/544)
- 如果你使用了**自定义群聊总结模板**，请在模板中要求模型为 `profile_updates` 的每一项填写消息前缀中的 `sender_id`。全局模式下，如果同一段对话有多名发言者，插件会跳过缺少明确归属的档案更新，群聊总结仍会保存。内置模板已适配。

### 问题修复

- **WebChat 历史同步** — 主对话和线程使用 AstrBot 提供的原始会话 ID 和历史分区，编辑或重试后可正确识别被替换的轮次。同一轮追加输入时保留已记录的用户消息。
- **记忆注入提示** — 缩短中文、英文、日文和俄文默认提示，移除插件名称，降低模型在回复中复述提示的概率。已保存的自定义模板继续优先使用。[#541](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/541)
- **数据库连接释放** — 主库与图谱库并行初始化时，任一方失败都会触发两边的连接池清理。插件卸载和初始化失败共用资源释放逻辑。

### 性能优化

- **会话处理** — WebChat 正常追加消息时先读取最近 4 条记录，无法确认历史分支时再扩大到 200 条。常规回复后，判断是否触发总结所需的数据库读取从 4 次减至 1 次。
- **图谱与向量召回** — 图谱检索利用现有状态索引过滤已归档的来源，减少全表扫描。向量筛选直接将候选 ID 写入 NumPy 数组，省去逐行构造字典和中间列表的开销。[#545](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/545)
- **缓存与内存** — BM25 索引写入不再挤占查询分词缓存，中文二元组在生成时去重。会话锁在使用结束后即可回收，更新总结游标时避免深拷贝整份元数据和重复序列化。启动时移除了重复的分词器初始化。

### 专项基准测试

| 测试场景 | 指标 | 2.16.2 | 2.16.3 |
| --- | --- | ---: | ---: |
| WebChat 正常追加，已有 1,000 条消息 | 历史同步耗时 | 4.32 ms | 0.24 ms |
| WebChat 历史同步 | 峰值分配 | 665.1 KiB | 13.1 KiB |
| 读取并转换 8,192 个向量候选 ID | 耗时 | 18.37 ms | 8.09 ms |
| 向量候选 ID 转换 | 峰值分配 | 2,655.1 KiB | 695.6 KiB |
| 内置分词器为 128 篇文档建立 BM25 索引 | 回收后留存 | 7,148.8 KiB | 12.0 KiB |
| 依次获取并释放 10,000 个不同会话的锁 | 回收后留存 | 1,422.7 KiB | 0.5 KiB |

两个版本均在同一台 Windows x64 主机上测试，使用 AstrBot 4.30.4、Python 3.12.9、SQLite 3.47.1 和合成数据。WebChat 历史接口由测试程序模拟。耗时取预热后 30 次运行的中位数。内存数据由 `tracemalloc` 单独采集，仅覆盖对应操作的 Python 分配，不含 FAISS 原生内存。这些局部测量结果不能用于推算 AstrBot 进程的总内存占用或端到端回复延迟。

### 兼容性与已知问题

- 主 CI 固定使用 AstrBot 正式版 `v4.30.4`。[发布 PR #546](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/546) 通过了 1,699 项后端测试、2 项离线召回评估和 220 项前端测试。
- 长时间运行后新建 SQLite 连接时出现的 `SQLITE_IOERR_SHORT_READ (522)` 仍在 [#534](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/534) 跟踪。目前尚未确认该问题与本版修复的启动阶段连接泄漏有关。

## 2.16.2 · 2026-12-08

2.16.2 为稳定性与可靠性维护版本，修复 Windows FAISS 并发检索 OpenMP 线程膨胀、SQLite 跨版本升级浮点索引失配、旧图谱共享边级联误删、总结 JSON 反斜杠修复丢失与仅开备份时调度器未启动等问题，新增 `migration_settings.sqlite_journal_mode` 配置与连接失败限频诊断，并将插件激活迁入 AstrBot 官方 `async def initialize()` 钩子。 [下载 2.16.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.16.2)

### 本次更新

- 为 FAISS 向量检索引入有界 2 线程执行池并限制单线程 OpenMP，修复 Windows 并发检索线程爆炸问题。([#531](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/531) / [#533](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/533))
- 新增 `migration_settings.sqlite_journal_mode`（`auto` / `wal` / `delete`）逃生阀、`open_connection()` 限频 `os.stat()` 诊断日志，并移除 `backup_sqlite_file()` 中会释放 Linux POSIX 锁的原生 `src.open("rb")`。([#345](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/345) / [#534](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/534) / [#539](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/539))
- 启动建表时按 `sqlite_source_id()` 自动 `REINDEX` 全部 3 个文档浮点表达式索引（`idx_doc_create_time`、`idx_doc_last_access_metadata`、`idx_doc_importance_metadata`），避免跨 Python/SQLite 升级后每日衰减触发 `SQLITE_CORRUPT_INDEX`。([#536](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/536))
- 删除或重建图谱时为仍指向旧共享边的其他记忆保留独立边，防止外键级联误删 `graph_entries`；总结 JSON 容错修复保留字面反斜杠；仅启用每日备份时仍正常启动 `DecayScheduler`。([#525](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/525) / [#526](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/526) / [#537](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/537))
- 将路由注册、全局激活与非阻塞后台初始化迁入 AstrBot 官方 `async def initialize()` 激活钩子。([#535](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/535))

### 安装与升级

更新到 2.16.2 后重载插件即可生效，无需手动数据库迁移；反复遇到 WAL/SHM 报错的环境可在 Dashboard 设置中将 `migration_settings.sqlite_journal_mode` 设为 `delete` 并重载。

## 2.16.1 · 2026-12-04

2.16.1 为紧急热修版本，修复 2.16.0 中 Dashboard `i18n.js` / `assets/base.min.js` 占位符替换抛出 `Invalid regular expression: /{0}/g: Nothing to repeat` 导致分页与带参数文案渲染中断的问题。 [下载 2.16.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.16.1)

### 本次更新

- 将 `pages/dashboard/i18n.js` 的 `window.t()` 占位符替换从 `new RegExp(...)` 改为 `String.prototype.replaceAll("{" + i + "}", String(arg ?? ""))` 并重新构建 `assets/base.min.js`，补充针对构建产物的回归测试。

### 安装与升级

更新到 2.16.1 后重载插件并强制刷新 Dashboard 页面（`Ctrl+F5`）即可生效，无需数据库迁移。

## 2.16.0 · 2026-12-04

2.16.0 为性能、架构与功能综合升级版本，新增作用域平台别名与 WebUI 按 `persona_id` 筛选记忆，落地大库 SQLite 页复制备份、启动并行化、召回热路径与索引优化、Dashboard 非默认语言包按需加载瘦身，并完成 `MemoryEngine` 组合式架构与 7 个超大模块的模块化重构。 [下载 2.16.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.16.0)

### 本次更新

- 新增 `filtering_settings.scope_platform_aliases` 配置项，支持在 `user` 作用域模式下将 `cron` 等非交互平台映射到目标平台作用域。([#506](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/506))
- WebUI 记忆分页列表支持按 `persona_id` 筛选（`list_memories_page()` 命中 `idx_doc_persona_metadata` 索引，新增 `list_available_personas()` 与前端人设筛选下拉框）。([#509](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/509) / [#514](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/514))
- SQLite 逻辑大小达到 `2 GiB` 且空闲页低于 5% 时直接使用 SQLite Backup API 复制页面以缩短大库备份耗时。([#508](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/508))
- `TextProcessor.async_init()` 后台预热 `jieba` 词典，`AtomStore.search_fts()` 改为 AND 优先 + OR 回补（20k atoms 命中中位数 `-91.2%`），补齐 `idx_graph_edges_source` 复合索引，优化图谱写入与召回缓存克隆，并并行化启动期 WAL/FAISS/BM25 初始化。([#510](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/510) / [#512](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/512) / [#518](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/518) / [#519](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/519))
- Dashboard 非默认语言包（`en` / `ru` / `ja`）改为按需加载并移除未使用的 `studio.css`，首屏资源 gzip 降至 `67,240 B`（82.1%）。([#511](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/511))
- 将全部 `astrbot.core.*` 导入收口至 `core/astrbot_compat.py`，将 `MemoryEngine` 重构为 `EngineService` + `RecallCache` 组合式架构，并按职责拆分 7 个超大前后端模块。([#512](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/512) / [#513](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/513) / [#515](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/515) / [#516](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/516) / [#517](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/517) / [#520](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/520) / [#521](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/521))

### 安装与升级

更新到 2.16.0 后重载 LivingMemory 即可生效；新增的 `idx_graph_edges_source` 索引会在启动时自动幂等创建，无需手动迁移数据库；兼容 AstrBot `4.24.2` 至 `4.30+`。

## 2.15.2 · 2026-12-02

2.15.2 为 AstrBot 4.30 兼容与体验升级版本，全面适配 AstrBot 4.30 统一会话配置覆盖、有效 `agent` 配置人格解析、WebChat `turn_id` 历史回滚对账、Steering 去重、公共 `astrbot.api.*` 导出、`bot_language: auto` 会话语言跟随与前端宿主 `themeColors` 主题色同步，并保持 `>=4.24.2,<5` 向下兼容。 [下载 2.15.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.15.2)

### 本次更新

- 被动群聊捕获（`PassiveGroupCaptureFilter`）适配 AstrBot 4.30 有效配置的 `platform_settings.id_blacklist`、`disabled_plugins` 与 `plugin_set`，同时保留 `<4.30` 兼容回退。([#507](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/507))
- 人格解析适配 4.30 有效 `agent` 会话配置（`cfg["agent"]`），避免被旧对话表过时的 `conversation.persona_id` 遮蔽。([#507](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/507))
- WebChat 编辑/重试回滚对账适配 4.30 的 `turn_id` 与 `message_history_manager` 活跃历史（支持 `webchat` 与 `webchat_thread` 桶），并新增 Steering 同轮重入去重与 `agent_wakeup` 反思短路。([#507](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/507))
- `/lmem cleanup` 优先使用 `context.conversations` 并兜底捕获 `ConversationConflictError`；工具与事件模块统一迁移至公共 `astrbot.api.*` 导入兼容层。([#507](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/507))
- `metadata.yaml` 新增 `category: ai_context`，i18n 补充 `views.dashboard`；`bot_language` 新增 `auto` 选项跟随 4.30 会话系统语言；Dashboard 外观系统接入宿主 `themeColors`。([#507](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/507))

### 安装与升级

更新到 2.15.2 后重载 LivingMemory 即可生效，无需数据库迁移；同时兼容 AstrBot `4.24.2` 至 `4.30+`。

## 2.15.1 · 2026-11-29

2.15.1 为稳定性与可靠性补丁版本，修复 SQLite 连接泄漏、语义聚类整合在 `faiss.IndexIDMap` 上静默失效、记忆注入时间戳与脏 `importance` 异常、图谱检索写入顺序依赖、WebUI 配置热重载失败与筛选重置丢包、旧版未知 `atom_type` 清空 atoms 路由以及 Beta 证据读取频道作用域未对齐等问题。 [下载 2.15.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.15.1)

### 本次更新

- 修复 `open_connection()` PRAGMA 失败时不关闭连接导致的 fd/WAL 世代泄漏，记录 `sqlite_errorcode` / `sqlite_errorname`，并在 `/lmem diag compact` 完成后提示重载插件。([#498](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/498) / [#504](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/504))
- 修复语义聚类整合（`granularity=semantic`）在 `VectorRetriever.find_similar_pairs()` 中因 `faiss.IndexIDMap` 调用 `reconstruct` 静默返回 0 组的问题，为 `run_consolidation()` 增加非阻塞防重入锁，并为语义聚类增加默认 12 条单组上限。([#499](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/499) / [#504](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/504))
- 修复记忆注入时间戳缺少合理范围校验（拒绝占位符避免渲染 `1970-01-01`，自动兼容毫秒/微秒戳）与脏 `importance` / `score` 导致整条记忆被跳过或召回日志崩溃的问题。([#502](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/502) / [#504](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/504))
- 消除图谱检索对物理写入顺序的依赖，统一按 `source_memory_id` / `content` / `node_key` 稳定排序。([#451](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/451) / [#504](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/504))
- 修复 WebUI 保存配置后 `reload_runtime_config()` 存储映射、`ConversationManager.identity_aliases` 与检索器属性名错配导致的崩溃，并修复设置页筛选状态下恢复默认或隐藏草稿保存丢失的问题。([#494](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/494) / [#495](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/495) / [#501](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/501) / [#504](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/504))
- 兼容历史库未知 `atom_type`（如 `rule`）降级为 `unknown`，补齐 Rerank `TimeoutError` 耗时/超时日志与过滤 0 命中 debug 日志。([#496](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/496) / [#497](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/497) / [#442](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/442) / [#504](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/504))
- 对齐 Beta 证据深读（`read_memory_evidence` 与内联原文展开）与检索的频道/附加作用域可见范围。([#493](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/493))

### 安装与升级

更新到 2.15.1 后重载 LivingMemory 即可生效，无需数据库迁移。执行 `/lmem diag compact` 压缩后建议重载插件刷新长连接。

## 2.15.0 · 2026-11-23

2.15.0 新增空闲补总结阈值配置、SQLite 三库空闲页回收与压缩、孤儿图向量只读预览，并改进事务化备份与群聊捕获热路径并发性能。 [下载 2.15.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.15.0)

### 本次更新

- 新增 `reflection_engine.idle_summary_minutes`（默认 `60`，允许范围 `0-1440`），设为 `0` 时关闭空闲补总结并清理历史残留的 `idle_summary_pending` 标记。([#480](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/480) / [#488](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/488) / [#491](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/491))
- 新增三库 SQLite 空闲页回收与 `/lmem diag compact`：新库默认启用 `auto_vacuum=INCREMENTAL`，手动压缩会在转换与 `VACUUM` 后截断 WAL（切回旧模式需再次执行 `VACUUM`）。([#476](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/476))
- 新增管理员只读命令 `/lmem diag orphans`，用于对账预览孤儿图向量候选范围而不执行删除。([#477](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/477))
- 统一事务化 SQLite 备份路径：预检磁盘空间、优先 `VACUUM INTO` 并支持回退 `Connection.backup()`、经 `PRAGMA quick_check` 校验后原子落地；跳过 0 字节 `conversations.db`，备份失败不阻断插件启动。([#449](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/449))
- 优化群聊捕获热路径的写后计数复用与 `ConversationManager` 会话缓存并发更新。([#447](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/447))

### 安装与升级

更新到 2.15.0 后重载 LivingMemory。历史库可在空闲时段执行一次 `/lmem diag compact` 启用增量空闲页回收。

## 2.14.3 · 2026-11-23

2.14.3 修复 Windows 历史日期建图中断、设置页群聊黑名单保存失效、作用域迁移档案冲突、质量闸门误杀及检索超时配置不生效。 [下载 2.14.3](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.14.3)

### 本次更新

- 容忍 Windows 下 1970 年前日期触发的 `OSError`，避免 `/lmem rebuild-graph` 与时间范围召回中断。([#484](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/484) / [#485](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/485))
- 修复设置页「群聊记忆黑名单」（`group-list`）显示全选且保存丢包的问题，并修复页面加载基线未初始化导致未保存提醒失效。([#481](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/481))
- 修复 `/lmem migrate-scope apply` 在多条旧作用域同人格档案并存时触发 `idx_profiles_scope_persona` 唯一约束失败，改为每组仅迁最新一条。([#487](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/487))
- 收紧质量闸门泛称匹配至言说主语语境、拒绝日志补充摘要片段，并为 `/lmem summarize` 增加遇到 `LowQualityMemoryError` 时自动重试一次。([#483](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/483))
- 在 `recall_engine` 中正式暴露并转发 `retrieval_timeout_seconds`（默认 `10.0` 秒，允许范围 `0.5-120.0` 秒）。([#482](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/482) / [#489](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/489))

### 安装与升级

更新到 2.14.3 后重载 LivingMemory。如需自定义检索/重排超时，可在 Dashboard「设置 → 召回」中调整 `recall_engine.retrieval_timeout_seconds`。

## 2.14.2 · 2026-11-19

2.14.2 修复记忆总结误判和重试窗口扩大。 [下载 2.14.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.14.2)

### 本次更新

- 质量检查识别原对话中的昵称，允许「圣某人」这类包含泛称字样的昵称和 `"0.7"` 这样的字符串评分。总结被拒绝时，日志会显示具体原因。
- 重试使用原片段范围，后续消息留给新的总结窗口。达到重试上限时，游标只跳过失败片段。 [#478](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/478)

### 安装与升级

更新到 2.14.2 后重载 LivingMemory。后续总结和待重试片段会应用新版规则。

## 2.14.1 · 2026-11-19

2.14.1 修复图谱人物统计、记忆召回和索引维护的问题。[下载 2.14.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.14.1)

### 本次更新

- 图谱和人物统计排除标记为 `is_bot` 的参与者，记忆注入仍将机器人显示为「我」。([#472](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/472))
- 修复仅通过关键词和图谱扩展命中的记忆被误滤的问题，修正上下文扩展顺序，统一中文 BM25 分词和双路评分，并改进记忆原子分类与图谱重建。保存 Dashboard 设置后会刷新运行时配置，本版也改善了读连接并发、归档记忆衰减和备份清理。([#471](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/471))

### 安装与升级

更新 LivingMemory 后重载插件。如果旧图谱里已经有机器人节点，请由管理员执行一次 `/lmem rebuild-graph` 重新生成图谱索引。

## 2.14.0 · 2026-11-17

2.14.0 是记忆质量、跨端作用域与 Dashboard 3D 星图升级版本：修正原子分类、总结解析回退、图入口二字组 FTS 与被动注入访问强化，新增群聊记忆黑名单、用户模式跨平台共享、私密记忆可见性提示与 Embedding Provider 动态重解析，并将 3D 知识图谱升级为多形态天体星系与深空天文台 HUD 界面、重做设置页为按需加载的分类导航工作台。公开命令与数据库结构兼容，无需手动迁移。

[下载 2.14.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.14.0)

### 本次更新

- **记忆质量**：原子分类不再把姓名中的单字判为偏好，过去完成表述归为 `EPISODIC` 而非 `PLANNED`（#445）；总结解析失败时不再逐字段正则回退生成残缺事实，`key_facts` 含纯标点残片时判为 `low`（#446）；忽略 `qq_official` 私聊 `unknown_selfid` 占位并回退到平台实例名（#439）。
- **召回与图谱**：自动注入不再更新 `access_count` 与 `last_access_time`，仅 `recall_long_term_memory` 与 `read_memory_evidence` 首屏触发访问强化（#427）；图入口 FTS 改为存储 CJK 单字与相邻二字组并在启动时回填旧库（#450）；`/lmem rebuild-graph` 按 `index_rebuild_settings.embedding_batch_size` 分批生成向量（#429）。
- **Provider 与作用域**：新增 `embedding_provider_resolver`，保存宿主 Embedding Provider 配置后无需重载插件（#441）；`filtering_settings.use_persona_filtering` 仅控制召回阶段，写入仍保留真实 `persona_id`（#438）；新增 `visibility` / `disclosed` 私密记忆注入提示与 `recall_engine.private_memory_notice_enabled` 开关（#390）；新增 `filtering_settings.group_blacklist` 群聊记忆黑名单（#440）与 `filtering_settings.user_scope_ignore_platform` 跨适配器共享（#442）；修复空 `filtering_settings.shared_adapter_ids` 退化（#442），`/lmem migrate-scope` 补齐用户档案与图向量元数据迁移（#373），启动时轻量探测 `networkx`（#448）。
- **3D 星图与界面**：3D 图谱支持旋涡、棒旋、絮状、环状、椭圆星系与星团形态，新增银核隆起、薄盘星尘与社区间潮汐星流；节点标签（`.space-node-label`）升级为带发光类型色点的深空 HUD 胶囊（区分 `.is-hub` 与 `.is-focus`），底部重构为悬浮遥测条与带状态灯的控制舱，并恢复 3D 节点检视面板的类型徽章与三列遥测指标；全局侧栏、2D 图谱、记忆表、召回页、系统页、提示词、档案页与诊断页全面升级（#469）。
- **设置页重做**：设置页拆分为按需加载的 `settings.min.js`，新增分类与子分组页签、项目计数、搜索清空、「仅显示已修改」筛选与布尔开关控件（#443）。
- **日志与工程化**：滑动窗口总结日志改为「本次片段 N 轮」（#444）；移除依赖 `__new__` 与 mock 调用断言的白盒测试，改为基于 `tests/test_plugin_blackbox.py` 与 `tests/real_engine_support.py` 的真实引擎黑盒测试（#467、#468）。

### 行为变化

- 自动注入不再强化记忆计数，仅显式调用 `recall_long_term_memory` 或 `read_memory_evidence` 首屏时增加 `access_count`。
- 关闭 `filtering_settings.use_persona_filtering` 时仍会写入当前会话的真实 `persona_id`，仅在召回时跨人格共享。
- 升级后首次启动会按 `PRAGMA user_version` 自动回填图入口二字组 FTS 索引，之后启动跳过。
- 修改宿主 Embedding Provider 后立即生效；若向量维度改变，仍需执行 `/lmem rebuild-index` 与 `/lmem rebuild-graph`。

### 验证

后端 1,616 项测试、覆盖率 86%、召回 golden set 2 项、Ruff 检查与格式化通过；前端 210 项测试、首屏体积门禁（gzip 80,518 B / 预算 81,920 B）与 VitePress 构建通过；PR #427、#430、#443、#448、#453–#469 的 CI backend 与 frontend 均通过。

### 安装与升级

1. 停止插件并备份完整数据目录，更新至 2.14.0 后重新启动 AstrBot，并重新打开插件视图。
2. 无需手动迁移；首次启动会自动按 `PRAGMA user_version` 回填图入口二字组 FTS 索引。
3. 若管理页面样式显示异常，请强制刷新页面以加载新的 `styles.min.css`、`graph-3d.min.js` 与 `settings.min.js` 资源。

## 2.13.0 · 2026-11-13

2.13.0 是 Dashboard 外观版本：默认外观升级到 macOS 26 Liquid Glass，新增外观面板自定义，并完成一轮样式层收敛——统一设计令牌、清理被皮肤覆盖的重复声明、补齐空状态与卡片留白、按皮肤重做诊断页。无命令、配置项、注入格式与数据库结构变化，无需迁移。

[下载 2.13.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.13.0)

### 本次更新

- **外观升级**：默认外观为 macOS 26 Liquid Glass——壁纸之上浮动玻璃侧栏与半透明窗口、同心圆角、彩色玻璃图标；系统开启「降低透明度」「增强对比度」时自动转为实色。
- **外观面板**：可自定义强调色、壁纸（含上传图片）、玻璃强度、圆角、密度、字体和自定义 CSS，支持主题 JSON 导出、导入与恢复默认；外观样式按需加载，不占首屏预算。
- **样式收敛**：设计令牌统一到 `tokens.css`；删除被皮肤覆盖、永不生效的重复组件声明与死令牌，组件样式收敛为 `art-direction.css` 单份定义；CSS 压缩器去掉声明冒号后的空格。
- **空状态与卡片**：通用空状态接入记忆表、诊断、提示词与召回页；设置页、系统页、提示词、档案页卡片留白单独放宽，提示词卡片间距 8→12px；诊断页按皮肤重做，页签改为分段控件，裸表格补卡片承载。
- **修复**：恢复此前被误删的皮肤文件，修复首屏体积门禁失败；修复 1024 宽度记忆表横向溢出、移动端状态标签被裁切、记忆表加载中误显「暂无数据」、诊断页移动端页签消失。
- **体积**：首屏 gzip 81,834 → 81,597 B（预算 81,920 B）。

### 行为变化

- 默认外观升级为 macOS 26 Liquid Glass；Studio、Paper、Terminal 风格与原有外观仍可在「外观与主题」切换。
- 无命令、配置项、注入格式或数据库迁移变化，升级后无需重建索引或重新生成 Embedding。
- 界面密度比 2.12.0 略收紧，卡片留白与侧栏宽度已按可读性单独调整。

### 验证

后端 1,606 项测试、覆盖率 86%、召回 golden set 2 项通过；前端 206 项、首屏体积门禁（gzip 81,597 B / 预算 81,920 B）与 VitePress 构建通过；PR #431、#432、#436 的 CI backend 与 frontend 均通过。

### 安装与升级

1. 停止插件并备份完整数据目录，更新至 2.13.0 后重新启动 AstrBot，并重新打开插件视图。
2. 无需数据库迁移或重建索引；外观设置保存在浏览器本地，可在「外观与主题」中恢复默认。
3. 若管理页面样式显示异常，请强制刷新页面以加载新的前端资源。

## 2.12.0 · 2026-11-12

2.12.0 是存储与召回链路性能版本：图路召回、节点匹配、作用域向量召回、原子检索与记忆写入事务都做了一轮定点优化。156 MB 真实库副本上，召回 DB 侧耗时约 90 ms → 10-20 ms，写一条记忆的图侧开销 41 → 26-30 ms。命令、配置、注入格式与数据库结构兼容，无需迁移。

[下载 2.12.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.12.0)

### 本次更新

- **召回提速**：图路归档过滤与节点探测重写（73-78 ms → 4-14 ms）；1-2 字中文节点匹配改走新增的 bigram 索引（13-19 ms → 1.1 ms）；作用域向量召回改用 IDSelectorBatch 一次过滤（p50 22.1-22.9 ms → 5.6-6.2 ms，每次取回文档行数 3759 → 约 100）；原子检索无命中不再全表 LIKE（16.3 ms → 0.4 ms）。
- **写入提速**：一条记忆的图数据（旧图删除、节点/边/入口写入、孤儿节点清理）合并为单事务，index_memory 41 → 26-30 ms、连接数 7 → 3；graph_entries.edge_id 补索引后删除单条记忆 489 → 17 ms、批量删 20 条 7.6 s → 0.14 s。
- **复测工具**：新增 scripts/benchmark_storage_recall.py，可对真实库副本复测图路读取、图写、index_memory 与原子回退路径。

### 行为变化

- 无命令、配置项、注入格式或数据库迁移变化，默认值不变。
- 升级后首次启动会回填图节点 bigram FTS 索引（1 万节点约 0.7 秒），数据库约增大 2.5 MiB/万节点；之后启动跳过。
- 旧原文格式的原子 FTS 仍保留 LIKE 回退；切换 recall_engine.tokenizer 后仍按既有说明重建索引。

### 验证

后端 1606 项测试与召回质量 golden set 通过，Ruff 检查与格式化通过；前端未改动；PR #433 的 CI backend 与 frontend 均通过。

### 安装与升级

1. 停止插件并备份完整数据目录，更新至 2.12.0 后重新启动 AstrBot，并重新打开插件视图。
2. 无需数据库迁移；首次启动自动创建 livingmemory_graph_nodes_bigram_fts 与 graph_entries.edge_id 索引，并回填现有图节点。
3. 大库首次升级启动会多花几秒建索引，属一次性成本；后续启动无额外开销。

## 2.11.0 · 2026-11-12

2.11.0 扩展了记忆的使用边界：新增外部记忆 API 与 MCP 桥接、版本化用户档案、请求级召回追踪、诊断面板、频道公共记忆与 LLM Provider 回退链，默认外观改为 Liquid Glass，并恢复全量图谱的完整返回。新能力默认保守，外部 API 与频道记忆默认关闭，追踪默认只留在内存；公开命令与既有配置兼容，无需数据库迁移。

[下载 2.11.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.11.0)

### 本次更新

- **外部记忆 API**：本机 HTTP 接口支持健康检查、人格列表、召回、写入（`idempotency_key` 幂等）、单条读取与软归档；Key 仅存哈希，支持读/写权限、人格与作用域限定和每分钟限流，审计写入 `external_api_audit.jsonl`；提供 `/lmem apikey` 命令与零依赖 MCP bridge（`search_memory`、`save_memory`、`list_personas`）。默认关闭。
- **用户档案**：按作用域与人格维护 `basic` / `preferences` / `status` / `task_preferences` 四区档案，带版本历史与待确认候选；Dashboard 可浏览、编辑、删除与审核，注入上限 300 字符且不占召回名额。
- **召回追踪**：记录各检索路线的候选与耗时、过滤原因与最终注入规模；`/lmem trace` 与「诊断」页可查，并支持记忆血缘（来源消息、取代链、图关联）。
- **诊断面板**：新增「诊断」页，集中展示召回追踪、频道记忆、外部 API Key 与审计、LLM 用量与回退链。
- **频道公共记忆**：群聊可开启频道作用域，群内总结进入频道池，群聊召回联合个人与频道作用域并保留保底槽位；默认关闭，不迁移已有数据。
- **Provider 回退**：新增有序备用 Provider 链与单 Provider 调用超时，主 Provider 超时、限流、5xx 或鉴权失败时自动切换；`/lmem status` 与诊断页显示回退次数。
- **外观与图谱**：默认外观改为 Liquid Glass（浮动玻璃导航、连续圆角、大幅 2D 图谱区），原有风格仍可切换；全量图谱恢复包含归档记忆与关系、不再截断，3D 星系布局恢复。
- **修复**：外部 API 路由分发、Key 吊销 POST 别名、外部 API 禁用态展示、响应式控件图标与全量图谱加载确认。

### 行为变化

- 默认外观变为 Liquid Glass；原 Editorial（原野）风格仍保留在「外观与主题」中。
- 用户档案默认启用，总结会生成档案并注入不超过 300 字符；可在 `profile_settings.enabled` 关闭。
- 召回追踪默认启用，但只保留最近 50 条在内存、不保存查询原文；需要落盘时开启 `trace_settings.persist_enabled`。
- 全量图谱恢复完整返回（含归档记忆与关系、不按节点/关系数截断）：这是对 2.10.0 行为的撤回，大库首次加载更慢，仍保留二次确认与取消。
- 外部记忆 API 与频道公共记忆默认关闭；开启外部 API 会在本机启动独立 HTTP 监听（默认 `127.0.0.1:7801`）。
- 新增数据表以幂等 `CREATE TABLE IF NOT EXISTS` 创建，升级自动完成，无需迁移。

### 验证

后端测试 1,600 项、前端测试 203 项通过；Ruff、Dashboard 产物检查（首屏 gzip 80,297 B，预算 81,920 B）与 VitePress 构建通过。

### 安装与升级

1. 停止插件并备份完整数据目录，更新至 `2.11.0` 后重新启动 AstrBot，并重新打开插件视图。
2. 无需数据库迁移；首次启动会自动创建 `memory_profiles`、`memory_profile_history`、`external_api_keys`、`external_api_idempotency` 四张新表。
3. 如不需要用户档案，关闭 `profile_settings.enabled`；不需要追踪时关闭 `trace_settings.enabled`。
4. 需要外部 Agent 读写记忆时，开启 `external_api.enabled`，用 `/lmem apikey create` 创建 Key，并按[外部记忆 API](/external-api)配置 MCP bridge。
5. 全量图谱仍保留加载确认；大库日常浏览建议使用默认受限子图。

## 2.10.0 · 2026-11-09

2.10.0 修正召回噪声与记忆保留策略，降低总结与注入成本，补齐数据体检、质量评测与工程门禁，并修复工具调用轮次丢失、全量图谱失控与备份无限增长等问题。多项默认值有调整，升级前请阅读下方“行为变化”。

[下载 2.10.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.10.0)

### 本次更新

- **记忆召回**：默认相似度门槛 0.45、近期槽位默认关闭、注入预算 3000/400；总结模板压缩约 70%，无关记忆不再大量注入。
- **生命周期**：清理默认改为归档（120 天/重要性 0.25），衰减 0.005、保护阈值 0.6；新增 supersede 数据通路；解析失败与低质量总结不再入库。
- **成本与性能**：仅瞬时错误才重试、反思路并发上限 2、写入复用 embedding；BM25/原子检索连接复用；Atom FTS、networkx 与 FAISS 启动问题修复；新增可选 builtin 分词器。
- **运维诊断**：新增 `/lmem diag` 与 `/lmem diag compact`；未就绪时页面快速失败并显示横幅；备份启动时自动清理（保留最近 2 份版本备份、总量 512 MB）。
- **图谱与界面**：全量图谱排除归档并限制 5000 节点/20000 关系，前端增加确认、进度与取消；首屏 gzip −15.2%，设置页与可访问性改进。
- **工程化**：main.py 覆盖率 97%、后端覆盖率 86%；新增召回质量离线评测与 coverage/docs CI 门禁；依赖补上界并声明宿主版本范围。

### 行为变化

- 低重要性记忆默认归档而非删除；召回门槛与近期槽位默认值变化，可通过配置回退。
- 全量图谱不再显示归档记忆，超限会截断并提示；工具调用轮助手文字开始入库。
- 升级后首次启动会清理历史备份，请先手动备份完整数据目录；切换 builtin 分词器后需重建索引。
- 自主回忆默认预算收紧为每请求 3 次调用/6000 字符；会话空闲约 60 分钟后下一轮会补一次总结。

### 验证

完整后端测试 1,375 项、前端测试 179 项通过，覆盖率 86%；Ruff、Dashboard 产物检查、VitePress 构建与文档检查通过。

### 安装与升级

1. 停止插件并手动备份完整数据目录（本版本会开始自动清理旧备份）。
2. 更新至 `2.10.0` 后重新启动 AstrBot，并重新打开插件视图；无需数据库迁移。
3. 如召回结果变少，可把 `recall_engine.min_similarity_for_retrieval` 调回 `0`、`recent_memory_count` 调回 `2` 后观察。
4. 如切换到 `builtin` 分词器，执行一次 `/lmem rebuild-index`；默认 `jieba` 无需重建。
5. 运行 `/lmem diag` 可查看数据库、备份与索引状态；`/lmem diag compact` 可压缩数据库文件。

## 2.9.2 · 2026-11-09

2.9.2 收敛插件内部模块结构并修复 Docker Desktop 共享挂载上 SQLite WAL 不可用导致的记忆写入失败。命令、配置项、页面 API、Agent 工具与数据库结构保持不变，无需迁移数据库。

[下载 2.9.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.9.2)

### 本次更新

- **Docker/WAL 回退**：数据库目录位于 Docker Desktop 宿主盘 bind mount（9p/drvfs、gRPC-FUSE、virtiofs）或网络共享时，SQLite 无法可靠映射 WAL 的 `-shm` 共享内存索引，新建连接会报 `SQLITE_IOERR`（`disk I/O error`），记忆写入随之中断。现在启动时识别挂载类型并探测 WAL，不可用时自动把已有 WAL 库安全转回 rollback journal 并提示迁移数据目录；迁移到 Docker 命名卷或本地磁盘后自动恢复 WAL。见 [#398](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/398)。
- **连接策略**：journal mode 在启动期对每个库设置一次，BM25、原子、图谱与会话存储的热路径连接只设置 `busy_timeout`，避免新连接在并发提交时立即返回 `database is locked`。
- **旧平台导入**：导入或迁移的记忆会把已停用的平台前缀重映射为当前平台标识，旧数据导入后仍能按会话召回。见 [#396](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/396)。
- **内部重构**：合并拆散的存储与处理器模块，`MemoryEngine` 按职责拆分，初始化器 3 个文件收敛为 2 个，页面路由改为声明式注册，删除未使用导出与死代码，生产 Python 代码减少约 1,849 行；检索写入并入引擎写事务，CI 增加 Ruff 门禁，3D 图谱场景改为懒加载。见 [#396](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/396)。

以上改动由 [@lxfight](https://github.com/lxfight) 贡献。最新完整测试：后端 1,210 项、前端 150 项通过；新增回归覆盖文件系统 WAL 探测与回退转换、热路径连接策略和旧平台前缀导入。

### 安装与升级

1. 停止插件并备份完整数据目录，更新至 `2.9.2` 后重新启动 AstrBot 并重新打开插件视图。无需数据库迁移。
2. 数据目录位于 Docker Desktop 宿主盘 bind mount 或网络共享时，启动日志会提示回退 rollback journal；把 `/AstrBot/data` 迁移到 Docker 命名卷或本地磁盘后会自动恢复 WAL。
3. 配置存在非法值时，本版本启动会直接失败并给出 `ConfigurationError`，请修正后再启动；旧注入方式配置值仍可读取，设置页统一为 `extra_user_content`。
4. [#345](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/345) 的 `unable to open database file` 是文件打开失败，与本版本处理的 `disk I/O error` 仍属两类问题，保持开放。

## 2.9.1 · 2026-11-05

2.9.1 修复记忆注入缺少参与者稳定标识，以及定时任务、后台任务等合成唤醒混入真实对话记忆的问题。无需迁移数据库或调整配置。

[下载 2.9.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.9.1)

### 本次更新

- **参与者稳定标识**：注入文本的 `Participants` 行优先读取 `participant_identities`，按“昵称#账号后四位”渲染，同名用户可区分、改名后仍能认出是同一人；账号只保留尾四位。机器人自身显示为“我”，无身份记录的旧记忆沿用昵称列表。修复 [#388](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/388)，见 [#391](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/391)。
- **反思窗口来源**：定时任务、后台任务与插件唤醒不再写入会话历史，不会进入反思窗口，也不改变消息总数、总结游标和未总结轮数。新版 AstrBot 的 `agent_wakeup` 事件与 4.29.4 及更早的 `cron` 平台事件都会被识别并跳过。修复 [#389](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/389)，见 [#392](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/392)。

以上改动由 [@lxfight](https://github.com/lxfight) 贡献。最新完整测试：后端 1,211 项、前端 150 项通过；新增回归覆盖同名/改名参与者与两类合成唤醒来源。

### 安装与升级

1. 停止插件并备份数据目录，更新至 `2.9.1` 后重新启动 AstrBot 并重新打开插件视图。无需数据库迁移或配置调整。
2. 修复只作用于升级后新产生的消息；之前已写入会话历史的定时任务/后台任务记录仍会保留，可按需清理或重新总结。
3. [#345](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/345) 的数据库文件打开失败仍需新增诊断日志定位，保持开放。

## 2.9.0 · 2026-11-03

2.9.0 新增适配器互通与旧记忆归属迁移，并修复反思积压、消息裁剪和整合隔离问题。已有向量与文档 ID 保留，无需重新生成 Embedding。

[下载 2.9.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.9.0)

### 本次更新

- **适配器互通**：按实例选择共享范围，继续叠加会话、用户作用域和人格过滤。旧数据自动恢复可识别的归属，来源不明的记录可在设置页分配或整体转交；迁移前备份 SQLite 库。见 [#384](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/384)。
- **有界总结与保留**：每段最多 `max_messages_per_segment` 条消息，默认 120；按原有片段预算连续消费积压。总结游标为 0 时仍执行 `max_messages_per_session` 硬上限，先清理已总结消息，不足时淘汰最旧未总结缓存并警告。
- **游标和整合**：读取快照时协调头部裁剪，按消息 ID 与时间戳提交游标；重试不越过后续片段。整合与反思的写入互斥，LLM 推理保持并行；会话整合也保留人格与适配器归属。见 [#386](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/386)。

以上改动由 [@lxfight](https://github.com/lxfight) 贡献。最新完整测试：后端 1,203 项、前端 150 项通过；适配器迁移、真实 SQLite/FAISS、裁剪并发和 Chrome 多尺寸操作均有验证。

### 安装与升级

1. 停止插件并备份完整数据目录。若要保留全部未总结原文，先提高 `max_messages_per_session` 或导出历史；硬上限可能淘汰尚未形成记忆的内容。
2. 更新至 `2.9.0`，重新启动 AstrBot 并重新打开插件视图。设置互通名单后，未选中和新加入的实例各自隔离；会话隔离开启时，不同实际会话仍然隔离。
3. 旧记录归属变更不改写 `session_id`。手动批量转交前，暂停相关适配器并等待总结结束；无法唯一恢复来源的旧记录需要显式分配。
4. [#345](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/345) 的数据库文件打开失败仍需新日志定位，保持开放。

## 2.8.4 · 2026-11-01

2.8.4 修复 3D 图谱加载，完善 SQLite 打开错误的诊断信息，并明确时间戳写入错误的宿主升级方法。无需修改插件配置或迁移数据库。

[下载 2.8.4](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.8.4)

### 本次更新

- **3D 加载**：沿用宿主改写后的鉴权地址并在打开页面时预加载模块；场景按需创建，离页时释放资源。修复 [#371](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/371)，见 [#378](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/378)。
- **SQLite 诊断**：访问统计写入失败时记录数据库路径、原生及扩展错误码、错误名称和完整堆栈。见 [#380](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/380)；[#345](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/345) 的打开失败根因仍需新增日志确认。
- **时间戳指引**：旧版宿主遇到 SQLModel 时间类型变更导致写入失败时，升级 AstrBot 至 4.29.0 或更高版本。见 [#379](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/379) 和上游 [#10211](https://github.com/AstrBotDevs/AstrBot/pull/10211)。

以上改动由 [@lxfight](https://github.com/lxfight) 贡献。功能 PR 的完整 CI 已通过，最新后端 1,174 项、前端 149 项测试通过；Chrome 沙盒已验证令牌过期后切换 3D、资源释放和重建。

### 安装与升级

1. 保留数据和配置，更新至 `2.8.4` 后重新启动 AstrBot，关闭并重新打开插件视图。
2. 出现时间戳写入错误时，同时升级宿主至 4.29.0 或更高版本；无需重新生成嵌入。
3. 若管理接口均提示“未找到该路由”，请确认运行环境已安装 `networkx`。依赖清单已声明 `networkx>=3.0`；可在 AstrBot 根目录使用运行 AstrBot 的 Python 环境执行：

```bash
python -m pip install -r data/plugins/astrbot_plugin_livingmemory/requirements.txt
```

## 2.8.3 · 2026-11-01

2.8.3 是维护版本，修复依赖缺失导致管理接口未注册、失效原子内容经旧摘要重新注入的问题，并降低大规模图谱的浏览器内存占用。无需修改配置或迁移数据库。

[下载 2.8.3](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.8.3)

### 本次更新

- **依赖与接口**：补齐直接使用的 Python 依赖，让页面 API 导入异常交由 AstrBot 处理，移除失败后跳过注册的分支。见 [#376](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/376)，由 [@lxfight](https://github.com/lxfight) 贡献。
- **生命周期**：普通召回和 Agent 召回注入时使用已筛选的有效原子内容，避免父记忆旧摘要和关键事实重新带入过期、遗忘或被替代的内容。见 [#369](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/369)，由 [@Ichooooooo](https://github.com/Ichooooooo) 贡献。
- **图谱性能**：收敛常驻边字段、按需构建索引，离开 3D 图谱时释放 GPU 与 Worker 资源，移除重复统计请求；无关系边节点仍保留来源记忆。见 [#372](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/372)，由 [@lxfight](https://github.com/lxfight) 贡献。

### 验证

合并验证的 CI 通过：后端 1,173 项、前端 149 项测试。原性能 PR 在同一台设备的 10,068 节点 / 200,068 条关系快照上，测得 2D 加载后 JS 堆内存从 144.1 MB 降至 47.0 MB；实际效果随设备和数据变化。

### 安装与升级

1. 保留插件数据和配置，更新代码后重新启动 AstrBot，再强制刷新管理页面，确认版本为 `2.8.3`。
2. 若仍提示缺少 Python 库，在 AstrBot 根目录使用运行 AstrBot 的同一 Python 环境执行以下命令，再重新启动：

```bash
python -m pip install -r data/plugins/astrbot_plugin_livingmemory/requirements.txt
```

3. 发布包包含离线前端资源，无需重新生成嵌入；返回大型 3D 图谱时会重新执行布局。使用 Git 安装时，在干净工作目录执行：

```bash
git fetch origin --tags
git switch --detach 2.8.3
```

## 2.8.2 · 2026-10-28

2.8.2 完善 3D 星系视图：加权社区、有厚度的旋臂、稳定运动、分层关系与星尘，并修复大图中的精准选点和细节展开。无需配置变更、数据库迁移或新增运行时依赖。

[下载 2.8.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.8.2)

### 本次更新

- **社区与形态**：按作用域计算加权 Louvain 社区，依真实关联安排远近；大社区沿厚旋臂展开，小社区与孤立节点呈星团分布，分支和末端不再集中到固定球壳。
- **稳定运动**：保留 Worker 初始形态，结合星系慢旋转与有界局部引力；悬停/聚焦时暂停该星系整体旋转，恢复时保留状态。
- **关系与光效**：总览显示社区主干，靠近后展开内部骨架，选中时显示直接关系；完整模式保留全部边。星尘仅提供氛围，每条高价值来源优先以总结节点呈现脉冲效果。
- **交互与工具**：按屏幕位置精准选点，细节跟随正在查看的中心；新增手动视觉数据生成脚本，默认 10,000 节点/200,000 条关系/1,200 条归档合成记忆，每次运行继续追加。

### 验证

- 全量 CI：后端 1,161 项、前端 147 项测试通过；功能 PR [#366](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/366) 的 CI 通过。
- Dashboard 和文档构建通过；同等沙盒中验证运动、实际选点、聚焦、缩放、手机尺寸、暂停与前后台切换，八种外观/明暗组合的详情保持可读。本机合成 10,000 节点/200,000 条关系完整模式约 25 FPS，表现随设备和数据变化。

### 安装与升级

1. 保留现有数据与配置，从发布页下载 **Source code (zip)** 并替换代码。
2. 重载插件并强制刷新管理页面，确认版本为 `2.8.2`。本次包含后端社区字段，需同步加载新前后端；减少动态效果开启时，可点击「继续运转」。
3. 发布包包含离线前端资源；视觉测试数据仅通过手动运行脚本追加，已有测试数据可用会话 `livingmemory:visual:galaxy` 筛选并加载全量图谱。
4. 使用 Git 管理插件时，在干净工作目录切换标签：

```bash
git fetch origin --tags
git switch --detach 2.8.2
```

## 2.8.1 · 2026-10-28

2.8.1 完善 3D 记忆图谱的空间布局、动态效果与阅读交互，加入分层引力运动、恒星辉光和高价值脉冲，并修复聚焦旋转中心及详情主题冲突。无需配置变更或数据库迁移，无新增运行时依赖。

[下载 2.8.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.8.1)

### 本次更新

- **引力与层级**：按记忆类型和真实关联选择引力源，同一星系保持一致旋转方向；展开内部层级并收紧外围末端节点，持续运动时仍保留三维纵深和内外层顺序。
- **恒星与脉冲**：代表节点带有辉光，来源记忆重要性达到 8/10 的事实或总结呈现脉冲光晕和旋转光束。
- **聚焦与主题**：围绕实际选择坐标旋转，投影为详情面板留白；3D 详情、编辑字段和迷你图谱使用统一深色配色，返回 2D 时恢复原主题。总览与选中关系线更清晰。
- **大图性能**：引力计算量随节点数线性增长，关系共享位置缓冲且不重建索引；暂停、悬停/聚焦冻结、减少动态效果与离页停止计算均可用。

### 验证

- 后端 1,155 项、前端 136 项测试通过；功能 PR [#361](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/361) 的 CI 通过。
- Dashboard 和文档构建通过；浏览器沙盒验证覆盖运动、聚焦、缩放、手机尺寸及前后台切换。本机合成 5,000 节点/100,000 条边约 26 FPS，真实数据和不同设备的表现可能不同。

### 安装与升级

1. 保留现有数据和配置，从发布页下载 **Source code (zip)** 并替换插件代码。
2. 重载插件并强制刷新管理页面，确认版本为 `2.8.1`。系统开启“减少动态效果”时，可在 3D 图谱中点击「继续运转」主动开启动画。
3. 发布包已包含离线前端资源，使用插件无需安装 Node.js；修改前端源码后再执行 `npm ci` 和 `npm run build:dashboard`。
4. 使用 Git 管理插件时，在干净工作目录切换标签：

```bash
git fetch origin --tags
git switch --detach 2.8.1
```

## 2.8.0 · 2026-10-28

2.8.0 新增独立的暖光 3D 图谱：点击节点时镜头平滑靠近，并可查看关联记忆；支持搜索、记忆定位及 2D/3D 选择同步。GPU 批量绘制与独立 Worker 布局支持大规模图谱，固定数量的全量截断已移除。无需配置变更或数据库迁移。

[下载 2.8.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.8.0)

### 本次更新

- **独立视觉与交互**：3D 视图采用暖光空间，提供旋转、平移、缩放、点击变焦和关联记忆；隐藏额外标题、统计栏及重复元信息。
- **大图性能**：GPU 批量绘制节点和索引关系，Worker 运行三维布局，静止或离页后停止绘制；结构概览和「全部关系」可切换。
- **宿主兼容**：Worker 内嵌为 Blob，适配 AstrBot 的 sandbox iframe，修复来源为 `null` 时无法创建 Worker 的问题。
- **社区入口**：QQ 一群 953245617 已满，新二群为 **1129994749**。

### 验证

- 后端 1,155 项、前端 115 项测试通过；功能 PR [#353](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/353) 的 CI 通过。
- Dashboard 和文档构建通过；浏览器沙盒验证覆盖点击变焦、触摸操作、记忆定位及合成大图，最高 5,000 节点/100,000 条边。真实数据及不同设备的表现可能不同。

### 安装与升级

1. 保留现有数据与配置，从发布页下载 **Source code (zip)** 并替换插件代码。
2. 重载插件并强制刷新管理页面，确认版本为 `2.8.0`，然后在图谱页切换「3D 空间」。
3. 发布包包含完整的离线前端资源，使用插件无需安装 Node.js；修改前端源码后再执行 `npm ci` 和 `npm run build:dashboard`。
4. 使用 Git 管理插件时，在干净工作目录切换标签：

```bash
git fetch origin --tags
git switch --detach 2.8.0
```

## 2.7.3 · 2026-10-26

2.7.3 是运行时修复版本，修复 SQLite 写事务异常后持续占锁与反思窗口积压无法在一次触发内消化的问题，并适配 AstrBot 4.27.3+ 的异步 Provider 与 Plugin View API。不引入新的运行时依赖，也没有强制迁移步骤；作为稳定版，它会正常参与 AstrBot 的版本更新提示。

[下载 2.7.3](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.3)

### 本次更新

- **SQLite 写锁恢复**：写事务异常、取消或提交失败时立即回滚，复用连接前清理残留事务；修复未提交写事务长期占锁、其他连接持续收到 `database is locked` 的问题。([#348](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/348))
- **反思积压一次消费**：新增 `reflection_engine.max_segments_per_run`（默认 10，范围 1-50）；单次后台任务从最老片段开始连续消费，直到积压清空或达到预算，每段独立保存来源窗口并推进游标。([#349](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/349))
- **AstrBot API 自适应**：AstrBot 4.27.3+ 优先使用异步 Provider 接口，旧版自动回退；Dashboard 优先使用 Plugin View 桥接，旧版 Pages 保持可用。最低兼容版本仍为 4.24.2。([#350](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/350))

### 验证

- 后端 `pytest` 1,154 项、前端 110 项全部通过，CI 通过。
- Dashboard 构建产物与源码一致，VitePress 文档构建通过；`git diff --check` 通过。

### 升级说明

1. 无需修改配置，也没有强制迁移步骤。
2. 跨天或长空闲较多、反思积压明显的会话可通过 `reflection_engine.max_segments_per_run` 调整单次消费上限；默认值 10 已覆盖大多数场景。
3. AstrBot 4.24.2 及以上均可直接升级：4.27.3+ 使用异步 Provider 接口，旧版本自动回退同步接口。
4. `unable to open database file` 属于 SQLite `SQLITE_CANTOPEN`，不由本次写锁修复覆盖；若升级后仍出现，请提供数据库路径、目录权限、磁盘状态与杀毒软件/同步盘信息。

### 安装与升级

1. 停止 AstrBot，备份插件代码、插件数据目录及配置。
2. 从发布页下载 **Source code (zip)**，解压到 `data/plugins/astrbot_plugin_livingmemory`，保留原数据与配置。
3. 启动或重载 AstrBot，确认插件版本为 `2.7.3`，打开 `插件 → LivingMemory → Views → dashboard`；旧版 AstrBot 中该入口显示为 Pages。
4. 通过 Git 管理插件代码时，可在干净工作目录切换标签后启动：

```bash
git fetch origin --tags
git switch --detach 2.7.3
```

## 2.7.2 · 2026-10-26

2.7.2 是文档补丁版本，让 README 与文档站完整说明嵌入模型和免费 BGE-M3 的配置方法。不修改运行时逻辑，无新增依赖和强制迁移步骤；作为稳定版，它会正常参与 AstrBot 的版本更新提示。

[下载 2.7.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.2)

### 本次更新

- **嵌入模型科普**：新增中英文「嵌入模型与 BGE-M3」页面，说明文本向量化、语义召回，以及索引和查询必须使用同一模型与维度的原因。
- **硅基流动 BGE-M3 配置**：补充免费 `BAAI/bge-m3` 的 API Key、API Base URL、模型 ID、1024 维设置与 AstrBot Provider ID 查找方式。
- **README 更新**：中英俄三份 README 增加免费嵌入模型章节和文档链接，仓库首页与插件市场可直接看到完整配置入口。
- **文档导航**：快速开始、配置参考和 VitePress 侧边栏加入新页面入口，新页面同时纳入中英文 parity 测试。

### 验证

- 后端 `pytest` 1,145 项全部通过；本版本无运行时行为变更。
- VitePress 文档构建通过；README 契约与中英文档 parity 测试 8 项通过。

### 升级说明

1. 无需修改配置，也没有强制迁移步骤。
2. 已在 2.7.1 中配置好 Embedding Provider 的用户可直接升级；尚未配置的用户可按新文档使用免费 `BAAI/bge-m3`。
3. 2.7.2 发布时为稳定版；历史预发布版本仍保留在 Releases 页面。

### 安装与升级

1. 停止 AstrBot，备份插件代码、插件数据目录及配置。
2. 从发布页下载 **Source code (zip)**，解压到 `data/plugins/astrbot_plugin_livingmemory`，保留原数据与配置。
3. 启动或重载 AstrBot，确认插件版本为 `2.7.2`，打开 `插件 → LivingMemory → Pages → dashboard`。
4. 通过 Git 管理插件代码时，可在干净工作目录切换标签后启动：

```bash
git fetch origin --tags
git switch --detach 2.7.2
```

## 2.7.1 · 2026-10-22

2.7.1 是 2.7.0 之后的补丁版本，聚焦配置体验与重复记忆：把高级配置从 AstrBot 插件配置页迁移到 Dashboard「设置」页（常用设置 + 5 类折叠分组），并新增写入时近重复合并。不引入新的运行时依赖，也没有强制迁移步骤；稳定版会正常参与 AstrBot 的版本更新提示。

[下载 2.7.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.1)

### 本次更新

- **配置页精简**：AstrBot 插件配置页只保留模型 Provider（含必填 Embedding Provider ID）与回复语言；召回、反思、图谱、整合等高级配置迁移到 Dashboard。
- **Dashboard 设置页**：顶部 8 个常用设置，其余按「记忆生成与生命周期、召回与工具、图谱与原子、访问与隔离、系统与维护」5 类折叠；支持搜索、一键展开/收起与四语字段说明。
- **写入时近重复合并**：同会话/人格内相似度达到阈值（默认 0.92）的总结记忆合并到已有记忆，保留主题、关键事实、原子与来源消息；失败时回退为新增。
- **Embedding Provider 说明修正**：明确必须显式填写；留空只回退到第一个可用 Provider，启动日志会输出 warning，避免向量/图索引初始化失败。

### 验证

- 后端 `pytest` 1,145 项、前端 109 项全部通过；CI 通过。
- 版本一致性与中英文档 parity 守卫通过；Dashboard 构建产物与源码一致。

### 升级说明

1. 无需修改配置，也没有强制迁移步骤。
2. 若尚未填写 Embedding Provider ID，请先在 AstrBot「LLM 配置」中启用后填写，否则向量/图索引可能初始化失败。
3. 保存 Dashboard 设置后重载插件，使初始化阶段读取的配置生效；近重复合并等运行时选项即时生效。
4. 旧记忆需要补图数据时可执行 `/lmem rebuild-graph`；更换 Embedding 模型后执行 `/lmem rebuild-index`。
5. 2.7.1 发布时为稳定版；历史预发布版本仍保留在 Releases 页面。

### 安装与升级

1. 停止 AstrBot，备份插件代码、插件数据目录及配置。
2. 从发布页下载 **Source code (zip)**，解压到 `data/plugins/astrbot_plugin_livingmemory`，保留原数据与配置。
3. 启动或重载 AstrBot，确认插件版本为 `2.7.1`，打开 `插件 → LivingMemory → Pages → dashboard`。
4. 通过 Git 管理插件代码时，可在干净工作目录切换标签后启动：

```bash
git fetch origin --tags
git switch --detach 2.7.1
```

## 2.7.0 · 2026-10-21

2.7.0 稳定版发布，整合 2.7.0-beta.1 至 `beta.4` 的全部改动。管理面板重做、召回质量、注入规范化、记忆生命周期、热路径性能与日语支持均进入稳定通道；稳定版不是预发布版本，会正常参与 AstrBot 的插件版本更新提示。不引入新的运行时依赖，无强制迁移步骤，现有配置可直接沿用。

[下载 2.7.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.0)

### 本版本包含

- **管理面板**：记忆来源与写入动机、召回路线分项得分、图谱与记忆双向联动、可重试错误状态和四种视觉风格。
- **召回质量**：分数级加权融合、候选扩展、跨路一致性奖励、中文 BM25 字符二元组与原子生命周期过滤。
- **一致性**：注入统一为 add-only 临时片段；WebUI 编辑/重试回滚对账、修订号与游标原子提交、失败补偿删除。
- **生命周期**：总结窗口按天/空闲切分、类型化原子 TTL 与衰减、整合回滚、归档可恢复、迁移前置备份。
- **性能与索引**：召回热路径解除 FAISS 落盘阻塞、写操作 journal 删除（单条写入 8→2 事务）、Dashboard 载荷瘦身、索引维护后台化与影子代际切换。
- **工程化与本地化**：CI 固定宿主版本、测试依赖锁定、版本与文档守卫、完整日语支持（命令回复、配置页、Dashboard）。

### 验证

- 后端 `pytest` 1,132 项与前端 107 项全部通过；CI 在固定宿主版本上运行。
- 中文与英文文档通过 parity 守卫；Dashboard 构建产物与源码一致。

### 升级说明

1. 无需修改配置，新增项均有默认值。
2. 升级后首次启动会自动补齐版本与索引信息；建议执行一次 `/lmem rebuild-index`，让旧记忆获得检索侧优化。
3. 召回默认值变化：`fusion_mode=score`、`fusion_bm25_weight=0.5`、`recall_candidate_multiplier=3`、`fusion_agreement_bonus=0.25`；设置 `fusion_mode=rrf` 可回到旧的排名级融合。
4. 插件最低要求 AstrBot 4.24.2；`@register` 已移除，元数据来自 `metadata.yaml`。
5. Dashboard 偏好（主题、明暗、语言）保存在浏览器本地，升级不受影响。

### 版本脉络

| 版本 | 重点 |
| --- | --- |
| 2.7.0-beta.1 | 管理面板视觉重做、图谱阅读稳定、编辑与导入流程 |
| 2.7.0-beta.2 | 记忆注入规范化（add-only），清理历史格式改写 |
| 2.7.0-beta.3 | 召回来源可见、分数融合与中文二元组、自主回忆 Beta |
| 2.7.0-beta.4 | 热路径性能、一致性加固、架构收敛、日语支持与载荷瘦身 |

### 安装与升级

1. 停止 AstrBot，备份插件代码、插件数据目录及配置。
2. 从发布页下载 **Source code (zip)**，解压到 `data/plugins/astrbot_plugin_livingmemory`，保留原数据与配置。
3. 启动或重载 AstrBot，确认插件版本为 `2.7.0`，打开 `插件 → LivingMemory → Pages → dashboard`。
4. 通过 Git 管理插件代码时，可在干净工作目录切换标签后启动：

```bash
git fetch origin --tags
git switch --detach 2.7.0
```

## 2.7.0-beta.4 · 2026-10-21

本次维护性预发布覆盖 PR 308–332（25 个合并请求）：召回与写入热路径性能、数据一致性加固、架构职责收敛，以及 Dashboard 载荷与日语支持。不引入新的运行时依赖，无强制迁移步骤，现有配置可直接沿用；稳定通道仍为 2.6.1。

[下载 2.7.0-beta.4](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.0-beta.4)

### 本次更新

- **召回更快**：FAISS 落盘改为读写锁，检索不再被整索引 flush 阻塞；LLM 钩子不再轮询初始化；启动索引读取移出事件循环；图路补齐反向边索引并复用只读连接；访问统计合并写；分词缓存与向量候选复用减少重复计算。
- **写入更省**：删除写操作 journal 与修复链（净减约 930 行），单条记忆写入事务从最多 8 个降为 2 个；批量删除补回提交边界，避免 `database is locked`。
- **数据更稳**：语义整合按 `(session_id, persona_id)` 分组、归档失败回滚；每日衰减只更新变化键、失败不再落日期标记；迁移前置备份并在失败时恢复；原子 FTS 补齐回填。
- **索引更可靠**：重建重试统一指数退避，移除限流字符串猜测；无法删除向量时归档标记 `needs_index_rebuild`，由启动校验重建清理幽灵向量。
- **前端更轻**：lucide 全量库替换为 21 个图标子集（约 -408 KB）；样式与脚本打包压缩，阻塞请求 14 → 5，CSS 85.9 KB → 69.2 KB；CSS 层叠安全去重。
- **架构与工程化**：写侧索引维护拆到 `MemoryIndexWriter`；reflection、`add_memory`、图快照三个大方法拆分为阶段方法；版本表与索引 DDL 单源化；CI 固定已验证宿主提交；测试依赖锁定；移除 `@register`；Dashboard 与配置页支持日语。

### 验证

- 后端 `pytest` 1,132 项全部通过，前端 107 项通过；CI 在固定宿主版本上通过。
- 新增文档中英 parity 守卫与版本一致性守卫，防止后续版本与文档漂移。

### 升级说明

1. 无需修改配置，新增项均有默认值。
2. 升级后首次启动会自动补齐索引与版本信息；索引较旧时可执行一次 `/lmem rebuild-index`。
3. 插件最低要求 AstrBot 4.24.2；`@register` 移除后依赖宿主自动识别继承 `Star` 的插件类。
4. Dashboard 偏好（主题、明暗、语言）保存在浏览器本地，升级不受影响。

### 本次重点 PR

| PR | 改动 | 作者 |
| --- | --- | --- |
| [#308](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/308) | 召回热路径解除 FAISS 落盘阻塞 | [@lxfight](https://github.com/lxfight) |
| [#309](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/309) | 图召回 I/O 优化与计时测试稳定化 | [@lxfight](https://github.com/lxfight) |
| [#310](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/310) | 整合、衰减与迁移可靠性加固 | [@lxfight](https://github.com/lxfight) |
| [#316](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/316) | 删除写操作 journal 与修复/重放链 | [@lxfight](https://github.com/lxfight) |
| [#317](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/317) | lucide 全量库替换为 21 图标子集 | [@lxfight](https://github.com/lxfight) |
| [#319](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/319) | Dashboard 样式与脚本打包压缩 | [@lxfight](https://github.com/lxfight) |
| [#321](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/321) | 移除废弃 `@register` 并固定 CI 宿主 | [@lxfight](https://github.com/lxfight) |
| [#323](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/323) | reflection 343 行主方法拆分 | [@lxfight](https://github.com/lxfight) |
| [#328](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/328) | 后端与配置页日语支持 | [@lxfight](https://github.com/lxfight) |
| [#329](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/329) | Dashboard 日语支持与语言菜单 | [@lxfight](https://github.com/lxfight) |

### 安装与升级

1. 停止 AstrBot，保留现有插件代码、插件数据目录及配置的备份。
2. 从测试版发布页下载 **Source code (zip)**，解压到 `data/plugins/astrbot_plugin_livingmemory`，保留原数据与配置。
3. 启动或重载 AstrBot，确认插件版本为 `2.7.0-beta.4`，打开 `插件 → LivingMemory → Pages → dashboard`。
4. 通过 Git 管理插件代码时，可在干净工作目录切换标签后启动：

```bash
git fetch origin --tags
git switch --detach 2.7.0-beta.4
```

## 2.7.0-beta.3 · 2026-10-20

本次预发布覆盖两个方向：管理面板从“展示数据”转为“支持判断”，召回链路的融合方式与索引质量同步提升；另有默认关闭的自主回忆 Beta 可选。本版不引入新的运行时依赖，也没有必须执行的迁移步骤，现有配置可直接沿用；稳定通道仍为 2.6.1。

[下载 2.7.0-beta.3](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.0-beta.3)

### 本次更新

**管理面板**

- 记忆列表标注每条记忆的写入方式（Agent 主动写入、导入、重新总结、自动总结），摘要质量偏低时单独标记；详情面板补充来源、`memorize_reason`，内容被编辑时显示原记忆 ID。
- 召回测试页按检索路线列出分项得分（文档关键词、文档向量、图关键词、图向量），并在结果头回显本次请求的 `k` 与会话过滤。
- 图谱与记忆列表双向打通：选中节点可列出关联记忆并直接打开，记忆详情提供「在图谱中定位」；节点详情改为非模态，可连续对比多个节点。
- 系统页与提示词页的请求失败改为页面内常驻提示并提供重试，取代一闪而过的 toast；常驻解释性文案已删除，改由控件状态与反馈表达。

**召回质量**

- 文档路融合由按名次等权改为按查询内归一化分数加权（`fusion_mode=score`，`fusion_bm25_weight=0.5`）。融合前每路候选由 `k` 扩大到 `3k`，两路均命中且名次接近的结果叠加一致性奖励（`fusion_agreement_bonus=0.25`）。
- BM25 在 jieba 词元之外索引并查询中文连续段字符二元组，短查询与店名、人名、型号等专有名词不再因索引侧与查询侧切词不一致而漏召回；英文与数字词元行为不变。
- 使用出厂默认参数、经真实检索链路（`MemoryEngine.search_memories()`，`k=10`）实测：中文评测集（1,211 问）MRR `0.86 → 0.95`、Hit@1 `0.79 → 0.93`；英文 LoCoMo（1,536 条带证据问答）MRR `0.66 → 0.73`、Hit@1 `0.53 → 0.62`。中文集为合成数据；LoCoMo 的记忆为原始会话文本，其绝对分数低于生产场景。

**自主回忆（可选 Beta）**

- 开启 `agent_tools.enable_agentic_recall_beta`（需同时开启 `agent_tools.enable_recall_tool`）后，模型可在单次请求内多轮检索：`recall_long_term_memory` 支持按当前发言人查经历、按事件时间范围过滤、排除已看候选与游标分页；新增 `read_memory_evidence`，按记忆 ID 读取有效事实与（整段原文对当前会话可见时）保留原文，事实与原文均以游标返回，截断后可精确续读。
- 单次请求共享三项预算：工具调用次数（`agentic_recall_max_calls`，默认 4）、累计工具耗时（`agentic_recall_time_budget_seconds`，默认 20 秒）与单次返回长度（`agentic_recall_max_result_chars`，默认 12000 字符）。预算耗尽后，模型基于已取得的证据作答。
- 回忆规则提示词以临时片段追加注入，不进入对话历史与插件消息库。关闭该开关时，工具注册、检索与提示词行为与 2.7.0-beta.2 一致。

**同时收录**

- 管理员专用遗忘工具（`agent_tools.enable_forget_tool`，默认关闭）：只做可逆归档，可从 Dashboard 恢复；单次条数与同会话冷却受限。
- `/lmem migrate-scope <target> [apply] [source]`：显式迁移既有记忆作用域，默认仅预览，`apply` 前自动备份数据库。
- `provider_settings.llm_stream_mode`（`auto`/`always`/`never`）：仅接受流式接口的 Provider 现在可用于记忆处理。
- 总结窗口按本地日期与长空闲切分，消息时间改用平台时间戳；会话库与 WebUI 编辑/重试回滚对账。
- FAISS 在非 ASCII 路径下改用纯 ASCII 临时目录写盘；修复多行 JSON 解析与总结提示词前缀缓存。
- 管理面板渲染、触摸、布局与编辑竞态修复；`vue` 3.5.44 与 `source-map-js` 1.2.2 安全更新；补充 zh-CN / ja-JP 插件本地化。

### 升级说明

- 现有配置无需修改，新增参数均有默认值。
- 召回默认值有变化：`fusion_mode=score`、`fusion_agreement_bonus=0.25`、`recall_candidate_multiplier=3`；如需保持旧行为，设置 `fusion_mode: rrf`。
- 如需让既有记忆获得字符二元组召回收益，执行一次 `/lmem rebuild-index`；新写入的记忆自动生效，重建期间召回保持可用。
- 面板偏好（主题、明暗、语言）保存在浏览器本地，升级不受影响。

### 已知限制

- 「全量图谱」模式下节点详情暂不列出关联记忆（该模式的快照不返回 entry 数据；受限概览与检索模式不受影响）。
- 中文评测集由模型生成，用于横向比较检索方案，不代表线上真实数据分布。
- 自主回忆为 Beta：真实模型下的工具调用采纳与端到端表现仍在验证中，开关默认关闭。

### 本次重点 PR

| PR | 改动 | 作者 |
| --- | --- | --- |
| [#274](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/274) | 可选自主多轮回忆 Beta：多轮检索、证据深读与单次请求预算 | [@Sisyphbaous-DT-Project](https://github.com/Sisyphbaous-DT-Project) |
| [#281](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/281) | 修复管理面板渲染、触摸、布局与编辑竞态 | [@lxfight](https://github.com/lxfight) |
| [#299](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/299) | 召回测试页展示检索路线分项得分 | [@lxfight](https://github.com/lxfight) |
| [#300](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/300) | 记忆来源与写入动机可见 | [@lxfight](https://github.com/lxfight) |
| [#301](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/301) | 图谱与记忆双向联动 | [@lxfight](https://github.com/lxfight) |
| [#302](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/302) | 图谱视觉编码自洽与稳定性 | [@lxfight](https://github.com/lxfight) |
| [#303](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/303) | 反馈与状态收敛，修正系统页与提示词页语义 | [@lxfight](https://github.com/lxfight) |
| [#304](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/304) | 清理死 i18n 键、被覆盖样式与装饰性文案 | [@lxfight](https://github.com/lxfight) |
| [#305](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/305) | 召回改为分数级加权融合并加宽候选 | [@lxfight](https://github.com/lxfight) |
| [#306](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/306) | 跨路线一致性奖励 | [@lxfight](https://github.com/lxfight) |
| [#307](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/307) | 中文 BM25 字符二元组 | [@lxfight](https://github.com/lxfight) |

完整变更记录（含此处未列出的修复与依赖更新）见 `CHANGELOG.md`。

### 安装与升级

1. 停止 AstrBot，保留现有插件代码、插件数据目录及配置的备份。
2. 从上方发布页下载 **Source code (zip)**，解压后将代码放到 `data/plugins/astrbot_plugin_livingmemory`；保留原有插件数据与配置，不要覆盖为空目录。
3. 启动或重载 AstrBot，在插件列表确认版本为 `2.7.0-beta.3`，再进入 `插件 → LivingMemory → Pages → dashboard`。
4. 如需让既有记忆获得字符二元组召回收益，发送 `/lmem rebuild-index`（分批执行，期间召回保持可用）。

通过 Git 管理插件代码时，可在干净的插件工作目录中切换到指定标签后启动 AstrBot：

```bash
git fetch origin --tags
git switch --detach 2.7.0-beta.3
```

## 2.7.0-beta.2 · 2026-09-16

本次为预发布测试版，覆盖 `2.7.0-beta.1` 之后的重构与行为规范收敛。稳定使用可继续选择 2.6.1。

[下载 2.7.0-beta.2](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.0-beta.2) · [稳定版 2.6.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.6.1) · [完整差异](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/compare/2.7.0-beta.1...2.7.0-beta.2)

### 这次更新了什么

- **记忆注入机制规范化，不再干预宿主对话历史**：为保持与 AstrBot 上游架构的长期兼容、适配其后续版本的技术演进，本版本对插件与 LLM 请求链路的交互方式进行了规范化收敛，收缩并移除了部分超出插件职责边界的非标准操作。记忆注入全面统一为 AstrBot 官方扩展点的追加式（add-only）写入：记忆以 `mark_as_temp` 临时片段追加到当前用户消息末尾，由 AstrBot 在保存对话历史时自动过滤，注入不写入对话历史、不影响前缀缓存。
- **移除历史格式归一化**：插件不再改写历史消息的 content 结构，消息格式保持 AstrBot 写入时的原样。
- **废弃非追加式注入方式**：`user_message_before`、`user_message_after`、`fake_tool_call`、`fake_tool_call_deepseek_v4`（含 `system_prompt`）已废弃，配置后自动回退至 `extra_user_content`，无需手动调整配置。
- **保留遗留残留清理**：`auto_remove_injected` 仅用于从请求上下文移除旧版本注入方式残留在历史中的片段，不触及用户自身的任何历史消息。
- **内部重构 (#268–#272)**：删除无效代码路径、页面 API 与整合管理器收敛至 MemoryEngine 公共 API、JSON 工具去重与 schema DDL 归一、召回作用域回退语义对齐、Mixin 契约改为类注解声明。

### 升级说明

- 旧配置中的注入方式无需手动调整，运行时自动回退；如需清理历史中以文本形式残留的旧注入片段，可执行 `/lmem cleanup`（伪造工具调用消息对会在每次请求时自动从上下文中移除）。

### 完整 PR 与作者

| PR | 改动 | 作者 |
| --- | --- | --- |
| [#268](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/268) | 移除死代码路径与未使用导出 | [@lxfight](https://github.com/lxfight) |
| [#269](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/269) | 页面 API 与整合管理器路由至 MemoryEngine 公共 API | [@lxfight](https://github.com/lxfight) |
| [#270](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/270) | JSON 工具去重，schema DDL 归一到单一来源 | [@lxfight](https://github.com/lxfight) |
| [#271](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/271) | 召回作用域回退与写入侧语义对齐 | [@lxfight](https://github.com/lxfight) |
| [#272](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/272) | Mixin 宿主契约声明为类注解 | [@lxfight](https://github.com/lxfight) |
| [#273](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/273) | 记忆注入规范化为 add-only，不再干预宿主对话历史 | [@lxfight](https://github.com/lxfight) |

### 安装与升级

1. 停止 AstrBot，保留现有插件代码、插件数据目录及配置的备份。
2. 从上方测试版发布页下载 **Source code (zip)**，解压后将代码放到 `data/plugins/astrbot_plugin_livingmemory`；保留原有插件数据及配置，不要将其删除或覆盖为空目录。
3. 启动或重载 AstrBot，在插件列表确认版本为 `2.7.0-beta.2`，再进入 `插件 → LivingMemory → Pages → dashboard`。
4. 旧配置中的注入方式会自动回退，无需手动调整；如需清理历史中以文本形式残留的旧注入片段，执行 `/lmem cleanup`。

通过 Git 管理插件代码时，可在干净的插件工作目录中切换到指定标签，再启动 AstrBot：

```bash
git fetch origin --tags
git switch --detach 2.7.0-beta.2
```

测试版在 GitHub 标记为 **Pre-release**，请使用指定标签；`releases/latest` 仍指向稳定版本。

## 2.7.0-beta.1 · 2026-09-07

本次为预发布测试版，覆盖正式版 **2.6.1** 之后的全部合并改动。稳定使用可继续选择 2.6.1；希望体验新界面和召回修复时，安装下面的测试版标签。

[下载 2.7.0-beta.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.7.0-beta.1) · [稳定版 2.6.1](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.6.1) · [完整差异](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/compare/2.6.1...2.7.0-beta.1)

### 这次更新了什么

- **四种主题**：Editorial、Studio、Paper、Terminal，各自支持浅色、深色和自动模式，选择保存在当前浏览器。
- **稳定阅读图谱**：放大、悬停或选择节点时暂停环境漂浮，标签优先级与碰撞区域保持稳定，减少密集文字闪烁和静止时的渲染开销。
- **清晰的管理流程**：先筛选、再选择、再操作；导入导出独立分组，导出范围明确，导入提供预检与确认。编辑关闭前检查未保存内容，保存期间防止重复提交和切换对象。
- **更可靠的召回与恢复**：新写入长记忆保留完整正文，作用域过滤先于结果限制，检索路由故障隔离，过期原子在缓存命中后仍会被过滤，图谱重建回滚保留待处理增量。
- **减少重复工作**：同次双路查询共享 Embedding，图路来源文档批量读取，FAISS 搜索在线程中执行；页面合并重复请求与滚动渲染，失败后给出重试入口。

历史已经被截断的正文无法由这次升级自动还原。图谱路使用记忆原子时只召回仍在生命周期内的事实。

### 完整 PR 与作者

以 Git 标签 `2.6.1` 为起点核对主分支提交，并按 GitHub PR 作者署名。

| PR | 改动 | 作者 |
| --- | --- | --- |
| [#259](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/259) | 召回、长正文存储与索引恢复修复；管理页面加载和移动端优化 | [@lxfight](https://github.com/lxfight) |
| [#260](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/260) | 四种可切换的管理界面主题 | [@lxfight](https://github.com/lxfight) |
| [#261](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/261) | 修复图谱放大后的标签闪烁 | [@lxfight](https://github.com/lxfight) |
| [#262](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/262) | 筛选、批量操作、导入和编辑的流程及并发保护 | [@lxfight](https://github.com/lxfight) |
| [#263](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/pull/263) | 测试版发布、完整 PR 署名、README 视觉更新与 VitePress 文档同步 | [@lxfight](https://github.com/lxfight) |

### 安装与升级

1. 停止 AstrBot，保留现有插件代码、插件数据目录及配置的备份。主题设置保存在浏览器，与数据备份分开。
2. 从上方测试版发布页下载 **Source code (zip)**，解压后将代码放到 `data/plugins/astrbot_plugin_livingmemory`；避免在插件目录内再嵌套一层带版本号的目录。保留原有插件数据及配置，不要将其删除或覆盖为空目录。
3. 启动或重载 AstrBot，等待依赖安装和初始化完成。在插件列表确认版本为 `2.7.0-beta.1`，再进入 `插件 → LivingMemory → Pages → dashboard`。
4. 刷新管理页面；若仍看到旧界面，强制刷新浏览器页面。按[快速开始](/guide/getting-started#验证是否工作)检查状态、写入和召回。

通过 Git 管理插件代码时，可在干净的插件工作目录中切换到指定标签，再启动 AstrBot：

```bash
git fetch origin --tags
git switch --detach 2.7.0-beta.1
```

测试版在 GitHub 标记为 **Pre-release**，请使用指定标签；`releases/latest` 仍指向稳定版本。Pages 管理界面需要 AstrBot 4.24.2 或更高版本。

### 测试重点与反馈

建议检查四种主题的明暗切换与刷新保持、密集图谱放大阅读、组合筛选、导入预检取消、未保存编辑保护，以及真实 Provider 下跨会话召回与长正文写入。可以在[问题反馈](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues/new/choose)中附上插件/AstrBot 版本、主题、浏览器、复现步骤和脱敏日志。

已有 Python 785 项与前端 55 项测试通过，并完成 VitePress 构建及模拟 AstrBot API 的浏览器回归。这些检查不替代真实模型服务与个人数据下的验证。

### 回到稳定版

停止 AstrBot，将插件代码换回 `2.6.1` 标签，再启动。若需要让数据也回到升级前的状态，请在停止 AstrBot 时恢复对应的数据和配置备份；升级之后新产生的记忆不在旧备份中。不要在运行期间直接覆盖数据库文件。

## 历史版本

完整历史见 [CHANGELOG](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/blob/master/CHANGELOG.md) 与 [GitHub Releases](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases)。

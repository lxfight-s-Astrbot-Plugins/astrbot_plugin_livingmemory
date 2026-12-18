# 模块迁移地图（v1.0，定稿候选）

> 等级：A 直接复用｜B 换依赖或 Adapter｜C 需重构｜D 可删除｜E 需进一步审计
> 依据：子代理 B 全量 grep（^from astrbot.）+ 15 个关键文件实读，file:line 证据见下；主架构师复核后定稿。

## 1. 宿主耦合总览（子代理 B 核实）
- **import 分布**：core/ 88 条、storage/ 7 条、根目录 3 个文件（main.py 5、service_protocol.py 1、contract 0）、scripts 0 条。
- **logger-only**（仅 from astrbot.api import logger）：storage 全部 7 个 DB 文件 + core 约 55 个文件（managers 全部 15、retrieval 7、processors 3、tools 4、page_api_modules 14、config_manager、usage_metrics、external_api、external_api_server、faiss_async_persist、i18n_backend、decay_scheduler、prompt_manager、conversation_models 等）。
- **真正的移植阻力（约 15 个文件）**：main.py、service_protocol.py、plugin_recall.py、event_handler.py、command_handler*（4）、astrbot_compat.py、passive_group_capture.py、event_handler_modules 若干、plugin_initializer.py、utils/__init__.py。
- **零 astrbot import 的干净文件**：memory_scope.py、text_processor、graph_extractor、atom_classifier、engine_context、agentic_recall_budget、vector_search、contract/*.pyi 等。

## 2. 特别核查项（关键触点收敛度）
| 触点 | 使用点数量 | 位置 |
| --- | --- | --- |
| sp（宿主 KV） | **仅 3 处 / 2 文件** | passive_group_capture.py:82,114；utils/__init__.py:75（get_persona_id） |
| current_message_event（宿主 contextvar） | **仅 1 处** | astrbot_compat.py:106-108 |
| FaissVecDB / embedding_storage / document_storage | 唯一 import 桥 | astrbot_compat.py:9,27-40,222；构造在 plugin_initializer*.py；引擎侧 getattr 鸭子类型（memory_engine.py:106,243-277 等） |
| unified_msg_origin（UMO 会话键） | 以 memory_scope.py 为核心（:45,:61-71,:215,:269,:274,:357 共 19 处）+ memory_engine_batch 32 处等 | 全库 scope 主键，需等价会话标识映射 |
| 对外接口层可剥离性 | 最佳 | memory_mcp_server.py 零依赖（A）；external_api_server.py 仅 logger + stdlib（A）；external_api.py 仅 logger（A）；service_protocol.py 唯一依赖 service_contract 装饰器（D）；contract/*.pyi 零依赖（A） |

## 3. 分级总表（v1.0）
| 模块 | 规模 | astrbot 依赖性质 | 等级 | 依据/动作 |
| --- | --- | --- | --- | --- |
| storage/ | 12 文件 / 5475 行 | 7 文件 logger-only；5 个零依赖 | **A** | 除 logger 一行外无宿主依赖（sqlite_connection.py:24、conversation_store.py:14） |
| core/managers/ | 18 / 8719 | 全部 logger-only；conversation_manager.py:21 另有 MessageType | **B** | FaissVecDB 全走 getattr 鸭子类型或构造注入（memory_engine.py:270、memory_engine_batch.py:275-315）→ 换向量 Adapter + logger 即可 |
| core/retrieval/ | 15 / 3777 | 7 个 logger-only；3 个摸 FaissVecDB 内部（embedding_storage.index、document_storage.get_session） | **B**（vector 三件套 C） | BM25/RRF/hybrid/dual_route 直接复用；vector_retriever/vector_search/graph_vector_retriever 需换自管向量库 |
| core/processors/ | 8 / 2629 | 全部 logger-only | **A** | 纯文本/图提取逻辑 |
| core/tools/ | 12 / 1973 | logger-only；memory_memorize_tool.py:10 另有 MessageType | **A/B** | MessageType 常量内联即可；方法体可平移为 MCP tool（M3） |
| core/event_handler_modules/ | 7 / 2256 | AstrMessageEvent/ProviderRequest/LLMResponse/MessageType（memory_recall.py:14-16、memory_reflection.py:14-15、group_capture.py:10-11） | **C→D** | 宿主聊天管线胶水；MCP 路线大多不需要；若保留需事件适配层 |
| core/memory_scope.py | ~400 行 | 零 astrbot（事件全鸭子类型 + 自有 ContextVar:28） | **A** | 注意：UMO 字符串约定原样保留，映射为 space |
| core/external_api.py | ~912 | 仅 logger:30 | **A** | 换 logger 即可；业务依赖 storage/external_api_store + 常量 |
| core/external_api_server.py | ~348 | 仅 logger:29 + stdlib http.server | **A** | 直接作为独立服务 HTTP 基座 |
| scripts/memory_mcp_server.py | ~360 | 零依赖（全文已读） | **A** | 作为 MCP 入口原型（升级协议，M3） |
| main.py | 659 | Star/Context/StarTools/filter/provider（:14-18） | **D** | 独立服务不需要 Star 壳；启动编排参考重写 |
| core/plugin_initializer*.py | 4 文件 | Context:12、FaissVecDB 懒加载+线程构造、get_all_embedding_providers | **C**（maintenance 变体 A） | 自管 provider 选择、数据目录与索引构造（plugin_initializer.py:327-346、plugin_initializer_faiss.py:182,241-252） |
| core/utils/ | 8 / 1094 | __init__.py:8,10,75（sp+Context）；formatting/stopwords 等 logger-only | **B/A** | get_persona_id 链路替换为本地会话配置；其余干净 |
| core/base/ | 6 / 545 | config_manager.py:8、usage_metrics.py:11 均 logger-only | **A** | |
| core/schedulers/ | 2 / 306 | decay_scheduler.py:13 logger-only | **A** | 保留调度语义 + 持久运行状态（M4） |
| core/models/ | 5 / 683 | conversation_models.py:13 logger-only | **A** | memory_atom 零依赖，TTL/衰减公式原样 |
| core/prompts/ | 2 / 283 | prompt_manager.py:16 logger-only | **A** | 抽为配置化模板 |
| core/page_api.py | ~762 | quart（:15）+ plugin facade（:41-58） | **C→D** | 独立服务用 external_api_server 覆盖同批路由 |
| core/page_api_modules/ | 16 / 3208 | import 侧仅 logger；运行期反向依赖重（settings_handler.py:53,59,208 等） | **C**（MCP 路线多可弃） | 14 个 handler 插到 plugin 对象 |
| service_protocol.py | 37 | service_contract:5 | **D** | 宿主服务注册专用；契约结构由 contract/*.pyi 保留 |
| contract/ | 1 个 .pyi | 零依赖 | **A** | 纯类型契约（MemoryHit）可作响应 schema |
| core/astrbot_compat.py | ~230 | astrbot.core 内部：FaissVecDB:9,38、current_message_event:106、Provider:27-29 | **B** | 设计良好：宿主触点全部收敛在此层，替换为自实现/stub |
| core/i18n_backend.py | ~200 | 仅 logger:11 + 自有 ContextVar | **A** | 可保留 |
| core/passive_group_capture.py | ~180 | sp:6 + AstrMessageEvent:7 + CustomFilter:8 + MessageType:9 | **C** | 纯宿主机制；独立服务无被动捕获概念 |

## 4. 结论与工作量分布
1. **宿主耦合面高度收敛**：sp 仅 3 处、current_message_event 仅 1 处、FaissVecDB 桥仅 1 处；约 60 个文件只差一行 logger import。
2. **三处集中工作量**：① astrbot_compat → plugin_initializer*（Faiss 与 provider 装配）C；② 检索层 vector 三件套换自管向量存储 C；③ 聊天管线层（main/event_handler/event_handler_modules/passive_capture）D 或事件适配。
3. **对外接口层几乎零改造**（external_api + HTTP server + MCP bridge + contract）——路线 A 最省力部分。

## 5. 未验证事项（子代理 B 标注）
- storage 中 5 个零 import 文件的具体文件名未逐一列出（本轮由主架构师在测试/迁移阶段补）。
- validators/（2 文件 logger-only 但摸 Faiss 内部）归入 B，未逐行看。
- main.py 659 行仅抽查关键区段；pages/ 前端不在范围。
- 与子代理 C（接口/测试）与阶段零报告的差异已在本表统一（以本轮实测为准）。

---

## 6. M0.1 修订：提取约束（W1 行为规范）
- **copy-on-extract**：新服务包从上游**复制**文件；**绝不移动/删除/修改**上游 storage/**、core/** 等目录（否则 AstrBot 插件 import 断开，违反 ADR-011 与工作原则 4）。
- 移植分支只新增目录（livingmemory/、tests_new/、docs/standalone/），不改动上游既有文件。
- 交付检查：在 AstrBot a5fc0af 环境下 `python -c "import astrbot_plugin_livingmemory"` 冒烟通过。
# 测试基线（v1.1 定稿）—— 环境、运行记录与归因

> 复现环境：Windows 11 / Python 3.14.2 / venv：D:\SQM\desktop\gowork\LM-MCP\.venvs\lm-standalone
> 数据来源：子代理 A（依赖与测试基线审计）+ 主架构师本机实跑与归因。全部只读，未改业务代码。

## 1. 官方 CI 基线（上游 .github/workflows/test.yml）
- 宿主：AstrBot（AstrBotDevs/AstrBot）@ a5fc0afea9277c586f21d366b618a239c438451d（v4.30.4 stable），插件放 AstrBot/data/plugins/astrbot_plugin_livingmemory。
- Python 3.12；Node 24（dashboard 资产用例，缺 node 则跳过）。
- 安装：AstrBot requirements + 插件 requirements + requirements-dev；npm ci。
- Lint：ruff check --target-version py310 + ruff format --check（官方支持面 3.10–3.12）。
- 测试：coverage run -m pytest；覆盖率门禁 84%（.coveragerc）。

## 2. 本机可重复环境（已建立）
```powershell
python -m venv D:\SQM\desktop\gowork\LM-MCP\.venvs\lm-standalone
$env:HTTP_PROXY=''; $env:HTTPS_PROXY=''; $env:NO_PROXY='*'
& .venvs\lm-standalone\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt coverage ruff
```
- 坑 1：本机 pip 默认继承系统/WinINET 代理（127.0.0.1:3067 未监听）→ 全量 ProxyError；必须清空 HTTP(S)_PROXY 并设 NO_PROXY=*。
- 坑 2：PowerShell 传空字符串参数会被丢弃（--proxy '' 会错位导致安装参数错乱），不要用该写法。
- 已装：pytest 9.1.1、pytest-asyncio 1.4.0、quart 0.23.1、aiosqlite 0.22.1、jieba 0.42.1、SQLAlchemy 2.1.10、numpy 2.5.5、pydantic 2.14.4、networkx 3.7、aiofiles 25.1.0、coverage 7.16.1、ruff 0.15.22。

## 3. 依赖矩阵（子代理 A）
| 依赖 | 约束 | 用途 | 代表 import 点 |
| --- | --- | --- | --- |
| networkx | >=3,<4 | 图谱 | core/page_api_modules/graph_handler.py:26 |
| jieba | >=0.42.1,<1 | 中文分词 | core/processors/text_processor.py:38 |
| aiofiles | >=23,<26 | 异步文件 IO | core/schedulers/decay_scheduler.py:77 |
| aiosqlite | >=0.20,<1 | SQLite 异步 | storage/conversation_store.py:12 |
| numpy | >=1.24,<3 | 数值/索引 | 生产 import 点未全量核验 |
| pydantic | >=2,<3 | 配置/工具模型 | core/base/config_validator.py:10 |
| quart | >=0.20,<1 | 宿主页面 API（独立服务 HTTP 基座用 stdlib，不依赖） | core/page_api.py:15 |
| sqlalchemy[asyncio] | >=2,<3 | 宿主 FAISS DocumentStorage | core/retrieval/vector_search.py:32 |
| pytest / pytest-asyncio | ==9.1.1 / ==1.4.0 | 测试 | tests/** |
| ruff / coverage | ==0.15.22 / ==7.16.1 | Lint / 覆盖率 | CI |
| pytz | >=2021.3,<2027 | 时区（测试） | tests/test_utils_extended.py:7 |

## 4. 测试运行记录（全部实跑）
| # | 环境 | 命令 | 结果 | 归因 |
| --- | --- | --- | --- | --- |
| 1 | 系统 Python（无依赖） | --collect-only | 1121/1123 收集（2 deselected），52 errors | 环境 |
| 2 | 系统 Python（无依赖） | 全量 | Interrupted，0 用例执行 | 环境 |
| 3 | 系统 Python | test_memory_atom.py -x | 15 passed / 1 error | 环境 |
| 4 | venv（全依赖） | 全量 | 11 收集错误（AstrBot 内部模块/faiss）→ 中断 | 环境 |
| 5 | venv（全依赖） | 全量 --continue-on-collection-errors | **1409 passed / 128 failed / 124 errors / 2 deselected（78–111s）** | 见 §5 |

## 5. 失败与错误归因（核心结论）
**根因单一：本机没有真实 AstrBot，测试桩不支持带参构造宿主类。** 证据链：
```
多测试 setup → tests/real_engine_support.py:103  provider = _DeterministicEmbeddingProvider()
           → tests/integration/test_real_db_end_to_end.py:42  super().__init__({"id":...,"type":...}, {})
           → TypeError: object.__init__() takes exactly one argument（桩 EmbeddingProvider 无 __init__）
```
| 类别 | 数量 | 归因 |
| --- | --- | --- |
| failed：EmbeddingProvider 桩构造 TypeError（:42） | 122 | **环境**（缺真实 AstrBot） |
| failed：FaissVecDB 桩不接受参数（test_memory_dedup.py:46 等） | 1 | **环境** |
| failed：ModuleNotFoundError（faiss / yaml / astrbot.core.provider.entities / astrbot.api.message_components） | 4 | **环境**（缺宿主依赖，含 PyYAML） |
| failed：Node 相关断言（node:internal/modules/package_json_reader） | 1 | **环境**（本机无 Node 24） |
| errors（setup/fixture，124） | 124 | **环境**：抽样 4/4 命中同一桩构造根因（real_engine_support.py:103 → :42） |
| **业务断言失败** | **0（已确认范围内）** | — |

结论：本地在无 AstrBot 条件下，**通过 1409、失败/错误全部可归因于环境**；未发现业务断言失败。

## 6. AstrBot 桩机制（tests/conftest.py）
1. 可选第三方兜底桩（conftest.py:47）：aiosqlite / jieba / pytz 缺失时注入最小桩。
2. AstrBot 全桩：真实 astrbot.api 或 FaissVecDB 不可导入时注入约 25 个模块路径（api/event/platform/provider/star、core.agent/config/star/provider/message.components/db 等）。
3. 局限（本次实测暴露）：桩类不支持带参构造与内部子模块（EmbeddingProvider(dict, dict)、FaissVecDB(...)、astrbot.core.provider.entities），故宿主耦合用例在本地必然失败——这是环境边界，不是被测代码缺陷。

## 7. Python 兼容性（子代理 A）
- 依赖约束无排除 3.14 的上限；但 jieba / sqlalchemy / quart / aiosqlite 在 3.14 的实际兼容性未逐一验证。
- 两处弃用但可用：asyncio.iscoroutinefunction（core/managers/memory_engine.py:398）、asyncio.get_event_loop_policy()（tests/conftest.py:457）。
- **官方支持面 3.10–3.12（CI 3.12 / ruff target py310）；移植与验收应以 3.12 为准**，3.14 属超范围验证。

## 8. 缺口与后续动作
1. **完整基线**：如需与 CI 一致的全绿基线，按 CI 方式拉取 AstrBot @ a5fc0af 到独立目录后重跑（重量级，M1 前按需执行）。
2. PyYAML 缺失：宿主提供，本机 venv 未装；移植后 yaml 使用点需显式列入依赖（E 级复核项）。
3. Node 24 缺失：前端资产用例本地跳过/失败，属环境。
4. 覆盖率实测未跑（需完整基线）。

## 9. 未验证事项
- 252 个失败/错误中抽样覆盖 4 例 + 全量日志按异常归类；未逐条人工裁定全部 252 项（分类口径为「异常类型 + 发生位置」，可复算）。
- faiss 相关用例修复后的行为；Python 3.14 下 jieba/sqlalchemy 兼容性；pytest 9.2.0 与 9.1.1 差异。

---

## 10. M0.1 补证（2026-12-18：真实 AstrBot + Python 3.14，最终基线）
> 本节结果取代 §4/§5 的临时结论（那两节基于「无真实宿主」的桩环境）。

### 10.1 环境
- 解释器：本机 **Python 3.14.2**（venv：`.venvs\lm-astrbot`）。
- 宿主：AstrBot @ **a5fc0afea9277c586f21d366b618a239c438451d**（v4.30.4，clone 于 `reference/AstrBot`）；插件按 CI 方式置于其 `data/plugins/astrbot_plugin_livingmemory`。
- 依赖：AstrBot requirements（66 行，实装约 230 包，含 faiss-cpu 1.16.1 / PyYAML / quart / sqlalchemy 等）+ 插件 requirements + requirements-dev。

### 10.2 运行结果（CI 命令原样执行）
| 项目 | 命令 | 结果 |
| --- | --- | --- |
| 完整套件 | `python -m coverage run -m pytest -q` | **1 failed / 1762 passed / 2 deselected / 661 warnings（215.44s）** |
| eval 门禁 | `python -m pytest -q -m eval` | **2 passed** |
| 覆盖率门禁 | `python -m coverage report --fail-under=84` | **TOTAL 86%**（通过；26 files skipped） |
| 对照（桩环境） | `pytest --continue-on-collection-errors`（无宿主） | 128 failed / 124 errors / 1409 passed |

**唯一失败**：`tests/test_dashboard_assets.py::test_dashboard_build_outputs_are_current` —— 该用例通过 subprocess 调 npm 构建并比对产物；本机无 Node 24/node_modules（CI 会 `setup-node 24` + `npm ci`），并伴随 Windows GBK 解码告警。**归因：环境（缺 Node）。**

### 10.3 252 项失败/错误最终分类矩阵
| 原（桩环境）分类 | 数量 | 真实宿主下 | 裁定 |
| --- | --- | --- | --- |
| failed：EmbeddingProvider 桩构造 TypeError | 122 | 全部 passed | **环境**（缺真实 AstrBot） |
| failed：FaissVecDB 桩不接受参数 | 1 | passed | **环境** |
| failed：ModuleNotFoundError（faiss / yaml / astrbot.core.*） | 4 | passed（宿主依赖提供） | **环境** |
| failed：Node 断言（dashboard 资产） | 1 | 仍失败 | **环境**（本机无 Node 24） |
| errors：setup/fixture | 124 | 全部 passed | **环境** |
| **真实业务失败** | — | **0** | — |

### 10.4 特别核查（任务指定四项）
1. **Node 断言**：确认为 dashboard 资产构建用例（test_dashboard_assets.py 内 subprocess+npm 路径），非业务缺陷；CI 由 Node 24 + npm ci 覆盖。本机未安装 Node，未验证装 Node 后通过。
2. **faiss**：由 AstrBot 依赖 `faiss-cpu>=1.12.0` 提供；本机实装 **faiss-cpu 1.16.1（cp314 win_amd64 轮子）**，相关用例全绿 → 3.14 下 faiss 可用（推翻旧描述）。
3. **yaml**：随宿主依赖安装，ModuleNotFoundError 消失；新服务需将 PyYAML 显式列入自依赖。
4. **astrbot.core.***：真实宿主存在，所有收集错误消失。

### 10.5 日志与产物
- `docs/standalone/baselines/pytest-astrbot-314.txt`（完整套件日志）
- `docs/standalone/baselines/pytest-stub-314.txt`（桩环境对照日志）
- `docs/standalone/baselines/coverage-314.txt`（覆盖率报告）

### 10.6 未验证 / 保留项
- **3.12 侧未实跑**（策略见 ADR-021：由 CI 双版本矩阵覆盖；本地 3.12 standalone 下载方案已备、未落地）。
- Node 用例在安装 Node 24 后的行为未在本机验证（CI 已覆盖）。
- 覆盖率 86% 仅代表 3.14 本机环境。
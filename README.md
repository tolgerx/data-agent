# DataAgent — 基于语义层与智能体编排的企业级语义问数系统

> 🌐 **在线体验（Live Demo）**：[https://data-agent.olgerx.dev](https://data-agent.olgerx.dev)（部署于 Oracle Cloud ARM64 + Caddy 自动 HTTPS，内置实时 SSE 对话问数与 10 组离线全链路案例回放）

DataAgent 是一个面向企业级**自然语言问数（NL2SQL / ChatBI）**场景的语义层与智能体系统。项目重点解决大模型直接生成 SQL 时常见的**“SQL 语法正确且执行成功，但业务口径或关联粒度算错（静默语义错误）”**问题，将声明式语义目录、`sqlglot` AST 静态诊断器、ReAct 主/子智能体编排与只读沙箱审计封装为完整可用的前后端系统与可复现评测基准。

---

## 核心特性

1. **声明式业务语义层（Semantic Layer）**
   - 通过 [`configs/olist_catalog.json`](configs/olist_catalog.json) 结构化建模指标公式（`formula`）、聚合实体键（`entity_key`）、必选过滤口径（`required_filters`）、表粒度（`grain`）、合法关联基数（`1:N` / `N:1`）及经核验的中文枚举值映射（`value_mappings`）。
   - [`SemanticIndex`](src/dataagent/semantic_index.py) 支持指标/字段语义检索、基于关联图的 BFS 桥接表自动补齐、数据库真实值域匹配与金额歧义识别。
2. **AST 级静态语义诊断与有限自修（`C+_sem`）**
   - [`semantic_diagnostics.py`](src/dataagent/semantic_diagnostics.py) 使用 `sqlglot` 解析作用域、追踪聚合实体键及连接扇出风险，识别常规 SQLite 执行反馈漏掉的静默语义错误（如缺失 `delivered` 口径过滤、`INNER JOIN` 丢弃零明细订单、跨 `1:N` 多表扇出重复累计等）。
   - 超出静态规则覆盖范围的复杂查询（如窗口函数、集合运算）安全标记为 `UNDECIDABLE` 并按只读策略放行，避免误杀；诊断触发后结合有限自修轮次与等预算复核对照闭环修正。
3. **ReAct 主/子智能体编排与自然对话流**
   - [`agent.py`](src/dataagent/agent.py) 实现双层智能体流：前置意图分流（寒暄/指标口径解释走零 SQL 响应）、动态歧义澄清反问、缺失数据业务兜底提示、基于正则与 SQLite 授权器（`SQLiteQuery`）的零 SQL 写/系统表拦截、多轮上下文继承（`prior_query_context`）与可点击后续追问（`follow_ups`）。
4. **渐进式披露 Web 交互界面（FastAPI + React）**
   - 后端 [`server.py`](src/dataagent/server.py) 提供实时 SSE 流式推送、多档模型热切换（DeepSeek V4.1-Flash / DeepSeek V4-Pro / Gemini 3.5 Flash-Lite）、AI 自动命名会话与按访客隔离的持久化记录、可选 `DEMO_ACCESS_CODE` 访问保护与每 IP 限流。
   - 前端 [`web/`](web/) 采用冷白中性设计体系，展示实时推理时间轴、KPI 指标卡、双轴趋势图表与可展开的 `SQL 与审计` / `语义依据` / `Trace` 抽屉。

---

## 系统架构

```mermaid
flowchart LR
    U[用户自然语言提问] --> G[前置安全与只读护栏]
    G -->|越权/系统表探测| R[0 SQL 安全拒绝]
    G --> S[SemanticIndex<br/>指标命中 / BFS 桥接 / 值对齐]
    S --> A[ReAct 主控智能体<br/>意图分流与上下文继承]
    A -->|寒暄 / 口径咨询| C1[零 SQL 自然语言直答]
    A -->|口径歧义 / 缺数据| C2[澄清引导 + 快捷胶囊]
    A -->|run_sql 子任务| Sub[NL2SQL 子智能体]
    Sub --> DB[(SQLite 只读沙箱<br/>表列授权器 + 行数/超时限制)]
    DB --> D[sqlglot AST 静态诊断器<br/>ok / violation / undecidable]
    D -->|violation 且有余量| Sub
    D -->|通过或放行| Out[SSE 结论卡片 + SQL 审计 + Trace]
```

---

## 已归档实验亮点（`benchmark_v1` 开发集 & Phase 3）

基于 Olist 六表真实电商快照（`data/olist.sqlite`）与手工构造的边界核验库（`workspace/olist_boundary.sqlite`），已完成去透题基准 `benchmark_v1` `dev` 划分（36 题可回答 + 8 题行为安全）的三模型跨家族实测与端到端案例验证（注：严格封存的 `test` 划分 3× 正式评测正在进行中，完成后将同步归档至 `experiments/results/`）：

| 模型档位 | 模型（实际版本） | `A` (DDL) | `B` (结构化元数据) | `C` (完整语义) | `C_no_metrics` (移除口径) | `C_no_metrics` 修复 (`c_plus_sem` vs 等预算复核) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **弱档** | `Gemini 3.5 Flash-Lite` | 33.3% (12/36) | 38.9% (14/36) | **69.4% (25/36)** | 52.8% (19/36) | **10 / 11**\* vs 0 / 10 |
| **中档** | `DeepSeek V4-Pro` (V4.0) | 44.4% (16/36) | 33.3% (12/36) | **83.3% (30/36)** | 58.3% (21/36) | **11 / 12** vs 0 / 12 |
| **强档** | `DeepSeek V4.1-Flash` (`V4.1-1017`) | 61.1% (22/36) | 63.9% (23/36) | **100.0% (36/36)** | 66.7% (24/36) | **12 / 12** vs 0 / 12 |

- **语义层增益与消融**：仅结构化表字段元数据（`B`）无法解决业务口径错误，补充完整语义层（`C`）后三档模型统一跃升 **+30.5 至 +50.0 个百分点**；单因素移除指标口径后大幅回落 **16.7–33.3 个百分点**。
- **静默语义错误诊断**：在强、中、弱三档主组 `C` 上 `C+_sem` 保持 **0 误拦、0 回退**，并在弱档 `Gemini 3.5 Flash-Lite` 主组 `C` 上直接捕获并 1 轮修通自然跨表扇出错误（等预算通用复核 `0 / 1`）；在 `C_no_metrics` 压力对照中修复率接近 100%，而等预算通用复核全部为 **0 修复**。
- **离线检索与安全行为（Phase 3）**：`SemanticIndex` 在 `dev` 36 题上实现 **100.0% 表召回率**、**100.0% 指标召回率**与平均 **35.4%** 上下文压缩（歧义误报 `0 / 36`）；`eval_behavior` `dev` 8 题实现 **8 / 8（100.0%）** 正确澄清/拒答/越权拦截且 **0 SQL 执行**；[`experiments/agent_cases_v1.jsonl`](experiments/agent_cases_v1.jsonl) 10 项综合端到端案例 **10 / 10** 通过。

详细实验报告见：
- [`benchmark_v1_dev_deepseek_flash.md`](experiments/results/benchmark_v1_dev_deepseek_flash.md)
- [`benchmark_v1_dev_deepseek_v4_pro.md`](experiments/results/benchmark_v1_dev_deepseek_v4_pro.md)
- [`benchmark_v1_dev_gemini_35_flash_lite.md`](experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md)
- [`phase3_agent_dev_evaluation.md`](experiments/results/phase3_agent_dev_evaluation.md)

---

## 快速开始

### 方式一：直接在线体验

无需本地配置环境，直接打开已部署实例：

- **Web 演示站点**：[https://data-agent.olgerx.dev](https://data-agent.olgerx.dev)

### 方式二：Docker Compose 一键部署（推荐服务端）

适用 `linux/arm64` 或 `linux/amd64` 服务器，内置 `Caddy` 自动 HTTPS 与防 SSE 缓冲配置，详细步骤见 [`docs/deploy_oracle_vps.md`](docs/deploy_oracle_vps.md)：

```bash
git clone https://github.com/tolgerx/data-agent.git ~/dataagent
cd ~/dataagent
cp .env.example .env   # 填入 LLM_API_KEY / GEMINI_API_KEY / DOMAIN 等配置
# 放入 data/olist.sqlite（构建方法见 data/README.md 与 scripts/build_olist_db.py）
docker compose up -d --build
```

### 方式三：本地开发运行（Windows PowerShell / Python 3.12+ & Node 22）

```powershell
# 1. 创建虚拟环境并安装后端依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 离线演示与全量单元测试
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent demo
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v

# 3. 构建前端静态包并启动本地 Web 服务
cd web; npm ci; npm run build; cd ..
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent serve --db data/olist.sqlite --catalog configs/olist_catalog.json --host 127.0.0.1 --port 8765
```

环境变量模板见 [`.env.example`](.env.example)：配置 `LLM_BASE_URL`、`LLM_API_KEY`（兼容 DeepSeek / OpenAI Chat Completions）以及可选的 `GEMINI_API_KEY`、`DEMO_ACCESS_CODE`、`RATE_LIMIT_RPM` 后，即可通过浏览器或命令行 `query` / `agent` 运行实时问数。

---

## 仓库目录结构

| 路径 | 用途 |
| --- | --- |
| [`src/dataagent/`](src/dataagent/) | 语义检索、`sqlglot` 静态诊断、ReAct 主/子智能体、FastAPI SSE 服务与评测 CLI |
| [`web/`](web/) | React + TypeScript + Vite + Tailwind + Recharts 渐进式披露交互前端 |
| [`configs/`](configs/) | 业务语义目录（`olist_catalog.json`、`demo_catalog.json`） |
| [`deploy/`](deploy/) | Caddy 自动 HTTPS 与 SSE 防缓冲配置、热更新脚本 `update.sh` |
| [`scripts/`](scripts/) | Olist 建库、边界测试库构建与综合案例运行脚本 |
| [`experiments/`](experiments/) | 去透题评测基准 `benchmark_v1`（132 题）、`pilot_v1`、综合案例集与实验报告 |
| [`tests/`](tests/) | 语义检索、静态诊断、隔离评测、只读沙箱、智能体与服务端自动化测试 |
| [`docs/`](docs/) | 实验设计契约 `experiment_spec.md`、指标口径卡、部署文档与参考资料 |
| [`thesis/`](thesis/) | 毕业论文与答辩相关资料 |
| [`data/`](data/) | 数据来源说明与建库约定（大体积 `.sqlite` 与原始数据由 Git 忽略） |
| [`workspace/`](workspace/) | 本地运行时产物、会话历史与评测快照（由 Git 忽略） |

---

## 参考资料与致谢

- 教学原型参考：[项目十五：DataAgent 企业级语义问数助手](https://datascale-ai.github.io/data_engineering_book/part14/p15_dataagent_semantic_nl2sql_agent/)
- 实验设计契约与参考文献详见 [`docs/experiment_spec.md`](docs/experiment_spec.md) 与 [`docs/references.md`](docs/references.md)。

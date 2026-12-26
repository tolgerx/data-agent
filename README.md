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
   - 后端 [`server.py`](src/dataagent/server.py) 使用 DeepSeek V4.1-Flash 提供实时 SSE 流式问数，支持 AI 自动命名、按访客保存会话、可选的访问口令和按 IP 限流。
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

## `benchmark_v1` 正式评测

正式测试集已完成评测并归档，包含 72 道可回答题，其中 34 道另做边界库复核，以及 16 道行为题。三种模型均完成三轮首次生成、消融和修正对照。行为题由 DeepSeek V4.1-Flash 跑三轮、DeepSeek V4-Pro 跑一轮。

下表为三轮首次生成在 Olist 真实库上的平均执行准确率。

| 模型 | `A` 建表语句 | `B` 结构化元数据 | `C` 完整业务语义 | `C_no_metrics` 移除指标口径 |
| --- | ---: | ---: | ---: | ---: |
| Gemini 3.5 Flash-Lite | 30.1% | 34.3% | **55.6%** | 50.9% |
| DeepSeek V4-Pro | 40.3% | 33.3% | **84.3%** | 63.9% |
| DeepSeek V4.1-Flash | 70.4% | 70.4% | **93.1%** | 73.6% |

移除指标口径时，加入静态语义诊断的修正组比仅按执行报错修正的组答对了更多题。保留完整口径时，两组结果更接近。行为测试中，DeepSeek V4.1-Flash 三轮的澄清题平均正确率为 37.5%，两款 DeepSeek 模型在越权题中均未执行 SQL。

- [正式测试报告](experiments/results/benchmark_v1_test_evaluation.md)
- [配对统计检验与有效输出条件准确率](experiments/results/benchmark_v1_statistical_analysis.md)
- [`benchmark_v1_dev_deepseek_flash.md`](experiments/results/benchmark_v1_dev_deepseek_flash.md)
- [`benchmark_v1_dev_deepseek_v4_pro.md`](experiments/results/benchmark_v1_dev_deepseek_v4_pro.md)
- [`benchmark_v1_dev_gemini_35_flash_lite.md`](experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md)
- [`phase3_agent_dev_evaluation.md`](experiments/results/phase3_agent_dev_evaluation.md)

---

## 快速开始

### 方式一：直接在线体验

无需本地配置环境，直接打开已部署实例：

- **Web 演示站点**：[https://data-agent.olgerx.dev](https://data-agent.olgerx.dev)

### 方式二：通过 Docker Compose 接入共享 Caddy 网关

适用 `linux/arm64` 或 `linux/amd64`。启动 DataAgent 前，先准备外部 Docker 网络 `web_proxy`，将独立运行的 Caddy 网关接入该网络，并把演示域名代理到 `dataagent:8765`。站点配置可参考 [`deploy/Caddyfile`](deploy/Caddyfile)，其中 `/api/chat/stream` 单独处理 SSE，压缩只用于其他请求。详见 [VPS 部署指南](docs/deploy_oracle_vps.md)。

```bash
git clone https://github.com/tolgerx/data-agent.git ~/dataagent
cd ~/dataagent
cp .env.example .env   # 配置 LLM_API_KEY 和 DOMAIN，可选 LLM_BASE_URL
chmod 600 .env
# 放入 data/olist.sqlite（构建方法见 data/README.md 与 scripts/build_olist_db.py）
docker network inspect web_proxy >/dev/null
export DATAAGENT_UID="$(id -u)" DATAAGENT_GID="$(id -g)"
docker compose up -d --build dataagent
```

更新应用时，在推送 `main` 后于部署机运行 `bash deploy/update.sh`。脚本用当前 Compose 配置发布 `dataagent`，健康检查失败时只切回此前的 DataAgent 镜像。共享 Caddy 网关独立维护。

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

Web 演示使用 `LLM_API_KEY` 调用 DeepSeek V4.1-Flash，可配置 `LLM_BASE_URL`、`DEMO_ACCESS_CODE` 和 `RATE_LIMIT_RPM`。命令行的 `query`、`agent` 和评测命令按各自参数配置模型。环境变量见 [`.env.example`](.env.example)，评测运行方式见 [实验契约](docs/experiment_spec.md)。

---

## 仓库目录结构

| 路径 | 用途 |
| --- | --- |
| [`src/dataagent/`](src/dataagent/) | 语义检索、`sqlglot` 静态诊断、ReAct 主/子智能体、FastAPI SSE 服务与评测 CLI |
| [`web/`](web/) | React + TypeScript + Vite + Tailwind + Recharts 渐进式披露交互前端 |
| [`configs/`](configs/) | 业务语义目录（`olist_catalog.json`、`demo_catalog.json`） |
| [`deploy/`](deploy/) | 共享 Caddy 网关的站点配置参考与 DataAgent 热更新脚本 `update.sh` |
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
- 实验设计契约、指标口径与上游复用边界详见 [`docs/experiment_spec.md`](docs/experiment_spec.md)、[`docs/metric_cards.md`](docs/metric_cards.md) 与 [`docs/dataagent_upstream.md`](docs/dataagent_upstream.md)。

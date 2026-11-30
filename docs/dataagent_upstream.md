# DataAgent 上游仓库核验记录

本文档记录对导师参考材料所指向的 `DataAgent` 上游代码仓库的实地核验结果，用于固定版本、识别环境约束并明确本课题的复用与适配边界（对应开题任务书第 3 节要求）。

## 1. 仓库与版本信息

- **上游地址**：`https://gitcode.com/datagallery/dataagent.git`
- **本地检出位置**：`external/dataagent`（浅克隆，已由 `.gitignore` 忽略，不纳入本仓库提交）
- **核验日期**：`2026-12-01`
- **固定 Commit**：`c89db632e0a6d6a6b4bc62419777286f2e967787`（提交时间 `2026-11-30 21:30:55 +0800`，包版本 `datagallery-dataagent==0.2.0`）
- **开源许可证**：Apache License 2.0（`external/dataagent/LICENSE`）

## 2. 架构与依赖核验

根据 `external/dataagent/pyproject.toml`、`README_zh.md`、`config.example.yaml`、`examples/nl2sql-entry.yaml` 及核心目录结构：

1. **Python 版本限制**：`requires-python = ">=3.11,<3.13"`。当前本地默认运行环境为 **Python 3.14.7**（Windows），因此上游包无法直接装入当前主 `.venv`；若需运行上游完整服务，需单独建立 Python 3.11/3.12 虚拟环境。
2. **依赖与部署复杂度**：
   - 上游 `0.2.0` 为包含 Web 工作台、TUI（Node.js 22.12+）、FastAPI Server、AG-UI 事件流、A2A SDK 与 Deep Agents 的完整平台栈。
   - 核心 Python 依赖固定较严（如 `langgraph==1.2.11`、`langchain==1.3.18`、`sqlglot==28.1.0`、`psycopg2-binary`、`pymysql`、`opentelemetry-exporter-otlp-proto-http`）。
   - `examples/nl2sql-entry.yaml` 中的标准 NL2SQL 入口额外依赖外部语义检索服务（`semantic.base_url: $env{SEMANTIC_BASE_URL}`）。
3. **关键子模块梳理**：
   - `dataagent/data_gateway/`：提供统一数据库访问与 SQL 安全检查（`build_sql_service`、`check_read_only_sql`、`check_sql`），SQLite 下支持只读模式与操作授权器，安全解析基于 `sqlglot`（`data_gateway/sql_security/`）。
   - `dataagent/semantic_client/`：向外部语义服务发起 HTTP/TLS 请求获取业务上下文。
   - `dataagent/db_explore/` 与 `dataagent/plugins/{nl2sql, nl2sql-react}/`：包含表探查、NL2SQL 执行节点与 ReAct 数据库工具。

## 3. 本课题的复用与隔离边界

结合开题任务书“上游服务不兼容时先以本地配置和索引验证同一链路”的原则，确定边界如下：

| 层次 | 上游 `DataAgent` 做法 | 本仓库轻量实现与复用方式 | 原因与实验考量 |
| --- | --- | --- | --- |
| **执行与安全沙箱** | `data_gateway`（`mode=ro` + SQLite authorizer + `sqlglot` 检查） | 沿用相同机制：本地 `src/dataagent/sqlite_query.py` 使用 `mode=ro` + `PRAGMA query_only=ON` + `set_authorizer` 白名单；后续 `C+_sem` 的静态诊断亦采用 `sqlglot` | 保持只读安全语义等价，且不绑定上游 Python `<3.13` 与重型服务栈 |
| **业务语义上下文** | 通过 `semantic_client` 调用外部 HTTP 语义服务 | 使用本地版本受控的 `configs/olist_catalog.json`（含 `tables`、`joins`、`metrics`、`value_mappings`），预留 `SEMANTIC_SERVICE_URL` 环境变量接口 | 确保 A/B/C 与消融实验的语义输入完全确定、可复现、零外部服务状态漂移 |
| **智能体编排与 Trace** | `LangGraph` + Deep Agents + AG-UI + 会话产物 | 使用轻量 `LangGraph` 状态机串联生成、诊断、执行与有限修正，输出单任务 `trace.json` | 方便冻结 `C` 首次 SQL、精确控制 `C+_exec` / `C+_sem` 与等预算对照的调用次数 |
| **前端工作台（后续）** | `ui/web` / `ui/tui` | 前期以 CLI 与自动化评测为主；后期轻量展示仅按任务书展示单次查询、澄清与多步轨迹 | 控制工程范围，优先保障实验与论文核心工作量 |

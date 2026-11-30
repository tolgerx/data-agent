# 基于语义层与智能体编排的企业语义问数系统设计与实现

项目探索业务语义增强的自然语言数据库查询（NL2SQL），并以中文订单场景验证语义层与查询编排。

## 当前状态

- 已实现单轮查询原型。LangGraph 串联语义检索、SQL 生成和 SQLite 只读执行。SQL 校验或执行失败时最多修正两次，每轮 SQL 和错误随查询结果保存。[LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
- 语义目录覆盖已交付订单数、商品成交额和客单价。离线演示使用模拟订单与固定 SQL。真实模型、Olist 数据和对照实验仍待验证。

## 本地运行

在仓库根目录使用 PowerShell。当前已在 Python 3.14 下验证。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent demo
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

离线演示生成独立的模拟 SQLite 文件，预期返回 2 笔已交付订单、41.00 元商品成交额和 20.50 元客单价。查询记录保存在 `workspace/runs/<运行目录>/trace.json`，包含问题、语义目录版本、每次尝试的 SQL 及报错、结果与用时。

连接兼容 OpenAI Chat Completions 的服务时，在当前终端设置 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL_NAME`。将命令中的数据库路径替换为离线演示输出的 `database`，即可让模型在同一份模拟数据上生成 SQL。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent query --db '<演示数据库路径>' --catalog configs/demo_catalog.json --question '已交付订单的客单价是多少？'
```

数据库连接使用只读模式，SQLite 授权器将读取限定在语义目录允许的表和列。原型最多返回 200 行，超出时在结果中标记 `truncated`。[Python sqlite3 文档](https://docs.python.org/3/library/sqlite3.html)

## 参考资料

导师提供：[项目十五：DataAgent 企业级语义问数助手](https://datascale-ai.github.io/data_engineering_book/part14/p15_dataagent_semantic_nl2sql_agent/)。

阅读记录见 [docs/references.md](docs/references.md)，后续计划见 [docs/roadmap.md](docs/roadmap.md)。

## 目录

| 路径 | 用途 |
| --- | --- |
| `docs/` | 方向说明、资料索引、设计决策 |
| `src/` | 查询应用与编排 |
| `configs/` | 不含密钥的语义目录与配置 |
| `data/` | 数据来源说明；本地数据默认不提交 |
| `experiments/` | 实验配置、指标和失败案例记录 |
| `tests/` | 查询流程与只读执行回归测试 |
| `thesis/` | 开题、论文和答辩材料 |
| `workspace/` | 本地运行记录和演示数据库，Git 忽略 |

## 下一步

接入真实模型，核对 Olist 数据授权与字段口径，再为问数试点准备可复核的参考查询。完整实施步骤见路线文档。

## 配置与数据约定

`query` 从进程环境读取模型连接配置。数据库、原始数据、模型文件及运行日志由 Git 忽略。提交数据样例前应确认来源、授权和脱敏情况。

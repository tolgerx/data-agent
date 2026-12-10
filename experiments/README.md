# 实验记录

真实模型基线在正式指标目录与试点参考答案核验后运行。每次正式实验记录代码版本、环境、数据快照、题集划分、模型与生成参数、指标和失败案例。运行产物保存在本地 `workspace/`。

## 运行 A/B/C 首次生成与判分

在仓库根目录运行。语义目录中的表与列须与评测 SQLite 快照一致。题目与参考答案使用实验契约的两份 JSONL，通过 `id` 关联。A/B/C 评测选取可回答题。一个快照对应一个划分与数据库，可用 `--split` 和 `--dataset` 从合并题库选择。

在当前终端设置 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL_NAME`。评测默认使用 `temperature=0`，也可以通过 `--provider-default-temperature` 使用服务端默认值。

DeepSeek 模型可用 `--disable-thinking` 关闭推理模式；Gemini 4 等支持标准 OpenAI `reasoning_effort` 的模型可使用 `--reasoning-effort low`（与 `--disable-thinking` 互斥），并可通过 `--request-timeout` 调整单次模型请求超时（默认 60 秒）。快照记录实际请求的模式与参数。同一次 A/B/C 运行共用一套配置。

### Gemini 4 预检探活与双家族模型切换（PowerShell）

同代强弱对照主实验采用 `gemini-4-hydrogen`（轻量基线）与 `gemini-4-neon`（强模型）。依据 Gemini 4 官方规范，服务端会忽略 `temperature`/`top_p`/`top_k`（超出范围会返回 400），因此运行 Gemini 4 时应统一传 `--provider-default-temperature --reasoning-effort low`。本地 `.env` 同时保留 DeepSeek（`LLM_*`）与 Gemini（`GEMINI_*`）配置，在 `.env` 中填好 `GEMINI_API_KEY` 后，可在同一终端随时切换 4 档模型：

```powershell
# 1) 1 条请求探活（默认读取 .env 中的 GEMINI_BASE_URL 与 GEMINI_API_KEY，且默认省略 temperature）
D:\grad-thesis\.venv\Scripts\python.exe -X utf8 scripts/probe_llm.py --model gemini-4-hydrogen --reasoning-effort low
D:\grad-thesis\.venv\Scripts\python.exe -X utf8 scripts/probe_llm.py --model gemini-4-neon --reasoning-effort low

# 2A) 切换到 Gemini 4（将 MODEL 设为 gemini-4-hydrogen 或 gemini-4-neon；评测时加 --provider-default-temperature --reasoning-effort low）
$env:LLM_BASE_URL = (Get-Content .env | Where-Object { $_ -match '^GEMINI_BASE_URL=' } | ForEach-Object { $_.Split('=', 2)[1] })
$env:LLM_API_KEY = (Get-Content .env | Where-Object { $_ -match '^GEMINI_API_KEY=' } | ForEach-Object { $_.Split('=', 2)[1] })
$env:LLM_MODEL_NAME = "gemini-4-hydrogen"

# 2B) 切回 DeepSeek（将 MODEL 设为 deepseek-flash 或 deepseek-v4-pro）
$env:LLM_BASE_URL = (Get-Content .env | Where-Object { $_ -match '^LLM_BASE_URL=' } | ForEach-Object { $_.Split('=', 2)[1] })
$env:LLM_API_KEY = (Get-Content .env | Where-Object { $_ -match '^LLM_API_KEY=' } | ForEach-Object { $_.Split('=', 2)[1] })
$env:LLM_MODEL_NAME = "deepseek-flash"
```

```powershell
New-Item -ItemType Directory -Force workspace/eval
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval generate --db '<数据库快照>' --catalog '<语义目录.json>' --questions '<题目.jsonl>' --split dev --dataset olist --snapshot workspace/eval/first-pass.jsonl
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval score --db '<数据库快照>' --catalog '<语义目录.json>' --references '<参考答案.jsonl>' --snapshot workspace/eval/first-pass.jsonl --report workspace/eval/scores.json
```

A 组使用建表语句，B 组使用同一批表的结构化元数据，C 组在 B 组基础上增加业务语义。每题每组生成一次。快照记录实际提示、SQL 或模型错误、服务返回的模型版本、调用耗时和可获得的 token 用量。生成命令无需读取参考答案。

判分命令复用快照并执行本地参考 SQL，无需模型配置。结果列按位置比较，保留重复行和空值，按 `ordered` 决定是否比较行顺序，`abs_tolerance` 指定绝对数值容差。参考答案标记 `boundary_check` 时，通过 `--boundary-db` 传入边界库。报告单独列出边界复核结果，真实数据执行准确率按真实库计算。快照与报告使用新文件名，避免覆盖前次运行。

参考 SQL 和模型 SQL 共用单条查询时间上限，离线判分默认 10 秒。可用 `--query-timeout` 调整，正式实验各组使用同一上限，实际值写入判分报告。

需要运行单因素消融时，可在 `eval generate` 上通过 `--groups` 指定实验组，例如 `--groups C,C_no_metrics,C_no_values`，`eval score` 会自动按快照清单中的组别汇总结果。

## 运行 C+_exec / C+_sem 与等预算修正对照

复用已冻结的首次快照（默认取 `--source-group C`），自动继承首次快照里的 `temperature`、`thinking` 与 `reasoning_effort`，分别生成 `c_plus_exec`（仅 SQLite 执行错误反馈）、`c_plus_sem`（执行错误 + `semantic_diagnostics` 静态语义诊断）及触发子集上的 `equal_budget_recheck`（1 次通用复核），可用 `--request-timeout` 设置单次请求超时（默认 60 秒）：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval_repair generate --db '<数据库快照>' --catalog '<语义目录.json>' --questions '<题目.jsonl>' --first-pass workspace/eval/first-pass.jsonl --snapshot workspace/eval/repair.jsonl
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval_repair score --db '<数据库快照>' --catalog '<语义目录.json>' --first-pass workspace/eval/first-pass.jsonl --repair-snapshot workspace/eval/repair.jsonl --references '<参考答案.jsonl>' --boundary-db workspace/olist_boundary.sqlite --report workspace/eval/repair-scores.json
```

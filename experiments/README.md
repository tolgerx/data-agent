# 实验记录

真实模型基线待 Olist 建库和试点参考答案核验后运行。每次正式实验记录代码版本、环境、数据快照、题集划分、模型与生成参数、指标和失败案例。运行产物保存在本地 `workspace/`。

## 运行 A/B/C 首次生成与判分

在仓库根目录运行。语义目录使用现有的 JSON 格式，目录中的表与列须与评测 SQLite 快照一致。题目文件每行提供 `id`、`question`。独立的参考答案文件每行提供同一 `id`、`reference_sql` 和布尔值 `ordered`，可选 `abs_tolerance`，默认绝对容差为 `1e-8`。

在当前终端设置 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL_NAME`。评测默认使用 `temperature=0`，也可以通过 `--provider-default-temperature` 使用服务端默认值。

```powershell
New-Item -ItemType Directory -Force workspace/eval
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval generate --db '<数据库快照>' --catalog '<语义目录.json>' --questions '<题目.jsonl>' --snapshot workspace/eval/first-pass.jsonl
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval score --db '<数据库快照>' --catalog '<语义目录.json>' --references '<参考答案.jsonl>' --snapshot workspace/eval/first-pass.jsonl --report workspace/eval/scores.json
```

A 组使用建表语句，B 组使用同一批表的结构化元数据，C 组在 B 组基础上增加业务语义。每题每组生成一次。快照记录实际提示、SQL 或模型错误、服务返回的模型版本、调用耗时和可获得的 token 用量。生成命令无需读取参考答案。

判分命令复用快照并执行本地参考 SQL，无需模型配置。结果列按位置比较，保留重复行和空值，只有 `ordered` 为真时才比较行顺序。快照与报告使用新文件名，避免覆盖前次运行。

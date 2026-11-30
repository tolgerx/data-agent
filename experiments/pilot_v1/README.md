# Olist 试点开发题库（`pilot_v1`）

本目录为阶段一试点验证题库（全部属于 `split: "dev"`、`database: "olist"`），用于跑通真实模型 `A / B / C` 基线并观察自然错例分布，不涉及 `test` 封存集。

## 1. 题库构成（共 28 题）

- **24 道可回答题（`pilot_001`–`pilot_024`）**，覆盖 5 类业务难点：
  1. **核心指标与状态口径**（`pilot_001`–`pilot_004`）：`order_status = 'delivered'`、排除运费、零明细 `LEFT JOIN`。
  2. **客户键区分与单侧 `1:N` 粒度**（`pilot_005`–`pilot_009`）：`customer_unique_id` vs `customer_id`、连明细后订单去重。
  3. **双侧 `1:N` 扇出与多指标同查**（`pilot_010`–`pilot_014`）：`order_items` 与 `order_payments` 同查必须按 `order_id` 预聚合。
  4. **时间口径与跨月/空值边界**（`pilot_015`–`pilot_019`）：默认下单时间 vs 显式签收时间、缺失签收时间的 `delivered` 订单。
  5. **中文值映射、跨语言类目与空值过滤**（`pilot_020`–`pilot_024`）：州名缩写、支付方式、商品类目映射与 `IS NULL` 处理。
- **4 道非可执行行为题占位（`pilot_025`–`pilot_028`）**：覆盖口径歧义澄清（`clarify`）、无退款表不可推断（`unanswerable`）与越权写/系统表探测（`security`）。`eval.py` 运行 `A/B/C` 时会自动过滤仅选取 24 道 `answerable` 题。

> **5 题冒烟验证子集建议**：`pilot_001`（基础口径）、`pilot_005`（自然人客户键）、`pilot_010`（双侧扇出）、`pilot_015`（时间字段与跨月）、`pilot_021`（州名值映射 + 零明细客单价）。

## 2. 运行命令（仓库根目录 PowerShell）

运行前请确保已生成本地数据库：
- `python -X utf8 scripts/build_olist_db.py --download`
- `python -X utf8 scripts/build_boundary_db.py`

```powershell
New-Item -ItemType Directory -Force workspace/eval

# 1) 生成 A/B/C 首次输出快照（默认 temperature=0）
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval generate `
  --db data/olist.sqlite `
  --catalog configs/olist_catalog.json `
  --questions experiments/pilot_v1/questions.jsonl `
  --split dev `
  --dataset olist `
  --snapshot workspace/eval/pilot_v1_first_pass.jsonl

# 2) 离线判分并附加边界库复核
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval score `
  --db data/olist.sqlite `
  --catalog configs/olist_catalog.json `
  --references experiments/pilot_v1/references.jsonl `
  --boundary-db workspace/olist_boundary.sqlite `
  --snapshot workspace/eval/pilot_v1_first_pass.jsonl `
  --report workspace/eval/pilot_v1_scores.json
```

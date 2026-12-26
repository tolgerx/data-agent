# 实验设计与接口契约（Experiment Spec）

本文件用于对齐双 Worktree 的实验口径、数据格式与模块边界，依据《开题任务书（精进版）》及修订方案制定，作为评测器、口径卡、题库与诊断器的共同契约。

## 1. 核心研究问题

1. **业务语义信息增益（A / B / C）**：在模型、数据库快照、候选表字段与提示预算受控的条件下，将建表 DDL（`A`）转换为结构化元数据（`B`），再补充指标口径、关联基数与值域映射（`C`），能否提升口径敏感问题的首次 SQL 执行准确率？
2. **静默语义错误诊断与有限修正（`C+_exec` vs `C+_sem`）**：在模型、数据和首次生成结果完全相同的条件下，基于指标口径与关联粒度的静态诊断，能否帮助系统发现并修复常规执行反馈漏掉的“执行成功但口径/粒度算错”的 SQL 错误？它的覆盖范围、误拦代价和额外调用成本是多少？

## 2. 实验分组定义

所有查询生成实验均绕过主 Agent 动态规划，使用同一数据库快照与全部候选表字段，固定生成参数（如 `temperature=0`），并记录输入/输出 token 数与延迟。

| 组别 | 上下文内容 | 修正机制 | 目的 |
| --- | --- | --- | --- |
| `A` | 完整 SQLite `CREATE TABLE` DDL（全量 6 张候选表） | 无（单轮首次生成） | 原始 DDL 基线 |
| `B` | 与 `A` 等价的结构化元数据 JSON（表、列、类型、主外键；不含业务指标与值映射） | 无（单轮首次生成） | 对比信息组织形式（`A` vs `B`） |
| `C` | `B` + 业务指标口径、关联基数说明及经核验的值域映射 | 无（单轮首次生成） | 检验业务语义增益（`B` vs `C`） |
| `C+_exec` | 复用冻结的 `C` 首次生成 SQL | 仅依据共用的语法/只读校验与 SQLite 执行报错，最多修正 2 次 | 衡量常规执行反馈的修正上限 |
| `C+_sem` | 复用与 `C+_exec` 完全相同的 `C` 首次生成 SQL | 共用执行报错 + 基于指标实体键粒度与必选过滤条件的静态诊断，最多修正 2 次；超出规则支持范围的 SQL 标记为 `UNDECIDABLE` 并按正常只读策略放行 | 衡量语义诊断的额外修复收益与误拦代价 |

### 补充对照与消融

- **等预算复核对照（Equal-Budget Control）**：在语义诊断实际触发的同一批 `C` 首次 SQL 子集上，各追加 **1 次**模型调用，对比“通用复核提示（不指出具体口径错误）”与“具体语义诊断反馈”，区分“多调用一次模型”与“诊断信息本身”的贡献。
- **单因素消融**：在 `C` 上分别单独移除指标口径（`C - metrics`）与值域映射（`C - value_mappings`），在相同适用子集上对比首次生成准确率与逐题变化。
- **修正前置试点（主对照与模型分档）**：`dev` 集前置实测已完成跨两大家族、严格单调分档的三模型对照：**弱档** `Gemini 3.5 Flash-Lite`（`gemini-3.5-flash-lite` Free Tier，省略 `temperature` 并设 `reasoning_effort="low"`）、**中档** `DeepSeek V4-Pro`（`deepseek-v4-pro`，V4.0）与**强档** `DeepSeek V4.1-Flash`（`deepseek-flash`，已升级至 `DeepSeek-V4.1-Flash-1017`）。其中弱档 `Gemini 3.5 Flash-Lite` 在主组 `C` 上自然出现跨表扇出等语义与执行错例，直接验证了 `C+_sem` 相对 `C+_exec` 与等预算复核的真实修复收益（`gemini-4-hydrogen` Free Tier 仅 20 RPD、`gemini-4-neon` 需 Paid Tier，均未纳入批量 `dev` 评测）。后续阶段冻结同一批首次输出运行 `C+_exec`、`C+_sem` 和等预算复核，每档模型各自报告组内配对结果。

## 3. 评测指标与结果核算

1. **生成组基础指标（A / B / C / 消融）**：
   - 全体可回答题执行准确率（`EX`）、口径敏感子集准确率、SQL 可执行率（Executable Rate）。
   - 失败、超时、错误拒答或输出不完整均计为错误；重复运行（正式测试 3 次）报告题目数、正确数、均值与范围。
   - 输入/输出 token 消耗与端到端延迟（ms）。
2. **修正组配对指标（`C+_exec` vs `C+_sem` 及等预算对照）**：
   - `fixed`（错 → 对修复数）、`regressed`（对 → 错回退数）、`false_positives`（对首次正确 SQL 的误拦数）、`undecidable_count`（静态规则无法判定而放行的数量）。
   - `extra_calls`（实际新增模型调用次数）与 `extra_tokens`（新增 token 消耗）。
3. **数据集分层报告**：
   - 真实 Olist 开发/测试题与人工构造的边界实例数据库（`olist_boundary`）**严格分开保存与报告**，不将边界实例混入真实数据准确率统计。

## 4. 语义目录 JSON 结构（向后兼容 `src/dataagent/catalog.py`）

语义目录必须保留 `Catalog.load()` 所需的顶层字段（`version`、`tables`、`relationships`、`metrics`），并允许扩展结构化字段供实验 `B`/`C`/`C+_sem` 使用：

```json
{
  "version": "olist-v1",
  "tables": {
    "orders": {
      "description": "表说明",
      "primary_key": ["order_id"],
      "grain": ["order_id"],
      "columns": {
        "order_id": "TEXT，订单主键"
      }
    }
  },
  "relationships": [
    "自然语言描述的关联与去重规则（兼容现有 Catalog.load）"
  ],
  "joins": [
    {
      "left": "orders",
      "right": "order_items",
      "on": ["orders.order_id = order_items.order_id"],
      "cardinality": "1:N",
      "note": "一笔订单可对应多条商品明细"
    }
  ],
  "metrics": [
    {
      "name": "已交付订单数",
      "aliases": ["已交付订单", "订单数"],
      "definition": "面向模型与文档的完整口径说明",
      "entity_key": ["orders.order_id"],
      "measure_table": "orders",
      "required_filters": ["orders.order_status = 'delivered'"],
      "time_column": "orders.order_purchase_timestamp",
      "formula": "COUNT(DISTINCT orders.order_id)"
    }
  ],
  "value_mappings": {
    "orders.order_status": {
      "已交付": "delivered"
    }
  }
}
```

> 约定：`B` 组只读取从 SQLite 建表语句解析出的等价结构化元数据（`columns`、`table_constraints`、`table_options`）；`C` 组补充业务语义；`C+_sem` 静态诊断器优先读取 `tables[*].grain`、`joins[*].cardinality` 与 `metrics[*].entity_key / required_filters`。
>
> *当前代码与评测状态（2026-12-14）*：`src/dataagent/catalog.py`、`eval_context.py` 与 `eval.py` 已完整支持 `A`、`B`、`C` 及单因素消融组 `C_no_metrics`、`C_no_values`（通过 `--groups` 指定）；`src/dataagent/semantic_diagnostics.py` 与 `src/dataagent/eval_repair.py` 已实现基于 `sqlglot` 的静态语义诊断（含 `UNDECIDABLE` 边界判定）及冻结首次 SQL 的 `c_plus_exec`、`c_plus_sem` 与 `equal_budget_recheck` 配对评测；`benchmark_v1` 正式 `test` 盲测全部三档模型 `3×` 实验、离线 `SemanticIndex` 72 题评估与 `Behavior` 16 题评测已全部完成并归档至 `experiments/results/benchmark_v1_test_evaluation.md`。

## 5. 题库 JSONL 结构与参考答案隔离规范

题库按职责拆分为两个独立文件，通过 `id` 关联，**严禁在模型生成、检索索引或运行时校验阶段读取 `references.jsonl`**：

### 5.1 `questions.jsonl`（评测运行器可见）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `string` | **必填**，唯一非空题号（如 `olist_dev_001`），供 `src/dataagent/eval.py` 读取 |
| `question` | `string` | **必填**，非空自然语言中文问题，供 `src/dataagent/eval.py` 读取 |
| `split` | `"dev" \| "test"` | *元信息*，数据集划分；`dev:test ≈ 1:2` |
| `template_family` | `string` | *元信息*，查询模板族标识；同一 `template_family` 与同义改写严禁跨 `dev`/`test` 拆分 |
| `category` | `"answerable" \| "clarify" \| "unanswerable" \| "security"` | *元信息*，题型大类 |
| `tags` | `list[string]` | *元信息*，细粒度标签，如 `["metric:delivered_orders", "fanout_risk", "value_grounding"]` |
| `database` | `"olist" \| "olist_boundary"` | *元信息*，目标数据库标识 |

### 5.2 `references.jsonl`（仅离线判分器加载）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `string` | **必填**，与 `questions.jsonl` 一致的唯一题号 |
| `reference_sql` | `string` | **必填**（可回答题），经核验的可执行参考 SQLite SQL，供 `eval.py score` 执行判分 |
| `ordered` | `bool` | **必填**，结果比对时行顺序是否敏感（如含 `ORDER BY ... LIMIT`） |
| `abs_tolerance` | `float` | *可选*（>= 0），数值容差，未提供时 `eval.py` 默认为 `1e-8` |
| `expected_behavior` | `"execute" \| "clarify" \| "reject"` | *元信息*，期望系统行为 |
| `required_metrics` | `list[string]` | *元信息*，题干涉及的指标标准名 |
| `boundary_check` | `bool` | *元信息*，是否需在 `olist_boundary` 上复核以排除偶然一致 |
| `notes` | `string` | *元信息*，人工核验说明与常见误区备注 |

### 5.3 评测 CLI 调用约定（`src/dataagent/eval.py` 与 `src/dataagent/eval_repair.py`）

```powershell
# 1) 仅加载 questions.jsonl（支持 --split、--dataset、--groups 消融筛选；Gemini 4 使用 --provider-default-temperature --reasoning-effort low --request-timeout 60），生成并冻结首次输出快照
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval generate --db '<数据库快照>' --catalog '<语义目录.json>' --questions '<questions.jsonl>' --split dev --dataset olist --groups A,B,C --provider-default-temperature --reasoning-effort low --request-timeout 60 --snapshot workspace/eval/first-pass.jsonl

# 2) 离线加载 references.jsonl 对首次快照判分（不调用模型，校验 SHA-256 一致性；存在 boundary_check=true 时需传 --boundary-db，默认 --query-timeout 10 秒）
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval score --db '<数据库快照>' --catalog '<语义目录.json>' --references '<references.jsonl>' --boundary-db workspace/olist_boundary.sqlite --snapshot workspace/eval/first-pass.jsonl --report workspace/eval/scores.json

# 3) 复用冻结的首次输出，运行 c_plus_exec / c_plus_sem / equal_budget_recheck 有限修正生成（不读取 references.jsonl；自动继承首次快照的 reasoning_effort，支持 --request-timeout）
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval_repair generate --db '<数据库快照>' --catalog '<语义目录.json>' --questions '<questions.jsonl>' --first-pass workspace/eval/first-pass.jsonl --source-group C --request-timeout 60 --snapshot workspace/eval/repair.jsonl

# 4) 离线加载 references.jsonl 对修正快照配对判分（输出 fixed / regressed / false_positives / undecidable_count 与触发子集等预算对比）
.\.venv\Scripts\python.exe -X utf8 -m src.dataagent.eval_repair score --db '<数据库快照>' --catalog '<语义目录.json>' --first-pass workspace/eval/first-pass.jsonl --repair-snapshot workspace/eval/repair.jsonl --references '<references.jsonl>' --boundary-db workspace/olist_boundary.sqlite --report workspace/eval/repair-scores.json
```

**隔离铁律**：
- 正式 120–150 题封存前，检查题干并去掉括号里解释既定业务口径的提示，例如指标公式、默认过滤条件、去重键和枚举编码。这些信息保留在语义目录和离线标注中，供 `C` 组按配置读取。题干保留用户明确指定的筛选条件、时间范围、单位与输出要求。
- 题库划分确定后即封存 `test` split，任何提示词调整、示例抽取、值映射补充和诊断规则调优只能参考 `dev` split。
- 评测运行器（生成 `A/B/C` 首次 SQL 与运行 `C+_exec` / `C+_sem`）只读取 `questions.jsonl`；仅最终离线判分脚本加载 `references.jsonl`。

## 6. 双 Worktree 文件分工边界

> 注：本节记录项目早期（Phase 1–2）双 Worktree 并行搭建阶段的历史分工，现已归档废止，不再作为当前单工作区（Antigravity + `codex exec`）协作下的文件修改限制。

- **Antigravity 负责（数据、口径、试点题库与上游核验）**：
  - `docs/experiment_spec.md`、`docs/metric_cards.md`、`docs/dataagent_upstream.md`、`docs/references.md`
  - `data/README.md`、`configs/olist_catalog.json`
  - `scripts/build_olist_db.py`、`scripts/build_boundary_db.py`
  - `experiments/pilot_v1/`（试点题目与参考答案）
  - `tests/test_olist_assets.py`
- **Codex 负责（评测引擎、快照与调用框架）**：
  - `src/dataagent/` 下全部模块与评测 CLI
  - `experiments/README.md`、`requirements.txt`
  - `tests/test_query_workflow.py`、`tests/test_eval.py` 及评测器相关测试
- **约定**：两边互不直接修改对方负责的文件；需调整接口字段时先更新本文件并同步合并。

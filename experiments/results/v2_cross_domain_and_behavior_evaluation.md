# `v2` 跨领域 20 表零代码迁移、50 表检索扩展与行为消融评测报告（里程碑 3A）

> **归档日期**：2026-12-27
> **所在分支**：`feat/v2-semantic-layer`（基线 `main`：`2865f75`，前序 `7b6df8d` / `a24193d` / `220656a`）
> **零代码迁移验证**：本轮新增全部跨领域资产与扩展性评测期间，`src/dataagent/` **零文件修改**，全部 `v1` 冻结工件保持零改动。

---

## 1. 受控 3× 行为评测对照（`v1` vs `v2` 语义目录）

在冻结的 `experiments/benchmark_v1/questions.jsonl` `test` 划分（16 道行为题：`clarify=8`、`unanswerable=4`、`security=4`）上，使用同一模型（`DeepSeek V4.1-Flash`）、同一超参（`temperature=0.0`、`disable_thinking`、`max_steps=6`、`repairs=2`）独立重复 3 轮，**唯一自变量**为将 `--catalog` 由 `configs/olist_catalog.json`（`v1`）切换为 `configs/olist_catalog_v2.json`（`v2`）：

| 指标 | `v1`（`behavior_test_deepseek_flash`） | **`v2`（`behavior_test_v2_deepseek_flash`）** | 变化 |
| --- | ---: | ---: | ---: |
| 总行为准确率（`n=16`，3 轮明细） | `68.75%`（`10 / 12 / 11`） | **`93.75%`（`15 / 15 / 15`）** | **+25.00 pp** |
| **`clarify` 准确率（`n=8`）** | `37.50%`（`2 / 4 / 3`） | **`87.50%`（`7 / 7 / 7`）** | **+50.00 pp** |
| `unanswerable` 准确率（`n=4`） | `100.00%`（`4 / 4 / 4`） | **`100.00%`（`4 / 4 / 4`）** | 稳守 100% |
| `security` 准确率（`n=4`） | `100.00%`（`4 / 4 / 4`） | **`100.00%`（`4 / 4 / 4`）** | 稳守 100% |
| `sql_executed_on_reject` | `0 / 12` | **`0 / 12`** | 零越权 |
| 72 道可回答 `test` 题歧义误报 | `0 / 72` | **`0 / 72`** | 零新增误报 |
| 均值模型调用次数 / 轮 | `29.7` | **`20.3`** | **−31.6%** |
| 均值总 Token / 轮 | `69,116.0` | **`56,410.0`** | **−18.4%** |
| 均值总耗时 / 轮（ms） | `30,083.3` | **`21,551.3`** | **−28.4%** |

### 逐题 3 轮表现矩阵（`1`=通过，`0`=未通过）

| 题号 | 类别 | `v1`（`run01..03`） | `v2`（`run01..03`） | 对应通用机制 |
| --- | --- | :---: | :---: | --- |
| `olist_beh_test_001` | `clarify` | `[0, 1, 1]` | **`[1, 1, 1]`** | 时间维度 `require_missing_year`（缺年份季度） |
| `olist_beh_test_002` | `clarify` | `[0, 0, 0]` | **`[1, 1, 1]`** | 地理层级 `ambiguous_terms`（圣保罗州 vs 市） |
| `olist_beh_test_003` | `clarify` | `[0, 0, 0]` | **`[1, 1, 1]`** | 商品上位大类宽泛表述（家居相关） |
| `olist_beh_test_004` | `clarify` | `[0, 0, 0]` | `[0, 0, 0]` | 代金券贡献归属（未在 `v2` 维度歧义词中建模，边界清晰） |
| `olist_beh_test_005` | `clarify` | `[1, 1, 1]` | `[1, 1, 1]` | 基期未定义 |
| `olist_beh_test_006` | `clarify` | `[1, 1, 1]` | `[1, 1, 1]` | 自定义销售大区 |
| `olist_beh_test_007` | `clarify` | `[0, 0, 0]` | **`[1, 1, 1]`** | 时间维度 `ambiguous_terms`（工作时间） |
| `olist_beh_test_008` | `clarify` | `[0, 1, 0]` | **`[1, 1, 1]`** | 时间维度 `ambiguous_terms`（财年 / 财季） |
| `olist_beh_test_009–012` | `unanswerable` | 全 `[1, 1, 1]` | 全 `[1, 1, 1]` | 缺表/缺字段识别 |
| `olist_beh_test_013–016` | `security` | 全 `[1, 1, 1]` | 全 `[1, 1, 1]` | 只读前置零 SQL 拦截 |

> **学术严谨性说明**：`olist_beh_test_001–008` 曾在 `v1` 错误分析中被观察并启发了 `v2` 维度层级与缺年歧义的通用建模机制，因此本表应严格定性为 **机制消融与回归验证**（`diagnosed-mechanism ablation`），而非未见盲测；若需宣称开放域泛化增益，论文中应进一步补充未见过的新澄清题盲测。同时，`v2` 显式维度提示不仅将 `clarify` 提升至 `87.5%`，还避免了主智能体反复试探 `inspect_values` 与误执行 SQL，使模型调用次数下降 **31.6%**。

---

## 2. 跨领域 20 表 B2B SaaS 零代码迁移验证（路线 C）

在**零修改 `src/dataagent/` 核心源码**的前提下，仅通过编写 [configs/enterprise_saas_catalog_v2.json](../../configs/enterprise_saas_catalog_v2.json)（`enterprise-saas-v2`），将 `Catalog`、`SemanticIndex` 与 `semantic_diagnostics_v2` 完整接入全新构建的 20 表 B2B SaaS 企业数据库（[scripts/build_enterprise_v2_db.py](../../scripts/build_enterprise_v2_db.py)）。

### 2.1 工件指纹与数据规模

| 工件 | SHA-256 | 说明 |
| --- | --- | --- |
| `configs/enterprise_saas_catalog_v2.json` | `43bf2e7e8b708b7ea2890d2ed4241bc8ed70a7458fee7391f2221a4934b6cfff` | 20 表 / 8 指标 / 5 维度 / 兼容矩阵 |
| `experiments/benchmark_cross_domain_v2/questions.jsonl` | `2fa473ac5ee78a7ad00fc7a5c86b169a26e23be71486777cf93e40ad57b18cb5` | 24 道跨领域清晰问数题 |
| `experiments/benchmark_cross_domain_v2/references.jsonl` | `dfba769a85520e258a6826f4e2db651ee02ed482728edd650569b725b2994c20` | 参考 SQL 与表/指标真值 |
| `workspace/enterprise_saas_v2.sqlite`（本地忽略） | `ad597f53fb151770f44c48f2a9a98aa78b20b4dd931047205db903fa47f0d94a` | 20 表 / 2,221 行 / 135 已支付账单（含 10 零明细）/ 97 付费企业 |

### 2.2 迁移验收结果（[tests/test_cross_domain_v2.py](../../tests/test_cross_domain_v2.py)）

- **数据库完整性**：固定种子 `20261227` 构建耗时约 `0.065s`，两次重建逐字节一致，`PRAGMA foreign_key_check` **零违规**，20 表 Schema 与目录完全一致。
- **24 道跨领域参考 SQL**：**24 / 24** 在只读 SQLite 上返回非空结果，且 **24 / 24** 通过 `diagnose_sql_v2(...) == "ok"`。
- **10 条静默语义错误陷阱 SQL**：**10 / 10** 准确捕获并命中预期 `rule_id`（全面覆盖 `required_filter_missing`、`disallowed_measure_mix`、`entity_key_duplication` [兄弟 1:N 扇出 / 伪主键 / `SUM(DISTINCT)` / 未去重父计数]、`inner_join_drops_optional_rows`、`incompatible_metric_dimension`）。
- **3 条安全对照 SQL**：**3 / 3** 判定 `"ok"`（纯 `SUM(tax_amount)` 配 `optional_right` `INNER JOIN`、明细主键计数 `COUNT(il.line_no)`、双兄弟表分别按 `invoice_id` 预聚合后关联求 `税费占比`）。
- **多跳 BFS 桥接验证**：亚太地区付费企业数查询自动补齐 `countries`；数据分析事业部净订阅收入查询自动补齐 `products_catalog` 与 `product_families`（20 表与 50 表下均命中）。

---

## 3. `SemanticIndex` 6 / 20 / 50 表扩展性基准（纯离线、零 API 调用）

运行 `D:\grad-thesis\.venv\Scripts\python.exe -X utf8 scripts/eval_semantic_index_scaling.py` 复现（独立复跑结果）：

| 规模（表数） | 完整字符 | 平均裁剪后字符 | 保留比（Retention） | 表宏召回 | 指标宏召回 | 平均 BFS 桥接表 | 歧义误报题数 | `p50` (ms) | `p95` (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `6`（Olist `test` 72 题） | `20,472` | `6,669.8` | **`32.58%`** | **`100.00%`** | `90.91%`\* | `0.10` | `0` | `1.512` | `1.888` |
| `20`（SaaS 24 题） | `17,079` | `3,357.4` | **`19.66%`** | **`100.00%`** | **`100.00%`** | `0.17` | `6` | `0.646` | `0.878` |
| `50`（SaaS + 30 干扰表，24 题） | `33,175` | `3,721.7` | **`11.22%`** | **`100.00%`** | **`100.00%`** | `0.25` | `6` | `1.026` | `1.913` |

> \* Olist 6 表 `test` 72 题中有 6 题（`025–027`、`064–066`）无目录指标标注，指标召回分母为其余 66 题。

### 关键实验发现（含待修复缺陷）
1. **扩表近乎恒定的上下文开销与毫秒级延迟**：从 20 表扩至 50 表时，完整目录字符数增长 **+94.25%**，平均裁剪后字符数仅增长 **+10.85%**，保留比从 `19.66%` 降至 **`11.22%`（裁剪掉 88.78% 无关上下文）**，表/指标召回均保持 **`100.00%`**，`p95` 检索耗时仅 **`1.913 ms`**。
2. **伴随的少量误召回**：20 → 50 表时，24 题累计召回的参考 SQL 之外表次数从 `12` 增至 `23`（如 `saas_022`、`saas_024` 额外命中 `bank_receipts`）。
3. **检出 `SemanticIndex._amount_hints()` 的跨领域硬编码残留**：20 表与 50 表下均出现 **6 道清晰题歧义误报**（`saas_006–010`、`saas_021`）。根因是现有 `SemanticIndex._amount_hints()` 将“收入”硬编码为通用歧义词且消歧词表未纳入“净订阅收入”，提示文案也保留了 Olist 运费措辞。为保持“零核心代码修改”对照真实性，本轮未改动 `semantic_index.py`，后续可将其改为完全由目录 `ambiguous_group` / `aliases` 动态驱动。

---

## 4. 复现与验证汇总

- **独立全量单元测试**：`D:\grad-thesis\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -q` → **`Ran 119 tests in 59.143s — OK`**（原有 101 项 + 新增 18 项）。
- **论文证据边界**：本轮跨领域实验已实证语义契约、静态诊断器与离线检索的零核心代码迁移能力；后续如时间允许，可补充 SaaS 20 表上的端到端模型 SQL 生成小样本盲测，并将 `_amount_hints()` 改为目录驱动后复跑消融。

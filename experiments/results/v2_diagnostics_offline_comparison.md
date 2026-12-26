# `v2` 阶段性成果与静态诊断离线复测归档报告（里程碑 1–2）

> **归档日期**：2026-12-27
> **所在分支**：`feat/v2-semantic-layer`（基线 `main`：`2865f75`；暂未合并或推送至 `main`）
> **冻结红线**：`configs/olist_catalog.json`、`experiments/benchmark_v1/*`、`workspace/eval/*`、`src/dataagent/semantic_diagnostics.py`、`src/dataagent/eval*.py`、`src/dataagent/model.py`、`src/dataagent/agent.py`、`scripts/build_boundary_db.py` 均保持零改动。

---

## 1. 归档范围与工件指纹

| 工件 | 对应提交 | SHA-256 | 说明 |
| --- | --- | --- | --- |
| `configs/olist_catalog.json` | `v1` 冻结 | `61d7e072be5c05ffcbd44fd447b9cc6e822f5020569ceabbbc0954815fe13330` | 未改动，用作 `v1` vs `v2` 对照基准 |
| `configs/olist_catalog_v2.json` | `7b6df8d` | `4dda6a62dca2da6b4dc1af30b3ddae37468aa241247b4e4e58662caab96a377d` | `olist-v2`（12 项指标 + 5 个显式维度 + 4 条兼容规则） |
| `src/dataagent/semantic_diagnostics_v2.py` | `a24193d` | `2a6451a05273c4e3cd287c87a9937d237a1f2602a198ab1b9c31bad3b0e59cd` | 纯契约驱动静态诊断器（零 Olist 硬编码） |
| `src/dataagent/repair_guard_v2.py` | `a24193d` | `d2d30dbf6c261c5dfc647f9bb2902cb68c1dab6e1c34f939305c5094caf9dd0e` | 前序有效 SQL 回滚保护组件 |

---

## 2. 里程碑 1（路线 A 契约底座，`7b6df8d`）成果摘要

1. **向后兼容的 `v2` 目录 Schema（`src/dataagent/catalog.py`）**：
   - `Join` 新增可选 `optional_right: bool`（在 `orders → order_items` 与 `products → product_category_name_translation` 标注为 `true`）。
   - `Metric` 新增诊断契约字段：`measure_columns`、`disallowed_mix_columns`、`disallowed_distinct_keys`、`disallow_sum_distinct`、`aggregation_semantics`（7 类枚举校验）。
   - 顶层新增一等 `dimensions`（5 个显式维度：客户地理、商品类目、订单时间、支付方式、订单状态）与 `metric_dimension_compatibility`（4 条禁止直接切分规则）。
   - `Catalog.load()` 在目录启用 `v2` 契约时严格校验表/列/层级/指标/维度引用存在性；`Catalog.business_context()` 对 `v1` 目录保持字节级一致（SHA-256 快照回归通过）。
2. **`SemanticIndex` 检索与消歧升级（`src/dataagent/semantic_index.py`）**：
   - 支持维度检索与 BFS 桥接表补齐、基于 `explicit_disambiguators` / `require_missing_year` 的结构化歧义澄清，以及指标–维度不兼容警告；防止地理模糊匹配吞掉州/市显式消歧；`v1` 检索回归 276/276 一致。
3. **12 项异构指标双库实测基线（详见 [docs/metric_cards_v2.md](../../docs/metric_cards_v2.md)）**：

| 版本 | 指标 | 真实库（`data/olist.sqlite`） | 边界库（`olist_boundary.sqlite`） |
| --- | --- | ---: | ---: |
| `v1` 保留 | 已交付订单数 | `96,478` | `3` |
| `v1` 保留 | 商品成交额 | `13,221,498.11` | `280.00` |
| `v1` 保留 | 客单价 | `137.04` | `93.33` |
| `v1` 保留 | 已交付实付总额 | `15,422,461.77` | `350.00` |
| `v1` 保留 | 已交付下单客户数 | `93,358` | `2` |
| `v2` 新增 | 平均履约时长 | `12.56` 天 | `5.82` 天 |
| `v2` 新增 | 准时交付率 | `91.89%` | `100.00%` |
| `v2` 新增 | 客户复购率 | `3.00%` | `50.00%` |
| `v2` 新增 | 已交付运费总额 | `2,198,275.64` | `40.00` |
| `v2` 新增 | 平台运费占比 | `14.25%` | `11.43%` |
| `v2` 新增 | 多件订单占比 | `9.99%` | `66.67%` |
| `v2` 新增 | 分期支付订单占比 | `51.47%` | `33.33%` |

*(注：真实库有 8 笔已交付订单缺少签收时间，两项履约指标按 96,470 笔计；另有 1 笔无支付流水已交付订单保留在分期支付订单占比分母中；7 个手工上位大类覆盖真实库 73 类中的 47 类，全部成员已核验真实存在。)*

---

## 3. 里程碑 2（路线 B 纯契约静态诊断与回滚保护，`a24193d`）实测结果

### 3.1 去硬编码与跨领域验证
- `src/dataagent/semantic_diagnostics_v2.py` 已通过正则静态检查，**零 Olist 表名、列名或指标名硬编码**，全部规则（`required_filter_missing` 含 `IS NOT NULL`、`disallowed_measure_mix`、`entity_key_duplication`、`inner_join_drops_optional_rows`、`incompatible_metric_dimension`）均由 `Catalog` 契约动态派生。
- 在第二业务域（合成 SaaS 目录）上全部 5 类规则、明细主键计数放行、纯求和放行与 M:N 扇出拦截均通过单元测试。
- 在 `pilot_v1` 24/24 参考 SQL、12/12 失败样本及 `olist_catalog_v2.json` 12/12 指标参考 SQL 上全部回归通过。

### 3.2 `v1` vs `v2` 离线复测主表（1,296 条冻结 `benchmark_v1` `test` 首次尝试）

覆盖 3 档模型 × 2 实验组（`C` 与 `C_no_metrics`）× 3 轮（每行 `N = 216`），以 `data/olist.sqlite` 真实库执行结果判定首次 SQL 是否正确：

| 模型 | 实验组 | 版本 | `N` | 正确 | `TP` | **`FP`** | `undecidable` | `missed` | 无 SQL |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `DeepSeek V4.1-Flash` | `C` | `v1` | 216 | 201 | 0 | 14 | 29 | 4 | 0 |
| | `C` | **`v2`** | 216 | 201 | 0 | **6** | 29 | 4 | 0 |
| `DeepSeek V4.1-Flash` | `C_no_metrics` | `v1` | 216 | 160 | 39 | 22 | 21 | 6 | 1 |
| | `C_no_metrics` | **`v2`** | 216 | 160 | **39** | 27 | 21 | 6 | 1 |
| `DeepSeek V4-Pro` | `C` | `v1` | 216 | 182 | 1 | 10 | 18 | 30 | 0 |
| | `C` | **`v2`** | 216 | 182 | **1** | **1** | 18 | 30 | 0 |
| `DeepSeek V4-Pro` | `C_no_metrics` | `v1` | 216 | 138 | 39 | 19 | 22 | 32 | 0 |
| | `C_no_metrics` | **`v2`** | 216 | 138 | **39** | **12** | 22 | 32 | 0 |
| `Gemini 3.5 Flash-Lite` | `C` | `v1` | 216 | 120 | 4 | 18 | 12 | 32 | 51 |
| | `C` | **`v2`** | 216 | 120 | **4** | **14** | 12 | 32 | 51 |
| `Gemini 3.5 Flash-Lite` | `C_no_metrics` | `v1` | 216 | 110 | 26 | 21 | 18 | 18 | 52 |
| | `C_no_metrics` | **`v2`** | 216 | 110 | **26** | **21** | 18 | 18 | 52 |
| **合计** | **全部** | **`v1`** | **1,296** | **911** | **109** | **104** | **120** | **122** | **104** |
| **合计** | **全部** | **`v2`** | **1,296** | **911** | **109** | **81** | **120** | **122** | **104** |

- **主组 `C` 汇总（648 题次）**：`TP` 保持 **`5 → 5`**（零漏检回退），`FP` 从 **`42 → 21`（−50.0%）**；其中 `DeepSeek V4-Pro` 主组 `C` 误拦从 `10` 降至 `1`（−90.0%），`DeepSeek V4.1-Flash` 从 `14` 降至 `6`（−57.1%），`Gemini 3.5 Flash-Lite` 从 `18` 降至 `14`（−22.2%）。
- **全部汇总（1,296 题次）**：`TP` 保持 **`109 → 109`（100% 保持）**，总 `FP` 从 **`104 → 81`（净降 23 次，−22.1%）**。

### 3.3 误拦变化逐题归因
- **`v1` 误拦 → `v2` 放行（共 28 次）**：
  - `deepseek_flash / C`：`run01/olist_test_022, 023`；`run02/olist_test_022, 023, 024`；`run03/olist_test_022, 023, 024`（8 次）
  - `deepseek_v4_pro / C`：`run01/olist_test_022, 024`；`run02/olist_test_022, 023, 024, 053`；`run03/olist_test_022, 023, 024`（9 次）
  - `deepseek_v4_pro / C_no_metrics`：`run01/olist_test_023, 053`；`run02/olist_test_022, 053, 054`；`run03/olist_test_023, 053`（7 次）
  - `gemini_35_flash_lite / C`：`run01/olist_test_053, 054`；`run02/olist_test_054`；`run03/olist_test_054`（4 次）
  - 成因：明细主键计数区分（`COUNT(order_item_id)` 不再误判为订单计数）。
- **`v1` 放行 → `v2` 拦截（共 5 次）**：
  - `deepseek_flash / C_no_metrics`：`run01/olist_test_028, 030`；`run02/olist_test_030`；`run03/olist_test_028, 030`（5 次）
  - 成因：反向 `INNER JOIN`（`order_items INNER JOIN q*_orders`）计算客单价确实会丢弃零明细订单；仅因 Olist 真实库当期无零明细订单才在真实库判对，属隐藏语义隐患。

### 3.4 Gemini 前序有效 SQL 回滚保护复测（`repair_guard_v2.py`）

| 实验组 | 修正模式 | `N` | 触发回滚 | 原 `regressed` | 保护后 `regressed` | 原回退明细 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `C` | `c_plus_exec` | 216 | 0 | 0 | 0 | — |
| `C` | **`c_plus_sem`** | 216 | 6 | **3** | **0** | `run02/023, 053, 054`（均为 `model_error`） |
| `C` | `equal_budget_recheck` | 21 | 2 | 1 | 0 | `run02/053`（`model_error`） |
| `C_no_metrics` | `c_plus_exec` | 216 | 0 | 0 | 0 | — |
| `C_no_metrics` | **`c_plus_sem`** | 216 | 3 | **2** | **0** | `run01/037`、`run03/023`（均为 `model_error`） |
| `C_no_metrics` | `equal_budget_recheck` | 45 | 1 | 4 | 3 | `run01/002, 003` 与 `run02/001`（`executed` 语义退化），`run01/050`（`execution_error` 已恢复） |

`c_plus_sem` 两组合计触发 9 次回滚，**名义回退从 `5` 降至 `0`**；余下 `equal_budget_recheck` 的 3 次回退均为成功执行但结果错误的语义退化，符合设计预期不触发回滚。

---

## 4. 审查迭代记录与复现命令

- 在第 1 轮代码审查中，通过离线复测定位并修复了 4 处通用逻辑缺陷（`SUM(CASE ... THEN child_col END)` 条件求和的 `value_lineage` 误判、超集 `GROUP BY (parent_fk, extra)` 左连 1:1 漏判、`HAVING COUNT(child.fk) > 0` 非父计数查询误判，以及标量子查询引用无过滤 CTE 的 `required_filter_missing` 漏检），使 `TP` 从初版 `102` 恢复至 `109`、总 `FP` 从初版 `110` 降至 `81`。
- 复现命令：
  ```powershell
  D:\grad-thesis\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -q
  D:\grad-thesis\.venv\Scripts\python.exe -X utf8 scripts/compare_diagnostics_v1_v2.py
  ```
- 独立验证结果：`Ran 101 tests in 87.504s — OK`。

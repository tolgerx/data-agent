# `benchmark_v1` 开发集实测与双档模型对比报告（DeepSeek V4 Pro）

## 1. 实验条件与指纹

- **运行日期**：`2026-12-11`
- **代码提交**：`48120d0`
- **题库与划分**：`experiments/benchmark_v1` 的 `split="dev"`、`database="olist"`，共 **36** 道可回答开发题（`olist_dev_001`–`olist_dev_036`，其中 **25** 道开启 `boundary_check`）；`test` 划分（72 道可回答题）及 24 道行为题保持封存未运行。
- **模型与参数**：DeepSeek API `deepseek-v4-pro`（响应字段 `response_model = "deepseek-v4-pro"`），`temperature = 0.0`，`thinking = disabled`（`--disable-thinking`），SQLite 只读查询超时 `10.0` 秒，单次修正上限 `2` 轮。
- **本地运行产物目录**：`workspace/eval/benchmark_v1_dev_deepseek_v4_pro/`（已由 `.gitignore` 忽略）。

| 工件 | SHA-256 |
| --- | --- |
| `data/olist.sqlite` | `035431861e2887ff673b5f07df5e7505f21fbd6f46aebf8e4308bd79d14ded5d` |
| `workspace/olist_boundary.sqlite` | `4130fff8b382ed562202de9aa05226391bba52cc28d8e230390d2dd6858f5a6c` |
| `configs/olist_catalog.json` | `61d7e072be5c05ffcbd44fd447b9cc6e822f5020569ceabbbc0954815fe13330` |
| `experiments/benchmark_v1/questions.jsonl` | `6d1238ea84fce5238059c7939e939b32c902d0db20a5f3ad14dc3b58b9120bdc` |
| `experiments/benchmark_v1/references.jsonl` | `ef0ca11214e9329618f041e20d76131bb511c1e33a222aad397f796853e00542` |
| `first-pass.jsonl` | `177767c9147b58609caed2cd4e795ddb1421e8e74f1c828a7290a8f257d23902` |
| `repair-C.jsonl` | `8ddb2e69957ea394c0606509b58e0df56f25456d650266fc3427d33240be8512` |
| `repair-C_no_metrics.jsonl` | `895b9569792f8eb8b60da0a6974ac66240f0802782f22e9e158b948ef3a7c3ac` |

---

## 2. `deepseek-v4-pro` 首次生成与单因素消融结果

| 组别 | 真实库正确 (`EX`) | SQL 可执行率 | 边界复核正确 | 总 Token | 模型耗时 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `A` · 仅建表 DDL | 16 / 36（**44.4%**） | 36 / 36（100.0%） | 13 / 25（52.0%） | 27,627 | 63,024 |
| `B` · 结构化元数据 | 12 / 36（**33.3%**） | 36 / 36（100.0%） | 13 / 25（52.0%） | 49,953 | 60,888 |
| `C` · 完整业务语义 | **30 / 36（83.3%）** | 36 / 36（100.0%） | **23 / 25（92.0%）** | 162,466 | 54,321 |
| `C_no_metrics` · 移除指标口径 | 21 / 36（**58.3%**） | 36 / 36（100.0%） | 19 / 25（76.0%） | 128,690 | 63,136 |
| `C_no_values` · 移除值映射 | 31 / 36（**86.1%**） | 36 / 36（100.0%） | 23 / 25（92.0%） | 144,739 | 62,878 |

> 注：`C` 组全部 6 道未通过题（`olist_dev_022`–`027`）与 `C_no_values` 组全部 5 道未通过题均不是口径错误，而是结构性超行截断（`truncated`）：模型在 `GROUP BY o.order_id / c.customer_unique_id HAVING COUNT(...) >= k` 外层漏写 `SELECT COUNT(*) FROM (...)`，返回了数千行逐实体明细并在 200 行上限处截断。其中 `olist_dev_026/027` 在 5 笔订单边界库中恰好只有 1 位复购客户，因此边界库偶然通过。

---

## 3. 双档模型横向对比（`deepseek-flash` vs `deepseek-v4-pro`）

| 组别 | `deepseek-flash` 真实库 (`EX`) | `deepseek-flash` 边界库 | `deepseek-v4-pro` 真实库 (`EX`) | `deepseek-v4-pro` 边界库 |
| --- | ---: | ---: | ---: | ---: |
| `A` · DDL | 22 / 36（61.1%） | 18 / 25（72.0%） | 16 / 36（44.4%） | 13 / 25（52.0%） |
| `B` · 结构化元数据 | 23 / 36（63.9%） | 18 / 25（72.0%） | 12 / 36（33.3%） | 13 / 25（52.0%） |
| `C` · 完整业务语义 | **36 / 36（100.0%）** | **25 / 25（100.0%）** | **30 / 36（83.3%）** | **23 / 25（92.0%）** |
| `C_no_metrics` · 移除指标口径 | 24 / 36（66.7%） | 22 / 25（88.0%） | 21 / 36（58.3%） | 19 / 25（76.0%） |
| `C_no_values` · 移除值映射 | 35 / 36（97.2%） | 25 / 25（100.0%） | 31 / 36（86.1%） | 23 / 25（92.0%） |

### 跨模型核心发现

1. **业务语义接地决定准确率上限，并体现跨版本鲁棒性**：注——按现行接口与版本实况，三模型形成单调递增的三档序列（**弱档：`Gemini 3.5 Flash-Lite` < 中档：`DeepSeek V4-Pro`（V4.0） < 强档：`DeepSeek V4.1-Flash`（`V4.1-1017`）**）。`deepseek-v4-pro`（V4.0）与已升级的 `deepseek-flash`（`V4.1-1017`）存在小版本代差，此处作为同厂商跨版本鲁棒性验证，不作为同代参数规模对照（三档跨家族完整对比见 [benchmark_v1_dev_gemini_35_flash_lite.md](benchmark_v1_dev_gemini_35_flash_lite.md)）。作为中档模型，`deepseek-v4-pro` 在无业务语义的 `A` / `B` 组上分别仅获 44.4% / 33.3%，接入完整语义层后跃升至 83.3%（未受截断的 30 题业务口径全对），验证了企业问数瓶颈在于**业务口径接地而非单模型规模**。
2. **两档模型暴露出互补且一致的语义错因**：
   - **客户标识误用**（`A` / `B` 独有高频陷阱）：`deepseek-v4-pro` 在 `A` / `B` 组对所有 6 道客户数题（`olist_dev_001/002/003/025/026/027`）均误用订单级 `customer_id` 代替 `customer_unique_id`，导致复购客户数全部算成 `0`。接入 `C`（或包含字段语义说明的 `C_no_metrics`）后该错误全部消失。
   - **双侧 `1:N` 扇出翻倍**（`A` / `B`）：`deepseek-v4-pro` 在 `olist_dev_017/018/019/021` 直接同层 `JOIN order_items ... JOIN order_payments` 求和，造成金额重复放大。
   - **缺少指标口径时的通用退化**：移除 `metrics`（`C_no_metrics`）后，两档模型均掉回 58%–67% 区间（主要漏加 `order_status = 'delivered'` 或误用签收时间）。
   - **SQL 包装与截断盲区（新发现）**：`deepseek-v4-pro` 在 `olist_dev_022`–`027` 稳定漏掉 `HAVING` 外层计数包装，返回超 200 行被只读执行器截断。由于现有 `eval_repair.py` 对 `truncated` 状态未接入修正回路，这类非报错但结构截断的失败为后续改进提供了直接依据。

---

## 4. 受控修正与等预算对照结果（`deepseek-v4-pro`）

### 4.1 主实验组：`--source-group C`

| 模式 | 初始正确 | 最终正确 | 触发数 | `fixed` | `regressed` | `false_positives` | `undecidable` | 额外调用 / Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `c_plus_exec`（真实库） | 30 / 36 | 30 / 36 | 0 | 0 | 0 | 0 | 0 | 0 / 0 |
| `c_plus_sem`（真实库） | 30 / 36 | 30 / 36 | 0 | 0 | 0 | **0** | **3** | 0 / 0 |
| `equal_budget_recheck` | — | — | 0 | 0 | 0 | 0 | 0 | 0 / 0 |

- 在 30 条正确与 6 条截断的 `C` 首次 SQL 上，`diagnose_sql` 保持 **0 误拦**；`olist_dev_019/020/021` 因使用窗口函数或复杂连接被标记为 `undecidable`（`连接或窗口函数的实体粒度超出静态分析范围`）并按只读规则放行。

### 4.2 诊断能力压力对照：`--source-group C_no_metrics`（单列标注，不与主组 `C` 混表）

| 评估域 / 模式 | 题目数 | 初始正确 | 最终正确 (`EX`) | 触发数 | `fixed` | `regressed` | `false_positives` | 额外调用 / Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **真实库** · `c_plus_exec` | 36 | 21 | 21（58.3%） | 0 | 0 | 0 | 0 | 0 / 0 |
| **真实库** · `c_plus_sem` | 36 | 21 | **32（88.9%）** | **12** | **11** | **0** | **0** | 12 / 46,638 |
| **真实库触发子集** · `equal_budget_recheck` | 12 | 0 | **0（0.0%）** | 12 | **0** | 0 | 0 | 12 / 46,534 |
| **边界库** · `c_plus_exec` | 25 | 19 | 19（76.0%） | 0 | 0 | 0 | 0 | 0 / 0 |
| **边界库** · `c_plus_sem` | 25 | 19 | **22（88.0%）** | 6 | **3** | 0 | 3* | 6 / 23,051 |
| **边界库触发子集** · `equal_budget_recheck` | 6 | 3 | 3（50.0%） | 6 | 0 | 0 | 3* | 6 / 23,010 |

- **严格 1 对 1 等预算配对（真实库 12 题触发子集）**：`c_plus_sem` 首轮即修复 **11 / 12（91.7%）**，`equal_budget_recheck` 仅修复 **0 / 12（0.0%）**（`c_plus_sem_only_correct = 11`、`equal_budget_only_correct = 0`）。
- **唯一未修通案例分析（`olist_dev_021`）**：该题在修正前同时存在两个独立错误——CTE 中漏加 `order_status = 'delivered'`，且外层查询连接 `customers` 后漏写 `GROUP BY c.customer_state` 与 `SUM(...)`（返回了按单条明细排序的 8 笔客户记录而非 8 个州汇总）。`c_plus_sem` 准确诊断并修好了 `missing_delivered_filter`，但外层聚合粒度遗漏不属于当前 4 条指标口径规则范围，说明静态诊断器只能可靠修复规则覆盖范围内的语义错误。
- **\*边界库 `false_positives = 3` 原因同前**：`olist_dev_030/034/035` 在真实 Olist 上均为漏过滤的 `wrong_result` 并被成功修复，但在 5 笔边界库上因非 `delivered` 订单不含对应条件而偶然输出相同数值。

# `benchmark_v1` 开发集实测与修正对照报告（DeepSeek Flash）

## 1. 实验条件与指纹

- **运行日期**：`2026-12-11`
- **代码提交**：`c6a354e`
- **题库与划分**：`experiments/benchmark_v1` 的 `split="dev"`、`database="olist"`，共 **36** 道可回答开发题（`olist_dev_001`–`olist_dev_036`，其中 **25** 道开启 `boundary_check`）；`test` 划分（72 道可回答题）及 24 道行为题保持封存未运行。
- **模型与参数**：DeepSeek API `deepseek-flash`（响应字段 `response_model = "deepseek-flash"`），`temperature = 0.0`，`thinking = disabled`（`--disable-thinking`），SQLite 只读查询超时 `10.0` 秒，单次修正上限 `2` 轮。
- **本地运行产物目录**：`workspace/eval/benchmark_v1_dev_deepseek_flash/`（已由 `.gitignore` 忽略）。

| 工件 | SHA-256 |
| --- | --- |
| `data/olist.sqlite` | `035431861e2887ff673b5f07df5e7505f21fbd6f46aebf8e4308bd79d14ded5d` |
| `workspace/olist_boundary.sqlite` | `4130fff8b382ed562202de9aa05226391bba52cc28d8e230390d2dd6858f5a6c` |
| `configs/olist_catalog.json` | `61d7e072be5c05ffcbd44fd447b9cc6e822f5020569ceabbbc0954815fe13330` |
| `experiments/benchmark_v1/questions.jsonl` | `6d1238ea84fce5238059c7939e939b32c902d0db20a5f3ad14dc3b58b9120bdc` |
| `experiments/benchmark_v1/references.jsonl` | `ef0ca11214e9329618f041e20d76131bb511c1e33a222aad397f796853e00542` |
| `first-pass.jsonl` | `3070eabcee638c829549eef4f622d71afb7bfc25e3df3d1eeaa1a1cb32ee34ac` |
| `repair-C.jsonl` | `251f06a1f12c2beaac95cd6fc7d5c6111d80ff4e0b848d2edcb1516780ba80f4` |
| `repair-C_no_metrics.jsonl` | `e679e24db91c26bd8ea7f85e2f2f8ec2eff7007421ca34e0b32ea0c3c50436ef` |

---

## 2. 首次生成与单因素消融结果（`A / B / C / C_no_metrics / C_no_values`）

| 组别 | 真实库正确 (`EX`) | SQL 可执行率 | 边界复核正确 | 总 Token | 模型耗时 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `A` · 仅建表 DDL | 22 / 36（**61.1%**） | 35 / 36（97.2%） | 18 / 25（72.0%） | 28,087 | 19,808 |
| `B` · 结构化元数据 | 23 / 36（**63.9%**） | 35 / 36（97.2%） | 18 / 25（72.0%） | 50,227 | 18,570 |
| `C` · 完整业务语义 | **36 / 36（100.0%）** | 36 / 36（100.0%） | **25 / 25（100.0%）** | 162,372 | 21,241 |
| `C_no_metrics` · 移除指标口径 | 24 / 36（**66.7%**） | 36 / 36（100.0%） | 22 / 25（88.0%） | 128,950 | 20,923 |
| `C_no_values` · 移除值映射 | 35 / 36（**97.2%**） | 35 / 36（97.2%） | 25 / 25（100.0%） | 144,858 | 20,430 |

### 核心观察（首次生成与消融）

1. **去透题题库有效拉开了基线差距**：去掉括号口径提示后，模型无法再靠猜测拿高分，`A`（61.1%）与 `B`（63.9%）出现大量口径与实体错题，完整 `C` 组（100.0%）相比 `B` 组提升 **+36.1 个百分点**（成本代价为总 Token 约 `3.23×`）。
2. **单因素消融清晰定位了核心增益来源**：仅移除指标口径（`C_no_metrics`）后，准确率从 **100.0% 骤降至 66.7%（-33.3 pp）**，12 道错题全部能正常执行但业务口径出错（100% 静默语义错误）；而移除 `value_mappings`（`C_no_values`）仅丢 1 题（`olist_dev_020` 出现列别名报错 `no such column: paid`），说明 `tables` 列描述与英文表名对部分中文值已提供线索，指标口径卡才是决定性因素。
3. **`A` / `B` 组自然错例分布**：
   - **指标与金额口径错配**：`olist_dev_013/014/015` 在客单价分子混入 `freight_value`；`olist_dev_016/017/018` 把“实付总额”错算为 `price + freight_value` 而非 `order_payments.payment_value`。
   - **枚举值映射失败**：`A` 组 `olist_dev_012` 把“银行付款单”猜成 `'bank_slip'`（正确为 `'boleto'`）。
   - **漏掉 `delivered` 状态或零明细丢单**：`olist_dev_013/030/031–035` 频繁漏加 `order_status = 'delivered'`；`olist_dev_005/017` 在真实库碰巧算对但在边界库因 `INNER JOIN order_items` 丢弃零明细订单而失败。
   - **执行性能与格式错**：`A` 组 `olist_dev_019` 触发 10 秒超时；`B` 组 `olist_dev_007` 返回非有效 JSON（`model_error`）。

---

## 3. 受控修正与等预算对照结果

### 3.1 主实验组：`--source-group C`（复用冻结 `C` 首次 SQL）

| 模式 | 初始正确 | 最终正确 | 触发数 | 修复数 (`fixed`) | 回退数 (`regressed`) | 误拦数 (`false_positives`) | `undecidable` | 额外调用 / Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `c_plus_exec`（真实库） | 36 / 36 | 36 / 36 | 0 | 0 | 0 | 0 | 0 | 0 / 0 |
| `c_plus_sem`（真实库） | 36 / 36 | 36 / 36 | 0 | 0 | 0 | **0** | **3** | 0 / 0 |
| `equal_budget_recheck` | — | — | 0 | 0 | 0 | 0 | 0 | 0 / 0 |

- **关键结论**：在全部 36 条正确 `C` 首次 SQL 上，`diagnose_sql` 保持 **0 误拦**；其中 3 条复杂多指标差额查询（`olist_dev_019/020/021`）使用了 `UNION` / `UNION ALL` 合并州集合，被准确识别为 `undecidable`（`集合操作或递归 CTE 超出静态分析范围`）并按只读规则放行，未产生任何无效调用或正确回退。

### 3.2 诊断能力压力对照：`--source-group C_no_metrics`（单列标注，不与主组 `C` 混表）

由于主组 `C` 在 `deepseek-flash` 上已达 36/36（0 错例可用于验证修复收益），我们在同一批冻结首次输出中的 **`C_no_metrics` 消融组**（存在 12 条全部可执行的静默语义错误）上单独运行 `eval_repair`，直接对比 `c_plus_exec`、`c_plus_sem` 与触发子集上的 `equal_budget_recheck`：

| 评估域 / 模式 | 题目数 | 初始正确 | 最终正确 (`EX`) | 触发数 | `fixed` | `regressed` | `false_positives` | 额外调用 / Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **真实库** · `c_plus_exec` | 36 | 24 | 24（66.7%） | 0 | 0 | 0 | 0 | 0 / 0 |
| **真实库** · `c_plus_sem` | 36 | 24 | **36（100.0%）** | **12** | **12** | **0** | **0** | 12 / 46,350 |
| **真实库触发子集** · `equal_budget_recheck` | 12 | 0 | **0（0.0%）** | 12 | **0** | 0 | 0 | 12 / 46,041 |
| **边界库** · `c_plus_exec` | 25 | 22 | 22（88.0%） | 0 | 0 | 0 | 0 | 0 / 0 |
| **边界库** · `c_plus_sem` | 25 | 22 | **25（100.0%）** | 6 | **3** | 0 | 3* | 6 / 22,876 |
| **边界库触发子集** · `equal_budget_recheck` | 6 | 3 | 3（50.0%） | 6 | 0 | 0 | 3* | 6 / 22,701 |

- **严格 1 对 1 等预算配对（真实库 12 题触发子集）**：在各自仅追加 **1 次**模型调用（Token 几乎相等：`46,350` vs `46,041`）的条件下，`c_plus_sem` 首轮即修复 **12 / 12（100%）**，`equal_budget_recheck` 仅修复 **0 / 12（0%）**（`c_plus_sem_only_correct = 12`、`equal_budget_only_correct = 0`）。
- **\*边界库 `false_positives = 3` 说明**：`olist_dev_030`、`034`、`035` 的初始 `C_no_metrics` SQL 漏掉了 `order_status = 'delivered'`，在真实 Olist 上均判为 `wrong_result` 并被 `c_plus_sem` 成功修复；由于 5 笔边界订单中取消与已发货订单恰好不含 `NULL` 类目且无签收时间，这 3 条漏过滤 SQL 在边界库上偶然输出了与真值一致的数值，导致边界口径下计为 `initial == correct` 且被触发。
- **规则命中明细**：12 题全部触发 `missing_delivered_filter`，其中 `olist_dev_013/014/015` 同时触发 `inner_join_drops_zero_item_orders`，模型在收到明确规则反馈后**均在 1 轮内同时补全状态过滤与 `LEFT JOIN`**。

---

## 4. 后续实验建议

1. 本次 `C` 组已实现 36/36（0 错例），`C_no_metrics` 压力测试也以 **12 vs 0** 验证了语义诊断反馈相对执行反馈与等预算通用复核的显著优势；但主实验组 `C` 仍需在更难结构或更弱模型上检验自然发生的 `C` 错例修复收益。
2. 下一步可保持 `test` 集封存，按需：
   - 用 `deepseek-v4-pro` 在 `dev` 集上补跑对照作为强模型档记录，验证强/轻两档在 `A / B / C` 上的差距；
   - 或推进 Phase 3（语义检索、字段值索引及 ReAct 风格主/子 Agent 编排与 24 道行为题评测）。

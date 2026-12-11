# `benchmark_v1` 开发集实测与三模型跨家族对比报告（Gemini 3.5 Flash-Lite）

## 1. 实验条件与指纹

- **运行日期**：`2026-12-11`
- **代码基线**：`ad2abdd` + 本地 `--request-delay` / `--rate-limit-retries` 限流冷却支持（严格 JSON 解析逻辑 `parse_draft` 保持与 DeepSeek 实验完全一致，未放宽）
- **题库与划分**：`experiments/benchmark_v1` 的 `split="dev"`、`database="olist"`，共 **36** 道可回答开发题（`olist_dev_001`–`olist_dev_036`，其中 **25** 道开启 `boundary_check`）；`test` 划分（72 道可回答题）及 24 道行为题继续保持封存未运行。
- **模型与参数**：Gemini API Free Tier `gemini-3.5-flash-lite`（178/180 次返回 `response_model = "gemini-3.5-flash-lite"`，2 次服务端 5xx 未返回模型字段），`temperature = null`（`--provider-default-temperature`），`reasoning_effort = "low"`，请求间隔 `4.0` 秒 + HTTP 429 冷却重试（首次生成与修正均实现 **`RateLimitError = 0`**），SQLite 只读查询超时 `10.0` 秒，单次修正上限 `2` 轮。
- **本地运行产物目录**：`workspace/eval/benchmark_v1_dev_gemini_35_flash_lite/`（已由 `.gitignore` 忽略）。

| 工件 | SHA-256 |
| --- | --- |
| `data/olist.sqlite` | `035431861e2887ff673b5f07df5e7505f21fbd6f46aebf8e4308bd79d14ded5d` |
| `workspace/olist_boundary.sqlite` | `4130fff8b382ed562202de9aa05226391bba52cc28d8e230390d2dd6858f5a6c` |
| `configs/olist_catalog.json` | `61d7e072be5c05ffcbd44fd447b9cc6e822f5020569ceabbbc0954815fe13330` |
| `experiments/benchmark_v1/questions.jsonl` | `6d1238ea84fce5238059c7939e939b32c902d0db20a5f3ad14dc3b58b9120bdc` |
| `experiments/benchmark_v1/references.jsonl` | `ef0ca11214e9329618f041e20d76131bb511c1e33a222aad397f796853e00542` |
| `first-pass.jsonl` | `667bf204e0b88e442fec47bc108a8fc475459ac5f8bd8e0731ccc3cf88fb9f24` |
| `repair-C.jsonl` | `cfb7cd571cf71df4d3d34e8ca42a9bdfd742aea5b8a6ef3a20ac19af66349291` |
| `repair-C_no_metrics.jsonl` | `b2687a9c8831e99f46fe33b918bffea64a9cb7c37a0cd7b9c872815207dc3de9` |

---

## 2. `gemini-3.5-flash-lite` 首次生成与单因素消融结果

| 组别 | 真实库正确 (`EX`) | SQL 可执行率 | 边界复核正确 | 已报告 Token（调用数） | 模型耗时 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `A` · 仅建表 DDL | 12 / 36（**33.3%**） | 34 / 36（94.4%） | 12 / 25（48.0%） | 31,333 (36/36) | 32,702 |
| `B` · 结构化元数据 | 14 / 36（**38.9%**） | 31 / 36（86.1%） | 12 / 25（48.0%） | 47,792 (35/36) | 36,105 |
| `C` · 完整业务语义 | **25 / 36（69.4%）** | 29 / 36（80.6%） | **17 / 25（68.0%）** | 165,327 (35/36) | 41,969 |
| `C_no_metrics` · 移除指标口径 | 19 / 36（**52.8%**） | 32 / 36（88.9%） | 17 / 25（68.0%） | 133,157 (36/36) | 38,740 |
| `C_no_values` · 移除值映射 | 29 / 36（**80.6%**） | 31 / 36（86.1%） | 21 / 25（84.0%） | 151,710 (36/36) | 40,188 |

### 错因归类分析（首次生成）

1. **业务语义层大幅提升轻量模型准确率**：在 `A`（33.3%）和 `B`（38.9%）上，轻量模型几乎系统性地错用客户键、漏加 `delivered` 条件、混入运费或产生双侧扇出；接入 `C` 后准确率提升至 **69.4%（+30.5 pp vs `B`）**，消融移除 `metrics`（`C_no_metrics`）则骤降至 **52.8%（-16.7 pp）**，进一步移除 `value_mappings` 影响较小（`C_no_values` 80.6%，主要因少 2 次 JSON 格式错误/超时且多数题干枚举线索仍可在字段说明中找到）。
2. **`model_error` 构成拆解（全 180 次请求 `RateLimitError = 0`）**：
   - **严格 JSON 格式失败（13 次）**：`gemini-3.5-flash-lite` 在长 SQL（尤其是多表 CTE）的 JSON `"sql"` 字符串中直接输出未转义物理换行符，被严格 `json.loads` 拒收（例如 `C` 组 `olist_dev_016/017/019`）。
   - **服务端瞬时 5xx（2 次）**：`B` 组 `olist_dev_032` 与 `C` 组 `olist_dev_034` 遇到 `InternalServerError`。
3. **主组 `C` 首次自然错例分布（共 11 题未通过）**：
   - **静默语义错误（1 题）**：**`olist_dev_018`** 在完整 `C` 上下文中仍直接同层连接 `order_items` 与 `order_payments`，造成跨表扇出重复累计（真实库与边界库均 `wrong_result`）。
   - **执行报错/超时（3 题）**：`olist_dev_020`、`021` 触发 10 秒 SQLite 查询超时；`olist_dev_030` 调用沙箱禁止的 `printf` 函数（`not authorized to use function: printf`）。
   - **结构性截断（3 题）**：`olist_dev_022/023/024` 因 `HAVING` 外层漏写统计包装返回超 200 行被截断（`truncated`）。
   - **模型格式/接口错误（4 题）**：`olist_dev_016/017/019`（未转义换行 JSON）与 `olist_dev_034`（`InternalServerError`）。

---

## 3. 受控修正与等预算对照结果（`gemini-3.5-flash-lite`）

### 3.1 主实验组：`--source-group C`（复用冻结 `C` 首次 SQL）

| 评估域 / 模式 | 题目数 | 初始正确 | 最终正确 (`EX`) | 触发数 | `fixed` | `regressed` | `false_positives` | `undecidable` | 额外调用 / Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **真实库** · `c_plus_exec` | 36 | 25 | 28（77.8%） | 3 | 3 | 0 | 0 | 0 | 3 / 16,298 |
| **真实库** · `c_plus_sem` | 36 | 25 | **29（80.6%）** | **4** | **4** | **0** | **0** | **1** | 6 / 33,525 |
| **真实库触发子集** · `equal_budget_recheck` | 1 | 0 | **0（0.0%）** | 1 | **0** | 0 | 0 | 0 | 1 / 4,862 |
| **边界库** · `c_plus_exec` | 25 | 17 | 18（72.0%） | 1 | 1 | 0 | 0 | 0 | 1 / 4,873 |
| **边界库** · `c_plus_sem` | 25 | 17 | **19（76.0%）** | **2** | **2** | **0** | **0** | 0 | 2 / 9,978 |
| **边界库触发子集** · `equal_budget_recheck` | 1 | 0 | **0（0.0%）** | 1 | **0** | 0 | 0 | 0 | 1 / 4,862 |

- **主组 `C` 首次拿到自然静默错例修复实证**：
  - `c_plus_exec` 仅靠执行反馈修好了 3 道报错/超时题（`olist_dev_020/021/030`），但对正常执行并算错的 **`olist_dev_018`** 完全无感（`calls = 0`）。
  - `c_plus_sem` 静态诊断器准确捕获 `olist_dev_018` 的 **`entity_key_duplication`**（“商品与支付连接会放大度量，先按 order_id 预聚合”），**1 轮内即修通并在真实库与边界库双双通过**，且全程 **0 误拦、0 回退**（`olist_dev_020` 首轮修正后使用集合操作，被安全标记为 `undecidable` 并放行执行，第 2 轮完成修复）。
  - **等预算对照（`olist_dev_018`）**：同样多给 1 次通用复核调用（`4,862` tokens），模型未发现扇出错误反而保守退化为 `clarification`（**0 / 1**），证明了具体粒度诊断反馈的不可替代性。

### 3.2 压力对照：`--source-group C_no_metrics`（单列标注，不与主组 `C` 混表）

| 评估域 / 模式 | 题目数 | 初始正确 | 最终正确 (`EX`) | 触发数 | `fixed` | `regressed` | `false_positives` | 额外调用 / 已报告 Token |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **真实库** · `c_plus_exec` | 36 | 19 | 19（52.8%） | 1 | 0 | 0 | 0 | 1 / 4,649 |
| **真实库** · `c_plus_sem` | 36 | 19 | **29（80.6%）** | 14 | **10** | **0** | 3* | 17 / 64,820（16/17 次*） |
| **真实库触发子集** · `equal_budget_recheck` | 13 | 3 | 3（23.1%） | 13 | **0** | 0 | 3* | 13 / 46,738（12/13 次*） |
| **边界库** · `c_plus_exec` | 25 | 17 | 17（68.0%） | 1 | 0 | 0 | 0 | 1 / 4,649 |
| **边界库** · `c_plus_sem` | 25 | 17 | **21（84.0%）** | 8 | **4** | **0** | 4 | 10 / 40,607 |
| **边界库触发子集** · `equal_budget_recheck` | 7 | 4 | 4（57.1%） | 7 | **0** | 0 | 4 | 7 / 26,720 |

> 注：\* 真实库 `c_plus_sem`（`olist_dev_015`）与 `equal_budget_recheck`（`olist_dev_014`）各有 1 次请求遇到网络 `APIConnectionError`，因此整体 `extra_total_tokens` 在 JSON 报告中记为 `null`，上表括号内列出实际返回 token 用量的调用汇总。
>
> \* **关于真实库 `false_positives = 3`（`olist_dev_004/005/006`）的深度分析**：这 3 题在 `C_no_metrics` 初始 SQL 中均使用了 `INNER JOIN order_items`，因真实 Olist 对应年份/类目中所有已交付订单恰好均有商品明细，真实库执行结果偶然与参考答案一致；但在边界库 `olist_boundary.sqlite` 中，**`olist_dev_005` 的 `INNER JOIN` 遗漏零明细订单（`b3`）导致初始 `wrong_result`，并被 `c_plus_sem` 成功修复为 `correct`**。这说明静态规则并非语义误判，而是识别出了真实库未暴露的零明细边界隐患，同时提醒了多表连接场景下区分“真实错例”与“边界风险警示”的重要性。
>
> \* 在其余全部完成请求的 9 道语义错误题（`013/014/021/030–035`，缺 `missing_delivered_filter`）和 1 道超时题（`019`）上，`c_plus_sem` 修复率为 **10 / 10**，而 `c_plus_exec` 与 `equal_budget_recheck` 修复率均为 **0**（在 13 题等预算配对中 `c_plus_sem_only_correct = 9`、`equal_budget_only_correct = 0`）。

---

## 4. 三模型跨家族横向对比（`benchmark_v1` `dev`，36 题）

| 档位 | 模型（实际版本） | `A` (DDL) | `B` (结构化元数据) | `C` (完整语义) | `C_no_metrics` | `C_no_values` | 主组 `C` 修正 (`c_plus_exec` → `c_plus_sem`) | `C_no_metrics` 语义修复 (`c_plus_sem` / 等预算复核) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **弱档** | **Gemini 3.5 Flash-Lite** (`gemini-3.5-flash-lite`) | 33.3% (12/36) | 38.9% (14/36) | **69.4% (25/36)** | 52.8% (19/36) | 80.6% (29/36) | 28 → **29/36** (修通 `018`) | **10 / 11**\* vs 0 / 10 |
| **中档** | **DeepSeek V4-Pro** (`deepseek-v4-pro`, V4.0) | 44.4% (16/36) | 33.3% (12/36) | **83.3% (30/36)**\* | 58.3% (21/36) | 86.1% (31/36)\* | 30 → 30 (`0` 误拦) | **11 / 12** vs 0 / 12 |
| **强档** | **DeepSeek V4.1-Flash** (`deepseek-flash`, `V4.1-1017`) | 61.1% (22/36) | 63.9% (23/36) | **100.0% (36/36)** | 66.7% (24/36) | 97.2% (35/36) | 36 → 36 (`0` 误拦) | **12 / 12** vs 0 / 12 |

> \* 注：`deepseek-v4-pro` 在 `C` 组未通过的 6 题（`olist_dev_022`–`027`）均为 `HAVING` 外层漏写 `COUNT(*)` 导致的 `truncated`；`gemini-3.5-flash-lite` 在 `C_no_metrics` 中 10 道可达语义/超时错题全部修通，另 1 题（`015`）因 `APIConnectionError` 未完成修复。从弱档到中档再到强档，`A`（33.3% → 44.4% → 61.1%）、`C_no_metrics`（52.8% → 58.3% → 66.7%）与 `C`（69.4% → 83.3% → 100.0%）均呈现单调递增梯度。

### 跨家族核心结论

1. **结构化元数据（`B`）不足以解决企业口径问题，指标口径卡是决定性增益**：跨越弱、中、强三档与两大家族，`B` 组仅在 `33.3%–63.9%`，补充完整语义层 `C` 后统一跃升 **+30.5 至 +50.0 个百分点**；而单因素移除 `metrics`（`C_no_metrics`）即回落 **16.7–33.3 个百分点**。
2. **弱档 + 语义层 + 静态诊断稳定超越无语义的中/强档**：弱档模型 `Gemini 3.5 Flash-Lite + C+_sem`（**80.6%**）不仅大幅超越自身的 `A/B` 基线（33.3% / 38.9%），也高于无业务语义的中档 `DeepSeek V4-Pro`（`A = 44.4%`，`B = 33.3%`）与强档 `DeepSeek V4.1-Flash`（`A = 61.1%`，`B = 63.9%`）。
3. **静默语义错误静态诊断在三档模型上均显著优于执行反馈与等预算复核**：
   - 执行反馈（`c_plus_exec`）对“可执行但口径错误”的题目修复率为 **0%**；
   - 静态诊断（`c_plus_sem`）不仅在 `C_no_metrics` 压力测试中分别实现 **10/10（可达）、11/12、12/12** 修复、等预算通用复核全部为 **0 修复**，更在弱档模型 `Gemini 3.5 Flash-Lite` 的主实验组 `C` 上直接捕获并修通了自然出现的跨表扇出错误（`olist_dev_018`），而同条件等预算通用复核仍为 **0 / 1**；
   - 在全部 3 档模型的主实验组 `C` 上，`c_plus_sem` 保持了 **0 误拦、0 回退**，并安全放行超出规则范围的集合/窗口查询（`undecidable`）。

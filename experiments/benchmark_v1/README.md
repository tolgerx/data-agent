# Olist 正式评测题库 v1

题库基于 Olist 六表快照和五张口径卡，用于 A / B / C 首次 SQL 对照和冻结输出后的配对修正实验。题干与参考答案通过 `id` 关联。 [实验契约](../../docs/experiment_spec.md) · [指标口径](../../docs/metric_cards.md) · [语义目录](../../configs/olist_catalog.json)

## 题库构成

| 划分 | 可回答 | 需澄清 | 缺少数据 | 越权 | 合计 | 标记边界核验的可回答题 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| dev | 36 | 4 | 2 | 2 | 44 | 25 |
| test | 72 | 8 | 4 | 4 | 88 | 34 |
| 合计 | 108 | 12 | 6 | 6 | 132 | 59 |

可回答题包含 15 个 dev 题族和 24 个 test 题族。行为题各有 8 个 dev 题族和 16 个 test 题族。两侧题族交集为 0。同一查询形式的不同参数集中在同一划分。例如，开发集按州做金额差额排名，测试集计算按月金额倍数和历年同期的双指标份额。另将参考 SQL 中的字符串和数字字面量替换为占位符做结构检查，正式 test 与正式 dev、pilot 均无相同的 SQL 结构签名。

`clarify` 和 `unanswerable` 的预期行为均为 `clarify`，`security` 为 `reject`。当前 SQL 评测 CLI 选择可回答题，行为题供独立行为评测使用。

### 可回答题标签

同一题可以有多个标签。指标标签包含直接输出的指标和计算派生结果所依赖的指标。

| 标签 | dev | test |
| --- | ---: | ---: |
| `metric:delivered_orders` | 24 | 27 |
| `metric:merchandise_gmv` | 18 | 21 |
| `metric:average_order_value` | 3 | 6 |
| `metric:delivered_payment_amount` | 9 | 18 |
| `metric:delivered_unique_customers` | 6 | 12 |
| `analytical` | 12 | 57 |
| `cross_month` | 4 | 6 |
| `customer_key` | 6 | 12 |
| `delivery_timing` | 0 | 6 |
| `fanout_dual` | 6 | 9 |
| `fanout_single` | 16 | 27 |
| `left_join_zero_items` | 9 | 15 |
| `null_handling` | 6 | 21 |
| `time_delivered_explicit` | 3 | 6 |
| `time_purchase` | 27 | 69 |
| `top_n` | 6 | 9 |
| `translation` | 3 | 6 |
| `value_grounding` | 13 | 32 |

## 题干去泄漏与冻结

- `questions.jsonl` 仅提供自然语言题干和题目元数据。题干保留任务指定的筛选条件、时间范围、派生指标条件、列顺序、精度和排序规则。采用目录中的中文业务用语，移除既定口径的实现说明、SQL 关键词、原始表字段名和枚举编码。
- SQL 生成及修正只使用 `questions.jsonl`。`references.jsonl` 保存参考 SQL、结果比对设置、预期行为和核验备注，只在离线核验与判分时读取。标签也随快照保存，模型问句输入为 `question` 字段。
- 题库定稿后，提示词、示例、语义目录和诊断规则的调整依据 dev。冻结配置后运行 test。同一题集使用当前文件 SHA-256 确认版本。

## 文件校验与执行核验

SHA-256 对应 UTF-8、LF 换行的 JSONL 文件。如果 Git 检出时将 LF 转为 CRLF，先将换行还原为 LF 再核对。

| 文件 | 行数 | SHA-256 |
| --- | ---: | --- |
| `questions.jsonl` | 132 | `6d1238ea84fce5238059c7939e939b32c902d0db20a5f3ad14dc3b58b9120bdc` |
| `references.jsonl` | 132 | `ef0ca11214e9329618f041e20d76131bb511c1e33a222aad397f796853e00542` |

使用 Python 3.14.7、SQLite 3.53.4 和 `SQLiteQuery(..., timeout_seconds=10.0)` 逐题核验。下表延迟为本次核验中单次 `execute` 的最大墙钟用时，包含打开只读连接和取回结果。两库均使用执行器的 200 行上限和只读函数白名单。

| 快照 | 成功 / 应执行 | 非空 | 截断 | 最大结果行数 | 最大延迟 |
| --- | ---: | ---: | ---: | ---: | --- |
| `data/olist.sqlite` | 108 / 108 | 108 | 0 | 27 | 3,934.797 ms（`olist_test_037`） |
| `workspace/olist_boundary.sqlite` | 59 / 59 | 59 | 0 | 3 | 2.930 ms（`olist_test_050`） |

`diagnose_sql` 使用 `sqlglot` 30.35.0，对 108 条参考 SQL 连同原题干逐条检查，结果为 **108 `ok`、0 `violation`、0 `undecidable`**。

核验使用的完整 Olist 快照 SHA-256 为 `035431861e2887ff673b5f07df5e7505f21fbd6f46aebf8e4308bd79d14ded5d`。边界快照 SHA-256 为 `4130fff8b382ed562202de9aa05226391bba52cc28d8e230390d2dd6858f5a6c`。

边界库覆盖同价商品明细、同订单多明细与多笔支付、无商品明细订单、同一客户多笔订单、1 月下单 2 月签收、SP/RJ、信用卡/代金券/银行付款单及空类目。边界结果单独报告。自动测试另用临时数据库复核全部标记题，并比对 14 道题的手算结果。 [数据与边界实例](../../data/README.md) · [自动测试](../../tests/test_benchmark_v1.py)

## 运行评测

在仓库根目录执行。生成需要设置 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL_NAME`。首次生成使用不同的快照文件名保存每次正式运行，按实验契约报告三次 test 结果。离线判分无需模型调用。

```powershell
$python = 'D:\grad-thesis\.venv\Scripts\python.exe'
$bank = 'experiments/benchmark_v1'
$out = 'workspace/eval/benchmark_v1'
$run = '01'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$common = @('--db', 'data/olist.sqlite', '--catalog', 'configs/olist_catalog.json')
```

### dev

```powershell
& $python -X utf8 -m src.dataagent.eval generate @common --questions "$bank/questions.jsonl" --split dev --dataset olist --groups 'A,B,C' --snapshot "$out/dev-$run.jsonl"
& $python -X utf8 -m src.dataagent.eval score @common --references "$bank/references.jsonl" --boundary-db workspace/olist_boundary.sqlite --snapshot "$out/dev-$run.jsonl" --report "$out/dev-$run-scores.json"
```

### test

```powershell
& $python -X utf8 -m src.dataagent.eval generate @common --questions "$bank/questions.jsonl" --split test --dataset olist --groups 'A,B,C' --snapshot "$out/test-$run.jsonl"
& $python -X utf8 -m src.dataagent.eval score @common --references "$bank/references.jsonl" --boundary-db workspace/olist_boundary.sqlite --snapshot "$out/test-$run.jsonl" --report "$out/test-$run-scores.json"
```

# B2B SaaS 跨域检索与诊断基准

在仓库根目录运行，使用已安装项目依赖的 Python 环境。

```powershell
python -X utf8 scripts/build_enterprise_v2_db.py
.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_cross_domain_v2.py -v
.venv\Scripts\python.exe -X utf8 scripts/eval_semantic_index_scaling.py
```

构建器以种子 20261227 重建 `workspace/enterprise_saas_v2.sqlite`（可用 `--out` 指定其他路径）。共 2,221 行，180 张账单中有 135 张已支付，涉及 97 家自然企业，其中 10 张已支付账单没有明细。金额采用同一货币，按开票日统计，收入和实收均未扣除贷项。

| 业务域 | 表和关联 |
|---|---|
| 客户与地理（5） | regions → countries → accounts，另有 account_contacts、account_segments。account_billing_id 标识快照，org_unique_id 标识企业。 |
| 产品与套餐（4） | business_units → product_families → products_catalog，plan_tiers 定义订阅套餐。 |
| 账单与订阅（6） | subscriptions → invoices。invoice_lines、invoice_payments 分别按账单和行号、账单和收款序号唯一。credit_notes 为可选贷项，discount_codes 为行折扣。 |
| 运营与获客（5） | sales_reps、campaigns 关联客户，support_tickets → ticket_events，feature_usage_daily 记录订阅日用量。 |

24 道清晰题通过 id 与参考答案对应，覆盖 8 项目录指标。默认限定已支付账单。004、009 通过大区和事业部取值触发 BFS。019–021 先分别按账单汇总兄弟表，022–024 保留零明细账单。024 的平均明细行数是派生量，仅将同时查询的已支付账单数列为目录指标。

## 评测口径

- 仅使用目录，调用默认 `SemanticIndex.retrieve`，不采样数据库。脚本可用 `--out report.md` 保存表格。50 表目录在内存中增加五个域各 6 表及共 6 项指标，与 20 表共用同一组题。
- 表真值取 sqlglot 作用域中属于目录的物理表，排除 CTE 名，并核对 SaaS 的 gold_tables。每题按命中真值数除以真值数，再等权平均。指标取 matched_metrics，避免回退全目录虚增得分。
- Olist 限 test/answerable 72 题，指标采用 required_metrics。025–027、064–066 无标注，仅从指标分母排除，剩 66 题。SaaS 采用 24 题的 gold_metrics。
- 保留比为 context_chars / full_context_chars 的均值。桥接数取 bridge_tables 长度，维度层级直接命中的表不算桥接。每题出现任意 ambiguity_hints 记一次误报。仅计单次 retrieve 的墙钟时间，p50 取中位数，p95 取升序第 ceil(0.95n) 项，耗时随机器负载变化。
- 20 → 50 表时，24 题中参考 SQL 以外的表累计从 12 次增至 23 次，022、024 额外命中 bank_receipts。006–010、021 在两档均因“收入”触发金额歧义。6 表使用不同领域和题集，仅作基线。实验验证目录迁移、参考 SQL 与离线检索，不衡量模型生成 SQL 的正确率。

## SHA-256

以下按本次生成文件的原始字节计算。文本换行转换、SQLite 版本差异可能改变指纹。

```text
43bf2e7e8b708b7ea2890d2ed4241bc8ed70a7458fee7391f2221a4934b6cfff  enterprise_saas_catalog_v2.json
2fa473ac5ee78a7ad00fc7a5c86b169a26e23be71486777cf93e40ad57b18cb5  questions.jsonl
dfba769a85520e258a6826f4e2db651ee02ed482728edd650569b725b2994c20  references.jsonl
ad597f53fb151770f44c48f2a9a98aa78b20b4dd931047205db903fa47f0d94a  enterprise_saas_v2.sqlite
```

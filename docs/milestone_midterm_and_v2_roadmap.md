# 中期检查封版基线与后续 `v2` 演进规划

> **文档状态**：阶段性封版存档（创建日期：2026-12-14）
> **适用周期**：2026 年 12 月中期检查封版 $\rightarrow$ 2027 年春季 `v2` 迭代与正式毕业答辩
> **定位说明**：本文档记录 `DataAgent` 毕设课题截至中期检查节点的全量冻结基线、已暴露的核心技术短板，以及面向 2027 年春季正式答辩的 `v2` 演进路线（显式维度与层级建模、纯契约驱动与聚合感知静态诊断、跨库迁移验证）。

---

## 1. 中期检查封版基线（`v1` Milestone Snapshot，2026-12-14）

### 1.1 冻结红线与当前交付物状态

为保证中期检查可追溯性与后续 `v1` vs `v2` 对照实验的科学严谨性，**严格保持以下 `v1` 工件冻结不改**：
- 语义目录与数据库：`configs/olist_catalog.json`（`olist-v1`，SHA-256 `61d7e072be5c...`）、`data/olist.sqlite`（SHA-256 `035431861e28...`）、`workspace/olist_boundary.sqlite`（SHA-256 `4130fff8b382...`）
- 基准与隔离参考：`experiments/benchmark_v1/questions.jsonl`（132 题，SHA-256 `6d1238ea84fc...`）、`experiments/benchmark_v1/references.jsonl`（SHA-256 `ef0ca11214e9...`）
- 冻结快照与核心引擎：`workspace/eval/*`、`src/dataagent/semantic_diagnostics.py`、`src/dataagent/eval*.py`、`src/dataagent/model.py`、`src/dataagent/agent.py` 及定稿报告 [benchmark_v1_test_evaluation.md](../experiments/results/benchmark_v1_test_evaluation.md)、[benchmark_v1_statistical_analysis.md](../experiments/results/benchmark_v1_statistical_analysis.md)

当前各条线交付状态：
- **Git 主干（`origin/main`）**：已同步全部实验脚本、Web 演示前后端、部署配置与定稿评测报告（封版提交起点 `8660662`）。
- **USTC Overleaf 毕业论文工程（`D:\grad-thesis\thesis\overleaf-project\`，不入 Git）**：已完成五轮学术审查精修，远程 `XeLaTeX + BibTeX` 编译通过，共 **60 页**、**31 篇**全引参考文献、**0** 编译错误、**0** 未定义引用、**0** `Overfull \hbox` 警告，中英文摘要各占 1 页。
- **中期检查本地归档（`D:\grad-thesis\thesis\midterm-check\`，不入 Git）**：含填报底稿、冻结题库/SHA-256 指纹与评测报告存档。
- **线上交互演示系统**：部署于 `https://data-agent.olgerx.dev`（Oracle ARM64 + Docker Compose + Caddy 自动 HTTPS，支持 SSE 流式审计展示、三档模型调用与离线案例回放）。

### 1.2 `v1` 实证结论与已识别的四项核心短板

在 `benchmark_v1` `test` 划分（72 道未见可回答题，其中 34 题同步复核边界库；另含 16 道未见行为题）上的关键结果：
1. **业务语义层增益**：注入完整业务语义（`C`）相对结构化元数据（`B`），跨弱/中/强三档模型（`Gemini 3.5 Flash-Lite`、`DeepSeek V4-Pro`、`DeepSeek V4.1-Flash`）首次真实库 `EX` 分别提升 **+21.3 pp**（`34.3% → 55.6%`）、**+50.9 pp**（`33.3% → 84.3%`）与 **+22.7 pp**（`70.4% → 93.1%`）；单因素消融表明移除指标口径卡（`C_no_metrics`）会带来 `4.6–20.4 pp` 的显著下跌。
2. **静态语义诊断作用边界**：完整语义下 `c_plus_sem` 与 `c_plus_exec` 总准确率接近（弱档 `58.8%` vs `59.3%`，中档 `86.1%` vs `85.6%`，强档同为 `94.9%`），但能捕获常规反馈漏掉的扇出与丢单错例；在缺失指标定义的压力组（`C_no_metrics`）下，`c_plus_sem` 恢复至 `63.9% / 83.8% / 89.8%`，严格单次调用等预算题目级配对检验跨三档校正后显著优于通用复核（$p_{\mathrm{adj}} < 0.011$）。
3. **语义检索与安全防线**：`SemanticIndex` 在 `test` 72 题上取得 **100.0%** 表与指标召回、**64.66%** 平均上下文字符保留比与 **0 / 72** 歧义误报；行为评测中预设 `security` 越权题 **16/16**（100%）在模型调用前完成拦截，`unanswerable` 缺表题在强档实现 **12/12**（100%）拒答。

**同时暴露出四项最值得在 `v2` 解决的关键瓶颈**（构成明年工作的主要抓手）：
- **短板 1（语义层本体不完整，缺少显式维度与层级建模）**：`v1` 仅建有 5 张指标卡与 4 个平铺字段的 `value_mappings`，未将“维度（Dimension）”设为与 `metrics` 并列的一等建模对象，缺乏地理/商品分类层级（Hierarchy）、同名称歧义标注与“指标–维度可汇总性兼容约束”。行为评测中 `clarify` 准确率仅 **37.5%**（强档），真实轨迹 `olist_beh_test_002`（“圣保罗本地”未区分州与市）与 `olist_beh_test_003`（“家居相关类目”无上位大类映射）均直接源于此。
- **短板 2（静态诊断规则偏依赖表名硬编码，且缺乏聚合语义感知）**：`semantic_diagnostics.py` 存在针对 Olist 表/列的特化判断；一方面 `entity_key_duplication` 未区分明细主键计数 `COUNT(oi.order_item_id)` 与非去重订单计数从而产生误拦，另一方面 `case_10` 复核揭示 `inner_join_drops_zero_item_orders` 仅看连接形式而未判断目标度量聚合语义（纯运费求和下 `INNER JOIN` 与 `LEFT JOIN` 均返回 `385,513.29`，无实际数值差异却仍触发改写）。
- **短板 3（修正闭环缺少前序有效 SQL 回滚保护）**：弱档 `Gemini 3.5 Flash-Lite` 的 5 次名义 `regressed` 100% 由误拦触发二次调用后遭遇 `model_error`（接口异常或 JSON 解析失败）所致，系统尚未保留上一轮已通过只读执行的合法 SQL 兜底。
- **短板 4（单数据库小规模验证限制）**：全部定量实验均仅在 6 张表的 Olist 数据集完成，尚未提供跨业务领域或更大 Schema 规模（20–50 表）下的迁移与扩展性实证。

---

## 2. 面向 2027 年春季正式答辩的 `v2` 演进路线

启动 `v2` 时须遵守一条核心原则：**以 `v1` 为固定对照基线，所有 `v2` 改造均新建配置文件与评测数据集版本号（如 `v2`），使改进收益可通过 `v1` vs `v2` 消融直接量化。**

### 路线 A（P0 核心）：语义层 `v2` — 显式维度层级建模与异构指标扩展

1. **升级语义契约 Schema（新建 `configs/olist_catalog_v2.json`，不动 `olist_catalog.json`）**：
   - 将原五元组 $\mathcal{M}=\langle E,K,A,F,J\rangle$ 扩充为包含**显式维度集合**、**维度层级（Hierarchy）**与**指标–维度可汇总性兼容矩阵**的完整业务语义层：
     - **地理层级与重名歧义标注**：`customer_state`（州） $\rightarrow$ `customer_city`（市） $\rightarrow$ `customer_zip_code_prefix`（邮编），显式标注“圣保罗 / 里约热内卢”等跨行政层级重名实体需触发歧义澄清（`ambiguous_hierarchy`）。
     - **商品类目上位层级**：建立“家居类（`home_living`）” $\rightarrow$ `{cama_mesa_banho, moveis_decoracao, utilidades_domesticas, ...}` 等一级大类到 73 个底层类目的映射层级，并标明口语宽泛概念（如“家居相关”）应优先确认范围或按映射大类汇总。
     - **时间维度与默认粒度规范**：区分 `order_purchase_timestamp`（下单）、`order_approved_at`（审批）、`order_delivered_carrier_date`（发货）、`order_delivered_customer_date`（签收）适用场景，明确年/季/月/日截断及空窗连续时间轴（Time Spine）处理规范。
     - **指标–维度兼容性约束（`metric_dimension_compatibility`）**：显式声明合法切分维度与禁止跨扇出切分（例如禁止用 `order_payments.payment_type` 直接切分 `order_items.price`，否则须通过订单级归因策略或拒算处理）。
2. **扩充 10–12 个有代表性的异构业务指标**：
   - 在现有 5 项最小完备集之上，利用 Olist 既有 6 张表扩充真实企业分析指标，重点覆盖新算法复杂度而非简单叠加相似公式：
     - **履约与时效指标**：平均履约时长（签收减下单天数，涉及日期差与 `NULL` 过滤）、准时交付率（实际签收 $\le$ 预计送达比例，布尔条件比率）。
     - **留存与复购指标**：客户复购率（同一 `customer_unique_id` 跨两笔及以上已交付订单占比，涉及二阶段分组聚合与 CTE）。
     - **结构与支付特征指标**：平台运费占比（`freight_value / payment_value` 跨子表安全关联比例）、分期订单占比、多件订单占比（订单粒度的子表预聚合计数过滤）。
3. **验证目标（`v1` vs `v2` 对照）**：
   - 构造 `benchmark_v2`（扩充维度切分、上位大类、履约/复购及暗含层级歧义的行为题，严格继承模板族零交叉与去透题原则）。
   - 验证显式维度层级接入后，`SemanticIndex` 与主控编排器在 `clarify` 子集上能否较 `v1` 的 **37.5%** 实现大幅跃升，并测算指标增至 10–12 个且加入维度定义后的上下文检索压缩比与准确率变化。

### 路线 B（P0/P1 核心）：静态诊断器 `v2` — 纯契约驱动、聚合语义感知与回滚保护

1. **完全剥离 Olist 表/列硬编码**：
   - 将当前散布在 `semantic_diagnostics.py` 中的表名/字段常量（如 `orders` / `order_items` / `price` / `freight_value` 等特化判断）重构为完全由 `catalog_v2` JSON Schema 驱动的通用规则编译器，依据契约中的 `grain`、`joins.cardinality`、`required_filters` 与 `disallowed_mix_columns` 自动派生作用域检查逻辑。
2. **引入“聚合语义感知”与“主键明细计数区分”**：
   - **消除 `case_10` 类无实际收益的保守误触发**：分析 `inner_join_drops_zero_item_orders` 的触发前提——当查询仅针对右表度量列执行可加总和 `SUM(right_measure)`（如仅统计 `SUM(freight_value)`）且不涉及左表订单计数、`COUNT(*)` 或分母型比率时，零明细订单在求和上贡献为 0，应跳过或降级为信息提示，避免不必要的额外模型改写调用。
   - **区分明细主键计数与订单数（压降主组误拦）**：在 AST 列血缘追踪中识别目标聚合列是否属于子表自有主键或非主表实体键（如 `COUNT(oi.order_item_id)`），仅在指标口径明确指向“订单/客户粒度”而缺乏 `DISTINCT` 时报错，根治 `olist_test_022/023/024/053/054` 等误拦。
   - **新增维度兼容性静态检查规则**：若查询将某指标与兼容矩阵中明确禁用的维度列直接混合分组（且未经过合法预聚合转换），静态报错并给出拆解建议。
3. **修正闭环增加“前序有效 SQL 回滚保护”**：
   - 在受控修正和在线子智能体循环中记录 `last_valid_execution`（上一轮通过沙箱只读执行且未报错的候选 SQL 与结果）；一旦后续修复遭遇 `model_error`（API 异常/超时/JSON 失败）或新语法错误，自动回退保留前序有效结果，把弱档因外部抖动造成的非语义回退降为 **0**。

### 路线 C（P1 重要）：跨领域与大规模 Schema（20–50 表）迁移验证

完成路线 B 的“纯契约驱动零硬编码”重构后，直接回应答辩必问的泛化性质疑：
1. **第二套独立多表业务库适配**：选取一组包含 15–30 张表、含多事实表与星型/雪花维度的公开企业业务库（如 BIRD / Spider 2.0 精选子集或开源零售/SaaS SQLite 库），仅通过编写其 `catalog_v2.json`（零修改诊断与检索核心源码）完成系统接入。
2. **两项补充实证实验**：
   - **跨库迁移小样本盲测**：在第二数据库上测试未见题生成准确率、`C+_sem` 静默错误修复收益与零回退特性，证明方法不绑定于 Olist 6 表；
   - **`SemanticIndex` 表规模扩展性实验**：构建包含 6 表、20 表与 50 表（通过多主题域扩展或混合干扰表）的递增语义目录，观测检索器在表数量扩大后的召回率、上下文字符保留比及延迟变化曲线。

### 路线 D（可选 P2）：解耦式轻量意图与歧义分类器

- 在 `v1` 仅靠全局系统提示与局部分类触发的基础上，评估增加独立前置轻量路由/歧义检测节点（例如在命中多个行政层级重名或低检索置信度时先发 `clarify`），并与路线 A 的“纯目录层级约束方案”做延迟、Token 成本与 `clarify` 准确率消融对照。

---

## 3. 重启 `v2` 时的工程与论文操作守则

1. **分支隔离与向后兼容**：从当前冻结 `main` 新建功能分支（如 `feat/v2-semantic-dimensions`）；所有新配置文件与数据集采用 `_v2` 后缀，**不覆盖** `configs/olist_catalog.json`、`experiments/benchmark_v1/*` 与 `workspace/eval/*`，确保随时能回到或复算 `v1` 基线。
2. **线上演示兼容性**：如将 `v2` 接入 Web 演示（`src/dataagent/server.py` 与 `web/`），继续遵守 Perplexity 冷白设计规范（最高字重 `500`、禁用 `Sparkles`、不展示上下文裁剪率），同时保留 `v1` 在线回放轨迹正常浏览。
3. **评测纪律**：任何 `v2` 评测题库在编制之初必须执行 `dev` / `test` 模板族零交叉隔离；涉及行为澄清的测试用例严禁通过回流 `test` 题原词到系统提示词作弊提分，改进须来自通用语义目录 Schema、维度层级机制或独立前置路由模块。
4. **论文合入策略**：修改毕业论文第 3–6 章前，先按 `AGENTS.md` 规范拉取 USTC Overleaf 网页版最新源码进行 diff；保留 `v1` 核心受控对比数据作主实验基线，将 `v2` 升级作为系统完备性演进、消融提升（特别是 `clarify` 指标改善与误拦下降）及跨库泛化实验补充进对应小节与第 6 章。

---

## 4. 毕业答辩高频追问备忘（`v1` 现状口径 vs `v2` 升级口径）

| 高频答辩追问 | `v1` 现状坦诚回答口径 | 完成 `v2` 后的升级回答口径 |
| --- | --- | --- |
| 1. 为什么语义层只有 5 个指标？ | 这 5 个指标覆盖订单主表、明细行、支付流水、比率分母与伪客户键 5 类核心粒度，是检验静默语义错误的最小完备集合；复杂度主要通过时间窗、同比与跨口径对账体现。 | 已扩充至 10–12 个异构指标，覆盖履约时效、复购率与跨表比例，并与显式维度协同支持企业常见分析需求。 |
| 2. 系统是否缺乏独立的维度建模？ | 是，`v1` 仅通过列注释与平铺 `value_mappings` 做了隐式维度支撑，缺少显式维度层级与指标–维度兼容矩阵；第 4 章中 `37.5%` 的澄清瓶颈正好揭示了这一研究动机。 | 已将 `v1` 契约扩展为“指标 + 显式维度层级 + 可汇总性兼容矩阵”，并实证对比了补充层级建模前后 `clarify` 准确率与跨粒度误切拦截提升。 |
| 3. 完整语义下 `C+_sem` 与 `C+_exec` 准确率接近，为何还需静态诊断？ | 完整语义层下模型已获得大量口径提示，总体准确率接近，但仍会出现偶发双侧扇出（`olist_test_050`）与零明细丢单（`olist_test_022/049`）；在业务语义不完整时（`C_no_metrics`），静态诊断体现出 9.3–17.6 pp 的补偿收益与等预算统计显著优势。 | 静态诊断升级为“契约自动派生 + 聚合语义感知”，在保持无语义压力恢复能力的同时，压降了 `COUNT(detail_pk)` 等误拦率，并消除弱档接口异常回退。 |
| 4. `case_10` 里从 `INNER JOIN` 改成 `LEFT JOIN` 结果没变，为何算有效案例？ | 在实证复核中如实披露了这一现象：纯运费求和场景下零明细订单不贡献运费，因此改写前后同为 `385,513.29`；该案例价值在于展示多步对账机制的同时，揭示了静态规则须结合聚合算子语义才能避免过度触发。 | 已在 `v2` 修复该机制：静态规则根据聚合类型区分“影响分母/计数型”与“纯子表求和型”，此类场景不再触发无效重写调用。 |
| 5. 仅在 Olist 6 张表上验证，如何证明可迁移至更大数仓？ | 当前实验依托 Olist 载体聚焦静默语义错误机理，也已在第 6 章坦诚界定局部硬编码与 6 表规模的局限性。 | 已去除表/列硬编码，并在第二套 15–30 表企业库及 6/20/50 表扩展实验中实证了契约迁移能力与检索召回稳定性。 |

---

## 5. `v2` 实施进度归档（更新日期：2026-12-27）

当前在隔离分支 `feat/v2-semantic-layer`（基线 `main` `2865f75`，暂未合并至 `main`）上已完成前两个里程碑，全程零改动 `v1` 冻结工件，详细报告与指纹见 [v2_diagnostics_offline_comparison.md](../experiments/results/v2_diagnostics_offline_comparison.md)：

- **已完成 · 里程碑 1（路线 A 契约底座，`7b6df8d`）**：扩展 `catalog.py`（向后兼容 `v1` 字节级快照）、新增 `configs/olist_catalog_v2.json`（12 项异构指标 + 5 个一等显式维度层级 + 4 条兼容矩阵）与 [metric_cards_v2.md](metric_cards_v2.md)，并升级 `semantic_index.py` 支持维度检索、BFS 桥接与结构化歧义/禁配提示（双库基线 24/24 精确匹配）。
- **已完成 · 里程碑 2（路线 B 静态诊断 `v2` 与回滚保护，`a24193d`）**：新增零 Olist 硬编码的 `semantic_diagnostics_v2.py`、`repair_guard_v2.py` 与 `scripts/compare_diagnostics_v1_v2.py`。在 1,296 条冻结 `benchmark_v1` `test` 首次尝试离线复测中，`TP` 保持 **`109 → 109`**（零漏检回退），总 `FP` 从 **`104 → 81`（−22.1%）**，主组 `C` `FP` 从 **`42 → 21`（−50.0%）**；Gemini `c_plus_sem` 经回滚保护后名义回退从 **`5 → 0`**。全量单元测试 **`101 / 101 OK`**。
- **已完成 · 里程碑 3A（路线 C 跨领域 20 表零代码迁移、50 表扩展与 `v2` 行为消融）**：详细报告见 [v2_cross_domain_and_behavior_evaluation.md](../experiments/results/v2_cross_domain_and_behavior_evaluation.md)。全程**零修改 `src/dataagent/`**，仅新增 `configs/enterprise_saas_catalog_v2.json` 完成 20 表 B2B SaaS 企业库（2,221 行，24/24 参考 SQL `"ok"`，10/10 陷阱命中，3/3 对照 `"ok"`）；6/20/50 表 `SemanticIndex` 保留比依次降至 `32.58% → 19.66% → 11.22%` 且三档表召回均为 `100.00%`（50 表 `p95` `1.913 ms`，并如实检出 `_amount_hints()` 硬编码残留致 6 题误报）；受控 3× 行为消融（`DeepSeek V4.1-Flash`）中 `clarify` 从 **`37.50%` 升至 `87.50%`**（总行为准确率 `68.75% → 93.75%`，调用 −31.6%，Token −18.4%，72 可回答题 0 歧义误报）。全量单元测试 **`119 / 119 OK`**。
- **已完成 · 里程碑 3B（检索彻底去硬编码、12 题未见行为盲测与 20 表 SaaS 端到端实测）**：详细报告见 [v2_unseen_behavior_and_saas_e2e_evaluation.md](../experiments/results/v2_unseen_behavior_and_saas_e2e_evaluation.md)（全程仅用 `DeepSeek V4.1-Flash`）。`SemanticIndex._amount_hints()` 对 `v2` 目录改为动态生成，20/50 表清晰题歧义误报均由 **`6 → 0`**（三档全为 `0`）；12 题全新未见行为盲测（3× `v1` vs `v2`）中 `clarify` 从 **`16.67%` 升至 `95.83%`**（总准确率 `44.44% → 97.22%`，误执行 SQL `20/24 → 1/24`，调用 −59.6%，Token −54.7%，耗时 −76.5%）；20 表 B2B SaaS 端到端首测中 `A/B/C/C_no_metrics` 分别为 `25.00% / 20.83% / 95.83% / 33.33%`（**`B → C` +75.00 pp**），`C` 上 `c_plus_sem_v2` **0 误拦 / 0 回退**、`C_no_metrics` 上净修 **`+6 题`（`8 → 14`，0 回退，vs `c_plus_exec` 0 修复）**。全量单元测试 **`125 / 125 OK`**。
- **已完成 · 里程碑 4（USTC Overleaf 毕业论文合入）**：已将 `v2` 全部成果（路线 A/B/C 与 3B 实证表及诚实边界分析）合入毕业论文相关章节，经 `olcli` 远程编译通过（**67 页**、**0** 编译错误、**0** 未定义引用、**0** `Overfull \hbox`，中英文摘要各占 1 页）。
- **已归档 · 全面技术审计与后续排期**：已完成对 `feat/v2-semantic-layer`（`5d1940a`）的全栈只读技术审计与 2025–2026 业界对标，全文与 Tier 1–3 路线图见 [v2_architecture_audit_and_roadmap.md](v2_architecture_audit_and_roadmap.md)。**Tier 1** 作为答辩前高性价比候选项按需推进；**Tier 2 / Tier 3** 暂缓留档，待答辩后评估演进。

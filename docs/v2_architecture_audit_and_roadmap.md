<!-- 归档说明 -->
> **文档状态**：只读全面技术审计归档（留存待办路线图）
> **审计日期**：2026-12-27
> **审计分支 / 提交**：`feat/v2-semantic-layer` @ `5d1940a`
> **审计执行**：Codex CLI `gpt-6.3-astra`（`model_reasoning_effort="medium"`，只读模式）
> **当前排期**：
> - **Tier 1**：答辩前高性价比候选项（待按需挑选推进）
> - **Tier 2 / Tier 3**：**暂缓留档**，作为答辩后的工程升级与长期研究 Backlog

---

# DataAgent 全面技术审计与业界对标评估

**审计对象**：`D:\grad-thesis`  
**审计分支**：`feat/v2-semantic-layer`  
**实际 HEAD**：`5d1940abdf139f7546b7829cd575d2bdd6399731`，已核验。  
**审计日期**：2026-12-27

本次采用只读源码审计、配置契约审查、题库结构统计、实验报告交叉核对和官方技术文档对标。没有修改仓库、执行部署、调用模型或运行数据库查询，没有读取 `.env`、真实凭证及 `data/olist.sqlite` 内容。

实验数字来自仓库已提交的报告。我独立核验了部分题库、配置与代码指纹，以及题目分布和统计关系。未重新运行实验，因此以下明确区分**报告实测、源码确认、静态推断、改进建议**。

---

# 1. 总体定位与客观评价

## 1.1 三个评价维度

先给结论。

| 评价维度 | 评级 | 判断 |
|---|---|---|
| 本科毕业设计 | **A / 90–94 分** | 优秀毕设候选，工程完整度和实验意识明显超过一般应用型毕设 |
| 工业界可用性 | **C+ / 55–62 分** | 有较完整的垂直领域 PoC 和演示系统，距离企业生产级自助分析仍有明显差距 |
| VLDB / SIGMOD 主会研究论文 | **Reject** | 缺少具有充分一般性的形式化方法、规模验证及强对照实验 |
| ACL 主会研究论文 | **Reject** | 受控实验有价值，但领域、语言、模型与任务分布不足以支撑普适性结论 |
| 应用型 Workshop / Demo / 本科科研展示 | **有竞争力** | 若进一步收紧研究问题、补齐在线闭环和扩大独立测试集，具有投稿价值 |

以上是我的评审判断，不对应学校官方评分或真实会议录用概率。

### 本科毕设为什么能评到 A

项目已经形成了一条较完整的研究与工程链路：

```text
业务指标定义与数据粒度
        ↓
结构化语义目录
        ↓
Schema / Metric / Value Retrieval
        ↓
LLM SQL Generation
        ↓
SQLite 受限执行
        ↓
SQL AST 静态语义诊断
        ↓
有限反馈修正
        ↓
Agent 编排、Web 交互、证据展示
        ↓
冻结题库、对照实验、统计检验与错误归因
```

其中各环节均能在仓库找到实质实现，尤其是：

- `src/dataagent/semantic_diagnostics_v2.py`
- `src/dataagent/semantic_index.py`
- `src/dataagent/eval_repair.py`
- `src/dataagent/eval_results.py`
- `experiments/results/benchmark_v1_statistical_analysis.md`

真正拉开本科毕设差距的是，项目尝试回答了**哪个机制有效、在哪些条件下有效、什么时候反而有害**，并保留了负面实验结果。

但需要强调，上图描述的是整个仓库具备的组件能力。当前 Web 实际调用链尚未完整接入 v2，后文会详细拆解。

---

## 1.2 四个真正站得住脚的核心亮点

### 亮点一：证明了业务语义信息比单纯结构化 Schema 更重要

根据 `experiments/results/benchmark_v1_test_evaluation.md:44–48`：

| 模型 | A：DDL | B：结构化 Schema | C：完整语义层 | B → C |
|---|---:|---:|---:|---:|
| Gemini 3.5 Flash-Lite | 30.1% | 34.3% | 55.6% | +21.3 pp |
| DeepSeek V4-Pro | 40.3% | 33.3% | 84.3% | +51.0 pp |
| DeepSeek V4.1-Flash | 70.4% | 70.4% | 93.1% | +22.7 pp |

三个模型上方向一致，而 A → B 没有稳定收益。

进一步移除指标定义后，强模型从 93.1% 降至 73.6%，中档模型从 84.3% 降至 63.9%。

这是整个项目最可靠、最值得放在论文摘要和答辩主线中的实验发现。

不过它支持的是**该任务中完整业务知识注入的收益**。由于 C 组同时增加了指标定义、业务说明、口径公式和关联知识，目前无法将全部增益归因于某一种语义层抽象。

---

### 亮点二：真正处理了数据库执行器无法发现的静默语义错误

`semantic_diagnostics.py` 和 `semantic_diagnostics_v2.py` 都超出了常见的 SQL 语法检查。

核心能力包括：

- SQL 作用域解析与列血缘追踪；
- 跨 CTE 的列来源分析；
- 父子实体粒度识别；
- 兄弟明细表 JOIN 扇出检测；
- 可选关系导致的父表记录丢失；
- 必选状态过滤检查；
- 指标与维度不兼容识别。

其中 `semantic_diagnostics_v2.py:45–237` 的 `Relation`、`SelectScope`，以及 `:480–546` 的 `_aggregates()` 是最有技术含量的实现。

实际成功案例见 `benchmark_v1_test_evaluation.md:135`：

`DeepSeek V4-Pro / run02 / olist_test_050` 同层关联商品明细和支付流水，SQL 正常执行，但两个金额均受到扇出影响。

- `C+_exec` 未发现。
- 等预算通用复核仍然错误。
- `C+_sem` 根据 `entity_key_duplication` 提示完成预聚合修复。
- 真实库与边界库均恢复正确。

这个案例足够支撑一次有质量的技术答辩，因为它直接展示了数据建模知识如何介入 LLM 的语义错误修正。

---

### 亮点三：实验设计有较强的因果归因意识

具体证据：

- `docs/experiment_spec.md:93–134` 规定题干与参考答案隔离。
- `src/dataagent/eval_repair.py:343–366` 显式组织配对比较。
- `benchmark_v1_statistical_analysis.md:13–18` 使用题目级聚合，避免把同一道题的三轮生成视为独立样本。
- `eval_results.py:7–51` 对无序结果、多重集、数值容差和重复行进行匹配。
- 真实数据库和五笔订单的手工边界数据库独立报告。

我还直接统计了 `experiments/benchmark_v1/questions.jsonl`：

| 数据划分 | 可回答题数 | 模板族数 |
|---|---:|---:|
| dev | 36 | 15 |
| test | 72 | 24 |

两个划分的 `template_family` 交集为空，test 每个模板族恰好包含三道题。

这说明项目确实执行了模板族隔离。同时也暴露了有效独立样本数量偏少的问题，见第 4 部分。

---

### 亮点四：v2 已经实现有实质内容的领域抽象迁移

对比源码：

- `semantic_diagnostics.py:39–41` 直接包含 `order_items.price`、`freight_value`、`payment_value` 等 Olist 字段。
- `semantic_diagnostics_v2.py:241–293` 从目录建立指标、度量列、主键、关联关系与维度映射。
- `configs/enterprise_saas_catalog_v2.json` 将相同机制应用于账单、收款、产品和企业客户。

根据 `v2_cross_domain_and_behavior_evaluation.md:57–63`：

- 24/24 跨域参考 SQL 放行；
- 10/10 人工静默错误陷阱命中；
- 3/3 安全对照 SQL 放行；
- 多跳维度桥接成功。

而且通过 `git diff 2865f75 HEAD` 可以确认，v2 阶段的 `src/dataagent/` 改动集中在四个文件：

```text
catalog.py
semantic_index.py
semantic_diagnostics_v2.py
repair_guard_v2.py
```

冻结的 v1 核心推理代码与评测代码没有被改写。

**这能够证明诊断规则具有一定程度的配置驱动迁移能力。**

---

## 1.3 五个最大的结构性短板

| 严重程度 | 短板 | 直接证据 |
|---|---|---|
| P0 | v2 实验链路与 Web 默认运行时脱节 | `agent.py:322` 仍调用 `diagnose_sql`，`__main__.py:72` 默认 v1 目录 |
| P0 | 语义层缺少确定性的指标编译能力 | `catalog.py:14–28` 保存字符串公式，v2 诊断器不验证公式等价性 |
| P0 | 强模型完整语义主组中，静态修正未体现稳定净收益 | v1 强模型 `C+_exec` 与 `C+_sem` 均为 94.9% |
| P1 | 第二领域与规模实验的实际任务复杂度有限 | SaaS 24 道参考 SQL 仅涉及 9/20 张表，50 表只测检索 |
| P1 | 业务权限治理、线上质量监测和结果级可验证性不足 | `SQLiteQuery` 使用全局目录白名单，`server.py` 使用访客和可选访问码 |

我认为当前最大的答辩风险是：

> 评委要求现场展示 v2 契约诊断、回滚保护以及 SaaS 跨域问数，随后追问线上演示与论文实验是否使用完全一致的系统。

按 `5d1940a` 的源码，目前不能给出肯定回答。

---

# 2. 架构与语义层设计深度评估

## 2.1 当前路线究竟属于什么技术范式

项目目前采用的是：

**Semantic-context-enhanced Text-to-SQL + Post-generation Static Semantic Checking**

即业务语义增强的自由 SQL 生成，结合生成后的静态口径检查。

实际链路见 `agent.py:207–367`：

```text
自然语言
   ↓
语义目录召回
   ↓
LLM 自由生成 SQLite SQL
   ↓
受限执行
   ↓
静态诊断
   ├── ok             → 接受
   ├── undecidable    → 放行
   └── violation      → LLM 修正
```

注意一个容易被忽略的实现细节：

**当前子智能体在执行之后才进行语义诊断。**

`agent.py:293` 先调用 `executor.execute(sql)`，到 `:322` 才调用 `diagnose_sql()`。

因此当前静态语义诊断并不承担执行前的资源保护或访问控制职责。

业界编译式语义层的典型组织方式则是：

```text
自然语言
   ↓
结构化业务查询意图
   ↓
Metric / Dimension / Filter / Time / Grain
   ↓
语义合法性检查
   ↓
确定性查询计划与 SQL 编译
   ↓
数据库执行
```

两条路线的核心区别在于：**谁拥有最终 SQL 的业务语义决定权。**

---

## 2.2 与业界五类语义层逐项对标

| 系统 | 核心机制 | 相比当前项目的优势 | 代价与局限 |
|---|---|---|---|
| dbt MetricFlow | Entity、Semantic Model、Metric Graph、查询规划 | 根据实体类型规划 JOIN，限制扇出与 chasm join | 需要准确建模实体及指标，特殊查询存在表达限制 |
| Cube | Cube、Measure、Dimension、声明式 JOIN、主键 | 集中定义关联方向、聚合和查询路径 | 模型维护成本较高，错误基数声明仍可产生错误 |
| Snowflake Semantic Views | 数据仓库原生逻辑表、事实、指标与维度 | 原生执行和语义治理，支持特定非可加维度声明 | 平台依赖和定义维护成本 |
| Databricks Metric Views | Unity Catalog 管理的指标定义、JOIN 和窗口度量 | 支持窗口、累计与半可加指标，具有明确的关联语义 | 仍依赖正确的源数据约束和指标建模 |
| Malloy | 声明式分析语言、聚合局部性和 JOIN 基数 | 对不合法的跨粒度聚合提供编译期限制 | 需要额外语言和建模体系 |
| DataAgent v2 | JSON 契约、自由 SQL、AST 静态诊断 | 适应开放式分析，接入轻量，能解释部分错误 | 无法保证任意 SQL 与指标定义等价 |

官方依据：

- [dbt MetricFlow — Joins](https://docs.getdbt.com/docs/build/join-logic)
- [Cube — Joins](https://docs.cube.dev/reference/data-modeling/joins)
- [Snowflake — Semantic Views](https://docs.snowflake.com/en/user-guide/views-semantic/overview)
- [Snowflake — 2026 年 NON ADDITIVE BY 支持](https://docs.snowflake.com/en/release-notes/2026/other/2026-03-05-semantic-views-semi-additive-metrics)
- [Databricks — Metric Views Joins](https://docs.databricks.com/gcp/en/uc-semantics/metric-views/joins)
- [Databricks — Window and Semiadditive Measures](https://docs.databricks.com/gcp/en/uc-semantics/metric-views/advanced-techniques)
- [Malloy — Aggregates](https://docs.malloydata.dev/documentation/language/aggregates.html)

### 两种路线的真实权衡

| 维度 | 自由 SQL + AST 诊断 | 编译式语义层 |
|---|---|---|
| 标准 KPI 一致性 | 受模型和规则覆盖率影响 | 已建模范围内较强 |
| 临时复杂分析 | 强 | 受 IR 和编译器能力限制 |
| 错误发生阶段 | SQL 生成后发现部分错误 | 可在规划阶段拒绝部分非法组合 |
| 初期建设成本 | 较低 | 较高 |
| 长期维护成本 | 规则和例外持续积累 | 主要集中在业务模型及编译逻辑 |
| 未定义业务需求 | 容易给出合理但错误的 SQL | 可以明确拒绝或要求补充模型 |
| 出错定位 | 需结合问题、模型、SQL 和规则 | 可追踪至指标与执行计划 |
| 可重复性 | 受模型采样影响 | 同一结构化计划通常更稳定 |

我不会建议这个项目现在完全重写成 MetricFlow。

更合理的方向是保留自由 SQL 的探索能力，同时把高频、标准、可明确建模的 KPI 收回到确定性编译路径中。

---

## 2.3 `catalog.py` 的抽象质量

### 已经形成的结构

三个目录的实际结构如下。

| 能力 | Olist v1 | Olist v2 | SaaS v2 |
|---|---:|---:|---:|
| 业务表 | 6 | 6 | 20 |
| JOIN 定义 | 5 | 5 | 22 |
| 指标 | 5 | 12 | 8 |
| 显式维度 | 0 | 5 | 5 |
| 指标维度兼容规则 | 0 | 4 | 2 |
| 业务值映射 | 有 | 有 | 有 |
| 聚合语义类型 | 无显式类型 | 有 | 有 |

定义位置：

- `catalog.py:7–38`，`Table`、`Metric`、`Join`
- `catalog.py:40–68`，`AmbiguousTerm`、`Dimension`、`CompatibilityRule`
- `catalog.py:80–84`，七类 `_AGGREGATIONS`
- `catalog.py:103–167`，`_validate_contract()`

值得肯定的是，v2 已经将一部分自然语言业务约定转化成机器能够消费的契约。

例如：

```text
measure_columns
disallowed_mix_columns
disallowed_distinct_keys
aggregation_semantics
optional_right
metric_dimension_compatibility
```

这些字段给了静态分析器相对稳定的输入接口。

### 但当前 Schema 还达不到生产级语义契约的强度

我检查了 `_validate_contract()`，发现以下缺口。

| 契约内容 | 当前校验状态 | 风险 |
|---|---|---|
| `measure_columns` 引用 | 已校验 | 较好 |
| `time_column` 引用 | 已校验 | 较好 |
| 维度名称重复 | 已校验 | 较好 |
| 指标名称重复 | 未见显式拒绝 | `self.metrics` 字典可能覆盖同名指标 |
| `primary_key` / `grain` 是否属于实际列 | 未见完整校验 | 错误实体键污染全部粒度诊断 |
| `entity_key` 的列引用 | 未见对应完整校验 | 指标实体定义可能失效 |
| `joins.on` 的两端及条件有效性 | 未见完整校验 | 错误关联可进入检索和诊断 |
| `cardinality` 枚举合法性 | 未见显式校验 | 拼写错误可能使规则静默失效 |
| `formula` 可解析性与返回类型 | 仅检查非空文本 | 错误公式仍可加载 |
| `required_filters` 完整表达能力 | 加载阶段未充分验证 | 不支持的表达式推迟到诊断阶段暴露 |
| 数据实际唯一性与基数 | 未见运行时持续验证 | 声明和实际数据可能漂移 |

还有一个具体的软件缺陷：

`catalog.py:67、166–167` 将 `CompatibilityRule.resolution` 设为可选，但 `semantic_diagnostics_v2.py:478` 直接通过 `rule["resolution"]` 取值。

一条合法加载、缺少 `resolution` 的禁配规则，在命中时可能触发 `KeyError`。`diagnose_sql_v2()` 的异常处理也没有捕获这一异常。

这是源码可直接推导的缺陷，未进行运行时复现。

**评价：目前属于结构化、部分可验证的业务契约，尚未形成类型安全的语义模型。**

---

## 2.4 多跳 JOIN、环路与扇出

### 已解决的部分

`semantic_index.py:91–125` 的 `_bfs_bridge_tables()` 可以在已选种子表之间补齐中间桥接表。

例如 SaaS：

```text
invoices
    ↓
accounts
    ↓
countries
    ↓
regions
```

以及：

```text
invoice_lines
    ↓
products_catalog
    ↓
product_families
    ↓
business_units
```

`semantic_diagnostics_v2.py:257–284` 又根据 `1:N` 和 `N:1` 构造父子关系、查找关系及主键集合。

这已经能够支持一定程度的跨表推理。

### 没有解决的部分

#### ① BFS 找到最短路径，不保证业务上选对路径

SaaS 本身已经存在真实的路径歧义：

```text
accounts → countries → regions
accounts → sales_reps → regions
accounts → campaigns → sales_reps → regions
```

三个路径可能分别代表客户所在地、负责人所属大区和获客活动所属大区。

`_bfs_bridge_tables()` 使用无向邻接集合、排序和 BFS，没有关联角色、路径优先级、指标限定路径或路径代价。

因此它能解决图连通性，却无法证明哪个业务角色正确。

此外，`retrieve()` 在 `semantic_index.py:488–492` 返回选中节点之间的全部关联边，多个备选路径仍交给模型自行决定。

#### ② 当前扇出检查主要覆盖共享父实体的兄弟明细

`semantic_diagnostics_v2.py:516–522` 遍历：

```python
self.children[p] - {b}
```

因此它擅长识别：

```text
              orders
              /    \
     order_items   order_payments
```

但对于以下场景，未见完整的一般性粒度证明：

- 多层级的事实表与子事实表；
- 桥接表驱动的 M:N；
- 有效日期区间关联；
- 一份事实映射至多个组织身份；
- 多重外键关联同一维表；
- 复合主键只匹配部分字段。

#### ③ `joined_once()` 存在过度推断唯一性的风险

`semantic_diagnostics_v2.py:143–163` 中，除了完全匹配 `grouping_key`，还允许匹配某个父实体键后，将含额外分组列的结果视作单次关联。

但以下两种情况具有本质差别：

```text
GROUP BY order_id, order_purchase_year
GROUP BY order_id, payment_type
```

前者的年份可能由订单唯一决定，后者的支付方式可能同一订单有多个。

现有逻辑没有一般性的函数依赖证明，无法可靠地区分两者。

相关正向测试见 `tests/test_diagnostics_v2.py:96–107`，目前未见针对任意额外分组列的完整反例覆盖。

### 判断

**多跳表召回已经实现，通用 JOIN 语义规划尚未实现。兄弟表扇出具有实际检测能力，一般性粒度安全仍是研究问题。**

---

## 2.5 非可加、半可加和复杂业务指标

当前 `_AGGREGATIONS` 包含七类：

```text
parent_entity_count
additive_detail_sum
ratio_with_parent_denominator
distinct_entity_count
order_level_avg_or_rate
two_stage_entity_rate
cross_child_ratio
```

这是一项合理的抽象尝试，但需要区分两件事情：

1. 能否在配置中描述某指标。
2. 能否判断一条任意 SQL 是否正确实现该指标。

当前第一项强于第二项。

| 业务能力 | 当前支持情况 | 证据与边界 |
|---|---|---|
| 普通可加金额 | 较好 | 商品成交额、净订阅收入 |
| 去重实体计数 | 部分支持 | `disallowed_distinct_keys`、`_aggregates()` |
| 比率与客单价 | 部分支持 | `ratio_with_parent_denominator` |
| 跨事实表比例 | 部分支持 | 平台运费占比、税费占比 |
| 两阶段用户指标 | 可配置 | 客户复购率有完整 SQL 公式 |
| 半可加余额 | 缺失 | 未见按时间维度指定 last/first 等聚合策略 |
| 漏斗转化 | 缺失 | 未见事件顺序、时间间隔和主体约束 |
| 同期群留存 | 缺失 | 未见 cohort anchor、周期偏移和留存分母模型 |
| 窗口分析 | 模型可能生成，诊断不支持 | `semantic_diagnostics_v2.py:580–581` |
| 累计、滚动窗口 | 缺少契约级支持 | 未见窗口范围和时间补齐语义 |

### 最关键的问题：`formula` 没有参与公式等价验证

`configs/olist_catalog_v2.json` 中客户复购率包含：

- 按自然人客户分组；
- 去重订单；
- 至少两笔订单；
- 以全部已购客户作为分母。

但是 `semantic_diagnostics_v2.py` 并没有读取 `formula` 来验证这些计算步骤。

因此，一条 SQL 即使：

- 把复购阈值从两笔写成三笔；
- 将百分比漏乘 100；
- 将分母替换为错误的客户集合；
- 在错误的时间范围内计算首次购买；

也可能不触发目前的静态规则。

这是根据规则覆盖范围作出的静态推断，未见上述反例的实际执行证据。

当前 `aggregation_semantics` 的主要作用是辅助选择检查策略，离完整的指标代数还有距离。

---

## 2.6 一个已经存在的配置一致性缺陷

这是我认为最值得优先修复的 v2 契约问题。

`configs/olist_catalog_v2.json:138–146`：

```text
orders → order_payments
cardinality = 1:N
```

这条关系没有声明 `optional_right: true`。

但在 `configs/olist_catalog_v2.json:484–501`，分期支付订单占比又明确要求保留无支付记录的订单，公式使用 `LEFT JOIN order_payments`。

`docs/metric_cards_v2.md:24` 进一步确认：

> 真实数据中存在一笔没有支付流水的已交付订单，该订单仍然计入分母。

而 `semantic_diagnostics_v2.py:263–264` 只有在声明 `optional_right` 时才会将关系登记到 `self.optional`。

由此可以确认：

**指标公式和数据事实要求保留无支付订单，但对应 JOIN 契约没有完整表达这一约束。**

该关系上的错误内连接不能依靠当前 `optional_right` 检查得到完整保护。

即使最终百分比经过四舍五入后恰好相同，业务含义依然可能错误。

这是一个非常好的反例，也说明为什么企业语义治理不能仅靠编写 JSON。

---

## 2.7 时间角色、时区、财年和口径冲突

Olist v2 已经提供五个时间角色，包括下单、审批、交付物流、签收、预计送达。

`Dimension.time_columns`、`Metric.time_column` 和 `AmbiguousTerm.require_missing_year` 都有实际价值。

但存在以下限制：

- `semantic_index.py:261` 通过 `20[0-9]{2}` 判断年份是否已提供。
- `semantic_diagnostics_v2.py` 未见核对实际 SQL 所用日期列与指标 `time_column` 一致性的逻辑。
- 财年、财季、工作时间主要通过歧义词要求澄清。
- 未见财年起始月份、业务日历、时区转换或日界线契约。
- 未见自然周、ISO 周、零数据月份补齐等一般性时间语义。

这与 v1 实际残余错误相吻合。`benchmark_v1_test_evaluation.md:148–149` 明确记录了连续月份环比、双时间字段和复杂分析错误。

对于多口径冲突，v2 已经具备：

- `ambiguous_group`
- `ambiguous_terms`
- `explicit_disambiguators`
- `metric_dimension_compatibility`

但缺少指标版本、生效日期、组织归属、默认口径优先级和审批状态。

例如同一企业可能同时使用财务收入、销售收入、管理会计收入。当前结构可以描述多个名称，但未见权威口径选择机制。

---

## 2.8 RLS、RBAC 与数据治理

目前 `SQLiteQuery.__init__()` 根据整个目录生成：

```python
self.allowed_columns
```

这是全局表列访问控制。

`server.py:297–311` 提供可选访问码，`:388–400` 提供签名访客 Cookie。

两者分别解决演示准入和访客会话隔离。

未见以下能力：

- 登录主体与企业身份系统集成；
- 用户、角色、组织和数据范围映射；
- 行级权限；
- 基于角色的列级授权；
- 字段脱敏；
- 指标权限；
- 查询目的或数据分级策略；
- 结果导出审批与审计。

尤其需要注意，`SemanticIndex._load_db_values()` 和 `search_values()` 也会访问实际字段值。未来即便在 SQL 执行器中增加 RLS，如果值检索没有共享同一权限上下文，整个系统仍然缺少一致的访问控制。

**企业级落地时，权限必须下沉到可信的查询计划和数据库执行层，并覆盖检索、结果和导出全过程。**

---

# 3. 规模与扩展性瓶颈评估

## 3.1 先明确 6、20、50 表实验实际证明了什么

根据 `v2_unseen_behavior_and_saas_e2e_evaluation.md:13–19`：

| 规模 | 完整字符 | 裁剪后字符 | 保留比例 | 表召回 | 指标召回 | p95 |
|---|---:|---:|---:|---:|---:|---:|
| Olist 6 表 | 20,472 | 6,669.8 | 32.58% | 100% | 90.91% | 1.748 ms |
| SaaS 20 表 | 17,079 | 3,357.4 | 19.66% | 100% | 100% | 0.866 ms |
| SaaS 50 表 | 33,175 | 3,721.7 | 11.22% | 100% | 100% | 1.509 ms |

这些结果说明，当前词法检索对现有题目能够有效压缩目录。

但需要明确四点。

### 第一，50 表没有进行完整 SQL 生成评测

`scripts/eval_semantic_index_scaling.py:150–155` 在内存中扩展目录并复用 SaaS 题目。

没有构造 50 表完整数据库并进行相应的 NL2SQL 盲测。

### 第二，扩展性实验没有加载数据库值索引

脚本 `:129`：

```python
index = SemanticIndex(catalog)
```

Web 服务 `server.py:275`：

```python
semantic_index = SemanticIndex(catalog, db_path)
```

因此报告的毫秒级延迟不包括实际数据库值索引的构建和有值索引情况下的全部检索开销。

### 第三，6 表和 20 表不构成同任务的连续规模曲线

6 表 Olist 的完整目录甚至比 20 表 SaaS 更长。

这已经说明表数不能单独代表语义复杂度。

### 第四，SaaS 的有效表覆盖仅为 9 张

我对 `experiments/benchmark_cross_domain_v2/references.jsonl` 中全部 24 道题的 `gold_tables` 进行了统计。

| 参考表 | 涉及题数 |
|---|---:|
| invoices | 24 |
| invoice_lines | 16 |
| accounts | 7 |
| invoice_payments | 6 |
| regions | 6 |
| countries | 6 |
| product_families | 4 |
| products_catalog | 4 |
| business_units | 3 |

其余 **11 张表没有进入任何一道题的参考 SQL**。

20 表库能够验证存在干扰表条件下的账单分析能力，但不足以证明系统已经具备完整的 20 表跨业务域分析能力。

---

## 3.2 外推到 200–1,000 张表，最先撞墙的顺序

以下排序属于基于源码的架构预测，仓库未见对应规模的实测。

### 第一瓶颈：主智能体上下文持续膨胀

这是一个比当前检索延迟更值得警惕的问题。

`agent.py:486–500` 构造 `catalog_overview` 时遍历：

```python
self.catalog.tables.items()
self.catalog.metrics
```

随后 `:552–560` 每轮决策都向主模型发送整个目录概览。

即使子智能体检索器将目录压缩到 11.22%，主控 Agent 仍然接收所有表名、业务描述、指标别名、定义和过滤条件。

因此：

> 语义检索子模块的压缩率不能直接代表整个 Agent 的上下文压缩率。

规模扩大时可能先出现：

- 主决策 Prompt 过长；
- 多轮重复发送目录；
- 相关信息被大量无关描述淹没；
- 推理成本增加；
- 主题或指标选择错误。

**优先方案**：增加领域路由，将主控上下文限制为候选业务域、候选指标和局部 Schema 子图。

---

### 第二瓶颈：纯词法召回精度下降和无关表膨胀

`SemanticIndex` 当前主要采用：

- ASCII Token；
- 中文单字与双字；
- IDF 加权余弦；
- 别名子串；
- 静态阈值；
- BFS 补桥。

关键代码：

```text
_tokens()                 :59–67
_cosine()                 :70–82
retrieve()                :401–532
top_k_metrics             = 3
top_k_values              = 8
metric cosine threshold   = 0.08
table cosine threshold    = 0.14
dimension threshold       = 0.18
```

尤其是 `:467–486`：

- 遍历所有表及字段；
- 达到阈值就加入候选；
- 未见表数量硬上限；
- 无种子表时退回全部表。

此外，`:507` 在没有指标命中时退回全部指标。

#### 当前已经出现的扩展性信号

`v2_cross_domain_and_behavior_evaluation.md:81` 报告：

- 20 表累计召回 12 次额外表；
- 50 表累计召回 23 次额外表。

根据我统计的 76 次参考表引用，以及报告中的 100% 表召回，可以进一步计算：

| 指标 | 20 表 | 50 表 |
|---|---:|---:|
| 正确参考表引用 | 76 | 76 |
| 额外表引用 | 12 | 23 |
| 平均每题额外表 | 0.50 | 0.96 |
| 表级 Micro Precision | 86.36% | 76.77% |
| 表级 Recall | 100% | 100% |

这里的 Precision 按参考 SQL 表集合计算，其他等价 SQL 路径可能导致该指标低估真实精度。

但趋势很明确：**召回率保持不变的同时，精度已经出现接近 10 个百分点的下降。**

企业中若存在大量：

```text
dwd_order_detail
dws_order_daily
ads_order_summary
order_snapshot
order_refund_detail
order_detail_history
```

仅靠词法重叠，越来越难识别正确事实表、正确粒度和正确时间版本。

---

### 第三瓶颈：Value/Cell Linking 的覆盖与治理

这里需要纠正一个前提。

**项目并没有完全缺失 Value Linking。**

`semantic_index.py` 已实现三类机制：

| 机制 | 位置 |
|---|---|
| 人工业务值映射 | `_match_values():330–365` |
| 数据库低基数文本值索引 | `_load_db_values():186–212` |
| 按需数据库枚举检索 | `search_values():534–602` |

还支持模糊词法匹配。

但现有设计主要适合低基数枚举值。

#### 硬限制一：200 个 distinct 值

`max_distinct_per_column=200`。

超过 200 个不同文本值的字段，整列不会加入预加载索引。

因此高基数商品名称、大规模企业客户名称、门店名称等典型企业字段，很难依赖这一路径完成值定位。

#### 硬限制二：无命中时退回无关枚举

`search_values():578–583` 在带条件查询无结果时，退回该列任意 `DISTINCT` 值。

这对探索字段取值有帮助，但若没有明确区分“精确匹配”和“仅供参考的样例”，可能使模型将无关枚举误当成候选答案。

#### 硬限制三：缺少数据质量和实体归一化

未见系统性支持：

- 别名演化和历史名称；
- 拼写错误及缩写；
- 跨语言实体匹配；
- Unicode、重音与格式归一化；
- 同一公司多个业务 ID；
- 枚举有效期；
- 按权限过滤值索引；
- 候选置信度校准。

#### 硬限制四：枚举扫描的资源成本

`_load_db_values()` 对目录列逐列执行 `DISTINCT` 查询。

对大量数字字段或低基数大表，找到 201 个文本值之前可能需要扫描很大范围的数据。

`server.py:274–276` 在应用初始化时构建该索引，这意味着扩展到上千列时启动时间也可能成为问题。

当前未见启动时长和大规模数据库扫描实测。

---

### 第四瓶颈：手写语义目录及 Schema Drift

当前目录的维护已经涉及：

```text
表说明
字段说明
实体键
数据粒度
关联方向
关联基数
指标定义
指标公式
时间字段
过滤条件
值映射
歧义短语
维度层级
兼容矩阵
禁配字段
```

当指标数从 12 扩展至数百，人工维护会迅速成为主要成本。

例如 `configs/olist_catalog_v2.json` 中商品大类仅覆盖 73 类中的 47 类，来自 `v2_diagnostics_offline_comparison.md:46`。

这体现了人工映射天然具有覆盖率边界。

当前已经存在一定物理结构检查：

`eval_context.py:30–36` 比较实际数据库列与目录列集合。

但它位于评测上下文构造路径。`server.py:536–555` 的健康检查主要验证第一张业务表和状态库可用性。

未见生产启动时完整验证：

- 所有表列类型；
- JOIN 唯一性；
- 外键孤儿率；
- 空值率变化；
- 枚举新增；
- 指标口径版本变化；
- 业务定义与物理数据约束一致性。

因此，**Schema 正常存在但数据语义已经漂移**，会比单纯删列更难发现。

---

### 第五瓶颈：数据库执行引擎和多方言

当前 SQLite 路线适合可复现的实验环境和轻量演示。

但源码中存在较强的方言绑定：

- `semantic_diagnostics_v2.py:567、583` 使用 SQLite 方言解析及限定列。
- `sqlite_query.py` 依赖 SQLite authorizer 和 progress handler。
- `semantic_index.py` 使用 `sqlite_schema`、`typeof()` 等。
- `eval_context.py` 使用 `pragma_table_xinfo`。
- Olist 指标使用 `julianday()` 等 SQLite 函数。
- `model.py:54` 与 `agent.py:46` 的提示词带有订单和 SQLite 场景限定。

| 目标引擎 | 首要适配问题 |
|---|---|
| PostgreSQL | Schema、日期函数、类型、事务只读、超时与原生 RLS |
| DuckDB | 分析函数、文件访问控制、内存与临时文件管理 |
| Snowflake | 多级命名空间、权限角色、计算成本及任务取消 |
| ClickHouse | 聚合函数、分布式查询、JOIN 语义和扫描资源预算 |

`sqlglot` 可以帮助处理语法和部分表达式转换，但不能自动解决业务日期语义、执行权限、计算成本和不同引擎的类型行为。

[Spider 2.0 官方基准](https://spider2-sql.github.io/) 包含 632 个企业级 Text-to-SQL 工作流问题，涉及超过 3,000 列的复杂环境、多种数据库方言以及数据转换任务。

当前 50 表离线目录实验与此类工作负载之间仍有显著距离，未见直接可比的实测证据。

---

# 4. 实验设计与效果含金量审视

这是整个审计中最重要的部分。

## 4.1 分清四个不同的研究命题

| 命题 | 当前证据强度 | 我的判断 |
|---|---|---|
| H1：业务语义层能够提升 SQL 生成准确率 | 强 | 当前最可靠结论 |
| H2：静态诊断可以修复部分执行成功但口径错误的 SQL | 较强 | 有真实案例及配对实验证据 |
| H3：完整语义层下静态诊断仍能稳定提升整体 EX | 弱 | 当前数据不支持 |
| H4：方法能够泛化至真实企业级跨领域场景 | 初步 | 合成第二领域具有可行性证据，外部效度不足 |
| H5：v2 能显著改善特定类型的澄清行为 | 中等 | 已有明显增益，但测试分布较窄 |
| H6：多智能体编排比单智能体更准确 | 不足 | 未见完整、同预算的主任务对照 |

论文中最危险的写法，是把这些不同命题合并为一句“语义层与智能体编排有效提升企业问数准确率”。

它们的证据等级并不相同。

---

## 4.2 v1 的统计设计如何评价

### 优点

`benchmark_v1_statistical_analysis.md` 中进行了：

- 单轮精确 McNemar；
- 题目级三轮胜负聚合；
- 双侧精确符号检验；
- 跨三档模型 Bonferroni 校正；
- `model_error` 与有效输出条件 EX 分离；
- 全量比较与触发子集比较分离。

对于本科毕业设计，这一统计意识是充分的。

尤其是报告没有将 72 道题 × 3 次直接视为 216 个独立样本。

### 缺口一：模板族内部相关性仍然明显

实际 test 的 72 道题由 24 个模板族组成，每族三题。

同一模板的年份、区域、过滤值变化，不一定产生独立的推理难度。

`benchmark_v1_statistical_analysis.md:18` 已经承认这一问题。

建议增加：

- 以 24 个模板族为单位的配对比较；
- 按模板族重采样的 Cluster Bootstrap；
- 平均 EX 差值及置信区间；
- 按模板族统计正收益、负收益和持平比例。

这比继续增加同一道题的第 4、第 5 次模型采样更有研究价值。

### 缺口二：缺少效应量区间

多数报告给出了准确率和 p 值，但缺少差值置信区间。

以 SaaS 主组为例，23/24 对应 95.83%。

按照单题独立的 Wilson 近似，95% 区间约为：

**79.8%–99.3%。**

而且这些题目存在共同指标与模板相关性，该区间仍可能乐观。

所以不能把 95.83% 当成已经精确估计出的跨领域能力。

### 缺口三：模型能力分档和服务稳定性混杂

`benchmark_v1_test_evaluation.md:15–17` 显示，Gemini 与 DeepSeek 使用不同的温度、推理模式和重试策略。

`benchmark_v1_statistical_analysis.md:24–28` 中 Gemini C 组：

- 总样本 216；
- `model_error` 51；
- 端到端 EX 55.6%；
- 有效输出条件 EX 72.7%。

因此所谓“弱模型”标签同时受到接口服务质量、JSON 格式可靠性和实际 SQL 推理能力影响。

我建议论文使用“实验中的较低基线模型”，避免将它解释为独立验证的模型能力严格排序。

---

## 4.3 静态语义诊断的真实边际收益

### 完整语义主组 C

根据 `benchmark_v1_test_evaluation.md:94–109`：

| 模型 | C | C+exec | C+sem | Sem 相对 Exec |
|---|---:|---:|---:|---:|
| Gemini Flash-Lite | 55.6% | 59.3% | 58.8% | −0.5 pp |
| DeepSeek V4-Pro | 84.3% | 85.6% | 86.1% | +0.5 pp |
| DeepSeek V4.1-Flash | 93.1% | 94.9% | 94.9% | 0.0 pp |

统计报告 `:72–74` 中，三档模型全量题目级检验的 p 值均为 1。

因此，**在完整语义主组上，未见静态语义修正能够稳定提高整体执行准确率的统计证据。**

但不显著也不能证明两种方法等效。可供比较的有效胜负题目很少：

- Gemini：3 胜、4 负；
- Pro：1 胜、0 负；
- Flash：1 胜、1 负。

统计功效明显不足。

### 强模型的成本问题更突出

| 指标 | C+exec | C+sem |
|---|---:|---:|
| 最终 EX | 94.9% | 94.9% |
| 平均额外调用 | 2.7 | 10.0 |
| 平均额外 Token | 13,223 | 48,584 |

数据来自 `benchmark_v1_test_evaluation.md:104–105`，均为每轮 72 题的平均额外开销。

静态语义修正消耗了约 **3.67 倍额外 Token**，最终平均 EX 持平。

如果我是企业架构评审人，我不会直接批准在所有强模型查询上启用强制重写。

更合理的策略是：

- 高确定性规则强制阻断；
- 中等置信度规则进行轻量复核；
- 低置信度规则仅记录；
- 根据指标重要性决定是否允许自动修正。

---

## 4.4 真正显著的结果来自压力组

`C_no_metrics` 压力组移除了首次生成阶段的指标口径信息。

| 模型 | C_no_metrics | C+exec | C+sem |
|---|---:|---:|---:|
| DeepSeek V4-Pro | 63.9% | 66.2% | 83.8% |
| DeepSeek V4.1-Flash | 73.6% | 74.1% | 89.8% |

来源：`benchmark_v1_test_evaluation.md:119–126`。

在严格追加一次调用的等预算比较中，`benchmark_v1_statistical_analysis.md:49–51` 给出：

| 模型 | 语义修正胜/负 | Bonferroni 校正后 p |
|---|---:|---:|
| Gemini | 12 / 1 | 0.01025 |
| DeepSeek V4-Pro | 14 / 0 | 0.0003662 |
| DeepSeek V4.1-Flash | 12 / 0 | 0.001465 |

这个结果具有明显价值。

它说明：**在首次生成缺少业务口径信息时，具体的契约诊断反馈比要求模型泛泛地重新检查更有效。**

不过这里存在一个顶会评审一定会提出的问题。

### 诊断器额外获得了完整业务知识

`eval_context.py:49–54` 构造 `C_no_metrics` 时删除首次生成上下文中的 `metrics`。

但语义诊断器仍然使用完整目录。

因此，压力实验实际比较的是：

```text
缺少指标知识的模型 + 通用复核

对比

缺少指标知识的模型 + 拥有完整业务知识的外部诊断器
```

两条路径调用预算一致，但业务知识预算不同。

它可以证明**外部契约反馈的补偿价值**，还不足以完全证明 AST 推理优于其他形式的业务知识补充。

建议新增一个非常关键的对照组：

```text
C_no_metrics + Relevant Metric Card Reinjection
```

在首次错误后，直接提供相关指标定义和公式，允许模型重新生成一次。

随后比较：

1. 通用重新检查；
2. 指标卡重新注入；
3. AST 诊断反馈；
4. 指标卡与 AST 联合反馈。

这是区分“提供了缺失知识”和“静态分析准确定位了错误”的关键实验。

---

## 4.5 v2 离线诊断结果如何评价

根据 `v2_diagnostics_offline_comparison.md:61–79`：

| 指标 | v1 | v2 |
|---|---:|---:|
| 首次生成题次 | 1,296 | 1,296 |
| TP | 109 | 109 |
| FP | 104 | 81 |
| undecidable | 120 | 120 |
| missed | 122 | 122 |
| 无 SQL | 104 | 104 |

进一步计算：

| 指标 | v1 | v2 |
|---|---:|---:|
| 全部告警 Precision | 51.17% | 57.37% |
| 完整语义主组告警 Precision | 10.64% | 19.23% |
| 压力组告警 Precision | 62.65% | 63.41% |

计算依据：

```text
Precision = TP / (TP + FP)

主组 v2 = 5 / (5 + 21)
压力组 v2 = 104 / (104 + 60)
```

这揭示了一个比“误拦下降 50%”更重要的事实。

**即使经过 v2 优化，完整语义主组中约五次告警只有一次对应真实库判错。**

而 `DeepSeek V4.1-Flash` 完整主组中：

```text
TP = 0
FP = 6
undecidable = 29
missed = 4
```

这说明该批强模型主组首次生成上，v2 没有检出新增真实库错误，却仍然产生六次相对于真实库 EX 的误拦。

### 这个 Precision 还要谨慎解释

报告 `:88–90` 指出，新增五次所谓误拦来自 `INNER JOIN` 可能丢弃零明细订单，而真实库中当前数据分布刚好让结果一致。

这类告警可能代表：

- 当前实例上的执行结果正确；
- 对所有符合业务约束的数据库实例并不正确。

因此更严谨的诊断标签应区分：

| 标签 | 含义 |
|---|---|
| Instance FP | 当前数据库结果正确，但被告警 |
| Semantic FP | SQL 实际符合业务定义，却被错误告警 |
| Latent Error | 当前结果偶然正确，边界实例能够暴露错误 |
| Confirmed TP | 已证明存在真实语义错误 |
| Undecidable | 当前规则无法判断 |

当前报告中的 FP 主要基于执行结果判定，不足以直接等同于真正的语义误报率。

这一点其实具有独立的科研价值。

---

## 4.6 `repair_guard_v2` 真正解决了什么

源码非常小，关键逻辑位于 `repair_guard_v2.py:6–14`。

它检查最后一次尝试，如果没有成功执行，就逆序寻找前一次 `executed` 尝试。

该机制能解决：

- API 异常；
- JSON 生成失败；
- SQL 执行错误；
- 其他最终未执行状态。

`v2_diagnostics_offline_comparison.md:94–103` 证实：

- Gemini 两组语义修正累计触发 9 次回滚；
- 名义回退从 5 次降到 0 次。

这是有效的工程改进。

但该逻辑存在三个边界。

### ① 可执行不等于语义正确

如果最后 SQL 执行成功但结果错误，不会回滚。

报告自身已经给出反例，`equal_budget_recheck` 仍保留三次成功执行但结果错误的回退。

### ② 回滚候选可能仍有语义告警

`agent.py:329–336` 中，触发语义违规的 SQL 也会记录：

```python
"execution_status": "executed"
```

而 `select_effective_attempt()` 不检查诊断状态。

未来简单接入线上时，可能把一个已知存在口径风险的候选重新作为有效答案。

### ③ 最终澄清也可能被覆盖

`select_effective_attempt()` 对任何非 `executed` 终态执行同一种选择逻辑。

如果模型在修正阶段发现问题需要澄清，现有选择逻辑并没有明确区分“合理澄清”和“技术故障”。

因此我建议将状态分为：

```text
EXECUTABLE
SEMANTICALLY_ACCEPTED
SEMANTICALLY_UNCERTAIN
SEMANTICALLY_REJECTED
NEEDS_CLARIFICATION
TECHNICAL_FAILURE
```

自动回滚优先选择此前通过检查的候选，无法确认时保留候选并告知用户风险。

---

## 4.7 v2 行为实验的含金量

### 第一套：原 benchmark_v1 的 16 题重跑

`v2_cross_domain_and_behavior_evaluation.md:11–40`：

| 指标 | v1 | v2 |
|---|---:|---:|
| 行为准确率 | 68.75% | 93.75% |
| clarify | 37.50% | 87.50% |
| unanswerable | 100% | 100% |
| security | 100% | 100% |
| 平均调用 | 29.7 | 20.3 |

报告已经主动说明这些题目曾启发 v2 机制设计。

因此这套实验可以支持：

- 修复已知行为错误；
- 验证目录增强机制；
- 量化给定样本上的调用开销下降；
- 证明新机制没有破坏已测拒答行为。

无法支持：

- 未见行为泛化；
- 开放域歧义识别能力；
- 企业自然语言真实意图分布上的 93.75% 准确率。

### 第二套：`benchmark_v2/behavior_unseen` 的 12 题

`v2_unseen_behavior_and_saas_e2e_evaluation.md:27–52`：

| 指标 | v1 | v2 |
|---|---:|---:|
| 总行为准确率 | 44.44% | 97.22% |
| clarify | 16.67% | 95.83% |
| 预期澄清题中的 SQL 记录 | 20/24 | 1/24 |
| 平均模型调用 | 33.00 | 13.33 |
| 平均 Token | 84,307 | 38,218 |
| 平均总耗时 | 49,252 ms | 11,556 ms |

增益很大，但我交叉检查题干和目录后发现一个重要边界。

| 新题考察表达 | v2 目录中是否已有对应规则 |
|---|---|
| 里约热内卢 | 有 |
| 里约 | 有 |
| 电子相关 | 有 |
| 时尚相关 | 有 |
| Q3 | 有 |
| 第四季度 | 有 |
| 支付方式 × 商品成交额 | 有 |
| 商品类目 × 已交付实付总额 | 有 |

对应 `configs/olist_catalog_v2.json:598–623、717、726、840、876` 及兼容矩阵。

我还检查了早期提交 `7b6df8d`，其中已经存在这些词条。

因此未见证据表明作者在新题完成后才回填这些规则，这一点应当公平承认。

但这八道澄清题本质上验证的是：

**已有业务知识和歧义规则能否在新问句中被正确触发。**

它还没有验证：

- 未收录实体的重名；
- 未收录商品上位类；
- 新型归因口径冲突；
- 不依赖显式关键词的隐含歧义；
- 用户故意省略业务上下文的多轮追问。

### 更重要的判分问题

`src/dataagent/eval_behavior.py:233–239`：

```python
actual = STATUS_TO_BEHAVIOR.get(trace.get("status"), "failed")
correct = actual == expected
```

也就是说，目前主要评估行为类别。

`behavior_unseen/references.jsonl` 中两道 `unanswerable` 的预期动作同样是 `clarify`。

所以一个模型即使提出了不相关的澄清问题，也可能因为动作正确而获得正确标签。

另外，`:238`：

```python
sql_executed = any(
    run.get("sql") is not None
    for run in trace.get("subagent_runs", [])
)
```

这里实际检查的是子任务最终 SQL 字段是否存在。

它无法完整区分：

- 生成过 SQL；
- 尝试执行过 SQL；
- 成功执行过 SQL；
- 早期执行后最终转为澄清。

因此报告中的 `sql_executed_on_clarify` 更准确的表述应是当前代理指标，而非经过数据库执行事件验证的精确执行次数。

还有一个独立问题：四道 `clear_controls` 验证的是 `ambiguity_hints` 为空，没有证据表明它们全部经过相同的三轮模型行为测试。

**97.22% 是一个值得展示的受控结果，但尚不是用户交互正确率。**

---

## 4.8 SaaS 20 表端到端实验的外部效度

### 正面结果

`v2_unseen_behavior_and_saas_e2e_evaluation.md:60–81`：

| 组别 | EX | 平均 Token |
|---|---:|---:|
| A | 25.00% | 1,402.7 |
| B | 20.83% | 2,682.5 |
| C | 95.83% | 8,364.2 |
| C_no_metrics | 33.33% | 6,881.3 |

压力组：

```text
C_no_metrics       8/24
C+exec             8/24
C+sem_v2          14/24
```

6 道净修复、0 回退，属于明确的可行性证据。

但我认为这里至少有六个需要主动披露的限制。

### ① 第二领域实际上高度接近 Olist 的关系结构

| Olist | SaaS |
|---|---|
| orders | invoices |
| order_items | invoice_lines |
| order_payments | invoice_payments |
| customer_unique_id | org_unique_id |
| delivered | paid |
| 商品成交额 | 净订阅收入 |
| 客单价 | 账单均价 |
| 平台运费占比 | 税费占比 |

这验证了同类关系结构下的抽象复用。

对库存余额、金融账户、事件流、物流轨迹、人力组织历史等异构数据模型的迁移能力，未见证据。

### ② 合成数据存在很强的确定性规律

`scripts/build_enterprise_v2_db.py:169–196`：

- 180 张账单；
- 固定种子；
- 日期固定间隔递增；
- 税额固定为净额的 8%；
- 已支付账单按规则生成收款；
- 账单 ID、账户快照 ID、订阅 ID 使用相同循环变量；
- 收款金额依赖由明细计算出的总额。

这些设计有利于复现和人工构造边界，却也可能使部分错误 SQL 偶然得到正确结果。

例如在当前数据生成方式下，部分错误关联键或利用固定税率的替代计算，有可能无法通过单数据库 EX 区分。

### ③ A/B 组可能缺少任务本身所需的业务定义

`benchmark_cross_domain_v2/README.md:20` 明确默认限定已支付账单。

但题目中“净订阅收入”“账单均价”“税费占比”等业务概念，单凭物理 DDL 并不一定能推断出唯一含义。

因此 B → C 的 +75 pp 同时衡量了：

- 业务定义的可获得性；
- 业务语义表示；
- SQL 生成能力；
- 固定业务规则的遵循能力。

不宜将 +75 pp 全部归因于某一种新算法。

### ④ 性能收益伴随大量上下文增长

C 组平均 Token 为 B 的约 3.12 倍。

当前实验没有等 Token 的业务知识对照，也没有将完整 SQL 公式替换成等价自然语言定义进行比较。

### ⑤ 所谓端到端主要覆盖 SQL 生成与修正

`scripts/run_v2_cross_domain_eval.py:139–190` 使用：

```text
build_contexts
→ generate
→ executor.execute
→ diagnose_sql_v2
→ run_guarded_repair
```

它没有通过：

- `DataAgentOrchestrator.run()`；
- Web SSE；
- `SemanticIndex.retrieve()` 的动态上下文裁剪路径；
- 主智能体多步决策；
- 最终自然语言答案生成。

因此应将其称为：

**20 表跨域 SQL 生成与受控修正端到端实验。**

它不能直接代表 Web 产品的实际问答成功率。

### ⑥ 参考答案与生成流程的隔离程度弱于 v1

`run_v2_cross_domain_eval.py:151–161` 在首次生成之前已经加载参考 SQL，并构造 `expected_result` 和 `assessors`。

从 `make_ask()`、`make_assessor()` 和 `eval_repair._feedback()` 的实际参数传递看，未见将正确答案或正确性标签直接送入模型的证据。

但参考答案和生成逻辑处于同一执行进程，隔离强度低于 v1 的独立生成和离线判分设计。

建议后续恢复双阶段隔离，以减少评审质疑。

---

## 4.9 额外发现的实验一致性问题

### 问题一：同一批首次生成的正确数存在差异

`benchmark_v1_statistical_analysis.md:37`：

```text
DeepSeek V4.1-Flash / C_no_metrics
159 / 216
```

`v2_diagnostics_offline_comparison.md:65–66`：

```text
DeepSeek V4.1-Flash / C_no_metrics
160 / 216
```

存在一题差异。

`scripts/compare_diagnostics_v1_v2.py:49–74` 重新执行 SQL，并对超时进行独立重试，这可能导致结果变化。

但在不访问冻结运行产物的约束下，未见足够证据确定具体原因。

论文应明确区分原始冻结判分和离线重放判分，并列出发生变化的题号。

### 问题二：v2 目录指纹存在换行符差异

我独立计算得到：

| 来源 | SHA-256 前缀 |
|---|---|
| Git HEAD 中的 LF 文件 | `f259e02d05a4` |
| Windows 工作区 CRLF 文件 | `4dda6a62dca2` |
| 离线诊断报告中的指纹 | `4dda6a62dca2` |

已经验证将 Git 文件的 LF 转成 CRLF 后，指纹与报告完全一致。

这不是业务内容被修改，但会影响 Linux 环境的论文复现。

建议同时记录文件原始字节指纹，以及规范化为 UTF-8、LF 后的指纹。

### 问题三：跨域零代码迁移需要限定阶段

`v2_cross_domain_and_behavior_evaluation.md` 的 3A 阶段确实报告未修改核心源码。

但之后 3B 阶段修改了 `_amount_hints()`，才将 SaaS 歧义误报从 6 降到 0。

并且 `semantic_index.py:17–18` 仍存在固定的中文金额和会计词表。

所以更准确的结论是：

> 诊断器可通过契约迁移到第二领域，检索器经过一次跨域通用化后消除了已发现的金额误报。

整个系统完全零硬编码、任意领域零代码迁移，目前未见证据。

---

# 5. 智能体运行时、安全与工程产品化评估

## 5.1 当前实际存在多条运行路径

这是仓库架构上需要首先理清的问题。

| 路径 | 检索 | 诊断 | 修正 | 使用位置 |
|---|---|---|---|---|
| `workflow.py` | `catalog.context_for()` | 未见语义诊断 | 执行错误重试 | LangGraph 基础查询 |
| `agent.py` | SemanticIndex | v1 `diagnose_sql` | 有限语义修正 | Agent、Web |
| `eval_repair.py` | 冻结实验上下文 | v1 | 配对受控修正 | v1 正式实验 |
| `run_v2_cross_domain_eval.py` | 完整实验上下文 | v2 | v2 guard | SaaS 实验 |
| `compare_diagnostics_v1_v2.py` | 冻结 SQL | v1 与 v2 | 离线重放 | 诊断比较 |

`workflow.py:20–82` 实现的是 LangGraph 生成、执行、重试流程。

`agent.py:391–656` 的实际 ReAct 主循环由 Python 手写实现。

`server.py:940–957` 创建的是 `DataAgentOrchestrator`。

因此答辩时，建议准确描述：

- 已实现 LangGraph 的基础查询工作流；
- 主/子智能体 ReAct 编排采用显式控制循环；
- 当前 Web 使用后者。

将整个在线系统直接描述为 LangGraph 驱动的多智能体执行图，会与实际调用链不完全一致。

---

## 5.2 v2 与 Web 的脱节程度

我核验了默认启动路径。

```text
Dockerfile:48
    ↓
python -m dataagent serve
    ↓
src/dataagent/__main__.py:72
    ↓
configs/olist_catalog.json
    ↓
server.py:create_app()
    ↓
DataAgentOrchestrator
    ↓
agent.py:322
    ↓
diagnose_sql()  [v1]
```

而 `diagnose_sql_v2()` 与 `run_guarded_repair()` 在 `src/dataagent/` 内检索到的是相应定义，没有在当前主运行时中找到实际接入调用。

即使手动将 `--catalog` 切换为 v2：

- `Catalog.load()` 可以读取 v2；
- `SemanticIndex` 可以消费 v2 维度和歧义规则；
- SQL 子智能体仍然调用 v1 诊断；
- 当前 `agent.py` 没有使用 v2 回滚保护。

`docs/milestone_midterm_and_v2_roadmap.md:68–69` 原计划明确包括在线子智能体回滚保护。

所以这个里程碑在实验组件层面完成，在在线运行时层面仍然存在未完成项。

当前线上 VPS 实际运行的版本、启动参数和服务状态没有进行检查，以上结论限定于仓库默认部署配置。

---

## 5.3 多轮对话状态与上下文污染

### 已实现能力

`web/src/App.tsx:470–494` 会从前序 Trace 中提取：

- 最近两个子问题；
- 最多三个指标；
- 最多四个值。

`server.py:820–833` 限制最近 20 条历史消息，并裁剪消息长度。

`agent.py:92–126` 从最近的有效助手上下文恢复业务线索。

`:458–477` 将先前子问题、值、最近用户问题和当前问题合并检索。

这能够支持相当自然的追问，例如：

```text
用户：2018 年圣保罗州的商品成交额是多少？
用户：那 2017 年呢？
用户：再按月拆一下。
```

### 潜在问题

#### ① 将召回候选作为已经确认的业务状态

`App.tsx:476–482` 继承的是：

```text
semantic_evidence.matched_metrics
semantic_evidence.value_hits
```

这些是检索结果，未必是最终 SQL 真正使用的指标和值。

如果上一轮误召回，错误可能被带入下一轮。

#### ② 缺少明确的状态覆盖机制

`agent.py:468–475` 通过文本拼接恢复上下文。

例如：

```text
第一轮：2018 年圣保罗州商品成交额
第二轮：换成里约州
第三轮：只看 2017 年
```

历史和当前内容中可能同时存在两个地区、两个年份。

当前主要依赖模型判断覆盖关系，未见字段级的状态更新和冲突消解器。

#### ③ 缺少主题切换和状态清空

用户可能在连续对话中从订单转向支付，再转向客户分析。

源码未见明确的业务主题变化检测、历史过滤条件失效机制或状态有效期。

#### ④ 业务历史由客户端提交

服务端接受 `ChatStreamRequest.history`，对字段进行类型和长度裁剪，但未见将其与服务端可信执行记录进行一致性核对。

对于公开演示，这种设计可以接受。对于企业审计，应将最终已确认业务计划保留在服务端。

### 建议状态结构

```json
{
  "metric_ids": ["merchandise_gmv"],
  "dimensions": ["purchase_month"],
  "filters": [
    {
      "field": "customer_state",
      "value": "RJ",
      "source": "user_confirmed"
    }
  ],
  "time_range": {
    "start": "2017-01-01",
    "end_exclusive": "2018-01-01"
  },
  "time_role": "purchase_time",
  "catalog_version": "olist-v2"
}
```

追问时执行字段级替换、追加、删除或澄清，并保留原始意图与变更来源。

这是比引入长期向量记忆更直接的解决方案。

---

## 5.4 SQL 只读隔离与资源安全

### 已经做得比较扎实的部分

`sqlite_query.py:22–77` 提供多层保护。

| 机制 | 当前实现 |
|---|---|
| 只读数据库 URI | `mode=ro` |
| SQLite 只读设置 | `PRAGMA query_only = ON` |
| 禁用可信 Schema | `PRAGMA trusted_schema = OFF` |
| 表列访问控制 | `set_authorizer()` |
| 函数白名单 | `READ_FUNCTIONS` |
| SQL 字符数限制 | 10,000 |
| 单值/记录长度限制 | `SQLITE_LIMIT_LENGTH=100000` |
| 查询超时 | `set_progress_handler()` |
| 返回行限制 | 最多 200 行 |
| 截断检测 | `fetchmany(MAX_ROWS + 1)` |

其中最有价值的是 SQLite 原生 authorizer。

它将实际读写行为限制交给数据库接口，而非完全依赖自然语言提示或 SQL 字符串匹配。

### 需要纠正的表述：当前 SQL 安全并没有完整依赖 AST

在 `SQLiteQuery.execute()` 中，执行前入口使用：

```python
re.match(r"\s*(SELECT|WITH)\b", ...)
```

核心安全控制由 SQLite 原生授权器承担。

`sqlglot` 的静态诊断属于业务语义检查，而且实际发生在执行之后。

因此论文建议分别描述：

- 数据访问安全；
- 查询资源限制；
- SQL 静态语义诊断。

不要将这三项混写成同一个 AST 安全校验机制。

### 仍需补齐的资源治理

#### 风险一：200 行输出限制不限制查询工作量

聚合、排序和多表关联可能在产生第一行结果之前就处理大量中间数据。

`fetchmany()` 只能限制返回规模，无法直接限制：

- 扫描行数；
- 中间连接规模；
- 排序临时空间；
- 聚合状态内存。

当前已有查询超时和容器资源约束，但未见独立的查询成本门禁。

#### 风险二：查询超时属于协作式超时

`sqlite_query.py:72` 每 1,000 个虚拟机操作检查一次 deadline。

`server.py:269` Web 默认查询超时为 10 秒。

它能有效处理大量长查询，但无法提供所有执行阶段的精确硬截止保证。

此外，服务取消信号与 SQLite 查询进度处理器当前没有统一关联。客户端断开或手动取消后，正在进行的数据库查询可能继续运行至自身结束或超时。

#### 风险三：`inspect_values` 资源预算弱于主查询

`agent.py:593–597` 对工具 `limit` 主要检查正整数。

`semantic_index.py:534–602` 的数据库查询单独创建连接，未见复用主查询执行器的同等超时、结果长度和进度控制。

这是我在工程侧最建议补齐的资源治理缺口之一。

#### 风险四：缺少更完整的总输出预算

`SQLITE_LIMIT_LENGTH` 和最大返回行数已经提供一定限制，但未见针对整个响应字节数、总列数、Trace 总大小、数据库工具观察结果总 Token 的统一预算。

建议将查询、枚举检索、Trace 和模型观察统一置于同一个请求预算内。

---

## 5.5 Agent 运行时的可靠性

### 已有资源边界

| 配置 | 默认值 | 源码位置 |
|---|---:|---|
| 主 Agent 最大步数 | 6 | `server.py:951` |
| 子 Agent 最大修正 | 2 | `server.py:952` |
| 每次会话最大模型调用 | 12 | `server.py:838` |
| 总请求时间 | 120 秒 | `server.py:837` |
| 单次模型输出 Token | 4,096 | `server.py:839` |
| 全局并发聊天 | 4 | `server.py:792` |
| 单 IP 并发聊天 | 1 | `server.py:791` |
| 每日模型调用额度 | 300 | `server.py:373–375` |

这些是源码默认值，实际部署配置未核验。

`server.py:972–988` 还在最终答案返回前检查：

- 是否存在成功子任务；
- 每个最新子任务是否成功；
- 是否存在有效结果；
- 是否截断；
- 最终消息是否为空。

这是一项有实际意义的防幻觉工程保护。

### 但仍有四个不足

**1. 最终数值没有和执行结果建立强绑定。**

`agent.py:642–650` 的 `answer` 直接使用模型生成的消息。

服务端验证成功结果存在，但未见核对自然语言中的数值、单位、百分比和比较关系。

**2. 主模型仅接收前 20 行观察。**

`agent.py:380–385`：

```python
obs["rows"] = res["rows"][:20]
```

如果 SQL 返回 100 行，主控模型看到的只是前 20 行，而 `truncated` 标志来自数据库的 200 行上限。

因此模型可能基于不完整观察进行归纳。

**3. 截断修正可能改变问题语义。**

`agent.py:309` 对结果超过 200 行提供补充筛选或 LIMIT 的建议。

当用户确实要求全部明细时，单纯添加 LIMIT 并不能满足原始请求。更合理的行为是分页、导出或明确提示结果仅为部分数据。

**4. 多智能体架构本身的收益缺少独立实验证据。**

`tests/test_agent.py` 有单步、多步、澄清、继承和安全测试，但未见针对主任务的大规模：

```text
单次 NL2SQL
vs 单 Agent 工具调用
vs 主子 Agent 编排
```

同预算、同题目、同模型的完整比较。

这意味着当前编排架构具有工程意义，但独立科研贡献尚未充分量化。

---

## 5.6 SSE、前端与证据链

### 工程层面的优点

`server.py:1017–1040`：

- SSE 事件；
- 10 秒 keep-alive；
- 非缓冲响应；
- 断开清理；
- 超时结束。

`deploy/Caddyfile:22–26`：

- 流式路径 `flush_interval -1`；
- 反向代理覆盖客户端 IP；
- 响应头超时设置。

`App.tsx:523–621` 实现流式事件解析和运行状态更新。

`ChatThread.tsx:326–345` 组合结果卡、模型和耗时。

进而：

- `ThinkingAccordion.tsx` 展示检索、工具步骤和语义证据；
- `InlineArtifactCard.tsx:507–658` 展示 SQL、修正轨迹、结果和 Trace 下载。

作为本科项目，已经具备较强的可展示性和排障能力。

### 但目前属于执行证据可见，业务计算依据仍不够透明

用户真正想核验一个指标时，通常需要知道：

| 问题 | 当前支持 |
|---|---|
| 运行了什么 SQL？ | 支持 |
| 查询了哪些表？ | 支持 |
| 返回了哪些结果？ | 支持 |
| 是否发生修正？ | 支持 |
| 指标的分子和分母分别是什么？ | 依赖 SQL 阅读 |
| 是否排除了未交付订单？ | 需要自行核对 |
| 为什么使用这一时间字段？ | 未见明确说明 |
| 为什么存在重复统计风险？ | 主要依赖诊断错误文本 |
| 最终答案中的数字对应结果哪一行？ | 未见结构化绑定 |
| 使用哪个版本的指标定义？ | 未见完整的答案级标注 |

### 两个具体前端问题

#### 问题一：金额澄清兜底存在 Olist 特化

`ChatThread.tsx:110–112、212–218`：

只要存在歧义提示，且模型没有提供选项，就可能回退到：

```text
按商品成交额
按已交付实付总额
```

在 v2 地理重名、财年或 SaaS 的场景下，这种兜底可能与真实歧义无关。

#### 问题二：校验标签可能过度承诺

`InlineArtifactCard.tsx:553–566` 对 `diagStatus === "ok"` 显示“校验通过”。

鉴于当前规则不能完整判断公式、日期和所有粒度错误，更准确的措辞是：

- 未发现已知口径问题；
- 已修正；
- 部分口径无法自动判断。

此外，组件使用 `attemptCount` 展示自动纠错轮数，首次生成也在 attempts 中，可能把一次修正显示为两轮纠错。

这属于小问题，但直接关系答辩演示的可信度。

---

## 5.7 部署与可观测性

### Docker 层面已有较好的安全意识

`docker-compose.yml:12–53`：

- 1.5 CPU；
- 2 GB 内存；
- 128 PID；
- 删除全部 Linux capabilities；
- 禁止新增权限；
- 只读容器根文件系统；
- 只读业务数据挂载；
- 64 MB 临时文件系统；
- 日志轮转；
- 健康检查。

`deploy/update.sh` 还实现了：

- `git pull --ff-only`；
- 按提交构建镜像；
- 保存前一镜像；
- 等待健康检查；
- 失败时恢复上一镜像。

这已经具备基本的可恢复部署能力。

### 生产级不足

| 问题 | 证据 |
|---|---|
| 回滚只恢复镜像，仍使用当前 Compose 配置 | `deploy/update.sh:36–37` |
| 健康检查不验证完整语义契约 | `server.py:536–555` |
| 进程内限流桶与并发状态 | `server.py:278–295` |
| 每次聊天使用独立工作线程 | `server.py:1012` |
| SSE 使用未指定容量的队列 | `server.py:836` |
| 持久化运行 Trace 默认关闭 | `server.py:989`，默认 0 小时 |
| 通用错误缺少可见的结构化归因 | `server.py:1003–1006` |

当前 Trace 已有模型调用次数、Token、耗时、步骤、子任务和检索证据，这是很好的基础。

但未见完整的线上指标体系，例如：

```text
query_success_rate
semantic_violation_rate
undecidable_rate
repair_success_rate
repair_regression_rate
clarification_rate
retrieval_miss_rate
model_error_rate
p95_time_to_first_event
p95_time_to_answer
cost_per_successful_answer
```

也未见用户对答案反馈后，自动进入离线回放、人工归因、知识修改及回归验证的闭环。

---

# 6. 对标 2025–2026 业界前沿技术与可借鉴改进

## 6.1 总体优先级

| 技术方向 | 当前契合度 | 建议 |
|---|---:|---|
| Hybrid Semantic-First Routing | 10/10 | 核心升级方向 |
| Verified Queries | 9.5/10 | 优先引入 |
| Execution-Guided Verification | 9/10 | 优先深化已有机制 |
| Schema Drift 与语义治理 | 9/10 | 工程化核心 |
| Hybrid Retrieval + Value Linking | 8.5/10 | 扩域时重点建设 |
| MCP | 6.5/10 | 有明确外部客户端需求时引入 |
| 多 Agent 辩论 | 3/10 | 当前阶段过度设计 |
| 自研大型向量数据库 | 2/10 | 当前阶段过度设计 |
| 全量模型微调 | 2/10 | 当前数据规模不支持 |

评分为基于本仓库的技术优先级判断。

---

## 6.2 MCP：值得做接口适配，暂时不值得重构整个系统

[MCP 官方规范](https://modelcontextprotocol.io/specification/2026-07-28) 提供模型应用与工具、资源之间的标准化交互方式，并强调工具访问和授权边界。

项目目前已经有天然的 MCP 工具雏形：

```text
lookup_semantics
inspect_values
run_sql
```

来源：`agent.py:37–58`。

建议进一步拆分为：

| MCP 工具 | 所对应的领域能力 |
|---|---|
| `search_metrics` | 检索指标与候选口径 |
| `describe_metric` | 查看指标定义、实体粒度及公式 |
| `list_compatible_dimensions` | 查询可用维度 |
| `resolve_value` | 业务值解析 |
| `validate_query_plan` | 查询计划合法性验证 |
| `execute_metric_query` | 执行可信语义查询 |
| `diagnose_sql` | 对自由 SQL 提供诊断 |

实现时保持当前核心代码独立，通过薄适配层暴露 MCP Server。

**值得引入的前提**是需要让多个客户端、IDE 或其他 Agent 复用语义工具。

如果只是为了当前单一 Web 应用，MCP 不会直接提高 EX、降低误拦或修复业务定义错误。

最不建议的是将当前工具调用全部改成网络调用，再用 MCP 作为架构升级的主要论据。

---

## 6.3 Semantic IR 编译优先：最值得投入的架构方向

我认为这是项目从优秀本科毕设走向成熟数据平台项目的关键。

### 推荐结构

```text
                    用户问题
                       │
                  Intent Router
                       │
          ┌────────────┼────────────┐
          │            │            │
       标准指标      复杂分析       语义不明
          │            │            │
     Semantic IR    Free SQL      Clarify
          │            │
    Contract Check     │
          │            │
    SQL Compiler       │
          └──────┬─────┘
                 │
          Runtime Guard
                 │
             Execution
                 │
          Result Validation
```

### 最小可行 IR

以商品成交额为例：

```json
{
  "metrics": ["merchandise_gmv"],
  "dimensions": ["customer_state"],
  "time": {
    "role": "purchase_time",
    "start": "2018-01-01",
    "end_exclusive": "2019-01-01"
  },
  "filters": [],
  "order_by": [
    {
      "metric": "merchandise_gmv",
      "direction": "desc"
    }
  ],
  "limit": 10
}
```

编译器负责：

1. 解析稳定的指标 ID；
2. 检查指标维度兼容性；
3. 确定事实表和实体粒度；
4. 注入必要过滤；
5. 规划 JOIN；
6. 自动进行必要的预聚合；
7. 生成目标 SQL；
8. 生成可供用户核验的口径说明。

### 第一阶段只建议覆盖四类

- `parent_entity_count`
- `additive_detail_sum`
- `distinct_entity_count`
- `ratio_with_parent_denominator`

这四类能够直接复用当前 Olist 主要指标和 SaaS 多项指标。

复杂跨事实比率、留存、窗口和临时探索问题继续走受控自由 SQL。

建议新增独立模块，例如：

```text
src/dataagent/semantic_ir.py
src/dataagent/semantic_planner.py
src/dataagent/semantic_compiler.py
src/dataagent/semantic_router.py
```

这些是建议落点，当前仓库未见上述实现。

### 评价指标也要改变

至少报告：

- IR 路由覆盖率；
- 路由正确率；
- 编译成功率；
- 编译路径 EX；
- 自由 SQL 路径 EX；
- 总体 EX；
- 拒答与错误放行率；
- 每个正确答案的模型成本。

否则只展示标准 KPI 的编译正确率，会掩盖路由错误和覆盖范围。

---

## 6.4 Verified Queries / Author-curated Knowledge Store

这是我认为工程投入相对较小、收益非常直接的一项升级。

业界可参考：

- [Snowflake Cortex Analyst Verified Query Repository](https://docs.snowflake.com/en/user-guide/views-semantic/verified-query-repository)
- [Databricks Genie Trusted Assets](https://docs.databricks.com/aws/en/genie-agents/tune-quality)

Snowflake 允许维护经过验证的自然语言问题与 SQL 对应关系。Databricks Genie 则进一步利用参数化查询和函数作为可信资产。

### 当前项目已经具备哪些原材料

- `docs/metric_cards.md`
- `docs/metric_cards_v2.md`
- 业务指标公式；
- 参考 SQL；
- 典型静默错误案例；
- 已有 Agent 回放机制。

### 建议引入如下资产

```yaml
id: verified_gmv_by_state
metric: merchandise_gmv
dimensions:
  - customer_state
parameters:
  - start_date
  - end_date
catalog_version: olist-v2
validation:
  real_database: required
  boundary_database: required
review_status: approved
```

附带经过人工审核的 SQL 模板、参数定义、适用条件和验证记录。

### 必须区分三种知识可信度

| 类型 | 使用方式 |
|---|---|
| Verified Template | 参数匹配后确定性执行 |
| Curated Example | 作为生成参考 |
| Historical Successful Query | 作为待人工复核的候选 |

执行成功的 SQL 不能自动成为 Verified Query。

同时必须严格隔离正式测试集答案。直接将 `benchmark_v1/test` 的参考 SQL 放进检索库再报告同一测试集增益，会破坏实验有效性。

---

## 6.5 Hybrid Retrieval 与 Value Linking

不建议直接从当前词法检索跳到全量向量数据库。

推荐分层实现。

### 第一层：改进现有词法检索

在 `semantic_index.py` 基础上：

- 使用字段级索引；
- 引入 BM25；
- 指标名称和业务描述分别加权；
- 设置表候选数量与 Token 上限；
- 记录每张表的召回理由；
- 限制全目录 fallback；
- 增加明确的低置信度澄清。

### 第二层：引入语义表示

为以下对象分别构建 Embedding：

- 业务指标；
- 维度；
- 表说明；
- 业务术语；
- 经过审核的历史问题。

使用词法召回和语义召回融合，再通过 Schema Graph 校验候选集合。

例如可采用 Reciprocal Rank Fusion 合并排序，不必一开始训练专用检索模型。

### 第三层：使用有业务语义的图规划

替代单纯最短路径，增加：

```text
角色匹配
关联基数
事实表粒度
路径长度
非必要跨事实连接
时间角色一致性
人工认证路径
```

图层输出应包括为什么选择这条 JOIN 路径。

### 第四层：建立受治理的 Value Index

支持：

- 低基数枚举预索引；
- 高频长尾实体搜索；
- 标准名称与别名；
- 值有效期；
- 候选歧义；
- 结果更新和缓存失效；
- 权限范围过滤。

当前 6 表阶段没有必要部署重型向量基础设施。先用明确的精度和召回数据证明收益，再决定是否引入独立服务。

---

## 6.6 Execution-Guided Critic 与 Test-Time Verification

现有 `C+_sem` 可以自然演进到这条路线。

### 第一优先级：确定性结果检查

按照指标定义增加结果约束：

| 指标 | 可检查的不变量 |
|---|---|
| 订单数 | 非负整数 |
| 客单价 | 成交额与订单数的比值符合指定精度 |
| 占比 | 满足定义所要求的范围 |
| 按主体统计 | 主体键符合预期唯一性 |
| 跨明细金额 | 聚合后满足相应金额守恒条件 |
| 趋势分析 | 时间排序、缺失周期策略符合定义 |

这些约束需要绑定到具体指标，防止把不适用的业务假设推广到所有查询。

### 第二优先级：跨实例验证

项目已经有手工边界数据库，建议进一步引入多份专门区分错误 SQL 的数据库实例。

例如：

- 同一订单多条同价明细；
- 零明细订单；
- 零支付订单；
- 跨期订单；
- 多种支付方式；
- 同一自然人多个业务身份；
- 日期临界点；
- 同一实体发生历史属性变化。

这与 Zhong 等人的 [Semantic Evaluation for Text-to-SQL with Distilled Test Suites](https://aclanthology.org/2020.emnlp-main.29/) 所倡导的多实例语义评测方向一致。

这是我认为最具有研究潜力的改进之一。

### 第三优先级：选择性多候选验证

只对以下情况追加模型调用：

- `undecidable`；
- 高价值指标；
- 多事实 JOIN；
- 两种解释均合理；
- 首次结果违反业务约束；
- 诊断修正前后结果差异显著。

可以采样两至三个候选，并比较：

- 计算口径；
- 查询结果；
- 实体粒度；
- 过滤条件；
- 静态诊断；
- 结果不变量。

需要注意，多个模型生成相同错误结果仍然可能发生，采样一致性不能独立充当正确性证明。

### 第四优先级：SQL-to-NL 双向校验

让系统将生成 SQL 从 AST 转换为简短语义摘要：

```text
统计对象：已交付订单
时间字段：下单时间
金额范围：商品明细价格，不含运费
聚合粒度：客户所在州
```

先由确定性抽取获得结构化事实，再判断其与原始问题是否一致。

当前 `SelectScope.lineage()`、`status_filters()` 和指标目录提供了可复用基础。

---

## 6.7 反馈闭环、影子评测与自动化治理

建议形成如下工作流：

```text
线上查询
  ↓
脱敏 Trace
  ↓
用户反馈 / 自动异常识别
  ↓
错误归因
  ↓
候选规则、指标或 Verified Query
  ↓
人工审核
  ↓
独立回归集
  ↓
影子评测
  ↓
版本发布
```

### 对项目最有价值的错误分类

```text
METRIC_LINKING_ERROR
DIMENSION_LINKING_ERROR
VALUE_LINKING_ERROR
JOIN_PATH_ERROR
GRAIN_ERROR
TIME_ROLE_ERROR
MISSING_FILTER
FORMULA_ERROR
OVER_CLARIFICATION
UNDER_CLARIFICATION
MODEL_FORMAT_ERROR
ANSWER_GROUNDING_ERROR
```

现有 `DiagnosticReport` 能承担其中一部分。

### Schema Drift 自动检查

建议定期比较：

- 真实 Schema 与目录；
- 字段类型变化；
- 主键唯一性；
- JOIN 匹配率；
- 新增枚举；
- 维度映射覆盖率；
- 指标在固定边界实例上的结果变化。

LLM 可以参与生成候选描述和指标定义，但最终批准应由业务负责人或数据治理人员完成。

这一方向比继续堆叠 Agent 数量更接近工业数据平台的核心能力。

---

## 6.8 额外建议：风险感知的选择性诊断

这是我认为六个指定方向之外，最值得独立研究的一项。

当前实验已经揭示：

```text
完整语义主组 v2 告警 Precision    19.23%
压力组 v2 告警 Precision        63.41%
```

同一种诊断策略在不同条件下具有明显不同的收益。

因此可以将诊断器从统一触发改写，升级为风险决策模块。

决策目标可以表达为：

\[
U_{\text{repair}}
=
P(\text{修复})V_{\text{fix}}
-
P(\text{回退})C_{\text{regress}}
-
C_{\text{LLM}}
-
C_{\text{latency}}
\]

当修正的预期收益大于成本时才触发。

候选特征包括：

- 规则类型；
- 是否存在明确指标命中；
- 是否跨事实表；
- 当前模型；
- 是否已有完整业务口径；
- 诊断证据确定性；
- 历史规则命中效果；
- 当前查询的业务重要性。

早期采用分级规则就足够。当前自然错误样本量还不足以支持复杂学习模型。

这个方向直接利用已有负面实验结果，可以成为后续研究的核心问题。

---

# 7. 分层改进路线图（按 ROI 排序）

以下时间是针对当前仓库、由熟悉项目的编码 Agent 连续实施并完成本地验证的粗略活动时间估计。涉及外部模型批量评测、业务人工复核及新数据库准备的等待时间另计，属于估计而非承诺。

## Tier 1：答辩前最高性价比

**目标：消除论文与实际系统之间的证据断层，提高实验可信度。**

| 排名 | 做什么 | 改动落点 | 预期收益 | 估计投入 |
|---:|---|---|---|---:|
| 1 | 接通 v2 独立运行时 | 新建 v2 runtime adapter，`server.py`、`__main__.py` | 现场可以真实展示 v2 诊断与回滚 | 1.5–3 小时 |
| 2 | 修正目录契约缺陷 | `catalog.py`、`olist_catalog_v2.json`、v2 tests | 消除可选支付关系、重复指标名及引用风险 | 40–90 分钟 |
| 3 | 改进回滚候选选择 | `repair_guard_v2.py` | 避免把已被诊断拒绝的 SQL 直接恢复为可信答案 | 45–90 分钟 |
| 4 | 统一实验统计口径 | v2 离线脚本、统计报告 | 解释 159/160 差异、FP 定义、文件换行问题 | 45–90 分钟 |
| 5 | 增加模板族统计与置信区间 | 独立统计分析脚本 | 提高科研严谨性，不依赖新模型调用 | 45–90 分钟 |
| 6 | 补齐行为判分 | 新版行为评测器与独立题集 | 区分动作正确、澄清内容正确、真实 SQL 执行 | 1–2 小时 |
| 7 | 补充指标卡重新注入对照 | 独立 v2 实验脚本 | 区分外部知识补充和 AST 定位收益 | 1–2 小时＋模型运行 |
| 8 | 改进业务证据卡片 | `InlineArtifactCard.tsx`、`ChatThread.tsx` | 用户能直接核验口径，消除错误澄清兜底 | 1–2 小时 |
| 9 | 补上枚举检索与查询预算 | `semantic_index.py`、独立运行时 | 减少高开销查询和取消失效风险 | 1–2 小时 |

此处涉及冻结核心文件的改动，应采用独立 v2 模块和显式版本切换，保持 v1 实验基线不变。

### 我认为 Tier 1 最重要的验收标准

- Web 明确展示使用的目录和诊断器版本；
- v2 默认演示能真实触发 v2 规则；
- 构造技术故障后能够正确保留可信候选；
- 无支付记录的订单边界得到正确保护；
- `undecidable` 不再表现为全面语义正确；
- 行为评测能够识别答非所问的澄清；
- 论文中明确区分 SQL 实验、Agent 实验和 Web 运行时；
- 现有 v1 冻结评测工件保持不变。

### 如果答辩前只能做三件事

1. **v2 运行时接通。**
2. **实验统计与结论边界修正。**
3. **新增等知识预算的诊断对照。**

这三项分别解决系统真实性、学术可信度和研究归因问题。

---

## Tier 2：工程与简历硬升级

**目标：让系统具备向企业内部受控问数平台演进的能力。**

| 排名 | 工作 | 改动落点 | 预期收益 | 估计投入 |
|---:|---|---|---|---:|
| 1 | 标准指标 Semantic IR 与确定性编译 | 新增 IR、Planner、Compiler | 从自由生成升级为可控制的业务计算 | 4–8 小时 |
| 2 | Verified Query 参数化执行 | 新增认证查询资产与路由器 | 高频问题稳定、可重复、可审核 | 2–4 小时 |
| 3 | 结构化多轮状态 | 新增 conversation state，更新 Web 协议 | 消除指标、时间和筛选条件污染 | 2–4 小时 |
| 4 | Hybrid Retrieval | `semantic_index.py` 及独立检索模块 | 提升同义表达与扩表精度 | 3–6 小时 |
| 5 | 有业务角色的 JOIN Graph | 新增关系规划和路径验证 | 处理多路径歧义和错误 JOIN | 3–6 小时 |
| 6 | Schema Drift 检测 | 新增契约验证 CLI 和 CI | 发现目录与实际数据不一致 | 2–4 小时 |
| 7 | PostgreSQL 或 DuckDB 适配 | 新增数据库执行适配层 | 证明跨引擎设计能力 | 4–8 小时 |
| 8 | 企业访问控制原型 | 身份、策略、数据库权限上下文 | 为企业数据隔离提供可信基础 | 6–12 小时以上 |
| 9 | 线上反馈与影子评测 | `server.py`、Trace、离线评测系统 | 建立持续质量改进机制 | 3–6 小时 |
| 10 | MCP 工具适配 | 独立 MCP Server | 多客户端复用语义平台 | 2–4 小时 |

### 最值得放在数据开发与 AI Infra 简历上的组合

我建议集中做以下五项：

```text
Semantic IR 编译器
+ 指标粒度与 JOIN Planner
+ Verified Query Repository
+ Schema Drift 检测
+ 离线评测与线上反馈闭环
```

它们共同体现的能力包括：

- 数据仓库建模；
- 指标平台设计；
- SQL 解析与编译；
- 数据质量治理；
- AI 应用可靠性；
- 查询平台工程。

这与项目现有的 `Catalog`、AST 诊断和评测体系衔接最自然。

---

## Tier 3：长期研究与投稿级方向

**目标：建立具有一般性、可复现、能够与强基线竞争的方法贡献。**

| 方向 | 核心研究问题 | 所需落地 | 研究投入 |
|---|---|---|---|
| 粒度与函数依赖静态分析 | 如何证明 SQL 聚合不会因 JOIN 改变统计粒度？ | 关系代数、函数依赖、唯一键传播、保守推理 | 高 |
| 契约驱动的反例数据库生成 | 如何自动构造能区分错误 SQL 的最小数据实例？ | 数据约束、变异 SQL、边界生成、多实例 EX | 高 |
| 风险感知选择性修正 | 什么时候应该修正，什么时候应该保留结果？ | 规则级置信度、成本模型、选择性预测 | 中高 |
| 跨领域语义层迁移 | 语义契约的迁移成本和泛化收益如何量化？ | 独立领域、异构关系、人工标注成本 | 高 |
| 企业大规模 Schema 检索 | 如何在固定 Token 预算内恢复正确的业务关联子图？ | 200–1,000 表、路径真值、图检索 | 高 |
| Agent 编排有效性 | 多 Agent 在何种复杂度下值得增加成本？ | 同预算、多模型、分解难度分层实验 | 中高 |

研究投入取决于新数据获取、人工标注和实验设计，未见足够依据给出可靠的完整投稿周期。

### 如果以 VLDB / SIGMOD 为目标

我最推荐的研究问题是：

**基于业务语义契约的 Text-to-SQL 聚合粒度错误检测与反例验证。**

将当前已有组件进一步抽象为：

```text
业务语义契约
      ↓
SQL 关系代数表示
      ↓
实体键与聚合粒度传播
      ↓
可证明错误 / 无法判定
      ↓
反例数据库验证
      ↓
风险感知修正
```

需要补齐：

1. 指标和 JOIN 粒度的形式化定义；
2. 支持的 SQL 子集；
3. 哪些条件下可以保证错误检测的可靠性；
4. 无法判定时的边界；
5. 多实例语义正确性评测；
6. 与确定性语义编译和现有 SQL 验证方法的比较；
7. 至少几个真正异构的独立业务域。

### 如果以 ACL 为目标

更适合聚焦：

**结构化业务知识反馈如何影响语言模型的 SQL 自修正，以及该收益在什么条件下消失。**

已有实验中最有意思的观察恰好是：

```text
完整业务知识 + 强模型
→ 静态诊断的边际收益接近零

缺失指标知识 + 契约反馈
→ 静态修正获得显著收益
```

围绕这一现象研究知识完整度、模型能力、反馈形式和错误类型的交互效应，比笼统宣称多智能体提升问数能力更有研究价值。

---

## 最终评审意见

经过此次源码与实验交叉审计，我对当前项目的最终评价如下。

| 维度 | 评分 |
|---|---:|
| 本科毕设工作量 | 9.5/10 |
| 工程完整度 | 8.0/10 |
| 数据建模意识 | 8.5/10 |
| 实验严谨性 | 8.0/10 |
| 静态诊断技术深度 | 7.5/10 |
| 语义层抽象完整性 | 6.5/10 |
| 跨领域泛化证据 | 5.5/10 |
| 企业级安全与治理 | 5.0/10 |
| 大规模扩展验证 | 4.5/10 |
| 顶会方法创新性 | 5.0/10 |

**我建议保留当前毕业论文题目，收紧论文的核心论断。**

当前最有说服力的三项贡献是：

1. 构建显式描述实体粒度、业务指标、维度兼容性和必要过滤条件的结构化语义目录，并通过多模型消融实验验证其对 SQL 生成的价值。
2. 实现基于 SQL AST、作用域和列血缘的业务语义诊断器，证明其能够发现部分数据库执行器无法识别的静默错误，并量化误拦、回退及适用条件。
3. 实现结合语义检索、有限修正与主子智能体编排的交互系统，通过跨领域原型和行为实验验证其可行性，同时明确规模、覆盖率和泛化边界。

**最终建议：本科答辩阶段优先完成 v2 在线闭环和证据一致性，工程升级阶段优先建设 Semantic IR 与 Verified Queries，科研阶段优先研究粒度推理、反例验证和选择性修正。**

当前最稀缺的价值已经存在于项目中，即明确的业务语义知识、SQL 静态分析和可追溯的实验体系。下一步应当围绕这三项能力继续深化。

# 毕业设计实施路线图（更新日期：2026-12-11）

本路线图对齐《开题任务书（精进版）》与 [实验设计与接口契约](experiment_spec.md)，承接各阶段工程与实验交付。

## Phase 1：数据底座、口径建模与 A/B/C 试点基线（已完成）

- 完成 Olist 6 表 SQLite 数据库构建与全库核验（`scripts/build_olist_db.py`、`data/README.md`）。
- 完成 5 项订单核心指标口径卡与 `olist-v1` 语义目录（`docs/metric_cards.md`、`configs/olist_catalog.json`）。
- 完成 5 笔可手算边界实例库构建（`scripts/build_boundary_db.py`）以识别结果偶然一致。
- 完成 `DataAgent` 上游仓库核验（commit `c89db632`，`docs/dataagent_upstream.md`）并记录复用边界。
- 实现 `A / B / C` 受控基线评测器（`src/dataagent/eval.py`、`eval_context.py`、`eval_results.py`），完成 28 题 `pilot_v1` 开发试点及首轮 DeepSeek Flash 实测（`experiments/results/pilot_v1_deepseek_flash.md`）。

## Phase 2：静态语义诊断、消融扩展与正式题库（2026 年 12 月 — 进行中）

1. **静态语义诊断与受控修正评测**：
   - 基于 `sqlglot` 实现静态语义诊断器（`C+_sem`），覆盖指标必选过滤遗漏、金额混入运费、实体键重复/双侧扇出及不当内连接丢单，超出支持结构的 SQL 显式判定为 `UNDECIDABLE` 并放行只读执行。
   - 实现 `C+_exec`、`C+_sem` 与等预算通用复核对照评测器（冻结首次 `C` 生成 SQL），统计 `fixed`、`regressed`、`false_positives`、`undecidable_count` 与新增调用/token 成本。
   - 支持单因素消融组（`C_no_metrics`、`C_no_values`）。
2. **去透题正式题库编制与封存**：
   - 按 120–150 题规模编制 `dev` / `test`（约 1:2，同模板族不跨划分），彻底去除题干括号内的口径提示，覆盖单步、多表粒度、跨月时间、值映射及澄清/越权行为题。
   - 封存 `test` 集后，在一强、一轻两档模型上跑通试点与 `C` 首次错例收集，完成 `C+_exec` / `C+_sem` / 等预算配对对照。

## Phase 3：语义检索、主/子 Agent 编排与中期检查（2027 年 1 月）

- 实现语义检索与字段值索引（结合别名、值域与向量召回）并集成到完整流程。
- 完善主/子 Agent（ReAct 风格编排）：主 Agent 负责澄清反问、任务分解与工具调用；NL2SQL 子 Agent 负责单步生成、语义诊断与有限自修；保留完整 `trace.json` 审计轨迹。
- 在封存行为题与 8–12 个单次、澄清及多步骤流程案例（时间趋势、维度对比与结果汇总）上完成全流程验证。
- 汇总中期检查材料（完成计划工作量 50% 以上），撰写论文设计与方法章节初稿。

## Phase 4：正式全量实验、轻量演示与论文答辩（2027 年春季第 3–16 周）

- 冻结最终配置，在 `test` 集上完成 3 次重复实验、单因素消融、边界复核与错误归因整理。
- 补齐轻量交互式演示界面（展示提问、语义依据命中、歧义澄清、SQL 安全审计轨迹与结果）。
- 完成毕业论文撰写、同行评阅修改、复现说明归档与答辩材料准备。

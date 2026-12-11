# 毕业设计实施路线图（更新日期：2026-12-11）

本路线图对齐《开题任务书（精进版）》与 [实验设计与接口契约](experiment_spec.md)，承接各阶段工程与实验交付。

## Phase 1：数据底座、口径建模与 A/B/C 试点基线（已完成）

- 完成 Olist 6 表 SQLite 数据库构建与全库核验（`scripts/build_olist_db.py`、`data/README.md`）。
- 完成 5 项订单核心指标口径卡与 `olist-v1` 语义目录（`docs/metric_cards.md`、`configs/olist_catalog.json`）。
- 完成 5 笔可手算边界实例库构建（`scripts/build_boundary_db.py`）以识别结果偶然一致。
- 完成 `DataAgent` 上游仓库核验（commit `c89db632`，`docs/dataagent_upstream.md`）并记录复用边界。
- 实现 `A / B / C` 受控基线评测器（`src/dataagent/eval.py`、`eval_context.py`、`eval_results.py`），完成 28 题 `pilot_v1` 开发试点及首轮 DeepSeek Flash 实测（`experiments/results/pilot_v1_deepseek_flash.md`）。

## Phase 2：静态语义诊断、消融扩展与正式题库（已完成）

1. **静态语义诊断与受控修正评测**：
   - 基于 `sqlglot` 实现静态语义诊断器（`C+_sem`，`src/dataagent/semantic_diagnostics.py`），覆盖指标必选过滤遗漏、金额混入运费、实体键重复/双侧扇出及不当内连接丢单，超出支持结构的 SQL 显式判定为 `UNDECIDABLE` 并放行只读执行。
   - 实现 `C+_exec`、`C+_sem` 与等预算通用复核对照评测器（`src/dataagent/eval_repair.py`），冻结首次 `C` 生成 SQL，统计 `fixed`、`regressed`、`false_positives`、`undecidable_count` 与新增调用/token 成本。
   - 支持单因素消融组（`C_no_metrics`、`C_no_values`）与 HTTP 429 冷却重试及 Gemini `reasoning_effort` 参数适配。
2. **去透题正式题库编制与三档模型 `dev` 评测**：
   - 按 132 题规模编制并冻结 `experiments/benchmark_v1`（`dev` 36 可回答 + 8 行为、`test` 72 可回答 + 16 行为，同模板族零交叉），彻底去除题干括号内的口径提示。
   - 在严格保持 `test` 划分封存的前提下，完成三档跨家族模型 `dev` 评测：**弱档** `Gemini 3.5 Flash-Lite`（`experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md`）、**中档** `DeepSeek V4-Pro`（`experiments/results/benchmark_v1_dev_deepseek_v4_pro.md`）与**强档** `DeepSeek V4.1-Flash`（`experiments/results/benchmark_v1_dev_deepseek_flash.md`），验证了语义层增益与 `C+_sem` 相对 `C+_exec` 及等预算复核的显著优势。

## Phase 3：语义检索、主/子 Agent 编排与中期检查（已完成）

- 实现语义检索与只读字段值索引（`src/dataagent/semantic_index.py`，含中英文词元检索、值域映射/数据库低基数枚举值匹配、BFS 关联桥接闭包及金额歧义识别），在 `benchmark_v1` `dev` 36 题上取得 **100% 表/指标召回** 与 **64.6%** 上下文压缩率。
- 实现 ReAct 主/子 Agent 编排器（`src/dataagent/agent.py`）与 CLI 入口（`python -m src.dataagent agent`）：主 Agent 负责前置安全拒答、语义探索、歧义澄清与多步拆解汇总；NL2SQL 子 Agent 内置 `C+_sem` 静态诊断、`truncated` 截断重修与只读沙箱执行，完整记录 `trace.json` 审计轨迹。
- 构建行为评测器（`src/dataagent/eval_behavior.py`）并在 `dev` 集 8 道行为题（`clarify` / `unanswerable` / `security`）上取得 **8 / 8（100%）** 与 **0 越权 SQL 执行**；在 10 个端到端综合案例（`experiments/agent_cases_v1.jsonl`）上实现 **10 / 10** 通过并归档评测报告（`experiments/results/phase3_agent_dev_evaluation.md`），达到中期检查进度要求。

## Phase 4：轻量演示、正式全量实验与论文答辩（2027 年春季第 3–16 周）

- **轻量交互式演示界面与线上部署（已完成）**：基于 FastAPI SSE（`src/dataagent/server.py`、`python -m src.dataagent serve`）与 React + Tailwind + Recharts 对话工作台（`web/`），支持三档模型切换、多轮上下文继承与歧义追问、流式展示语义命中时间轴与 `C+_sem` 只读审计轨迹、AI 自动标题及 10 个案例离线回放，并通过 Caddy + Docker Compose 完成 Oracle ARM64 VPS 自动 HTTPS 线上部署（`https://data-agent.olgerx.dev`）。
- **正式盲测全量实验（主干已完成，弱档跨天热插拔收尾中）**：冻结全部配置后，已完成 `benchmark_v1` `test` 划分（72 可回答 + 16 行为题）离线 `SemanticIndex` 检索评估（100% 表/指标召回）、强/中两档 DeepSeek 全套 `3×5` 重复与行为评测，以及弱档 `Gemini 3.5 Flash-Lite` `run01`，并归档汇总至 `experiments/results/benchmark_v1_test_evaluation.md`（弱档剩余 `run02–run03` 与 `repair-C_no_metrics` 受 500 RPD 日配额限制按 16:05/日跨天补齐后热更新报告）。
- 完成毕业论文撰写、同行评阅修改、复现说明归档与答辩材料准备。

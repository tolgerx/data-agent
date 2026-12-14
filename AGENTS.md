# 项目协作与论文撰写指南（AGENTS.md）

本文件为本仓库的项目级 Agent 指令，适用于在此仓库及关联 Worktree 中开展实验、修 Bug、线上部署或撰写毕业论文的任意 AI Agent。

---

## 1. 项目定位与权威文档索引

本项目是中国科学技术大学本科毕业设计 **《基于语义层与智能体编排的企业语义问数系统设计与实现》** 的代码与实验仓库（`DataAgent`）：面向 Olist 电商 6 表订单场景，研究结构化业务语义层、`sqlglot` 静态口径诊断（`C+_sem`）、`SemanticIndex` 检索与 ReAct 主/子智能体编排，并配备线上交互演示系统。

**真实事实依据（Source of Truth）**：
- 实验契约与口径卡：[docs/experiment_spec.md](docs/experiment_spec.md)、[docs/metric_cards.md](docs/metric_cards.md)、[docs/roadmap.md](docs/roadmap.md)
- 上游框架复用边界：[docs/dataagent_upstream.md](docs/dataagent_upstream.md)
- **正式盲测定稿数据（主论文依据）**：[experiments/results/benchmark_v1_test_evaluation.md](experiments/results/benchmark_v1_test_evaluation.md)（72 题 `test` + 34 题边界复核 + 16 题行为盲测，含全三档模型 `3×` 重复与误拦/行为归因）
- 开发集与 Agent 阶段报告：[experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md](experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md)、[experiments/results/phase3_agent_dev_evaluation.md](experiments/results/phase3_agent_dev_evaluation.md)
- 线上部署运维 Skill：[.agents/skills/oracle-vps-deploy/SKILL.md](.agents/skills/oracle-vps-deploy/SKILL.md)

---

## 2. 毕业论文撰写与 USTC Overleaf（`olcli`）规范

毕业论文正文直接在学校 LaTeX 平台（**USTC Overleaf**，`https://latex.ustc.edu.cn`）编写与编译；操作前请先读取全局 Skill `olcli-ustc`（`~/.gemini/config/skills/olcli-ustc/SKILL.md`）。

- **远端项目名称**：`毕业论文-基于语义层与智能体编排的企业语义问数系统设计与实现-图力格尔`（注：本地历史 `.olcli.json` 曾记录为 `基于语义层与智能体编排的企业语义问数系统设计与实现-图力格尔`，动手同步前先用 `olcli info` / `olcli list` 确认当前名称）。
- **本地同步工作目录**：主仓库 `D:\grad-thesis\thesis\overleaf-project\`（已纳入 `.gitignore`，**严禁将 Overleaf 源码或 `.olcli.json` 提交到 GitHub**；统一通过 `olcli pull` / `olcli push --dry-run` / `olcli push` / `olcli pdf` 与学校 Overleaf 双向同步）。
- **LaTeX 模板结构（`ustcthesis` + `XeLaTeX`）**：
  - 主入口：`main.tex`（`\documentclass[degree=bachelor]{ustcthesis}`）
  - 封面与宏包：`ustcsetup.tex`（`natbib` + `ustcthesis-bachelor`，已载入 `booktabs`、`threeparttable`、`longtable`、`algorithm2e`、`siunitx`、`bicaption`、`\graphicspath{{figures/}}`）
  - 正文与资产：`chapters/abstract.tex`、`chapters/intro.tex`（后续章节放 `chapters/*.tex` 并在 `main.tex` `\mainmatter` 中 `\include`）、`bib/references.bib`、`figures/`。
- **登录会话过期处理**：若 `olcli list` / `olcli pull` 返回 `Authentication required. Session may have expired.`，请提示用户在已登录校内 Overleaf 的浏览器访问 `https://latex.ustc.edu.cn/agent/setup` 获取一次性 Token，随后执行 `olcli auth --token <TOKEN>` 刷新会话（**严禁**永久修改全局 `~/.npmrc` `prefix`）。
- **学术真实性铁律**：写入论文的所有准确率、Token、耗时、SHA-256 指纹与错例分析必须严格取自 `experiments/results/*.md` 与 `docs/*.md` 实测定稿结果，严禁编造或私自修改已冻结的 `benchmark_v1` `test` 数据。

---

## 3. 仓库协作、测试与发布红线

1. **双 Worktree 与提交纪律**：
   - 本仓库为**公开 GitHub 仓库**（`https://github.com/tolgerx/data-agent.git`）；主分支 `main` 位于 `D:\grad-thesis`，Antigravity 工作区位于分支 `git_worktree_setup`。
   - **严禁执行 `git add .` 或 `git add -A`**（主目录下含未入库 `开题报告/`、`thesis/overleaf-project/`、`olcli-*` 等个人目录），必须显式 `git add <具体修改文件>`。
   - **严禁提交、打印或回显** `.env`、真实 API Key、`data/olist.sqlite`、`workspace/` 下的运行/评测产物或任何隐私凭证。
   - Commit Message 遵循 Conventional Commits：`<type>(<scope>): <简体中文摘要>`。
2. **实验基准冻结红线**：
   - 除非明确要求开展新的对照实验并独立存放在新目录/分支，否则**严禁修改** `configs/olist_catalog.json`、`experiments/benchmark_v1/*`、`src/dataagent/semantic_diagnostics.py`、`src/dataagent/eval*.py`、`src/dataagent/model.py` 及 `agent.py` 核心推理与口径逻辑。
3. **修改代码后的本地必验命令**：
   - Python 后端：`D:\grad-thesis\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v`
   - React 前端：`cd web; npm run build`
4. **前端 UI 规范（修改 `web/` 时遵守）**：
   - 严格沿用 Perplexity 冷白设计体系（`#FFFFFF` / `#F8F8F8` / `#191A1A` / `#20808D`）及配套暗色模式。
   - 全站最高字重为 `500`（禁用 `600`/`700`），禁用 `Sparkles` 图标，不展示“上下文裁剪率”。
5. **线上部署运维（`https://data-agent.olgerx.dev`）**：
   - 详细步骤与排障见 [.agents/skills/oracle-vps-deploy/SKILL.md](.agents/skills/oracle-vps-deploy/SKILL.md)；热更新在推送 `main` 后执行 `ssh -o BatchMode=yes osaka-arm "cd ~/dataagent && bash deploy/update.sh"`。
   - 严禁修改或删除 OCI 安全列表既有 `8443` 等规则；严禁在 `deploy/Caddyfile` 对 `/api/chat/stream` 启用压缩缓冲。

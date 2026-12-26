# 项目协作与论文撰写指南（AGENTS.md）

本文件为本仓库的项目级 Agent 指令，适用于在本仓库中开展实验、修 Bug、线上部署或撰写毕业论文的任意 AI Agent（含 Antigravity 与经终端调用的 Codex CLI）。

---

## 1. 项目定位与权威文档索引

本项目是中国科学技术大学本科毕业设计 **《基于语义层与智能体编排的企业语义问数系统设计与实现》** 的代码与实验仓库（`DataAgent`）：面向 Olist 电商 6 表订单场景，研究结构化业务语义层、`sqlglot` 静态口径诊断（`C+_sem`）、`SemanticIndex` 检索与 ReAct 主/子智能体编排，并配备线上交互演示系统。

**真实事实依据（Source of Truth）**：
- 实验契约与口径卡：[docs/experiment_spec.md](docs/experiment_spec.md)、[docs/metric_cards.md](docs/metric_cards.md)、[docs/roadmap.md](docs/roadmap.md)
- 上游框架复用边界：[docs/dataagent_upstream.md](docs/dataagent_upstream.md)
- **正式盲测定稿数据（主论文依据）**：[experiments/results/benchmark_v1_test_evaluation.md](experiments/results/benchmark_v1_test_evaluation.md)（72 题 `test` + 34 题边界复核 + 16 题行为盲测，含全三档模型 `3×` 重复与误拦/行为归因）
- 开发集与 Agent 阶段报告：[experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md](experiments/results/benchmark_v1_dev_gemini_35_flash_lite.md)、[experiments/results/phase3_agent_dev_evaluation.md](experiments/results/phase3_agent_dev_evaluation.md)
- 线上部署运维 Skill：[.agents/skills/oracle-vps-deploy/SKILL.md](.agents/skills/oracle-vps-deploy/SKILL.md)
- 论文中文写作 Skill：[.agents/skills/ustc-thesis-writing/SKILL.md](.agents/skills/ustc-thesis-writing/SKILL.md)

---

## 2. 毕业论文撰写与 USTC Overleaf（`olcli`）规范

毕业论文正文直接在学校 LaTeX 平台（**USTC Overleaf**，`https://latex.ustc.edu.cn`）编写与编译；操作前请先读取全局 Skill `olcli-ustc`（`~/.gemini/config/skills/olcli-ustc/SKILL.md`）。

- **远端项目名称**：`毕业论文-基于语义层与智能体编排的企业语义问数系统设计与实现-图力格尔`（注：本地历史 `.olcli.json` 曾记录为 `基于语义层与智能体编排的企业语义问数系统设计与实现-图力格尔`，动手同步前先用 `olcli info` / `olcli list` 确认当前名称）。
- **本地同步与交付目录**：
  - 论文工程：`D:\grad-thesis\thesis\overleaf-project\`（已纳入 `.gitignore`，**严禁将 Overleaf 源码或 `.olcli.json` 提交到 GitHub**）。
  - 中期检查归档：`D:\grad-thesis\thesis\midterm-check\`（已纳入 `.gitignore`，含填报底稿、冻结题库/SHA-256、评测报告与说明）。
- **LaTeX 模板结构（`ustcthesis v5.1.1` + `XeLaTeX`）**：
  - 模板已升级至官方最新 **`ustcthesis v5.1.1`（2026-11-16）**，全面对齐教字〔2025〕32 号与 2026 本科格式式样：主入口 `main.tex` 使用 `\declarationoforiginality`（学术诚信承诺书）与 `\printbibliography`；`ustcsetup.tex` 使用 `discipline`、补齐导师职称、`natbib` + `ustcthesis-numeric`（GB/T 7714—2025）、单语中文 `\caption`（已移除 `bicaption`），并载入 `tikz`、`pgfplots`、`listings`、`tabularx`、`multirow`、`algorithm2e`、`booktabs`、`threeparttable`、`siunitx`、`figures/ustc-logo.pdf`。
  - 全本章节：`chapters/abstract.tex`、`chapters/intro.tex`、`chapters/background.tex`、`chapters/architecture.tex`、`chapters/method.tex`、`chapters/experiments.tex`、`chapters/conclusion.tex`、`chapters/acknowledgements.tex` 与 `bib/references.bib`（21 篇文献）。
- **Overleaf 网页版优先与防覆盖铁律（必守）**：
  1. **先拉取对比再动笔**：任何论文修改开始前，必须先核查 Overleaf 远端网页版最新内容（使用 `olcli --timeout 60000 download <file> -o <临时路径>` 或拉取至临时目录后与本地 `D:\grad-thesis\thesis\overleaf-project\` 做文本 `diff`，或先 `olcli --timeout 60000 sync --no-delete --dry-run` 检视差异）。
  2. **以网页版为唯一权威基线**：一旦发现远端网页版与本地存在任何差异，必须先将远端网页版同步覆盖回本地（**严禁**凭记忆或本地旧文件直接覆盖用户在网页端的修改），再基于最新网页版做精确增量改动。
  3. **精准上传与推送前核对**：改完后若针对根目录单文件可使用 `olcli --timeout 60000 upload <文件>`（注意子目录如 `chapters/` 使用 `upload` 需带 `--folder <id>`，否则会传至根目录）；使用 `olcli --timeout 60000 push` 前**必须先执行 `olcli --timeout 60000 push --dry-run`**，核验待上传清单严格等于本次修改范围且不会误覆其他网页改动文件。
  4. **不自动下载 PDF**：编译验收仅执行 `olcli --timeout 60000 compile`（如需排查警告可临时拉取 log 并在检查后删除），**严禁自动执行 `olcli pdf` 往本地下载 PDF**，由用户在 Overleaf 网页端自行预览和下载。
- **登录会话过期处理**：若 `olcli list` / `olcli pull` 返回 `Authentication required. Session may have expired.`，请提示用户在已登录校内 Overleaf 的浏览器访问 `https://latex.ustc.edu.cn/agent/setup` 获取一次性 Token，随后执行 `olcli auth --token <TOKEN>` 刷新会话（**严禁**永久修改全局 `~/.npmrc` `prefix`）。
- **学术真实性铁律**：写入论文的所有准确率、Token、耗时、SHA-256 指纹与错例分析必须严格取自 `experiments/results/*.md` 与 `docs/*.md` 实测定稿结果，严禁编造或私自修改已冻结的 `benchmark_v1` `test` 数据。

---

## 3. 仓库协作、测试与发布红线

1. **单工作区与提交纪律**：
   - 本仓库为**公开 GitHub 仓库**（`https://github.com/tolgerx/data-agent.git`）；日常统一在主工作区 `D:\grad-thesis`（`main` 分支）开发与协作（不再常驻双 Worktree；如需临时隔离实验，完成后及时合回并清理 worktree）。
   - **严禁执行 `git add .` 或 `git add -A`**（主目录下含未入库 `开题报告/`、`thesis/overleaf-project/` 等本地个人目录），必须显式 `git add <具体修改文件>`。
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
   - 严禁修改或删除 OCI 安全列表既有 `8443` 等规则；严禁在 `~/gateway/conf/sites/data-agent.caddy`（及参考模板 `deploy/Caddyfile`）对 `/api/chat/stream` 启用压缩缓冲。

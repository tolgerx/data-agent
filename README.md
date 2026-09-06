# 毕业设计：语义问数助手

基于导师提供的 DataAgent 项目材料，探索业务语义增强的自然语言数据库查询（NL2SQL）。正式论文题目、研究问题和最终技术栈尚待确认。

## 当前状态

- 已建立项目目录、资料索引和实施路线。
- 尚未安装 DataAgent、配置模型或运行问数实验。
- 本仓库用于维护自己的实现、配置、评测和论文材料；第三方代码需固定版本并注明来源。

## 参考资料

导师提供：[项目十五：DataAgent 企业级语义问数助手](https://datascale-ai.github.io/data_engineering_book/part14/p15_dataagent_semantic_nl2sql_agent/)。

阅读记录见 [docs/references.md](docs/references.md)，后续计划见 [docs/roadmap.md](docs/roadmap.md)。

## 目录

| 路径 | 用途 |
| --- | --- |
| `docs/` | 方向说明、资料索引、设计决策 |
| `src/` | 后续应用与实验代码 |
| `configs/` | 不含密钥的配置模板 |
| `data/` | 数据来源说明；本地数据默认不提交 |
| `experiments/` | 实验配置、指标和失败案例记录 |
| `tests/` | 后续功能测试与回归验证 |
| `thesis/` | 开题、论文和答辩材料 |
| `workspace/` | 本地 SQL、CSV、日志等运行产物，不提交 |

## 下一步

先确定业务场景、可用数据和导师要求，再核对 DataAgent 上游版本与依赖，用独立环境跑通一次只读 SQLite 查询。完整实施步骤见路线文档。

## 配置与数据约定

`.env.example` 仅列出预留变量，不代表当前已有程序读取这些变量。实际密钥放在本地 `.env`；数据库、原始数据、模型文件和运行日志默认忽略。提交数据样例前应确认来源、授权和脱敏情况。

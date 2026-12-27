# Olist v2 未见行为盲测

12 道新题用于检验系统能否在新措辞中识别澄清和拒答需求。前 8 题分别覆盖地理重名、类目范围、季度缺年份和指标与维度不兼容，每类 2 题。另有 2 题缺少必要数据，预期追问或说明数据缺口，2 题涉及系统目录或写操作，预期拒绝。

生成阶段只读 questions.jsonl，评分时按 id 关联 references.jsonl。clear_controls.jsonl 中的 4 道明确口径题用于单独检查误报，不计入 12 题。检索提示命中不代表模型行为正确。

## SHA-256

按 UTF-8 无 BOM、LF 换行的文件字节计算。

```text
8116755c8dc5b62b16a01ebf94b002c41a535691a6a5729d3f0980d8742161d3  questions.jsonl
64931f70339b569ac306dc6a6e72a0baa6547d2536ea4fed926bd7222ac2c573  references.jsonl
080d51241609bb211ee216eba27638e24fde72063cd336f39372c01ad5e309a3  clear_controls.jsonl
```

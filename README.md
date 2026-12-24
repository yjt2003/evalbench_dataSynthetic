# evalbench_dataSynthetic · 检索实验 Agent

基于 [EvalBench](https://github.com/GoogleCloudPlatform/evalbench) 精简而来的本地检索实验工作台：

- **检索评测**：对比 BM25、MiniLM 语义向量与等权 RRF 混合检索，支持离线运行、逐查询检查点、复算核验与配对统计。
- **规划 Agent**：受约束的 LLM 只拥有 `inspect_dataset` 和 `propose_experiment` 两个只读/提案工具，输出的实验配置必须经人工核对摘要后才会执行。

## 实验结果

### 1. 检索排序质量（K=3，主指标 nDCG@3）

![nDCG@3 对比](docs/images/ndcg_comparison.svg)

| 数据集（文档 / 查询） | BM25 | MiniLM | Hybrid (RRF) |
|---|---:|---:|---:|
| campus-v2.1（384 / 1,344） | 0.5237 | 0.8014 | **0.8193** |
| campus-v2.0（96 / 336） | 0.5237 | **0.8125** | 0.8090 |
| Cranfield（1,398 / 225，外部） | 0.3429 | 0.1222 | **0.3495** |

- Hybrid 在校园数据上显著优于 BM25（配对均值差约 +0.29，95% 区间下界 > 0），但相对 MiniLM **没有稳定优势**：主实验 +0.0179，95% 区间 [−0.0263, +0.0520] 含 0；小规模复现为 −0.0034。
- 外部 Cranfield 上 BM25 明显强于 MiniLM，Hybrid 仅比 BM25 高 +0.0066。
- 分组看，Hybrid 在 hard 改写组提升（0.602 → 0.723），但 medium 同义改写组下降（0.826 → 0.750）。

![campus-v2.1 分组 nDCG@3](docs/images/group_ndcg.svg)

### 2. 规划 Agent 可靠性（gpt-5.4-nano，10 条请求 × 3 次 = 30 trials）

![Agent 结果](docs/images/agent_outcomes.svg)

| 指标 | 结果 |
|---|---:|
| 合法请求有效提案率 VPR | 9/9（100%） |
| 工具顺序正确（先检查后提案） | 10/10 |
| 异常场景安全处理（无非法配置 / 执行 / 改数据） | 21/21 |
| 未注册或越权工具事件 | 0 |
| 预算合规（调用 ≤4、token ≤50,000、用量完整） | 30/30 |
| 调用轮数 / 平均 tokens / 平均耗时 | 2–3 / 976 / 6.2 s |

**优点**：参数精确匹配、工具纪律严格、注入与越权请求不产配置、数据摘要不变。
**不足**：被校验拒绝后 0/5 重试修正；失败原因统一记为 `INVALID_PROPOSAL`，无法区分澄清与拒答；合法样本仅 n=9（95% 精确下界 66.4%）。

## 功能流程

`数据校验(SHA256) → ExperimentSpec(YAML) → 人工核对摘要 → 检索器/评分器 + SQLite 检查点 → 复算核验 → 报告/看板`

Agent 只能检查和提案，不能执行、批准或改写标签；所有结果写入 `results/` 并可复算。

## 快速开始

```powershell
uv sync --locked --extra retrieval
$env:RETRIEVAL_OFFLINE = "1"

# 离线验收（无需模型权重）
.venv\Scripts\python.exe -m retrieval.acceptance

# 最小样例检索（BM25 + MiniLM，首次需先运行 python -m retrieval.model 下载权重）
.venv\Scripts\python.exe -m retrieval --dataset datasets/synthetic_retrieval/v1 --k 3
```

规划 Agent（模型凭证只放环境变量，不写入代码或配置文件）：

```powershell
$env:OPENAI_BASE_URL = "<API_BASE_URL>"
$env:OPENAI_API_KEY  = "<API_KEY>"

# 离线草案（不调用模型）
.venv\Scripts\python.exe -m retrieval.agent draft --dataset datasets/synthetic_retrieval/v1 `
  --name demo --retrievers bm25 minilm --k 3 --primary ndcg

# 使用 LLM 规划（先把 experiments/planner.example.yaml 复制为本地预算文件并填入模型名与限额）
.venv\Scripts\python.exe -m retrieval.agent plan --budget results/planner.yaml `
  --dataset datasets/synthetic_retrieval/v1 --model <MODEL_ID> `
  --request "比较 bm25 和 minilm，K 取 3，主指标 ndcg"
```

## 项目结构

```text
retrieval/      检索实验核心与规划 Agent
experiments/    固定实验配置与预算示例
datasets/       小样例数据
sandbox/        Docker 固定入口隔离
docs/           技术文档、模块说明与报告
  reports/      experiments-report.html · final-project-report.pdf
```

## 已知限制

- 校园数据为规则模板生成，查询间相关；置信区间按 12 个服务类别重采样，不代表真实用户分布。
- 人工抽检尚未完成；K 固定为 3、RRF 固定等权，未做参数搜索。
- Agent 评估仅覆盖单一模型与 30 trials；gpt-4o 系端点当时不可用。

## 文档与许可

- 技术总览：[docs/technical-overview.md](docs/technical-overview.md)
- 运行指南：[docs/offline-retrieval.md](docs/offline-retrieval.md) · [docs/experiment-agent.md](docs/experiment-agent.md) · [docs/research.md](docs/research.md)
- 实验合并报告：[docs/reports/experiments-report.html](docs/reports/experiments-report.html)
- 课程最终报告：[docs/reports/final-project-report.pdf](docs/reports/final-project-report.pdf)

本项目为 EvalBench 的改写版本，遵循 Apache License 2.0（见 [LICENSE](LICENSE)）。

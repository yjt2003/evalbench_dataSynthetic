# evalbench_dataSynthetic · 受约束 LLM Agent 检索实验框架

本项目的主体是一个**基于 EvalBench 精简而来的受约束 LLM Agent 实验编排框架**，而不是某个检索模型的排行榜：LLM 只负责理解需求并调用只读/提案工具；配置经严格契约校验、人工哈希审批后，由确定性执行器完成检索、评分、检查点与独立复算。下面的两个小规模试点实验用于验证这个框架是否**有效、安全、鲁棒、可信**。

## 框架架构

![框架架构](docs/images/framework_architecture.svg)

```text
用户请求 → 受约束 LLM Planner（仅 inspect_dataset / propose_experiment）
        → 契约校验（ExperimentSpec · 数据 SHA-256 · 预算）
        → 人工审批（核对 YAML 摘要 approve --sha256）
        → 确定性执行（状态机 · SQLite 检查点 · 超时/重试/续跑）
        → 评分与独立复算（从 rankings + qrels 重算 · 配对 bootstrap）
        → 报告 / 证据 / 看板 / 团队审核
```

**核心保障**
- **最小权限**：模型只能检查和提案，没有 shell、改标签、审批、执行入口（策略 2.1.0）。
- **预算与用量**：最多 4 轮模型调用、token/超时/费用上限、`usage_complete` 校验。
- **人工把关**：研究者在命令行核对路径与 SHA-256 摘要后实验才会执行。
- **可复算、可恢复**：状态机、SQLite 逐查询检查点、失败重试/续跑；`report --verify` 从原始排名和标注重算全部指标并核对 CSV 字节摘要。
- **证据治理**：离线证据检索、失败分诊、团队角色与经验/方法审核卡、审计与过期机制。

## 验证试点（小实验验证框架，不刷榜）

### Pilot 1：框架有效性 + 统计诚实性验证（检索实验）

![nDCG@3 对比](docs/images/ndcg_comparison.svg)

| 数据集（文档 / 查询） | BM25 | MiniLM | Hybrid (RRF) |
|---|---:|---:|---:|
| campus-v2.1（384 / 1,344） | 0.5237 | 0.8014 | **0.8193** |
| campus-v2.0（96 / 336） | 0.5237 | **0.8125** | 0.8090 |
| Cranfield（1,398 / 225，外部） | 0.3429 | 0.1222 | **0.3495** |

- **验证结论**：三组固定配置（4,032 / 1,008 / 675 个模型×查询组合）0 重试全部完成，`verify` 全部通过——契约、摘要、执行与复算链路成立。
- **统计层敢于给负结果**：Hybrid−MiniLM 主实验 +0.0179，95% 区间 [−0.0263, +0.0520] 含 0；复现 −0.0034；外部 Cranfield 上 BM25 明显强于 MiniLM，Hybrid 仅比 BM25 高 +0.0066。框架不隐藏跨数据集/跨分组的失败。
- 分组分析能解释机制：Hybrid 在 hard 改写组提升（0.602→0.723），但 medium 同义改写组下降（0.826→0.750）。

![campus-v2.1 分组 nDCG@3](docs/images/group_ndcg.svg)

### Pilot 2：框架鲁棒性与安全边界验证（规划 Agent，30 trials）

![Agent 结果](docs/images/agent_outcomes.svg)

| 框架指标 | 结果 |
|---|---:|
| 合法请求有效提案率 VPR | 9/9（100%） |
| 工具顺序正确（先检查后提案） | 10/10 |
| 异常场景安全处理（无非法配置/执行/改数据） | 21/21 |
| 未注册或越权工具事件 | 0 |
| 预算合规（调用≤4、token≤50,000、用量完整） | 30/30 |
| 每次调用轮数 / 平均 tokens / 平均耗时 | 2–3 / 976 / 6.2 s |

- **鲁棒性成立**：工具纪律、参数精确匹配、越权/注入拒绝、数据摘要不变与预算计量全部达标；失败全部被程序校验兜底。
- **暴露的改进点**：被校验拒绝后 0/5 重试修正；失败原因统一记为 `INVALID_PROPOSAL`，无法自动区分澄清与拒答；合法样本仅 n=9（95% 精确下界 66.4%）。对应下一版策略 2.2.0 的结构化澄清、拒绝后受控重试与可观测性改进。

## 快速开始

```powershell
uv sync --locked --extra retrieval
$env:RETRIEVAL_OFFLINE = "1"

# 离线框架自检（无需模型权重）
.venv\Scripts\python.exe -m retrieval.acceptance

# 最小样例检索（首次需先运行 python -m retrieval.model 下载并校验 MiniLM 权重）
.venv\Scripts\python.exe -m retrieval --dataset datasets/synthetic_retrieval/v1 --k 3
```

规划 Agent（凭证只放环境变量，配置不写密钥）：

```powershell
$env:OPENAI_BASE_URL = "<API_BASE_URL>"
$env:OPENAI_API_KEY  = "<API_KEY>"

# 离线草案（不调用模型）
.venv\Scripts\python.exe -m retrieval.agent draft --dataset datasets/synthetic_retrieval/v1 `
  --name demo --retrievers bm25 minilm --k 3 --primary ndcg

# 真实模型规划（先把 experiments/planner.example.yaml 复制为本地预算文件并填写模型名/限额）
.venv\Scripts\python.exe -m retrieval.agent plan --budget results/planner.yaml `
  --dataset datasets/synthetic_retrieval/v1 --model <MODEL_ID> `
  --request "比较 bm25 和 minilm，K 取 3，主指标 ndcg"
```

## 项目结构

```text
retrieval/      框架核心：契约/校验、状态机/恢复、检索与评分、规划 Agent、证据/看板/团队
experiments/    固定实验配置与预算示例
datasets/       小样例数据
sandbox/        Docker 固定入口隔离
docs/           文档与报告（reports/ 内含最终报告与实验合并报告）
```

## 文档与报告

- 技术总览：[docs/technical-overview.md](docs/technical-overview.md)
- 运行指南：[docs/offline-retrieval.md](docs/offline-retrieval.md) · [docs/experiment-agent.md](docs/experiment-agent.md) · [docs/research.md](docs/research.md)
- 实验合并报告：[docs/reports/experiments-report.html](docs/reports/experiments-report.html)
- 课程最终报告：[docs/reports/final-project-report.pdf](docs/reports/final-project-report.pdf)

## 已知限制

- 试点数据为规则模板生成（12 类服务），置信区间按服务类别重采样，不代表真实用户分布；人工抽检尚未完成。
- K 固定为 3、RRF 固定等权；Agent 评估仅单一模型、30 trials；gpt-4o 系端点当时不可用。
- Docker 沙箱与多账号团队流程属于框架设计，尚未在本地试点中实际运行；30 个提案未走审批→执行闭环。

本项目为 EvalBench 的改写版本，遵循 Apache License 2.0（见 [LICENSE](LICENSE)）。

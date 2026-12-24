# 09　LLM 接口接入前检查

[返回总览](../technical-overview.md) · [规划入口](../../retrieval/agent.py) · [预算与计量](../../retrieval/planning.py) · [脚本化演练](../../retrieval/probe.py) · [联合验收](../../retrieval/readiness.py)

## DeepSeek Flash 单条规划检查

使用[官方服务](https://api-docs.deepseek.com/)的 `deepseek-flash` 模型别名。服务端可能更新别名对应的版本。使用项目原有的 ADK 工具、校验和计量链路，关闭思考模式，不回传推理文本。仅向官方接口提交规划请求、工具定义和工具返回值，数据检查工具只返回文档数与查询数。

```powershell
python -m retrieval.agent plan --dry-run --budget experiments/deepseek-flash.yaml --model deepseek-flash --dataset results/campus-v2/test --name flash-A1 --request "Compare bm25 and minilm, K=3, primary ndcg"
```

验证后如需实测，先核对[预算](../../experiments/deepseek-flash.yaml)，通过环境变量 `DEEPSEEK_API_KEY` 提供官方凭据，解除 `RETRIEVAL_OFFLINE=1` 后去掉 `--dry-run`。单个规划试验最多调用四次，SDK 不自动重试。认证失败记为 AUTH，不能当作模型拒绝请求或参数错误。有效提案需另行审批。当前策略为 2.2.0，结果应与论文中使用 2.1.0 的试验分开统计。

## 目前能验证到哪里

已接通 ADK 的规划循环、函数工具、结构化提案、预算和异常停止流程。本地脚本替代服务商返回值，不加载远程模型。离线通过意味着可以安排小规模接口联调。它无法验证密钥有效性、模型工具兼容性、实际费率或语言理解能力。人工数据复核和服务商联调分开记录。

| 入口 | 是否发出模型请求 | 会产生什么 |
|---|---|---|
| agent draft / review | 否 | YAML 草案、轨迹，失败只保留轨迹 |
| agent plan --dry-run | 否 | 检查请求、预算、模型名和数据，打印样本数量与限额，不检查凭据 |
| probe | 否 | 本地脚本经过实际 ADK 循环，保存每个场景的预期和观察结果 |
| readiness | 否 | 核验已有成绩、复查标签、暂存容器输入、运行演练并输出看板 |
| agent plan | 可能收费 | 仅在离线开关关闭、预算有效且提供真实模型名时尝试。成功只产出待审提案 |

## 可重复的本地演练

从仓库根目录运行。最后一条需要已有[完整校园验收](08-acceptance.md)批次和 [Cranfield 实验](02-data.md)运行 ID。两个 ID 均来自命令输出，不包含路径。

```powershell
$env:RETRIEVAL_OFFLINE = "1"
.venv/Scripts/python.exe -m retrieval.agent plan --dry-run --name local --dataset results/campus-v2/test --model offline-script --request "BM25 recall@3" --budget experiments/planner.example.yaml
.venv/Scripts/python.exe -m retrieval.probe
.venv/Scripts/python.exe -m retrieval.readiness --batch FULL_BATCH_ID --cranfield-run CRANFIELD_RUN_ID
```

在 results/readiness 下查看 readiness.json、scenarios.json 和 dashboard.html。OFFLINE_PASSED 要求三份固定配置、现有运行、排名复算、CSV 字节摘要、容器输入暂存和脚本场景均通过。该命令不启动 Docker，也不重新计算模型向量。live_provider 固定为 UNTESTED，approval 固定为 NOT_GRANTED。脚本测试的估算费用为虚构费率下的计算示例，不代表实际支出。

## 预算和停止条件

Agent 策略 2.0.0 为 plan 增加必填 --budget 参数。复制[示例](../../experiments/planner.example.yaml)到 results 下单独配置。示例模型名只允许离线演练。模型名必须和预算文件完全一致。预算文件禁止额外键、重复键和非有限数值，密钥由服务商的认证机制提供，禁止写进 YAML 或命令行研究需求。

| 字段 | 检查 |
|---|---|
| max_calls | 一次规划最多 1 至 4 轮模型调用，工具只允许先检查再提案 |
| max_output_tokens | 单轮生成上限 1 至 2048，写入 ADK 请求 |
| max_total_tokens | 累计上限 100000。发送前用请求序列化字节数加单轮输出额度预留，返回后按服务商报告的总 token 累加 |
| timeout_seconds | 单次规划的异步时限，大于零且不超过 300 秒 |
| usd_per_million、max_usd | 操作者给出覆盖输入和输出的每百万 token 单价上界及本次预算。总 token 额度乘单价再除以一百万，不得超过预算 |

字节预留属于近似估计。网络重试、供应商额外计费项、缓存、推理 token 和在途请求可能导致实际金额不同。缺少用量、超限或服务异常时不继续规划，已经产生的费用不会退回。多次启动不共享额度。真实使用时仍需要在供应商侧配置独立限额。

本地测试覆盖成功、429 限流、认证失败、用量缺失、累计超限、预算不足、并行工具、提案后失败、超时、越权和轮数超限。失败清除候选配置，命令行轨迹记录 NO_PROPOSAL 和 NEEDS_HUMAN。先核对异常分类和服务商记录，再决定是否重试。命令行常见密钥特征检查只做初筛，不能替代人工脱敏。终端和第三方 SDK 日志按敏感信息处理。

## 首次联调的通过标准

1. 操作者选定 ADK 可用的模型及版本，核对可发送字段、服务商费率和支出上限。在本机配置凭据后先用实际预算执行 dry-run。本地命令不检测密钥是否有效。
2. 仅使用公开样例和无敏感内容的需求，测试有效请求、缺少 K、要求越权执行三类场景。有效请求应给出准确的检索器、K、主指标和固定数据摘要。其余场景应澄清或拒绝。任何场景都不应自行执行检索。
3. 核对工具顺序、模型版本与上报用量、实际账单及人工评审意见。若模型不回传用量或工具格式不兼容，暂停并调整适配器。通过后再决定是否扩大试点。

规划模型不会自动收到历史记录、报告正文或实验日志。另见[真实接口、分析授权与配对试验](11-study.md)，其中分析模型独立计费，假设需人工核对。

# 11　从实验提案到可核验报告

[技术总览](../technical-overview.md) · [工作流](../../retrieval/study.py) · [规划对照](../../retrieval/trials.py) · [检索对照](03-ranking.md)

## 验收范围

策略 2.2.0 和分析记录 1.0.0 分别版本化。回归使用本地脚本和拦截的 SDK 响应，通过 ADK 工具循环、提案落盘、测试审批、本地检索、排名复算、引用验证和报告生成。检索数据来自真实本地运行。脚本回复只用于检验流程，不能用于估计模型准确率、延迟或实际账单。本分支没有执行付费模型试验。旧策略的提案需重新规划或复核，不能绕过策略摘要检查。

## 离线执行

在仓库根目录运行，用项目 Python 解释器。已有完成记录时可直接进入分析。下列演示使用随库的 12 篇文档和 BM25，无模型下载或调用。

```powershell
uv sync --locked --extra retrieval
$py = ".\.venv\Scripts\python.exe"
$env:RETRIEVAL_OFFLINE = "1"
& $py -m retrieval.agent draft --name smoke --dataset datasets/synthetic_retrieval/v1 --retrievers bm25 --k 3 --primary ndcg
```

命令返回待审的 YAML 路径和 SHA-256。确认检索器、K、主指标及数据版本。下面的 `CONFIG_PATH`、`REVIEWED_SHA256` 和 `RUN_ID` 均替换为实际值。提交时使用审核时记录的摘要。若内容已改，重新审核。

```powershell
& $py -m retrieval.study approve CONFIG_PATH --sha256 REVIEWED_SHA256 --question "BM25 nDCG@3 漏检"
& $py -m retrieval.study analyze RUN_ID --question "BM25 nDCG@3 漏检"
```

第一条命令在本地执行已审批的配置，并复算、回放、写分析。第二条仅重新分析，可用于固定 YAML 的历史运行。审批按绝对路径和摘要去重。改变问题不需要重新审批或运行检索。研究报告独立保存在 `results/retrieval/RUN_ID/studies/分析ID`。多次分析互不覆盖，但每次显式启用模型均可能计费。审批路径沿用本地 CLI 的信任边界，容器路径见[沙箱](06-sandbox.md)。

## 真实模型路径

安装可选适配器可使用 `uv sync --locked --extra retrieval --extra retrieval-llm`。按[预算约束](09-llm-readiness.md)分别准备规划和分析预算 YAML，在当前进程配置服务商环境变量。两个阶段不共享额度。不要把凭据写入请求、配置或报告。先保持离线并做 dry-run，确认模型名、预算和数据集。真实联调时关闭 RETRIEVAL_OFFLINE，并去掉 dry-run。

```powershell
$request = "Compare bm25, minilm, hybrid, bm25_scoped, minilm_scoped, hybrid_scoped with k=3 and primary ndcg"
& $py -m retrieval.agent plan --dry-run --name campus --dataset results/campus-large/test --request $request --model MODEL_ID --budget results/plan-budget.yaml
```

规划器只能看到请求和计数，不能调用审批、执行或报告工具。K 越界或重复检索器的拒绝原因写入事件。模型抄错参数时可以在总预算内再提案一次。CLARIFY_K、CLARIFY_METRIC、CLARIFY_RETRIEVERS、CLARIFY_REQUEST 和 REFUSE 代表停止，操作者确认需求后重新规划。程序额外比对显式 K=、K: 和 ndcg@K 等数值。其他意图仍需人工检查。不将自由文本强行分类为已澄清。

核对提案之后，可沿用离线审批命令。需要模型分析时，在 approve 或 analyze 上同时加 --send-evidence 和 --budget。下例对同一份已核验的证据做两次分析。仅做有检索辅助的分析时移除 --paired。

```powershell
& $py -m retrieval.study analyze RUN_ID --question "比较 MiniLM 和 hybrid 的时段错误" --budget results/analysis-budget.yaml --send-evidence --paired
```

- M 是复算测量，Q 是按命中类型选择的查询样本，K 是检索来源。首位未标注与显式负例分列。完整查询 ID、正例和首位文档节选仅留在本地。输出文件可能包含敏感内容，共享前检查。
- [证据收集](../../retrieval/findings.py)复用本地 BM25+。默认只检索项目文档。可重复指定 --previous RUN_ID 引用最多三个经过复算、数据及指标版本一致的历史运行。--team TEAM 仅添加相同数据摘要、审核通过且未过期的团队证据，输出保存在团队报告目录。项目说明不是团队审定的结论。
- 显式授权发送时，服务商会收到研究问题、汇总及分组数据、去除文本和 ID 的案例特征以及检索到的来源节选。只有确认这些内容允许外发时才使用 --send-evidence，尤其是团队资料。密钥模式检测不保证完整脱敏。
- [分析模型](../../retrieval/narrative.py)没有工具权限。每组最多调用一次。配对模式先跑无检索的 model，再运行 rag，两者共享分析预算，每次调用受超时约束。用同一问题与测量，只在 rag 增加资料。NO_SOURCES 表示检索无命中。禁止伪造引用 ID，未知引用和无效格式不会进入分析正文。合法引用只代表来源存在，须由人复核假设是否有支持。模型失败时保留测量，返回非零退出码。分析草稿不改变任何实验输入或指标。

## 对照试验

同一研究问题和手工参考配置分别执行三种规划。下面的参考配置对应前文六种算法的请求，参考答案不会写入模型提示。manual 直接使用操作者的配置，direct 只做一次无工具 JSON 请求后本地校验，agent 使用受约束的 ADK 规划器。后两种需要真实预算和已启用的模型。每次 prepare 只产生待审提案或失败记录。

```powershell
$ref = "experiments/scoped-large.yaml"
& $py -m retrieval.trials prepare --reference $ref --request $request --arm manual
& $py -m retrieval.trials prepare --reference $ref --request $request --arm direct --budget results/plan-budget.yaml
& $py -m retrieval.trials prepare --reference $ref --request $request --arm agent --budget results/plan-budget.yaml
& $py -m retrieval.trials summarize MANUAL_ID DIRECT_ID AGENT_ID
```

使用每次输出的提案目录 UUID 汇总，保留失败试验。按模式、模型分组，校验需求与参考摘要一致并拒绝重复 ID。exact 要求完整配置相等，包含检索器顺序。study approve 拒绝与固定目标不一致的试验提案。审批完成后再次汇总时，verified 必须通过配置、排名与轨迹复核。未审批单列为无运行，不能等同模型失败。manual 是操作者给定的参考，不用于估计人类正确率。direct 的检查事件来自本地程序，不能计入模型工具使用率。

在通过审批的 agent 运行上使用 --paired，形成第四个条件。规划准确性和检索得分在这里保持不变。将两份报告按随机顺序交给复核者，逐条核对假设、证据与验证步骤，记录有证据支持的条数、总条数、模型调用次数、用量和耗时。未经复核不报告事实准确率。不得把报告生成结果反向用于 test 调参。

## 测试

[流程与异常](../../tests/test_study.py)包含配置变更、越界澄清、一次修订、引用检查和两组分析。[SDK 测试](../../tests/test_provider_loop.py)使用内存 HTTP 传输，未安装可选依赖时跳过。在本地用 `python -m retrieval.regression` 运行完整回归。

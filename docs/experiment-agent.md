# 检索实验 Agent

[技术总览](technical-overview.md) · [权限与故障分类](modules/05-agent.md) · [运行和恢复](modules/04-runs.md)

离线开发时设置 `$env:RETRIEVAL_OFFLINE = "1"`，使用下方 draft 或 review。该开关会拒绝命令行 plan 和下载缺失权重。随时可用 `python -m retrieval.regression` 核对工具行为。

目标是把研究人员的要求转换为可审核的 ExperimentSpec。模型没有启动检索、改写标签、调用 Shell 或选择文件路径的工具。研究人员在命令行指定数据集目录与名称，核对生成的 YAML 后单独执行。

## 复用决策

| 已有实现 | 实际接口与处理 |
|---|---|
| retrieval/experiment.py 和 retrieval/data.py | 使用 ExperimentSpec、数据校验与 Run 状态记录。数据版本与摘要从本地数据计算，执行前再次核验。 |
| retrieval/__main__.py | approve 直接使用 submit。校验的文本与送入解析器的文本是同一份，保留原有 --config、--status 和 --compare。 |
| evalbench/scorers/trajectorymatcher.py | 回归测试使用 enforce_order=True 和 filter_native_tools=False，比较真实工具轨迹，避免本地工具被默认过滤。 |
| evalbench/evaluator/agentorchestrator.py | 它向 AgentEvaluator 分发被测场景。实验控制放在 retrieval 外层入口，避免引入模拟用户和数据库配置。 |
| evalbench/generators/models/agent_runtime.py 和 gemini.py | 这两条模型路径包含 SQL 解析或清洗。现有 judge 工具表只注册 fetch_url，未开放给本 Agent。 |
| evalbench/util/rate_limit.py | 处理 ResourceExhaustedError，不能推断数据或配置错误可重试。第一版限制模型轮数，执行失败保留原始状态。 |

## 开源方案选择

项目已依赖 [Google ADK](https://github.com/google/adk-python)。使用 [函数工具](https://adk.dev/tools-custom/function-tools/) 和 InMemoryRunner 处理模型循环。ADK 也提供[工具确认](https://adk.dev/tools-custom/confirmation/)，当前执行入口独立于模型会话，用户可以先审阅文件再启动运行。

[LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) 适合需要持久检查点和跨进程恢复的工作流。[Pydantic AI deferred tools](https://ai.pydantic.dev/deferred-tools/) 支持将审批交给外部调用方。现阶段沿用已有运行清单，不新增框架依赖。

## 可复现实验

在仓库根目录按 [离线运行指南](offline-retrieval.md) 准备环境、模型缓存和 campus-v2 数据。下面两条路径都只生成草案与轨迹。

**本地配置预检** 可以离线运行，不调用 LLM。

```powershell
.venv/Scripts/python.exe -m retrieval.agent review experiments/campus.yaml
```

**自然语言提案** 需要已配置凭据的 ADK 模型。按[接入检查](modules/09-llm-readiness.md)准备独立的本地预算文件，将 MODEL_ID 替换为预算中锁定的真实模型名。以下命令保留 --dry-run，仅做本地检查。移除该选项且关闭离线开关后可能产生费用。模型会收到指令、研究需求、工具描述和工具响应。数据概况只返回文档数与查询数。

```powershell
.venv/Scripts/python.exe -m retrieval.agent plan --dry-run --budget results/planner.yaml --dataset results/campus-v2/test --name campus-test --model MODEL_ID --request "比较 bm25 和 minilm，K 取 3，主指标为 ndcg"
```

先 inspect_dataset，再 propose_experiment。最多 4 次模型调用。模型只提议检索器、K 和主指标。若模型请求澄清，补全后重新调用。程序校验字段合法性，模型是否忠实理解研究意图仍需人工判断。失败的模型请求只保存轨迹与错误类型。

**本地批准** 核对 results/agent 下打印的 experiment.yaml 及 trace.json，尤其是模型、K、主指标和切分。用实际路径及审阅时的配置摘要替换下面两个占位符。配置摘要不同于 YAML 中的数据摘要。

```powershell
.venv/Scripts/python.exe -m retrieval.agent approve REVIEWED_YAML --sha256 REVIEWED_SHA256
.venv/Scripts/python.exe -m retrieval --status RUN_ID
```

批准时检查解码为 UTF-8 且换行归一后的配置文本摘要。结果清单的 source.approved_sha256 可关联提案。修改后需重新预检。同一路径与摘要重复批准会返回原有成功结果。失败时使用续跑，确需独立重复实验则重新生成草案。该流程适用于本地可信操作者，没有身份鉴别或多人审批。原命令行仍支持研究人员直接执行实验。

## 验证范围

```powershell
.venv/Scripts/python.exe -m pytest tests evalbench/test/trajectory_matcher_test.py -q
```

测试用脚本化 BaseLlm 提供离线响应，实际运行 ADK 事件循环、工具、轨迹评分和 BM25。该测试不衡量在线模型的理解准确率。

## 完全离线的操作流程

以下命令假定已安装依赖并生成 campus-v2。使用 BM25 时不需要任何模型权重。命令从仓库根目录运行。草案与预检都复用 Planner 和 ExperimentSpec。

```powershell
.venv/Scripts/python.exe -m retrieval.synthetic --check
.venv/Scripts/python.exe -m retrieval.synthetic --review results/campus-v2/review.csv
.venv/Scripts/python.exe -m retrieval.agent draft --name campus-bm25 --dataset results/campus-v2/test --retrievers bm25 --k 3 --primary ndcg
```

人工核对草案后可按上文批准。审核表只读，空白属于待审，一致率仅统计有效的 0 和 1。重复、漏行和文本变动会拒绝统计。分歧不会自动修改原始相关性标签。

研究人员也可直接执行已有配置。换成 experiments/campus.yaml 会同时运行本地 MiniLM，需提前备好模型缓存。

```powershell
.venv/Scripts/python.exe -m retrieval --config experiments/campus-bm25.yaml --key campus-baseline-01 --timeout 120
.venv/Scripts/python.exe -m retrieval --history
.venv/Scripts/python.exe -m retrieval.report RUN_ID --verify
```

- 同一提交键只用于同一份 YAML，已完成时返回原结果。更改配置需换键。省略键时每次独立运行。旧版没有状态的记录标为 LEGACY。
- 在另一终端用 `python -m retrieval --cancel RUN_ID` 请求停止。时间预算和取消均在查询、评分或文件输出边界检查，无法打断正在运行的一次模型调用。
- 仅单条检索的 TimeoutError 与 ConnectionError 自动重试，最多再试两次。配置、标注、评分错误不自动修改。失败时运行 `python -m retrieval.report RUN_ID` 查看诊断。
- 用 `python -m retrieval --resume RUN_ID --timeout 120` 从通过校验的中断运行续跑。每次创建新 ID，复用 SQLite 中已提交的查询排名，重新聚合全部指标。保留原目录，包含 predictions.db 及可能的 WAL 文件。禁止续跑仍持有运行锁的任务，数据、检索代码和环境必须兼容。未完成校验的任务须重新提交。
- 报告在 results/retrieval/RUN_ID/report.md。--verify 需要原数据，从保存的排序和原始标签重算各项指标并核对 CSV。它无法证明当时模型输出的原始分值真实无误。
- 同时评测两种模型时报告列出主指标差值和代表性查询。校园数据使用服务类别作为配对重采样单位，保留同一服务的问法和校区关联。区间用于敏感性分析，不代表真实世界的泛化能力。

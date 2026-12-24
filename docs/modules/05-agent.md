# 05　Agent 权限、轨迹和故障处理

[返回总览](../technical-overview.md) · [Planner](../../retrieval/agent.py) · [命令和复用决策](../experiment-agent.md) · [离线场景测试](../../tests/test_agent.py)

## 谁可以做什么

[Agent Profile](../contracts/AgentProfile.json) 是策略 2.2.0 的可审查快照。[工具注册表](../../retrieval/contracts.py) 定义模型可见函数的参数和结果契约。运行清单记录 policy_version 和 profile_sha256。新版支持校园检索变体、受限修订和澄清状态，使用方法见[提案到分析](11-study.md)。

| 操作 | 调用方和输入 | 输出、状态与拒绝条件 |
|---|---|---|
| inspect_dataset | 规划器，无参数 | 只读 documents、queries。数据无效即停，不创建 run |
| propose_experiment | 规划器，retrievers、k、primary | 检查后至多一份有效提案。字段越权或并行调用停止，合法字段超出范围可在预算内修正 |
| review_spec | 本地程序读取固定配置 | 预检失败无配置。不会启动检索 |
| approve、sandbox | 操作者确认文件与摘要 | 核对后才进入对应执行路径。模型无入口 |
| decide | 团队管理员或审核人，卡片 ID、决定和说明 | 不得自审，记录状态和审核轨迹，不修改实验分数 |

| 入口 | 可读取和输出的内容 | 停止条件 |
|---|---|---|
| draft | 按操作者指定的目录、名称、模型、K 和主指标生成配置 | 本地数据或字段校验失败即停止 |
| review | 读已有 YAML，检查版本与数据，输出重新序列化的草案 | 审批以新输出文件和摘要为准 |
| plan | 按[预算与接入规则](09-llm-readiness.md)运行，最多 4 轮。--dry-run 只做本地预检 | 离线模式拦截真实模型。工具越权、缺少用量、超限、无有效提案均停止 |
| approve | 由本地操作者显式提供路径和已核对的配置摘要 | 摘要或输入不符拒绝执行，同路径同摘要使用相同提交键 |

Agent 只注册两个工具。inspect_dataset 先验证固定目录，返回文档数和查询数。propose_experiment 只能提交检索器列表、K 和主指标，每次请求最多接受一份有效提案。模型没有更改路径、执行代码、访问 Shell、修改标签、批准或启动实验的工具。合法参数仍可能偏离研究意图，需人工逐项核对。

## 轨迹和状态

结果写到 results/agent 下的独立目录。trace.json 保存策略版本、入口或模型、事件时间、接受标记及结局。自然语言请求和指令只记摘要。有效草案为 PROPOSED，另有 experiment.yaml。预检或规划失败为 NO_PROPOSAL，保留异常类型。命令行参数解析失败发生在规划器之前。批准结果通过配置摘要关联独立运行清单。

规划会话使用内存，历史运行记录和项目证据可从本机显式检索。不会把历史查询、实验文本或证据自动发送给模型。此处的批准是本机流程控制，操作系统账号持有者仍能直接运行可信配置。

approve 在 results/agent/approvals 中按尝试记录 REQUESTED 和最终状态，包含操作者账号摘要、配置摘要、预期运行 ID 和时间。重复批准复用同一成功结果并单独留痕。NOT_COMPLETED 表示本次尝试未完成，不能据此推断同一 ID 的历史任务失败。Docker 的操作者摘要在 execution.json。账号来自本地登录环境，可被伪造或缺失，不承担授权功能。

## 自动动作和人工处理

| 信号 | 行为 | 再次提交的条件 |
|---|---|---|
| APPROVAL、SPEC、DATASET | 中止，保留原始输入 | 核对配置与标签，必要时发布新数据版本并重新审阅 |
| MODEL_CACHE、LOCAL_IO | 中止，检查本地权重、路径或权限 | 修复资源并重新校验 |
| 单条检索 TimeoutError、ConnectionError | 指数退避，最多共 3 次。耗尽归入 TRANSIENT_EXHAUSTED | 排障后从有效检查点续跑 |
| TIME_BUDGET、主动取消 | 保存已提交的查询 | 确认预算与运行锁后续跑 |
| CHECKPOINT、RETRIEVER、SCORING | 不自动修复程序或成绩 | 检查校验值、分数及输出，修复后重测 |
| UNKNOWN | 保留异常及阶段，交人工调查 | 有可验证的根因后再决定 |

规则依赖异常类型、阶段和部分消息文本，分类可能不完整。以 manifest.error、retries 和原始日志为准。执行 `python -m retrieval.report RUN_ID` 查看诊断。容器超时另看 [执行记录](06-sandbox.md)。

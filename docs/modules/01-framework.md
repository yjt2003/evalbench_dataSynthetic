# 01　EvalBench 基线与复用边界

[返回总览](../technical-overview.md) · [上游差异](../../FORK_NOTES.md) · [原生运行命令](../offline-retrieval.md)

## 追踪一次原生运行

上游基线为 `2b61741`。精简记录见 `fe3a26e`。先从 [BAT 配置](../../datasets/bat/offline.yaml) 进入 [evalbench.py](../../evalbench/evalbench.py)。[会话](../../evalbench/util/session.py) 准备运行环境，[Dataset](../../evalbench/dataset/dataset.py) 组织输入，[OneShotOrchestrator](../../evalbench/evaluator/oneshotorchestrator.py) 分派 SQLite 任务，生成和评分后由 [Analyzer](../../evalbench/reporting/analyzer.py) 汇总，[CSV Reporter](../../evalbench/reporting/csv.py) 写表。

本机原生检查跑了 16 条。Noop 返回空 SQL，命中 0/16 符合预期。核对 configs.csv、evals.csv、scores.csv 和 summary.csv，同时检查 Prompt、SQLGen、SQLExec Gen 和 Golden 错误数均为零。这只能证明流水线能执行。

## 概念如何对应

| 原生对象 | 职责 | 检索模块如何处理 |
|---|---|---|
| Dataset / EvalInputRequest | 组织样本、期望结果和输入参数 | 文档、查询、相关性表通过 ID 关联 |
| Scenario | 描述一次交互的目标、工具、轮次与期望行为 | 由脚本化 ADK 测试给定工具调用和停止条件 |
| Run Config | 选择数据源、生成器、评分器和报告方式 | YAML 只公开检索所需字段，避免带入数据库和云服务参数 |
| Generator / Evaluator | 产生响应并记录评测处理过程 | 检索器返回分数，执行器统一排序，规划器只产生候选配置 |
| Trajectory / Scorer | 记录行为并判断任务完成情况 | 上游轨迹匹配器评工具顺序，独立排名函数评分文档 |
| Repository / Reporting | 访问任务数据与写出结果 | 本地 YAML、SQLite、CSV、JSON 即可复算 |

## 保留与隔离

[AgentOrchestrator](../../evalbench/evaluator/agentorchestrator.py) 负责被测 Agent 场景。实验规划单独使用已有 ADK，复用 [TrajectoryMatcher](../../evalbench/scorers/trajectorymatcher.py)。评测排序无需 SQL 生成、数据库执行或模拟用户。[原生仓储](../../evalbench/repository/) 和云配置没有进入检索入口。上游文档中涉及已移除的服务时，以差异清单为准。

升级后先复跑 BAT，再跑轨迹和空结果回归。对生成器及服务的更改单独评审，避免将云凭据要求引入本地检索。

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

### 字段和依赖的去向

| [BAT 配置](../../datasets/bat/offline.yaml) 与 [EvalInputRequest](../../evalbench/dataset/evalinput.py) | 处理 | 本项目约束 |
|---|---|---|
| dataset_config、id、nl_prompt | 适配 | dataset 指向切分，queries.jsonl 使用 _id 和 text。查询与文档分开编号 |
| golden_sql、eval_query | 替换 | 用 qrels.tsv 表示查询和多个文档的相关性，不能按一次轨迹是否匹配给检索器打分 |
| model_config、generated_sql | 替换 | retrievers 选择适配器，输出文档 ID、分数和名次 |
| scorers、reporting.csv.output_directory | 适配 | primary 与 k 决定报告主指标，固定输出到按运行 ID 分隔的目录 |
| job_id、trace_id | 适配 | run_id 对应一次尝试，resumed_from 指向父实验，agent.json 连接规划轨迹 |
| SQL 初始化和清理、database_configs、dialects | 不使用 | 检索的只读文件和查询检查点由本地执行器管理 |
| ADK 会话、TrajectoryMatcher | 直接复用 | 负责工具循环和轨迹顺序测试。模型输出不参与最终相关性评分 |
| 数据摘要、版本、审批摘要、资源配额 | 新增 | 由清单、审批入口和固定容器分别检查 |

### 两类 Agent 的职责

```mermaid
flowchart LR
    A[行为回归场景] --> B[被测 Agent 或脚本化模型]
    B --> C[轨迹评分器]
    D[研究人员] --> E[实验编排 Agent]
    E --> F[只读检查与提案]
    F --> G{研究人员核对}
    G -->|退回| D
    G -->|批准| H[本地执行器或固定容器]
    D -->|取消或续跑| H
    H --> I[确定性排名评分]
```

做规划器回归时，编排 Agent 自身就是被测对象。研究人员持有审批与终止权。正常检索试验的被测对象为检索器，Agent 只能提供候选配置。

### 同步、异步与落盘

```mermaid
sequenceDiagram
    participant R as 研究人员
    participant P as Planner
    participant M as ADK 模型
    participant W as 执行器
    participant S as 本地存储
    R->>P: 目录与需求
    P->>S: 同步检查输入
    opt 显式启用在线规划
        P->>M: 异步请求最小上下文
        M-->>P: 函数调用或澄清
    end
    P->>S: 轨迹及有效草案
    R->>W: 核对配置与摘要
    W->>S: 原子更新运行状态
    loop 每个检索器和查询
        W->>S: 写入 SQLite 排名检查点
    end
    W->>S: 写 CSV 和摘要或记录失败
    S-->>R: 按运行 ID 核验报告
```

[AgentOrchestrator](../../evalbench/evaluator/agentorchestrator.py) 负责被测 Agent 场景。实验规划单独使用已有 ADK，复用 [TrajectoryMatcher](../../evalbench/scorers/trajectorymatcher.py)。评测排序无需 SQL 生成、数据库执行或模拟用户。[原生仓储](../../evalbench/repository/) 和云配置没有进入检索入口。上游文档中涉及已移除的服务时，以差异清单为准。

升级后先复跑 BAT，再跑轨迹和空结果回归。对生成器及服务的更改单独评审，避免将云凭据要求引入本地检索。

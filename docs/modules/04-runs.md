# 04　配置、状态和恢复

[返回总览](../technical-overview.md) · [配置与状态机](../../retrieval/experiment.py) · [执行入口](../../retrieval/__main__.py) · [恢复逻辑](../../retrieval/recovery.py)

## 提交契约

机器可读契约由 [contracts.py](../../retrieval/contracts.py) 导出。修改后用 `python -m retrieval.contracts` 重新生成并跑 [契约回归](../../tests/test_contracts.py)。

| 契约 | 生效点 |
|---|---|
| [ExperimentSpec](../contracts/ExperimentSpec.json) | 对应固定 YAML 输入。唯一性、K 与文档总数和数据摘要仍由执行器核验 |
| [DatasetManifest](../contracts/DatasetManifest.json) | 描述基础字段，生成器、分组语义和标签另由导入器验证 |
| [RunManifest](../contracts/RunManifest.json) | 新运行的清单字段，终态有完成时间，成功有逐表摘要和主指标 |
| [StateMachine](../contracts/StateMachine.json) | NEXT 定义合法正常转移，非终态可失败或取消。NEEDS_HUMAN 属于规划或处置建议，保留原运行终态 |

检索后端为本地适配器。随机种子属于数据清单，预算与超时分别由模型策略和执行器传入，容器并发由锁约束。这些字段没有重复开放给模型更改。

参考 [BM25 样例](../../experiments/campus-bm25.yaml)。YAML 使用安全解析，拒绝重复键、未知字段和隐式类型转换。name 长度 1 至 100，dataset 指向切分目录，version、sha256 必须匹配实际数据。retrievers 允许 bm25、minilm、hybrid 且不可重复。整数 K 必须在 1 到文档数之间。primary 支持 precision、recall、mrr、ndcg，默认 ndcg。

| 摘要 | 校验对象 | 使用位置 |
|---|---|---|
| spec.sha256 | 规范化数据与标注 | 固定输入 |
| source.sha256 / approved_sha256 | UTF-8 读取并统一换行后的 YAML 文本 | 配置快照与显式批准，修改注释也会改变摘要 |
| spec_sha256 | 解析后的结构化配置 | 清单复核、续跑 |
| artifact_sha256 | 各 CSV 的原始字节 | 识别内容变动，另从排名复算分数 |

## 运行和中断

```text
CREATED → VALIDATING → READY → RUNNING → SCORING → COMPLETED
任一非终态 → FAILED 或 CANCELLED
```

每次状态转移先写临时文件再替换 manifest.json。终态不可继续转移。目录位于 results/retrieval 下。按模型和查询向 SQLite 逐条提交排名，保留 predictions.db 及 WAL 文件。进程异常退出后，最后记录的状态可能仍为运行中。

```powershell
.venv/Scripts/python.exe -m retrieval --config experiments/campus-bm25.yaml --key demo-01 --timeout 120
.venv/Scripts/python.exe -m retrieval --history
.venv/Scripts/python.exe -m retrieval --status RUN_ID
.venv/Scripts/python.exe -m retrieval --cancel RUN_ID
.venv/Scripts/python.exe -m retrieval --resume RUN_ID --timeout 120
.venv/Scripts/python.exe -m retrieval --compare BASE_ID NEW_ID
```

命令按场景选用。相同提交键只复用输入匹配且核验通过的已完成结果。需要独立重复时省略键。取消仅接受 READY、RUNNING、SCORING。预算和取消在工作边界检查，无法即时中止正在执行的单次推理。

## 续跑条件和停止条件

1. 先看状态和错误阶段。配置校验尚未完成就失败时，修正输入重新提交。运行锁仍被持有时禁止续跑。
2. 续跑核对父记录、数据摘要、配置、检索代码、模型版本、Python 与相关依赖。读取检查点时验证校验值、排名长度、ID 和分数。
3. 创建新 ID，保留 resumed_from，复用有效排名并重算全部指标。检查点损坏或环境改变时，保留原目录，重新完整执行。
4. 跨运行比较先核验双方，要求相同数据摘要、K 和至少一个同名检索器。双方均有评分版本时须一致。输出为新结果减基线。缺少旧版本信息时应重新运行再做正式比较。

验证见 [状态机](../../tests/test_experiment.py) 和 [恢复、预算及重试](../../tests/test_recovery.py)。

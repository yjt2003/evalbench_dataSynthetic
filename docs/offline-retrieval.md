# 本地离线实验

在仓库根目录打开 PowerShell。实测环境为 Windows、Python 3.12.7、CPU。首次安装依赖和下载模型需要网络，无需模型 API Key。

```powershell
uv sync --locked --extra retrieval
.venv/Scripts/python.exe -m retrieval.model
```

模型下载命令会校验固定版本的 [MiniLM ONNX 权重及分词器](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9)，缓存在 results/minilm。清理缓存后需要重新运行下载命令。以下两条评测命令可以独立运行。

## 验证原生 EvalBench

```powershell
.venv/Scripts/python.exe -u evalbench/evalbench.py --experiment_config=datasets/bat/offline.yaml
```

evalbench.py 读取 YAML、配置会话并加载 BAT 数据。get_orchestrator 默认选择 OneShotOrchestrator，按数据库和方言分组，初始化 SQLite 后在线程池中处理任务。Noop 返回空 SQL，评分器计算逐条结果，process 汇总后由 CsvReporter 写入 results/<job_id>/。

- configs.csv 保存运行配置，evals.csv 保存 16 条评测，scores.csv 保存逐项评分，summary.csv 保存汇总。
- 预期命中 0/16。对于 exact_match，metric_score=100 是判定命中的目标分，实际命中数见 correct_results_count。检查日志中的 Prompt、SQLGen、SQLExec Gen 和 Golden Errors 是否均为 0。
- 仅使用随仓库提供的 BAT 测试配置和本地测试数据库。首次加载云 SDK 和启动子进程可能较慢。

## 比较检索器

```powershell
.venv/Scripts/python.exe -m retrieval --dataset datasets/synthetic_retrieval/v1 --k 3
.venv/Scripts/python.exe -m pytest tests -q
```

检索入口独立于 SQL 编排器。样例包含人工编写的 12 篇英文文档、8 条查询和 10 个正例，仅用于流程验证。替换数据时一并更新 manifest.json 中的版本、来源和数量。加载器检查重复 ID、重复文本、空值、孤立引用和标签范围。当前只有 test 切分，尚未检查跨切分泄漏。

BM25Okapi 使用小写单词和默认参数。MiniLM 截断至 256 tokens，对非填充位置做平均池化并归一化，用余弦相似度排序。同分时按文档 ID 字典序排序。两个模型均返回 K 篇文档，包括可能的零分结果。

每次在 results/retrieval/<run_id>/ 下保存四份文件。

| 文件 | 内容 |
|---|---|
| manifest.json | 数据摘要、代码提交、环境、模型版本、K 和起止时间 |
| rankings.csv | 每条查询的文档 ID、名次、原始分数和标注 |
| per_query.csv | 逐查询指标 |
| summary.csv | 对全部查询等权取平均 |

标签范围为 0 到 3，未标注文档按 0 处理，每条查询至少有一个正例。Precision 分母为 K，Recall 分母为正例总数，MRR 取前 K 中第一个正例排名的倒数，无命中时为 0。nDCG 使用指数增益 2^grade − 1 和 log2(rank + 1) 折扣。

在 v1、K=3 时，预期 BM25 的 Recall 为 0.75，MiniLM 为 1.00。Q4 的 fix my bike 与 D6 的 Bicycle repairs 可以用来检查词汇差异。样例很小，不能据此推断模型在其他数据上的优劣。

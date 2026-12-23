# 本地离线实验

[技术总览](technical-overview.md) · [数据契约](modules/02-data.md) · [检索和评分](modules/03-ranking.md)

在仓库根目录打开 PowerShell。实测环境为 Windows、Python 3.12.7、CPU。首次安装依赖和下载模型需要网络，无需模型 API Key。

```powershell
uv sync --locked --extra retrieval
$env:RETRIEVAL_OFFLINE = "1"
.venv/Scripts/python.exe -m retrieval.acceptance
```

上面的 BM25 验收不需要模型缓存。若要使用 MiniLM，需在允许下载且未开启离线开关的环境中单独运行 `python -m retrieval.model`。命令校验固定版本的 [MiniLM ONNX 权重及分词器](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9)，缓存在 results/minilm。开启离线开关后缺少缓存会停止。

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

每次在 `results/retrieval/<run_id>/` 下保存以下核心文件。另有 SQLite 检查点和运行锁，使用 YAML 时保存 experiment.yaml，校园数据另有 by_group.csv。

| 文件 | 内容 |
|---|---|
| manifest.json | 数据摘要、代码提交、环境、模型版本、K 和起止时间 |
| rankings.csv | 每条查询的文档 ID、名次、原始分数和标注 |
| per_query.csv | 逐查询指标 |
| summary.csv | 对全部查询等权取平均 |

标签范围为 0 到 3，未标注文档按 0 处理，每条查询至少有一个正例。Precision 分母为 K，Recall 分母为正例总数，MRR 取前 K 中第一个正例排名的倒数，无命中时为 0。nDCG 使用指数增益 2^grade − 1 和 log2(rank + 1) 折扣。

在 v1、K=3 时，预期 BM25 的 Recall 为 0.75，MiniLM 为 1.00。Q4 的 fix my bike 与 D6 的 Bicycle repairs 可以用来检查词汇差异。样例很小，不能据此推断模型在其他数据上的优劣。

## 生成并审核校园数据 v2.0.0

在仓库根目录运行，已有 results/campus-v2 时跳过第一行。生成器拒绝覆盖目录，以保留已有的人工审核记录。需要另一批数据时指定新的 --output 目录。

```powershell
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-v2 --seed 42
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-v2 --check
.venv/Scripts/python.exe -m retrieval --dataset results/campus-v2/dev --k 3
.venv/Scripts/python.exe -m retrieval --dataset results/campus-v2/test --k 3
```

生成与校验只使用 Python 标准库。评测沿用前文的离线模型。dev 有 2 个校区，test 有另外 4 个校区。两个集合使用各自的候选库，共享 12 类服务和英文问法模板。校验会检查规范化文本和 ID 的跨集重复，不保证语义独立。种子影响柜台号和审核抽样，换种子不会产生新的服务意图。

每个校区的各项服务分上午、下午两个柜台。easy 直接复用服务名称，medium 改写服务名称，hard 描述需求并改写时段，三组各自指向同一个目标柜台。multi 不限时段，有两个正例。明示困难负样本与查询服务相同，仅校区或时段一项不符，记录为 0。其余非正例不写入 qrels，评分时仍按 0 处理。

- quality.json 记录数据摘要、样本量、标签统计和分组。--check 重新计算并打印当前报告，不写入文件。
- review.csv 每个集合每组抽一条查询，列出其全部显式标注对。先在 human_grade 填入人工判断的 0 或 1，歧义记在 notes，再以 qid、did 对照对应集合的 qrels.tsv。人工审核不会直接修改评分标签。
- by_group.csv 按模型和问法汇总。hard_negative_at_1 是首位为显式困难负样本的查询比例。rankings.csv 的 judged 区分显式标注和未标注。
- 加载时重建预期记录并比较全部显式标签，可发现内容损坏或误改。模板和规则本身仍需独立审核。修改生成规则应保留旧版本以便复现。

### 测试集结果（seed 42，K=3）

| 问法 | 查询数 | BM25 Recall@3 | MiniLM Recall@3 |
|---|---:|---:|---:|
| easy | 96 | 100.00% | 100.00% |
| medium | 96 | 29.17% | 95.83% |
| hard | 96 | 37.50% | 79.17% |
| multi | 48 | 100.00% | 100.00% |
| 全部 | 336 | 61.90% | 92.86% |

分组名称是设计假设。BM25 在 medium 的召回低于 hard。上午和下午各占一半文档，本次 BM25Okapi 的 morning 和 afternoon 逆文档频率均为 0，因此仅靠这两个词不能区分时段。easy 组中 BM25 有一半查询首位是困难负样本，尽管前三位召回为 100%。同一意图的问法相关，不能将所有查询视为独立样本。当前结果只适用于这套模板和候选库。

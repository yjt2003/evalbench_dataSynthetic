# 03　检索器、评分和比较

[返回总览](../technical-overview.md) · [适配器](../../retrieval/retrievers.py) · [评分实现](../../retrieval/metrics.py) · [配对统计](../../retrieval/analysis.py)

## 输入和排序

执行器按文档 ID 字典序构建文本列表。适配器只接触文本，按相同顺序为每个候选返回一个有限分值。长度错误、NaN 或无穷会终止运行。统一按分数降序取 K 条，最终同分保留 ID 升序。零分也可能进入前 K。

| 名称 | 算法和依赖 | 限制 |
|---|---|---|
| bm25 | rank-bm25 的 BM25Okapi 默认参数，casefold 后匹配单词 | 英文样例未做词干还原，中文连续文本没有专门切词 |
| minilm | [固定模型与校验值](../../retrieval/model.py)，ONNX Runtime CPU，单序列截断至 256 tokens，均值池化后单位化，点积求余弦 | 需本地权重与分词器，长文尾部会截断 |
| hybrid | 两路全库排名分别算 1 / (60 + rank) 后求和，并列分数使用平均名次 | 独立建两路索引，不能把分值解释成概率 |
| bm25_scoped | BM25Plus，delta 为 0，优先满足校区、时段约束 | 仅适用于校园模板数据 |
| minilm_scoped | 相同的 MiniLM 编码器和文本约束 | 没有重新训练编码器 |
| hybrid_scoped | 两路分别做逐查询全库 min-max 归一化，词面权重 0.1，向量权重 0.9 | 同时改变了融合方式与排序约束，不能把全部增益归因于融合 |

## 校园检索对照实验

[排序实现](../../retrieval/retrievers.py) 只接收查询和文档正文，从文档中提取 campus 前的单词作为校区词表。查询唯一命中校区时使用该约束。morning 和 before noon 对应上午，afternoon 和 after noon 对应下午。没有时间或同时命中两个时段时不加时间约束。符合约束的文档在归一化分数上加 2，空候选时回退全库，常数分数归零。排序不读取生成器字段、相关性标签、查询 ID 或文档 ID。执行器照旧以文档 ID 打破并列。

[开发集搜索](../../retrieval/tune.py) 拒绝 test 输入。v2.1 dev 有 96 篇文档和 336 条查询。按主指标 nDCG@3，向量权重 0、0.25、0.5、0.75、0.9、1 的得分依次为 0.6491、0.9735、0.9735、0.9735、0.9757、0.9768。两个端点是单路检索。混合方案只在其余四种权重中选择，固定 0.9 后在两套 test 上同时运行三个基线和三个新方法。重新搜索只打印建议，不修改配置。

| 方法 | v2.0 test 原始 → 优化 | v2.1 test 原始 → 优化 | v2.1 配对差 95% 区间 | v2.1 前三名无正例的查询 |
|---|---|---|---|---|
| BM25 | 0.5237 → 0.6491 | 0.5237 → 0.6491 | [+0.0835, +0.1780] | 512 → 416 |
| MiniLM | 0.8125 → 0.9726 | 0.8016 → 0.9748 | [+0.1605, +0.1853] | 110 → 10 |
| Hybrid | 0.8090 → 0.9704 | 0.8193 → 0.9732 | [+0.1260, +0.1930] | 79 → 8 |

本轮 v2.1 运行 ID 为 `f6db5e30-b634-4982-b4a5-dd6b1976e02a`，v2.0 为 `6d84d97d-7a49-4eba-b9c0-5256aeef1944`。v2.1 上优化版 MiniLM 的 nDCG@3 最高，优化版 Hybrid 的 Recall@3 最高（0.9940）。两个版本共享模板，设计时已知基线失败类型，不能视作盲测。时段和校区约束与合成标签的构造规则高度一致，不能外推为通用检索提升。Cranfield 继续使用原有方法。

在完成[数据准备](02-data.md)及本地模型校验后执行下列命令。最后一行使用本次两个命令返回的运行 ID。

```powershell
$env:RETRIEVAL_OFFLINE = "1"
python -m retrieval.tune results/campus-large/dev
python -m retrieval --config experiments/scoped-large.yaml --timeout 1200
python -m retrieval --config experiments/scoped-v2.yaml --timeout 600
python -m retrieval.dashboard LARGE_RUN_ID V2_RUN_ID --output results/scoped-comparison.html
```

## 论文表 7 与表 8 的消融复查

完成[数据准备](02-data.md)并校验 MiniLM 后，在仓库根目录运行以下命令。

```powershell
$env:RETRIEVAL_OFFLINE = "1"
python -m retrieval.ranking_audit
python -m retrieval.ranking_audit --datasets scoped-large --single-thread --out results/single-thread
```

第一条实验命令按配置核对数据摘要，固定 K 为 3。两个校园集各评估 14 种组合，Cranfield 只运行 7 种无校园约束的组合。第二条只把 ONNX 的算子内、算子间线程数设为 1，复查 v2.1 的排序。输出目录中的 rankings.csv 保存每条查询的前三名，summary.csv 保存总体和分组指标。

对照[归档汇总](../reports/ranking-audit.csv)时，Okapi 和 Plus 分别代表 BM25Okapi 与 BM25Plus（δ = 0）。RRF 取等权倒数排名融合，Mix 使用词面 0.1、MiniLM 0.9 的归一化分数。+C 表示添加匹配奖励。只有校园数据定义了显式困难负例，外部集 HNR@1 留空。每次只改变一个因素，按同一批运行计算差值。

## 评分口径

每条查询独立计算，再按查询等权平均。分组表按问法重新取平均。前三项以 grade 大于 0 为命中。未标注按零分计，校园排名表用 judged 标示是否显式判定。

| 指标 | 计算与解释 |
|---|---|
| Precision@K | 前 K 中正例数除以 K |
| Recall@K | 前 K 中正例数除以全部已标正例数 |
| MRR@K | 第一个正例名次的倒数，未命中为 0，再跨查询平均 |
| nDCG@K | 增益为 2 的 grade 次方减 1，按 log₂(rank + 1) 折扣，除以理想前 K 的 DCG |
| hard_negative_at_1 | 首位为显式困难负例的查询比例，越低越好，未判定不计入分子 |

主指标在 YAML 里声明。报告以检索器出现顺序两两配对，后者减前者。校园数据按服务整体抽样 2000 次，种子 42，报告 95% 百分位区间。同一服务的校区和问法有关联。只有 12 个服务类别，不足以推断真实用户分布。

## 耗时与回归

manifest.timings 分开记录索引构建、实际新算查询数、逐查询毫秒 P50 和 P95。计时含检索、重试和排序，排除缓存读取、检查点写入及评分。全部复用时相应耗时为 null。比较耗时须保持硬件、线程、模型缓存和负载可比。

验证见 [评分与并列](../../tests/test_retrieval.py)、[融合与扩展集](../../tests/test_research.py) 和 [配对报告](../../tests/test_offline.py)。

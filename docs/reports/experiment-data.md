# 实验数据与离线复核

在仓库根目录使用 Python 3.11 或 3.12。安装好依赖后，复核过程只读取仓库文件，不调用模型，也不需要下载权重。测试将复现实验的临时路径建在 pytest 临时目录中，现有的 `results/` 保持不变。

```bash
python -m pip install ".[retrieval]" pytest
python -m pytest -q tests/test_experiment_snapshots.py
```

## 检索实验

- [Campus v2.0](../../datasets/campus-v2) 和 [Campus v2.1](../../datasets/campus-large) 分别包含 dev 和 test 的文档、查询、相关性标注与生成参数。对应的[生成器](../../retrieval/synthetic.py)使用种子 42。
- [两次检索运行及消融排名](retrieval-data/)保留 10,080 组检索结果和 25,095 组消融结果，每组为一个查询在一个方法下的前三名。复核代码用原始标注重算逐查询得分、分组指标与[消融汇总](ranking-audit.csv)，并核对两次运行的文件摘要。
- [Cranfield 二值标注](retrieval-data/cranfield-qrels.tsv)由[转换脚本](../../retrieval/cranfield.py)从[Glasgow Cranfield](https://ir.dcs.gla.ac.uk/resources/test_collections/cran/cran.tar.gz)生成。等级 1–4 记为相关，−1 记为不相关，去除两篇空文档。复核已有排名只用标注。重新检索需要按脚本指定的来源取得语料。

## 规划实验

| 记录 | 范围 |
| --- | --- |
| [初始试验](planner-trials.csv) | 30 次规划 |
| [Nano 后续实验](nano33-trials.csv)与[配对检索](nano33-paired-runs.csv) | 33 次规划及已执行的配对结果 |
| [五模型输入与判定规则](planner-cases.csv) | 策略 2.2.0，11 个场景，每个场景 3 次 |
| [五模型逐次记录](planner-five-models.csv)与[统计汇总](planner-summary.csv) | 5 × 33 = 165 次，D1 请求 K=96 |
| [超限请求](planner-oversized-k.csv) | 另列 15 次 D1 请求，K=10000，未计入上表 165 次 |

五模型实验按模型和试次编号配对。复核程序对照场景预期、最终提案及状态，重算各模型的分组通过数、错误数、调用量、报告的 token 总数和平均耗时。`overall` 的分母包含错误，`valid_only` 排除错误。工具接受参数和最终提案分别记录。超限测试单独保留首次参数、拒绝原因和重试参数。

# 07　复算、知识检索和报告

[返回总览](../technical-overview.md) · [核验逻辑](../../retrieval/analysis.py) · [知识检索](../../retrieval/knowledge.py) · [报告](../../retrieval/report.py) · [看板](../../retrieval/dashboard.py)

## 从报告回到原始排名

```powershell
.venv/Scripts/python.exe -m retrieval.report RUN_ID --verify --query "hybrid hard ndcg@3"
.venv/Scripts/python.exe -m retrieval.knowledge "困难负例" --run RUN_ID --limit 5
.venv/Scripts/python.exe -m retrieval.dashboard RUN_ID --output results/dashboard.html
```

先从 summary.csv 看总体，再查 by_group.csv 的问法差异。在 per_query.csv 以模型名和查询 ID 定位代表样本，到 rankings.csv 按名次核对文档 ID、分数、等级和显式判定标记，最后回查原数据和 qrels.tsv。普通数据可能没有分组表。

核验要求已完成状态、目录与 ID 匹配、配置快照及数据摘要一致。检查排名完整性、分数有限性和排序，再按原始标签复算逐查询、分组、总体与主指标。新记录同时核对 CSV 字节摘要。旧记录缺少 CSV 摘要会在核验报告中注明。核验需要原数据，无法证明模型当时确实输出这些原始分数，也不能抵御记录和摘要一起被替换。

## 证据来自哪里

- 本地 BM25+ 用英文词项和中文双字片段检索。资料范围为三份操作手册、本总览、模块文档及核验通过的运行汇总。相关分只表示词项匹配程度。
- knowledge 默认搜索历史完成记录，无法核验的记录会提示并跳过。显式指定无效 ID 会失败。指定运行时仍会检索项目文档。
- report 的 --query 自动启用核验，分别取当前运行最多 3 条测量和最多 2 段项目说明。evidence.json 保存查询、时间、运行 ID、数据摘要、命中原文、文件路径、版本摘要与相关分。report.md 展示节选，未命中会明确标出。项目说明可能含旧基线，以当前核验结果为准。
- 重生成会覆盖同一运行的报告，带查询时还会替换证据文件。需要长期保留不同分析时分别归档。看板是含完整查询和文档的独立 HTML，分享前须核对数据授权。

## 解读限制

报告把本次测量、方法资料、待验证问题分开。按[团队手册](10-team.md)提交论文方法卡后，可在独立账号复核通过时用 --team 附加同数据集的审核证据。report 命令不调用模型。[独立分析入口](11-study.md)允许显式开启大模型假设生成和对照实验。数据相近、模板复用或标签不全都可能影响比较。没有独立证据时不归因，不据此调整评分或变更原始标注。测试见 [验收与损坏检测](../../tests/test_acceptance.py)。

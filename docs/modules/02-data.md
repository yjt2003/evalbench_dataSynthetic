# 02　数据生成、导入和审核

[返回总览](../technical-overview.md) · [生成规则](../../retrieval/campus.py) · [导入器](../../retrieval/data.py) · [审计与抽样](../../retrieval/synthetic.py)

## 每个切分的输入契约

| 文件 | 必要字段 | 拒绝条件 |
|---|---|---|
| corpus.jsonl、queries.jsonl | 每行是一条带字符串 `_id` 和 `text` 的 JSON 对象 | 空值、重复键、同文件重复 ID 或忽略大小写与空白后重复的文本 |
| qrels.tsv | 表头为 query-id、corpus-id、score，制表符分隔 | 列数不符、引用缺失、重复配对、分值超出整数 0 至 3、查询无正例 |
| manifest.json | version 为非空字符串，documents、queries 为正整数 | 数量不符、重复键、生成器或切分未知 |

普通数据摘要覆盖清单、ID 与文本映射、标注，使用键排序后的 JSON 计算 SHA256。普通记录中的附加字段不参加评分和摘要。校园数据另按版本、切分和整数 seed 重建预期记录，逐项校验元数据和标签。不要给外部数据冒填 campus 标识。

## 生成规则与泄漏检查

[v1 样例](../../datasets/synthetic_retrieval/v1/) 有 12 篇文档、8 条查询，只做流程测试。校园数据每校区有 12 项服务和 2 个时段。v2.0.0 的 dev/test 分别有 2/4 个校区，v2.1.0 为 4/16。两版本之间复用了校区。每版本检查 dev/test 的 ID 和规范化文本交集，语义近重复仍需人工检查。

- easy、medium、hard 表示三类问法，限定校区、服务、时段。multi 不限时段，有两个正例。
- 同服务且满足全部约束记 1。同服务且只错一项记显式困难负例 0。其余未判定，评分按 0 处理。
- 生成器和自动核验共享规则。即使重建一致，也可能有共同的语义错误。

## 人工审核步骤

先运行[验收](08-acceptance.md)或[生成命令](../research.md)。在两份 review.csv 中，分别按 split 和 group 固定抽一个查询并列出其全部显式标注对。独立填写 human_grade 为 0 或 1，歧义记录在 notes。保留空白代表待审，避免调整标识和输入文本。

```powershell
.venv/Scripts/python.exe -m retrieval.synthetic --check
.venv/Scripts/python.exe -m retrieval.synthetic --review results/campus-v2/review.csv
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-large --check
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-large --review results/campus-large/review.csv
```

空表的一致率为 null。缺行、重复、内容变化会停止统计。分歧由研究人员裁决，工具不会改写 qrels。修改含义时新建版本和目录，保留原始清单、复核记录及 YAML。测试见 [test_campus.py](../../tests/test_campus.py) 和 [test_acceptance.py](../../tests/test_acceptance.py)。

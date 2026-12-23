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

## 可见文本复核

[文本复核器](../../retrieval/crosscheck.py) 从文档和问句中解析服务、校区与时段，分别构造满足地点和时间约束的候选集合，用交集和对称差重算正例与困难负例。该步骤不从 ID 或生成元数据读取答案。两个版本的 dev 与 test 共 2184 条查询、29904 对显式标注。复核仍共享服务同义词字典，无法证明同义关系自然或正确。

## 独立数据集 Cranfield

使用[格拉斯哥大学发布的原始包](https://ir.dcs.gla.ac.uk/resources/test_collections/cran/)，只在本机保留原文。把 cran.tar.gz 放在 results/sources 后运行下列命令。[转换器](../../retrieval/cranfield.py) 固定校验 SHA256，读取指定归档成员，不解包到工作区。已有输出目录时直接复用配置运行，避免覆盖。

```powershell
.venv/Scripts/python.exe -m retrieval.cranfield
.venv/Scripts/python.exe -m retrieval --config experiments/cranfield.yaml --timeout 1200
.venv/Scripts/python.exe -m retrieval.report RUN_ID --verify --query "cranfield ndcg@3"
```

本地版本为 cranfield-binary 1.0.0。拼接标题与摘要，查询按文件出现顺序从 1 编号，使用原文档 ID。1400 篇中 471 和 995 没有标题或摘要，排除两篇并记录唯一受影响的标注 (125, 995, 3)。保留 1398 篇文档、225 条查询、1836 对标注。

原包说明和 [ir_datasets 等级说明](https://ir-datasets.com/cranfield.html) 对正例等级的方向存在差异。此处仅将 1 至 4 记为相关，按后者将 −1 记为 0。用该二值口径重新计算 nDCG，不能与原分级任务直接混用。该集合只作外部验证，未用它调参。外部文本和看板的使用范围由数据使用者核对。

## 人工审核步骤

在已生成数据的仓库根目录运行以下命令，分别打开两个目录中的 blind-review.html。每页包含 8 个查询组，只带当前人工表的信息。页面不嵌入生成标签。逐篇选择相关、不相关或待审，关闭前导出 CSV。导出文件可直接交给原校验器。保留原始空表及每位审核人的独立副本。

```powershell
python -m retrieval.blind results/campus-v2
python -m retrieval.blind results/campus-large
python -m retrieval.synthetic --output results/campus-large --review REVIEWED.csv
python -m retrieval.blind results/campus-large --review REVIEWED.csv --output results/continue-review.html
```

生成器拒绝覆盖已有页面。继续审核时指定新的输出路径。验收程序读取每个数据根目录下的 review.csv，导出的表先核验，再由负责人归档和选定正式版本。浏览器测试用的临时评分不计入审核进度。

先运行[验收](08-acceptance.md)或[生成命令](../research.md)。在两份 review.csv 中，分别按 split 和 group 固定抽一个查询并列出其全部显式标注对。独立填写 human_grade 为 0 或 1，歧义记录在 notes。保留空白代表待审，避免调整标识和输入文本。

```powershell
.venv/Scripts/python.exe -m retrieval.synthetic --check
.venv/Scripts/python.exe -m retrieval.synthetic --review results/campus-v2/review.csv
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-large --check
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-large --review results/campus-large/review.csv
```

空表的一致率为 null。缺行、重复、内容变化会停止统计。分歧由研究人员裁决，工具不会改写 qrels。修改含义时新建版本和目录，保留原始清单、复核记录及 YAML。测试见 [test_campus.py](../../tests/test_campus.py) 和 [test_acceptance.py](../../tests/test_acceptance.py)。

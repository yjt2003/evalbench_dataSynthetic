# 离线检索研究与复现

[技术总览](technical-overview.md) · [证据与报告](modules/07-evidence.md) · [容器约束](modules/06-sandbox.md)

在仓库根目录运行。使用 [基础环境指南](offline-retrieval.md) 安装依赖并校验 MiniLM 缓存。模型推理、看板、文档检索和评测均可离线执行。首次安装 Python 依赖、下载权重与构建镜像需要网络。

## 固定输入并比较三种检索器

生成器拒绝覆盖已有目录。已有数据时用 --check 核对。v2.0 使用 2 个开发校区、4 个测试校区。v2.1 扩展到 4 个开发校区、16 个测试校区。每个校区保持相同的 12 种服务和两组时段。扩展版可用于测试候选集变大时的表现，不能视作独立采集的自然语料。

```powershell
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-v2 --seed 42
.venv/Scripts/python.exe -m retrieval.synthetic --output results/campus-large --large --seed 42
.venv/Scripts/python.exe -m retrieval --config experiments/hybrid-v2.yaml
.venv/Scripts/python.exe -m retrieval --config experiments/hybrid-large.yaml
```

Hybrid 使用等权倒数排名融合（RRF），在完整候选库上分别计算 BM25 和 MiniLM 的降序排名。并列文档取平均名次。两路分别计算 1 / (60 + rank) 后相加，按总分取前 K 条。所有配置预先固定，Hybrid 会单独运行两路索引与查询。

| 测试集 | 文档 | 查询 | BM25 nDCG@3 | MiniLM nDCG@3 | Hybrid nDCG@3 |
|---|---:|---:|---:|---:|---:|
| v2.0 | 96 | 336 | 0.5237 | 0.8125 | 0.8090 |
| v2.1 | 384 | 1344 | 0.5237 | 0.8016 | 0.8193 |

扩展版中 Hybrid 对 MiniLM 的 nDCG@3 平均差为 +0.0177。配对重采样区间包含零，尚不能认定融合有稳定优势。间接描述组表现改善，同义改写组则有所下降。按服务重采样，保留同一服务下相关的校区和问法。

## 独立语料复核

按 [Cranfield 导入规则](modules/02-data.md)转换原始集合，运行[固定实验](../experiments/cranfield.yaml)。下表为本地二值标注版本，截止位置 K 为 3。

| 检索器 | Precision | Recall | MRR | nDCG |
|---|---:|---:|---:|---:|
| BM25 | 0.3393 | 0.1930 | 0.4600 | 0.3429 |
| MiniLM | 0.1096 | 0.0563 | 0.2104 | 0.1233 |
| Hybrid | 0.3185 | 0.1829 | 0.4963 | 0.3477 |

Hybrid 的首个正例平均排名倒数更高，BM25 的前三位精确率和召回率更高。两者 nDCG 的平均差约 0.0048。未检验显著性，也未做截断长度或词汇覆盖消融，暂不判断成因。不能用此结果替代真实用户数据。

## 生成报告、看板和本地证据

将 LARGE_ID 和 SMALL_ID 换成本机的运行 ID。看板生成会逐一核对现有数据集与结果，原始文件必须仍然可读。打开 results/dashboard.html 即可交互。快照包含所选实验的查询文本和文档，勿随意分享私有数据。切换运行不会合并不同数据集的数值。

```powershell
.venv/Scripts/python.exe -m retrieval --history
.venv/Scripts/python.exe -m retrieval.report LARGE_ID --verify --query "hybrid hard ndcg@3"
.venv/Scripts/python.exe -m retrieval.dashboard LARGE_ID SMALL_ID
.venv/Scripts/python.exe -m retrieval.knowledge "hybrid hard ndcg" --run LARGE_ID --limit 3
```

知识检索用本地 BM25+ 搜索技术总览、模块文档、操作指南和已核验的汇总表、分组表。中文使用双字分词，英文保留指标名。每个命中给出文件来源、版本摘要、原始片段和相关分数。可重复指定 --run，省略时扫描全部完成记录并提示跳过无法核验的记录。报告的 --query 同时保存 evidence.json。检索分数只用于筛选证据。

## 固定入口的 Docker 隔离运行

需要 Linux 容器引擎。从仓库根目录执行下列命令。第一行构建本机镜像，检索源码变更后需要重新构建。第二行打印待审配置路径和摘要。核对后替换最后一行两个占位符。

```powershell
docker build -f sandbox/Dockerfile -t ais6002-retrieval:local .
.venv/Scripts/python.exe -m retrieval.agent review experiments/hybrid-v2.yaml
.venv/Scripts/python.exe -m retrieval.sandbox REVIEWED_YAML --sha256 REVIEWED_SHA256 --timeout 300
```

仅支持 datasets/ 或 results/ 下使用正斜杠的项目相对数据目录。程序只暂存四份输入文件、配置与必要的本地权重。容器使用固定入口和非特权用户，关闭网络，只读根文件系统和输入，限制为 2 CPU、2 GiB 内存、128 个进程和 64 MiB 临时盘。单次输出默认限额 128 MiB。宿主超时会请求清理容器，日志和执行状态保存在 results/sandbox 下。成功后在宿主重新核验成绩，导入 results/retrieval。容器执行始终新建任务，不使用普通 approve 的提交键。

仅用于可信镜像和预先写好的检索代码。当前不接受模型生成的任意脚本，也没有多用户身份认证。

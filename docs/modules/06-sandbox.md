# 06　固定入口的容器执行

[返回总览](../technical-overview.md) · [宿主执行器](../../retrieval/sandbox.py) · [镜像定义](../../sandbox/Dockerfile) · [构建与启动命令](../research.md)

## 输入和权限

宿主核验配置文本摘要，解析同一份 YAML。数据目录必须在仓库内，使用以 datasets/ 或 results/ 开头的规范相对路径。拒绝父目录跳转、反斜杠、逗号及保留的 results/retrieval 和 results/minilm 路径。仅复制清单、文档、查询、标签及必要模型文件，在暂存目录复核摘要。

| 边界 | 运行时限制 |
|---|---|
| 命令 | 固定 Python 检索入口和配置路径，不接收生成脚本 |
| 网络与权限 | Docker 网络 none，启用离线开关，非 root，移除 capabilities，禁止提权 |
| 文件 | 根文件系统、输入和权重只读，单独挂载输出目录 |
| 资源 | 2 CPU、2 GiB 内存、128 个进程，临时盘 64 MiB 且禁止执行，默认超时 300 秒 |

## 如何判断是否成功

每次 Docker 运行产生独立任务。results/sandbox 下的 execution.json 记录镜像 ID、配置摘要、时限和状态，runner.log 保存子进程输出。成功要求容器正常退出、清单状态为 COMPLETED、配置摘要匹配、宿主复算通过。随后将结果导入 results/retrieval。失败时保留工作目录，超时或取消会请求强制清理对应容器。

首次构建需要可用的基础镜像和 Python 依赖。空缓存下不能保证断网构建。运行时只使用本地镜像，镜像来源和 Docker 主机由操作者负责。输出目录没有独立磁盘配额，使用前检查磁盘余量。尚未覆盖不受信任脚本、多用户授权或对抗恶意宿主的场景。

## 验证范围

[test_research.py](../../tests/test_research.py) 检查暂存与看板快照。实际隔离需要本机 Docker 单独验证。使用相同 YAML 各跑一次宿主和容器，再用 `python -m retrieval --compare HOST_ID CONTAINER_ID` 检查四项指标。镜像更新后重新验证，保留两次运行 ID 和 execution.json。

# 文档索引

- [技术总览与模块索引](technical-overview.md)
- [离线运行指南](offline-retrieval.md)
- [实验规划 Agent](experiment-agent.md)
- [离线检索研究与容器运行](research.md)
- 模块说明：[01 框架与复用边界](modules/01-framework.md) · [02 数据与标注](modules/02-data.md) · [03 检索与评分](modules/03-ranking.md) · [04 运行与恢复](modules/04-runs.md) · [05 Agent 权限与轨迹](modules/05-agent.md) · [06 容器沙箱](modules/06-sandbox.md) · [07 证据与报告](modules/07-evidence.md) · [08 验收](modules/08-acceptance.md) · [09 LLM 接入检查](modules/09-llm-readiness.md) · [10 团队协作](modules/10-team.md)
- 方法卡：[BM25](methods/bm25.md) · [RRF](methods/rrf.md) · [nDCG](methods/ndcg.md)
- 机器可读契约：`docs/contracts/`

## 报告

- [实验合并报告](reports/experiments-report.html)：实验一（BM25 / MiniLM / Hybrid）与实验二（规划 Agent）的完整结果与统计检验
- [课程最终报告](reports/final-project-report.pdf)（源文件：[HTML](reports/final-project-report.html)）

> 说明：`modules/08-acceptance.md` 等文档保留了项目演进时的测试记录；仓库精简后已移除测试目录与 `retrieval.regression`，核心功能可通过 `python -m retrieval.acceptance`、`python -m retrieval.probe` 自行验证。

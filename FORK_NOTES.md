# FORK_NOTES — EvalBench 检索合成数据实验底座

本仓库是 [GoogleCloudPlatform/evalbench](https://github.com/GoogleCloudPlatform/evalbench)
的 fork，用于“基于 EvalBench 的检索实验 Agent”学习与改进项目。

- **上游基线**：`2b61741`（Merge pull request #764，2026-12-09 克隆）
- **上游仓库**：`https://github.com/GoogleCloudPlatform/evalbench.git`
- **当前远程仓库** [Li018/evalbench_dataSynthetic](https://github.com/Li018/evalbench_dataSynthetic)
- **许可证**：Apache License 2.0（见 `LICENSE`）
- **Python**：>= 3.11
- **包入口**：`google-evalbench = evalbench.evalbench:run`

## 检索扩展的维护入口

本地扩展放在 [retrieval](retrieval/)、[experiments](experiments/) 和 [sandbox](sandbox/) 下。模块边界、复用选择与回归要求见[技术总览](docs/technical-overview.md)。下文保留基线精简记录。

## 这次清理保留了什么

目的是把仓库收敛成“可运行的核心评测流水线 + 可参考的 Agent 评估实现”，
而不是带上上游完整的 GCP 部署与多云数据库产品矩阵。

保留：

- CLI 主流程：`evalbench/evalbench.py`、`dataset/`、`evaluator/`、`generators/`、
  `scorers/`、`reporting/`、`repository/`、`work/`、`mp/`、`util/`
- 本地数据库连接器：SQLite、PostgreSQL、MySQL、SQL Server（`evalbench/databases/`）
- 单轮 / 多轮 / Agent / streaming 等 orchestrator，以及
  `scorers/dataset_quality/`（合成数据质量评分，与检索合成数据项目直接相关）
- `container/`（Kubernetes/容器沙箱实现，作为节点 11 设计 sandbox 的参考）
- `datasets/bat/`（本地 SQLite 可跑的小型示例）与 `datasets/model_configs/`
- 核心单元测试（与已删除功能无关的部分）

## 删除了什么，以及原因

### 部署与展示层

- `evalbench_service/`：Cloud Run / GKE / k8s 部署清单
- `viewer/`：结果 dashboard 与预计算任务
- `.ci/`：Cloud Build CI 配置
- `.github/`：上游 release-please、CODEOWNERS、GitHub Actions
- `.gemini/`、`skills/`：Gemini Code Assist / EvalBench review skill
- `Makefile`、`pyinstaller.spec`、`run_client.sh`、`run_service.sh`、`tunnel.sh`、
  `.dockerignore`、release-please 配置

这些与“读懂并扩展评测流水线”无关，且把 fork 绑定到 Google 内部基础设施。

### gRPC 服务与 Google3 代理

- `evalbench/eval_server.py`、`evalbench/eval_service.py`
- `evalbench/client/`、`evalbench/evalproto/`
- `generators/models/grpc_proxy.py`、`agent_grpc_proxy.py`
- `evaluator/cortadoevaluator.py`、`cortadoorchestrator.py`
- `dataset/cortadoinput.py`
- `scorers/remote_scorer.py`、`reporting/remote_reporter.py`

CLI 是本项目的主要入口；服务端/反向流式代理会引入 protobuf 与 Google3
上下文，不属于检索实验的最小闭环。`dataset/evalinput.py` 等文件里的 proto
导入本来就有 `try/except ImportError` 保护，因此 CLI 不受影响。

### 云数据仓库 / 云报告

- `databases/alloydb.py`、`alloydb_omni.py`、`bigquery.py`、`bigtable.py`、
  `spanner.py`、`mongodb.py`、`emulator_manager.py`
- `reporting/bqstore.py`、`gcs_artifact.py`
- `generators/models/alloydb_ai_nl.py`、`query_data_api.py`、
  `gcp_data_engineering_agent.py`
- `evaluator/dataengineeringagentevaluator.py`、
  `dataengineeringagentorchestrator.py`、`dataset/dataengineeringagentinput.py`、
  `util/dataform_workspace.py`
- `scorers/dataformscorer.py`、`dataformcloudscorer.py`、`dbtscorer.py`

`databases/__init__.py` 与 `reporting/__init__.py`、`scorers/score.py`、
`generators/models/__init__.py`、`evaluator/__init__.py`、`dataset/dataset.py`
已同步去掉对应分支，避免导入已删除模块。

### 数据集与模型配置

- 删除 `datasets/` 下除 `bat/`、`model_configs/` 外的所有数据集（含
  `bird-interact/` 约 31 MB）
- 删除 `datasets/bat/` 中 MongoDB 与云数据库的 db_config/setup 目录
- 删除已删除 generator 对应的 model config（Agent gRPC proxy、AlloyDB AI、
  GCP Data Engineering Agent、Bigtable 版 Gemini CLI）
- `datasets/bat/example_run_config.yaml` 去掉已删除的 `gcs_artifacts` 报告段

## 已知影响 / 注意事项

1. 上游的 gRPC Eval 服务、BigQuery/GCS 报告、云数据库连接器不可用。
   `container/case_runner.py` 与 `evaluator/containeragentevaluator.py` 中仍有
   **惰性** 的 `reporting.gcs_artifact` 导入；只有配置 `gcs_artifacts` 时才触发。
   如果以后要用容器沙箱上传产物，需要恢复该模块或改写为本地产物存储。
2. 与已删除功能对应的上游测试已删除；少量测试中依赖 `eval_service` 的方法
   也一并移除，避免 pytest 在收集/执行时因缺模块失败。
3. `util/gcp.py`、`util/auth.py` 和云 SDK 依赖仍然保留，因为 Gemini/Claude
   Vertex 生成器、Cloud SQL 连接器仍会用到。后续若只做本地检索实验，可继续
   把依赖裁到最小。
4. 已为精简后的仓库重新生成 `uv.lock`。使用 `uv sync --locked --extra retrieval`
   安装，详见[离线运行指南](docs/offline-retrieval.md)。
5. 删除文件后与上游的 diff 会很大。合并上游更新时建议按目录评估，而不是
   直接 merge；本文件就是差异清单的起点。

## 本地运行

安装依赖（建议在独立 venv 中）：

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows
pip install -e .
```

运行 BAT SQLite 示例（需要 Gemini/Vertex 凭据）：

```bash
python evalbench/evalbench.py \
  --experiment_config=datasets/bat/example_run_config.yaml
```

如果只想离线跑通流水线，可把 `example_run_config.yaml` 中的 `model_config`
换成 `datasets/model_configs/noop_model.yaml`（生成空 SQL，指标应为 0），
并把 `llmrater` / `llm_consistency` 两个 scorer 暂时移除。

结果默认写到 `results/<job_id>/`。

## 后续扩展的落点

- 检索数据集适配器：`evalbench/dataset/`（新增 dataset_format 与 loader）
- 检索模型适配器：`evalbench/generators/models/`（实现 `QueryGenerator` 的窄接口）
- 检索指标 scorer：`evalbench/scorers/` 并在 `scorers/score.py` 注册
- 本地结果/报告：`evalbench/reporting/`
- 实验编排 Agent / sandbox：参考 `evalbench/evaluator/agentorchestrator.py`
  与 `evalbench/container/`

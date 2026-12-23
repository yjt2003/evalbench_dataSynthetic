# 10　团队审核、经验与引用

[返回总览](../technical-overview.md) · [权限与存储实现](../../retrieval/team.py) · [回归用例](../../tests/test_team.py) · [报告导出](../../retrieval/report.py)

## 三层记忆的读写边界

| 层次 | 写入与读取 | 保留范围 |
|---|---|---|
| 单次调用 | Planner 提供需求、指令、工具说明与两种工具的返回值。只返回数量或提案结果。请求体超过预算时直接停止 | ADK 内存会话，结束后不保存原始需求与对话，保留摘要 |
| 单次实验 | 提案 trace.json 保存策略、工具顺序、接受标记和结构化参数。批准通过后，将关联轨迹写到运行目录的 agent.json | 本机运行目录。用 `python -m retrieval.agent replay RUN_ID` 复核已接受工具能否还原同一配置。需要该版本策略、原数据和完整成绩 |
| 跨实验 | 团队提交 experience 卡，独立账号复核。按数据摘要和错误分类过滤后供研究人员决策 | 团队 SQLite。到期或撤销后停止检索。不会自动把经验发送给模型或应用到下一轮配置 |

回放不重放模型文本或被拒绝的参数。可信操作者直接运行 YAML、无提案轨迹的旧实验和失败实验不支持已批准工具回放。审批尝试另见 results/agent/approvals，执行状态与错误以运行清单为准。

## 团队和授权

本机命令使用 Windows 用户 SID 或 POSIX UID 的摘要。每个团队有独立的 results/teams/TEAM.sqlite。只允许小写字母开头的团队名。团队初始化时首个操作者为管理员。下例 90 天仅供演示，实际期限由团队指定。

```powershell
python -m retrieval.team identity
python -m retrieval.team --team campus init --days 90
python -m retrieval.team --team campus grant RESEARCHER_HASH researcher
python -m retrieval.team --team campus grant REVIEWER_HASH reviewer
python -m retrieval.team --team campus admit RUN_ID
```

| 身份 | 能做的事 |
|---|---|
| admin | 创建或停用成员、登记团队可用的来源运行，拥有以下角色功能。仍禁止自审 |
| researcher | 对已登记运行诊断或提交卡片，查看已通过卡片 |
| reviewer | 查看待审、批准、拒绝、撤销，查看审计历史 |
| reader | 查询已通过卡片和汇总统计 |
| disabled | 无团队接口权限 |

以 `grant ACCOUNT_HASH disabled` 停用权限。成员变更和审核在事务内处理。账号摘要没有跨主机身份认证能力。团队角色控制本模块的读写。原始运行目录、数据库文件、导出报告和可信 CLI 由操作系统 ACL 控制。多账号共用需管理员配置文件权限，能直接改写数据库的人可绕过应用层校验。不要把此模式当成面向陌生用户的托管服务。

## 失败处理与复盘

先执行 `python -m retrieval.team --team campus triage FAILED_ID`。失败记录保持 FAILED，处置建议标记 NEEDS_HUMAN。输出包括异常类型、阶段、重试次数、规则建议、可选动作和匹配的已审核经验。没有数据摘要时不引用其他实验。未经核对不会自动续跑或修改标签。保留父运行，确认故障消除后按[恢复手册](04-runs.md)操作。

```powershell
python -m retrieval.team --team campus admit CHILD_ID
python -m retrieval.team --team campus propose experience FAILED_ID --action resume --resolution CHILD_ID --scope "校区数据，预算耗尽" --text "确认预算后续跑，保留父运行"
python -m retrieval.team --team campus list experience --pending
python -m retrieval.team --team campus decide ENTRY_ID approved --note "已复核日志和父子运行"
python -m retrieval.team --team campus statistics
```

resolution 只能关联从该失败运行直接恢复的子运行。未产生子运行时可以省略，卡片仍需审核。统计只基于已通过且未过期的直接续跑记录，按故障类别和动作分组。分母为已审续跑数，分子为完成数。不能据此估计所有实验的成功率。来源被改动或无法复算时停止引用并交人工检查。

## 方法卡与报告证据

仓库包含 [BM25](../methods/bm25.md)、[RRF](../methods/rrf.md)、[nDCG](../methods/ndcg.md) 三份有出处的方法卡草稿。指定 --paper 时复制当时的正文、文献链接和摘要，连同本次适用条件送审。只有不同账号审批通过后才进入团队证据检索。

```powershell
python -m retrieval.team --team campus propose evidence RUN_ID --paper rrf --scope "仅适用于等权融合" --text "核对并列排名约定"
python -m retrieval.team --team campus list evidence --pending
python -m retrieval.team --team campus decide ENTRY_ID approved --note "已核对原文与适用条件"
python -m retrieval.report RUN_ID --query "rrf" --team campus
python -m retrieval.team --team campus history
```

拒绝用 rejected，撤销用 revoked。团队报告只附加同一数据摘要的已审核 evidence，输出到 results/teams/reports/TEAM/RUN_ID，不覆盖普通报告。经验卡不作为报告证据。未指定团队时不会读取任何团队记录。

## 保留和交付边界

卡片有效期从提交开始计算。审计查询只返回最近指定天数内的记录。到期为逻辑不可见，不自动删除 SQLite 内容、原始运行和离线副本。撤销不会追回已导出文件。团队须另外制定归档、备份、物理清理和离职撤权流程。测试用隔离临时目录模拟不同账号，没有为真实团队创建角色或代签审核。

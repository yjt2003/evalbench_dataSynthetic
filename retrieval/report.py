"""Render saved run evidence as Markdown. No model or retriever is loaded."""
import argparse
import csv
import json

from . import experiment, knowledge
from .analysis import paired_summary, rows_from, verify


def diagnosis(error):
    stage, kind = error.get("stage"), error.get("type")
    message = error.get("message", "")
    if kind == "BudgetExceeded":
        return "已达到运行时限。核对预算后可用 --resume 从已保存的查询继续。"
    if error.get("category") == "CHECKPOINT":
        return "检查点或运行环境已改变。请保留原记录并重新提交完整实验。"
    if error.get("category") == "TRANSIENT_EXHAUSTED":
        return "查询重试次数已经耗尽。排除连接故障后再续跑。"
    if "changed since review" in message:
        return "配置已变动。重新预检并核对审批摘要。"
    if "sha256 mismatch" in message or "version mismatch" in message:
        return "数据版本或摘要不符。核对原数据快照和配置，保留原标注。"
    if "k exceeds" in message:
        return "K 超过候选文档数。请研究人员确认 K 或数据集。"
    if kind == "FileNotFoundError":
        return "文件缺失。核对工作目录和输入路径。"
    if error.get("category") == "MODEL_CACHE" or ("Missing or invalid" in message and "retrieval.model" in message):
        return "本地模型缓存缺失或校验失败。检查 results/minilm。"
    if stage == "VALIDATING":
        return "检查配置、数据字段及相关性标注。"
    if stage == "SCORING":
        return "检查评分输入和结果目录写入情况。"
    return "原因尚未确定，请结合下方错误和运行阶段人工核查。"


def render(record, folder, *, check=False):
    state = record.get("state", "UNKNOWN")
    lines = [f"# 检索实验 {record['run_id']}", "", "状态 " + state, "",
             " → ".join(item["state"] for item in record.get("history", [])), ""]
    if "completed_queries" in record:
        lines.extend([f"已完成 {record['completed_queries']} 个模型与查询组合，"
                      f"其中复用 {record['checkpoint_hits']} 个，重试 {len(record['retries'])} 次。", ""])
    if record.get("resumed_from"):
        lines.extend([f"续跑来源 {record['resumed_from']}", ""])
    if state == "FAILED":
        error = record["error"]
        lines.extend(["## 规则诊断", "", diagnosis(error), "", "~~~json",
                      json.dumps(error, ensure_ascii=False, indent=2), "~~~"])
    elif state == "COMPLETED":
        if check:
            verify(record, folder)
            lines.extend(["已核对数据摘要，并用保存的排名和原标注重新计算指标，结果一致。", ""])
            if "artifact_sha256" not in record:
                lines.extend(["历史记录没有 CSV 文件摘要，仅能复核评分及配置。", ""])
        dataset = record["dataset"]
        lines.extend([f"数据版本 {dataset['version']} · {dataset['documents']} 篇文档 · "
                      f"{dataset['queries']} 条查询 · K = {record['k']}",
                      "", f"数据摘要 `{dataset['sha256']}`", ""])
        sections = [("总体指标", record["summary"], ["model"])]
        if "by_group.csv" in record["artifacts"]:
            with (folder / "by_group.csv").open(encoding="utf8", newline="") as f:
                sections.append(("分组指标", list(csv.DictReader(f)), ["model", "group", "queries"]))
        for title, rows, fields in sections:
            metrics = [key for key in rows[0] if key not in fields]
            lines.extend(["## " + title, "", "| " + " | ".join(fields + metrics) + " |",
                          "|" + "---|" * (len(fields) + len(metrics))])
            for row in rows:
                values = [str(row[key]) for key in fields] + [f"{float(row[key]):.4f}" for key in metrics]
                lines.append("| " + " | ".join(values) + " |")
            lines.append("")
        if len(sections) > 1:
            lines.extend(["hard_negative_at_1 为首位命中显式困难负样本的比例，越低越好。",
                          "校园数据使用共享模板，问法组别不代表实测难度。", ""])
        if record.get("timings"):
            lines.extend(["## 本次检索耗时", "", "| 模型 | 建索引 ms | 新算查询 | P50 ms | P95 ms |",
                          "|---|---:|---:|---:|---:|"])
            for name, stats in record["timings"].items():
                cells = ["—" if stats[k] is None else f"{stats[k]:.3f}"
                         for k in ("index_ms", "p50_ms", "p95_ms")]
                lines.append(f"| {name} | {cells[0]} | {stats['fresh_queries']} | {cells[1]} | {cells[2]} |")
            lines.extend(["", "耗时含查询打分、重试和排序，不含建索引、读取缓存及写入检查点。", ""])
        queries = rows_from(folder, "per_query")
        lines.extend(paired_summary(record, queries))
        lines.extend(["## 前 K 无正例的查询", ""])
        for row in record["summary"]:
            name = row["model"]
            misses = [q["query"] for q in queries if q["model"] == name
                      and float(q[f"recall@{record['k']}"]) == 0]
            lines.append(f"- {name} 共 {len(misses)} 条。前 5 个 ID 为 "
                         + (", ".join(misses[:5]) or "无"))
        lines.extend(["", "逐条证据见同目录 per_query.csv 和 rankings.csv。"])
    else:
        lines.append("本次运行没有已确认的完整成绩。")
    return "\n".join(lines) + "\n"


def write_report(record, folder, *, check=False, query=None, team=None):
    if team and not query:
        raise ValueError("team evidence requires a query")
    report = render(record, folder, check=check or query is not None)
    bundle = None
    if query is not None:
        if record.get("state") != "COMPLETED" or not knowledge.tokenize(query):
            raise ValueError("evidence requires a completed run and a non-empty query")
        bundle = dict(query=query, run_id=record["run_id"], collected=experiment.now(),
                      dataset_sha256=record["dataset"]["sha256"],
                      measurements=knowledge.search(query, knowledge.evidence(record), 3),
                      guidance=knowledge.search(query, knowledge.notes(), 2))
        sections = [("measurements", "本次已核验测量"), ("guidance", "项目文档，供核对方法")]
        if team:
            from .team import evidence, location
            bundle["reviewed"] = knowledge.search(query, evidence(team, record["dataset"]["sha256"]), 3)
            sections.append(("reviewed", "同数据集的团队审核资料"))
            folder = location(team).parent / "reports" / team / record["run_id"]
            folder.mkdir(exist_ok=True, parents=True)
        (folder / "evidence.json").write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf8")
        lines = ["", "## 本地证据索引", "", "检索词及完整命中片段见同目录 evidence.json。", ""]
        for key, label in sections:
            lines.extend(["### " + label, ""])
            if not bundle[key]:
                lines.extend(["未命中。", ""])
            for hit in bundle[key]:
                if key == "reviewed":
                    lines.extend([f"来源运行 {hit['run_id']} · 审核时间 {hit['reviewed']}", ""])
                lines.extend([f"`{hit['source']}` · SHA256 `{hit['revision']}`", ""])
                snippet = hit["text"][:360] + ("…" if len(hit["text"]) > 360 else "")
                lines.extend("    " + line for line in snippet.splitlines())
                lines.append("")
        lines.extend(["### 待验证问题", "",
                      "可逐条检查漏检查询的正例排名与显式负例。仅凭词项匹配无法判断失败原因。", ""])
        report += "\n".join(lines)
    (folder / "report.md").write_text(report, encoding="utf8")
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--verify", action="store_true", help="Recompute metrics from rankings and qrels")
    parser.add_argument("--query", help="Verify and attach a local evidence index to a completed report")
    parser.add_argument("--team", help="Include reviewed evidence from the same dataset")
    args = parser.parse_args()
    record = experiment.read_run(args.run_id)
    folder = experiment.run_path(args.run_id)
    write_report(record, folder, check=args.verify, query=args.query, team=args.team)
    if args.team:
        from .team import location
        folder = location(args.team).parent / "reports" / args.team / record["run_id"]
    print(folder / "report.md")


if __name__ == "__main__":
    main()

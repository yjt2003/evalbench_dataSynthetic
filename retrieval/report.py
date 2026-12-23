"""Render saved run evidence as Markdown. No model or retriever is loaded."""
import argparse
import csv
import json
from uuid import UUID

from . import experiment


def diagnosis(error):
    stage, kind = error.get("stage"), error.get("type")
    message = error.get("message", "")
    if "changed since review" in message:
        return "配置已变动。重新预检并核对审批摘要。"
    if "sha256 mismatch" in message or "version mismatch" in message:
        return "数据版本或摘要不符。核对原数据快照和配置，保留原标注。"
    if "k exceeds" in message:
        return "K 超过候选文档数。请研究人员确认 K 或数据集。"
    if kind == "FileNotFoundError":
        return "文件缺失。核对工作目录和输入路径。"
    if "Missing or invalid" in message and "retrieval.model" in message:
        return "本地模型缓存缺失或校验失败。检查 results/minilm。"
    if stage == "VALIDATING":
        return "检查配置、数据字段及相关性标注。"
    if stage == "SCORING":
        return "检查评分输入和结果目录写入情况。"
    return "原因尚未确定，请结合下方错误和运行阶段人工核查。"


def render(record, folder):
    state = record.get("state", "UNKNOWN")
    lines = [f"# 检索实验 {record['run_id']}", "", "状态 " + state, "",
             " → ".join(item["state"] for item in record.get("history", [])), ""]
    if state == "FAILED":
        error = record["error"]
        lines.extend(["## 规则诊断", "", diagnosis(error), "", "~~~json",
                      json.dumps(error, ensure_ascii=False, indent=2), "~~~"])
    elif state == "COMPLETED":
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
        lines.extend(["## 前 K 无正例的查询", ""])
        with (folder / "per_query.csv").open(encoding="utf8", newline="") as f:
            queries = list(csv.DictReader(f))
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    args = parser.parse_args()
    record = experiment.read_run(args.run_id)
    folder = experiment.ROOT / str(UUID(args.run_id))
    path = folder / "report.md"
    path.write_text(render(record, folder), encoding="utf8")
    print(path)


if __name__ == "__main__":
    main()

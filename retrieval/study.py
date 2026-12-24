"""Approve a reviewed proposal or analyse a completed retrieval run."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from . import agent, experiment, findings, narrative, report, team
from .planning import Limits, Meter, SECRET, StopPlanning, reason

VERSION = "1.0.0"


def approve(config, digest, timeout):
    raw = config.read_text(encoding="utf8")
    if hashlib.sha256(raw.encode()).hexdigest() != digest:
        raise ValueError("configuration changed since review")
    spec = experiment.ExperimentSpec.parse_yaml(raw)
    trace = agent.proposal_trace(config, digest)
    if trace is None:
        raise ValueError("expected a saved planner proposal and its trace")
    if "trial" in trace and trace["trial"]["expected_sha256"] != experiment.spec_digest(spec.model_dump()):
        raise ValueError("trial differs from reference configuration")
    agent.check_trace(spec, trace)
    record = agent.approve_local(config, digest, timeout)
    return record["run_id"]


def save(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    temp.replace(path)


def render(record, bundle):
    lines = ["# 检索实验分析", "", f"运行 ID `{record['run_id']}` · 主指标 {record['primary_metric']}",
             f"研究记录 `{bundle['id']}` · 轨迹 {bundle['replay']} · 分析模式 {bundle['mode']}", "",
             "    研究问题  " + " ".join(bundle["question"].split()), "",
             "## 复算结果", "", "| 来源 | 检索器 | 主指标 | 首位命中 | 延后命中 | 前 K 漏检 | 首位显式负例 | 首位未标注 |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for key, fact in bundle["facts"].items():
        if "counts" not in fact:
            continue
        row, counts = fact["scores"], fact["counts"]
        cells = [counts.get(k, 0) for k in ("first_hit", "late_hit", "miss", "explicit_negative", "unjudged")]
        lines.append(f"| {key} | {row['model']} | {row[record['primary_metric']]:.4f} | "
                     + " | ".join(map(str, cells)) + " |")
    lines += ["", "前三类互斥。后两列只统计首位未命中，未标注的文档不能直接判为负例。",
              "下列案例按检索器、命中位置和标注状态各选首例，不代表总体分布。", "",
              "## 查询证据", ""]
    for key, fact in bundle["facts"].items():
        if "query" not in fact:
            continue
        lines.extend([f"**{key} · {fact['model']}**", ""])
        for label, field in (("查询", "query"), ("首位", "first"), ("正例之一", "positive")):
            text = " ".join(fact[field + "_text"].split())
            lines.append(f"    {label} {fact[field]}  {text}".replace("\n", " "))
        lines.extend(["", "首个正例排名 " + str(fact["first_hit"] or "前 K 未命中")
                      + " · 首位 " + ("显式负例" if fact["status"] == "explicit_negative" else "未标注")
                      + (" · 不满足 " + ", ".join(fact["mismatches"]) if fact["mismatches"] else ""), ""])
    lines.extend(["## 分析与待验证问题", "", "指标和引用编号由程序校验。假设及引用是否支持推断仍需人工复核。", ""])
    for arm, result in bundle["analysis"].items():
        lines.extend([f"### {arm} · {result['status']}", ""])
        if "interpretation" in result:
            item = result["interpretation"]
            lines.extend(["引用 " + ", ".join(item["citations"]), "",
                          "    假设  " + item["hypothesis"], "    验证  " + item["test"], ""])
    if not bundle["analysis"]:
        lines += ["本次为离线分析，无模型解释。可逐条对照首位文档与正例，核对哪些约束没有得到满足。", ""]
    lines += ["## 引用索引", "", "完整数值、来源版本与样例见同目录 study.json。", ""]
    for key, fact in bundle["facts"].items():
        if fact["source"] == "by_group.csv":
            row = fact["scores"]
            lines.append(f"- {key} · {row['model']} / {row['group']} · {record['primary_metric']} "
                         + row[record["primary_metric"]])
    for key, hit in bundle["sources"].items():
        lines.extend(["", f"{key} · `{hit['source']}` · `{hit['revision']}`", "",
                      "    " + " ".join(hit["text"].split())])
    if not bundle["sources"]:
        lines.append("未检索到相关资料。")
    lines += ["", "---", "", report.render(record, experiment.run_path(record["run_id"]))]
    return "\n".join(lines)


async def interpret(bundle, model, limits, paired):
    meter = Meter(limits, require_usage=True)
    bundle["instruction_sha256"] = experiment.spec_digest(narrative.INSTRUCTION)
    for arm in (["model", "rag"] if paired else ["rag"]):
        hits = bundle["sources"] if arm == "rag" else {}
        if arm == "rag" and not hits:
            bundle["analysis"][arm] = {"status": "NO_SOURCES"}
            continue
        data = findings.model_context(bundle["facts"], hits)
        payload = dict(question=bundle["question"], primary=bundle["primary"], evidence=data)
        row = {"context_sha256": experiment.spec_digest(payload)}
        bundle["analysis"][arm] = row
        before = len(meter.calls)
        try:
            result = await narrative.generate(model, meter, narrative.INSTRUCTION, payload)
            row.update(status="DRAFT", interpretation=narrative.validate(result, data))
        except Exception as exc:
            row["status"] = meter.blocked or reason(exc)
            if isinstance(exc, ValueError) and not meter.blocked:
                row["status"] = "INVALID_COMMENTARY"
            else:
                break
        finally:
            row["calls"] = meter.calls[before:]
            bundle["usage"] = meter.summary()


def analyze(run_id, question, *, previous=(), team_name=None, model=None, limits=None, paired=False):
    if not question.strip() or len(question.encode()) > 1000 or SECRET.search(question):
        raise ValueError("invalid or sensitive question")
    if (model is None) != (limits is None) or paired and model is None:
        raise ValueError("model and budget required for generation")
    if isinstance(model, str) and (os.getenv("RETRIEVAL_OFFLINE") == "1" or model == "offline-script"):
        raise StopPlanning("OFFLINE")
    if paired and limits.max_calls < 2:
        raise ValueError("paired reports require at least two calls")
    record, facts, hits = findings.collect(run_id, question, previous, team_name)
    root = experiment.run_path(run_id)
    replay = "NO_AGENT_TRACE"
    trace = None
    if "approved_sha256" in record["source"] or (root / "agent.json").exists():
        replay = agent.replay(run_id)["replay"]
        trace = json.loads((root / "agent.json").read_text(encoding="utf8"))
    folder = root / "studies"
    if team_name:
        folder = team.location(team_name).parent / "reports" / team_name / run_id / "studies"
    folder /= str(uuid4())
    folder.mkdir(parents=True)
    bundle = dict(version=VERSION, id=folder.name, run_id=run_id, question=question, replay=replay,
                  created=experiment.now(), primary=record["primary_metric"], facts=facts,
                  sources=hits, analysis={}, spec_sha256=record["spec_sha256"],
                  dataset_sha256=record["dataset"]["sha256"], artifacts=record.get("artifact_sha256"),
                  approved_sha256=record["source"].get("approved_sha256"),
                  trace_sha256=trace["trace_sha256"] if trace else None,
                  request_sha256=trace["trace"].get("request_sha256") if trace else None,
                  mode="offline" if model is None else "provider" if isinstance(model, str) else "fixture")
    if model is not None:
        asyncio.run(interpret(bundle, model, limits, paired))
    save(folder / "study.json", bundle)
    (folder / "report.md").write_text(render(record, bundle), encoding="utf8")
    return folder, bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("approve", help="Approve and execute exactly the reviewed proposal locally")
    run.add_argument("config", type=Path)
    run.add_argument("--sha256", required=True)
    run.add_argument("--timeout", type=float, default=600)
    inspect = commands.add_parser("analyze")
    inspect.add_argument("run_id")
    for sub in (run, inspect):
        sub.add_argument("--question", default="bm25 ndcg@3 排名 漏检")
        sub.add_argument("--previous", action="append", default=[])
        sub.add_argument("--team")
        sub.add_argument("--budget", type=Path)
        sub.add_argument("--send-evidence", action="store_true", help="Send question, metrics and excerpts")
        sub.add_argument("--paired", action="store_true", help="Compare model reasoning with and without RAG")
    args = parser.parse_args()
    if bool(args.budget) != args.send_evidence or args.paired and not args.budget:
        parser.error("model analysis requires --budget and --send-evidence together")
    limits = Limits.load(args.budget) if args.budget else None
    if limits and (os.getenv("RETRIEVAL_OFFLINE") == "1" or limits.model == "offline-script"):
        parser.error("provider disabled")
    if args.paired and limits.max_calls < 2:
        parser.error("paired reports require at least two calls")
    run_id = approve(args.config, args.sha256, args.timeout) if args.action == "approve" else args.run_id
    folder, bundle = analyze(run_id, args.question, previous=args.previous, team_name=args.team,
                             model=limits.model if limits else None, limits=limits, paired=args.paired)
    print(folder / "report.md")
    for arm, result in bundle["analysis"].items():
        print(arm, result["status"])
    if any(row["status"] != "DRAFT" for row in bundle["analysis"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

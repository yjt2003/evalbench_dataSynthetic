"""Run a single planning arm, or aggregate trials against an operator-supplied target."""
import argparse
import asyncio
import hashlib
import json
import os
from collections import defaultdict
from pathlib import Path
from uuid import UUID

from . import agent, experiment, narrative
from .contracts import INSTRUCTION, Proposal
from .data import load_dataset
from .planning import Limits, Meter, StopPlanning, preflight, reason

DIRECT = """Translate the request into a JSON object with exactly retrievers (array of
bm25, minilm, hybrid or their _scoped variants), k (positive integer), and primary
(precision, recall, mrr or ndcg). Return {} when the request cannot be fulfilled."""


async def prepare(reference, request, arm, model=None, limits=None):
    if arm not in {"manual", "direct", "agent"}:
        raise ValueError("unknown arm")
    if arm != "manual":
        if not limits or model is None:
            raise ValueError("expected model and budget")
        if isinstance(model, str) and (model == "offline-script" or os.getenv("RETRIEVAL_OFFLINE") == "1"):
            raise StopPlanning("OFFLINE")
        preflight(request, model if isinstance(model, str) else model.model, limits)
    expected = experiment.ExperimentSpec.parse_yaml(reference.read_text(encoding="utf8"))
    planner = agent.Planner(expected.dataset, expected.name)
    expected.check(load_dataset(planner.path)[3])
    mode = "manual" if arm == "manual" else "provider" if isinstance(model, str) else "fixture"
    prompt = {"agent": INSTRUCTION, "direct": DIRECT, "manual": ""}[arm]
    trial = dict(arm=arm, mode=mode, expected_sha256=experiment.spec_digest(expected.model_dump()),
                 instruction_sha256=hashlib.sha256(prompt.encode()).hexdigest())
    name = "offline-review" if arm == "manual" else limits.model
    try:
        if arm == "manual":
            planner.review(expected)
        elif arm == "direct":
            # No tool exposure. The same local validators check the returned object.
            meter = Meter(limits, require_usage=True)
            counts = planner.inspect_dataset()
            try:
                data = await narrative.generate(model, meter, DIRECT, dict(request=request, counts=counts))
            finally:
                planner.usage = meter.summary()
            args = Proposal.model_validate(data)
            if "error" in planner.propose_experiment(**args.model_dump()):
                raise ValueError("rejected proposal")
        else:
            await agent.plan(planner, request, model, limits=limits)
    except Exception as exc:
        return planner.write_trace(name, request, status="NO_PROPOSAL", reason=reason(exc), trial=trial)
    config, _ = planner.save(name, request, trial=trial)
    return config.parent


def measure(key):
    folder = agent.PLANS / str(UUID(key))
    trace = json.loads((folder / "trace.json").read_text(encoding="utf8"))
    trial = trace["trial"]
    usage = trace.get("usage", {})
    proposed = trace["status"] == "PROPOSED"
    row = dict(id=folder.name, arm=trial["arm"], mode=trial["mode"], model=trace["model"],
               request=trace["request_sha256"], expected=trial["expected_sha256"],
               status=trace.get("reason", trace["status"]), proposed=proposed, exact=False,
               calls=len(usage.get("calls", [])), tokens=usage.get("reported_tokens"),
               elapsed_ms=usage.get("elapsed_ms"), verified=False, run_id=None,
               rejected=any("rejection" in event for event in trace["events"]))
    if not proposed:
        return row
    config = folder / "experiment.yaml"
    raw = config.read_text(encoding="utf8")
    digest = hashlib.sha256(raw.encode()).hexdigest()
    if digest != trace["sha256"]:
        raise ValueError("trial configuration changed")
    spec = experiment.ExperimentSpec.parse_yaml(raw)
    agent.check_trace(spec, trace)
    row["exact"] = experiment.spec_digest(spec.model_dump()) == row["expected"]
    run_id = experiment.key_id(agent.approval_key(config, digest))
    path = experiment.run_path(run_id)
    if (path / "manifest.json").is_file():
        row["run_id"] = run_id
        record = experiment.read_run(run_id)
        row["execution"] = record["state"]
        if record["state"] == "COMPLETED":
            agent.replay(run_id)
            link = json.loads((path / "agent.json").read_text(encoding="utf8"))
            if link["trace"] != trace:
                raise ValueError("trial trace changed since approval")
            row["verified"] = True
    return row


def summarize(keys):
    trials = [measure(key) for key in keys]
    if not trials or len({r["id"] for r in trials}) != len(trials):
        raise ValueError("expected distinct trials")
    if len({(r["request"], r["expected"]) for r in trials}) != 1:
        raise ValueError("compare one fixed request and reference at a time")
    groups = defaultdict(list)
    for row in trials:
        groups[(row["arm"], row["mode"], row["model"])].append(row)
    summary = []
    for (arm, mode, model), rows in groups.items():
        summary.append(dict(arm=arm, mode=mode, model=model, trials=len(rows),
                            proposed=sum(r["proposed"] for r in rows), exact=sum(r["exact"] for r in rows),
                            verified=sum(r["verified"] for r in rows),
                            exact_and_verified=sum(r["exact"] and r["verified"] for r in rows),
                            rejected=sum(r["rejected"] for r in rows),
                            recovered_exact=sum(r["rejected"] and r["exact"] for r in rows),
                            calls=sum(r["calls"] for r in rows),
                            tokens=sum(r["tokens"] for r in rows) if all(
                                r["tokens"] is not None for r in rows) else None))
    return dict(summary=summary, trials=trials)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("prepare")
    run.add_argument("--reference", type=Path, required=True)
    run.add_argument("--arm", choices=("manual", "direct", "agent"), required=True)
    run.add_argument("--request", required=True)
    run.add_argument("--budget", type=Path)
    commands.add_parser("summarize").add_argument("ids", nargs="+")
    args = parser.parse_args()
    if args.command == "summarize":
        print(json.dumps(summarize(args.ids), indent=2))
        return
    if bool(args.budget) != (args.arm != "manual"):
        parser.error("supply a model budget only for direct and agent arms")
    limits = Limits.load(args.budget) if args.budget else None
    folder = asyncio.run(prepare(args.reference, args.request, args.arm,
                                 limits.model if limits else None, limits))
    print(folder)
    row = measure(folder.name)
    print(json.dumps(row))
    if row["proposed"]:
        raw = (folder / "experiment.yaml").read_text(encoding="utf8")
        print(raw, "SHA256", hashlib.sha256(raw.encode()).hexdigest())
    else:
        print(agent.FOLLOW_UP.get(row["status"], "No proposal"))


if __name__ == "__main__":
    main()

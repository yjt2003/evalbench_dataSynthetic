"""Recheck existing pilot results and exercise local planning without any provider."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from . import dashboard, probe, sandbox, synthetic
from .agent import POLICY_VERSION
from .analysis import verify
from .experiment import ExperimentSpec, now, read_run, run_path


def check_run(name, key):
    config = Path("experiments") / f"{name}.yaml"
    raw = config.read_text(encoding="utf8")
    digest = hashlib.sha256(raw.encode()).hexdigest()
    spec = ExperimentSpec.parse_yaml(raw)
    record = read_run(key)
    if record["spec"] != spec.model_dump() or record["source"].get("sha256") != digest:
        raise ValueError(f"{name} run does not match pinned configuration")
    verify(record, run_path(key))
    if not record.get("artifact_sha256"):
        raise ValueError("need a run with artifact digests")
    with TemporaryDirectory() as folder:
        sandbox.stage(config, digest, Path(folder))
    result = dict(run_id=key, dataset_sha256=spec.sha256, config_sha256=digest,
                  scores=record["primary_scores"], primary=record["primary_metric"],
                  commit=record.get("commit"), dirty=record.get("dirty"))
    if name in ("hybrid-v2", "hybrid-large"):
        root = Path(spec.dataset).parent
        splits = synthetic.audit(root)["splits"]
        result["text_checks"] = {key: row["visible_text_check"] for key, row in splits.items()}
        result["review"] = synthetic.review_status(root, root / "review.csv")
    return result


def suite_ids(batch):
    path = Path("results/acceptance") / str(UUID(batch)) / "acceptance.json"
    receipt = json.loads(path.read_text(encoding="utf8"))
    if (receipt.get("mode") != "full" or receipt.get("state") != "PASSED"
            or [row["config"] for row in receipt["runs"]] != ["hybrid-v2", "hybrid-large"]
            or not all(row.get("verified") is True for row in receipt["runs"])):
        raise ValueError("expected a passed full acceptance batch")
    return {row["config"]: row["run_id"] for row in receipt["runs"]}


def check(folder, batch, external):
    folder.mkdir(parents=True, exist_ok=False)
    output = folder / "readiness.json"
    receipt = dict(started=now(), policy_version=POLICY_VERSION, state="FAILED",
                   stage="inputs", live_provider="UNTESTED", approval="NOT_GRANTED", runs={})
    try:
        ids = suite_ids(batch)
        ids["cranfield"] = external
        for name, key in ids.items():
            receipt["stage"] = name
            receipt["runs"][name] = check_run(name, key)
        reviews = [row["review"] for row in receipt["runs"].values() if "review" in row]
        receipt["human_review"] = dict(pending=sum(r["pending"] for r in reviews),
                                       disagreements=sum(len(r["disagreements"]) for r in reviews))
        receipt["stage"] = "planning"
        cases = asyncio.run(probe.run())
        synthetic.dump(folder / "scenarios.json", cases)
        receipt["scenarios"] = {case["scenario"]: case["passed"] for case in cases}
        if not cases or not all(receipt["scenarios"].values()):
            raise ValueError("scripted planning regression failed")
        receipt["stage"] = "dashboard"
        dashboard.export(list(reversed(ids.values())), folder / "dashboard.html")
        receipt.update(state="OFFLINE_PASSED", stage="complete")
    except BaseException as exc:
        receipt["error"] = type(exc).__name__
        raise
    finally:
        receipt["finished"] = now()
        synthetic.dump(output, receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, help="UUID from retrieval.acceptance --full")
    parser.add_argument("--cranfield-run", required=True, help="UUID from experiments/cranfield.yaml")
    args = parser.parse_args()
    os.environ["RETRIEVAL_OFFLINE"] = "1"
    folder = Path("results/readiness") / str(uuid4())
    print(folder / "readiness.json", flush=True)
    print(check(folder, args.batch, args.cranfield_run)["state"])


if __name__ == "__main__":
    main()

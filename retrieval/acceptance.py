"""Reproducible offline acceptance on the bundled public synthetic fixtures."""
import argparse
import os
from pathlib import Path
from uuid import uuid4

from . import campus, dashboard, model, synthetic
from .__main__ import submit
from .agent import Planner
from .experiment import ExperimentSpec, now, run_path
from .report import write_report


def prepare(spec):
    root = Path(spec.dataset).parent
    if not root.exists():
        synthetic.build(root, 42, spec.version)
        synthetic.dump(root / "quality.json", synthetic.audit(root))
        synthetic.write_review(root)
    audit = synthetic.audit(root)
    spec.check(audit["splits"]["test"])
    return synthetic.review_status(root, root / "review.csv")


def accept(folder, full):
    """Run only repository fixtures. No approval is issued on behalf of a human."""
    folder.mkdir(parents=True, exist_ok=False)
    receipt = {"started": now(), "mode": "full" if full else "bm25",
               "state": "RUNNING", "runs": [], "stage": "preflight"}
    path = folder / "acceptance.json"

    def checkpoint(stage):
        receipt["stage"] = stage
        temp = path.with_suffix(".tmp")
        synthetic.dump(temp, receipt)
        temp.replace(path)

    checkpoint("preflight")
    try:
        if full:
            model.verify()
        configs = ["hybrid-v2", "hybrid-large"] if full else ["campus-bm25"]
        for name in configs:
            checkpoint("data:" + name)
            config = Path("experiments") / f"{name}.yaml"
            raw = config.read_text(encoding="utf8")
            spec = ExperimentSpec.parse_yaml(raw)
            version = campus.LARGE_VERSION if name == "hybrid-large" else campus.VERSION
            expected = "results/campus-large/test" if name == "hybrid-large" else "results/campus-v2/test"
            engines = ["bm25", "minilm", "hybrid"] if full else ["bm25"]
            if (spec.dataset != expected or spec.version != version or spec.retrievers != engines
                    or spec.primary != "ndcg" or spec.k != 3):
                raise ValueError(f"unexpected acceptance configuration: {name}")
            review = prepare(spec)
            planner = Planner(spec.dataset, spec.name)
            planner.review(spec)
            checkpoint("execution:" + name)
            snapshot = folder / config.name
            snapshot.write_text(raw, encoding="utf8")
            record = submit(config=snapshot, timeout=600)
            if record["spec"] != spec.model_dump():
                raise ValueError("executed spec differs from preflight")
            run_id = record["run_id"]
            entry = dict(config=name, run_id=run_id, dataset_sha256=spec.sha256,
                         review=review, primary_scores=record["primary_scores"])
            receipt["runs"].append(entry)
            checkpoint("verification:" + name)
            bundle = write_report(record, run_path(run_id), query="bm25 ndcg@3")
            if not bundle["measurements"]:
                raise ValueError("expected local metric evidence")
            entry["report"] = (run_path(run_id) / "report.md").as_posix()
            entry["evidence"] = (run_path(run_id) / "evidence.json").as_posix()
            entry["verified"] = True
        checkpoint("dashboard")
        dashboard.export([item["run_id"] for item in reversed(receipt["runs"])], folder / "dashboard.html")
        receipt.update(state="PASSED", stage="complete")
    except BaseException as exc:
        receipt.update(state="FAILED", error=type(exc).__name__)
        raise
    finally:
        receipt["finished"] = now()
        checkpoint(receipt["stage"])
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="Also require local MiniLM and large fixture")
    args = parser.parse_args()
    os.environ["RETRIEVAL_OFFLINE"] = "1"
    folder = Path("results/acceptance") / str(uuid4())
    print(folder, flush=True)
    result = accept(folder, args.full)
    print(result["state"], folder / "acceptance.json")


if __name__ == "__main__":
    main()

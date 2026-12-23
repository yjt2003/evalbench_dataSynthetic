import argparse
import csv
import hashlib
import json
import platform
import subprocess
from importlib.metadata import version
from pathlib import Path
from statistics import mean

import numpy as np

from . import campus, model
from .data import load_dataset
from .experiment import ExperimentSpec, Run, compare, read_run
from .metrics import evaluate
from .retrievers import BM25, MiniLM


def benchmark(docs, queries, labels, k, engines, groups=None, on_scoring=None):
    rows, rankings, summary, grouped = [], [], [], []
    ids = sorted(docs)
    predictions = {}
    for name, engine in engines.items():
        index = engine([docs[i] for i in ids])
        predictions[name] = {}
        for qid, text in queries.items():
            values = index.scores(text)
            if len(values) != len(ids) or not np.isfinite(values).all():
                raise ValueError(f"{name}: invalid scores for {qid}")
            # Stable sort breaks score ties by document ID.
            top = sorted(zip(ids, values), key=lambda x: -x[1])[:k]
            predictions[name][qid] = top
    if on_scoring:
        on_scoring()
    for name, predictions_by_id in predictions.items():
        scores = []
        for qid, top in predictions_by_id.items():
            metrics = evaluate([did for did, _ in top], labels[qid], k)
            scores.append(metrics)
            row = dict(model=name, query=qid, **metrics)
            if groups:
                row["group"] = groups[qid]
                row["hard_negative_at_1"] = int(labels[qid].get(top[0][0]) == 0)
            rows.append(row)
            for rank, (did, value) in enumerate(top, 1):
                pair = dict(model=name, query=qid, rank=rank, document=did,
                            score=float(value), grade=labels[qid].get(did, 0))
                if groups:
                    pair["judged"] = did in labels[qid]
                rankings.append(pair)
        summary.append(dict(model=name, **{
            key: mean(m[key] for m in scores) for key in scores[0]
        }))
        if groups:
            for group in sorted(set(groups.values())):
                subset = [r for r in rows if r["model"] == name and r["group"] == group]
                averages = {key: mean(r[key] for r in subset)
                            for key in [*scores[0], "hard_negative_at_1"]}
                grouped.append(dict(model=name, group=group, queries=len(subset), **averages))
    results = {"summary": summary, "per_query": rows, "rankings": rankings}
    if groups:
        results["by_group"] = grouped
    return results


def execute(run, config=None, dataset=None, k=None, approved_sha256=None):
    source = {"config": str(config)} if config else {"dataset": str(dataset or "datasets/synthetic_retrieval/v1"),
                                                     "k": 3 if k is None else k}
    if approved_sha256 is not None:
        source["approved_sha256"] = approved_sha256
    run.transition("VALIDATING", source=source)
    if approved_sha256 is not None and not config:
        raise ValueError("approval requires a configuration")
    if config:
        raw = config.read_text(encoding="utf8")
        source["sha256"] = hashlib.sha256(raw.encode()).hexdigest()
        if approved_sha256 is not None and source["sha256"] != approved_sha256:
            raise ValueError("configuration changed since review")
        spec = ExperimentSpec.parse_yaml(raw)
        (run.path / "experiment.yaml").write_text(raw, encoding="utf8")
    else:
        spec = ExperimentSpec(name="local", **source, retrievers=["bm25", "minilm"])
    docs, queries, labels, dataset = load_dataset(Path(spec.dataset))
    packages = ["numpy", "rank-bm25"]
    if "minilm" in spec.retrievers:
        packages.extend(["onnxruntime", "tokenizers"])
    manifest = {
        "python": platform.python_version(),
        "packages": {p: version(p) for p in packages},
    }
    if "minilm" in spec.retrievers:
        manifest.update(model=model.MODEL, revision=model.REVISION)
    if Path(".git").exists():
        manifest["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        manifest["dirty"] = bool(subprocess.check_output(["git", "status", "--porcelain"]))
    groups = None
    if dataset.get("generator") == "campus":
        _, metadata = campus.generate(dataset["split"], dataset["seed"])
        groups = {key: item["group"] for key, item in metadata.items()}
    run.ready(spec, dataset, **manifest)
    engines = {"bm25": BM25, "minilm": MiniLM}
    run.transition("RUNNING")
    results = benchmark(docs, queries, labels, spec.k,
                        {key: engines[key] for key in spec.retrievers}, groups,
                        on_scoring=lambda: run.transition("SCORING"))
    artifacts = []
    for name, rows in results.items():
        path = run.path / f"{name}.csv"
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        artifacts.append(path.name)
    primary = f"{spec.primary}@{spec.k}"
    run.transition("COMPLETED", summary=results["summary"], artifacts=artifacts,
                   primary_metric=primary,
                   primary_scores={row["model"]: row[primary] for row in results["summary"]})
    return run.record


def submit(**options):
    run = Run()
    print(run.path, flush=True)
    try:
        return execute(run, **options)
    except KeyboardInterrupt:
        run.transition("CANCELLED")
        raise
    except Exception as exc:
        run.transition("FAILED", error={"stage": run.record["state"],
                                        "type": type(exc).__name__, "message": str(exc)})
        raise


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--config", type=Path)
    mode.add_argument("--status", metavar="RUN_ID")
    mode.add_argument("--compare", nargs=2, metavar=("BASE", "NEW"))
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--k", type=int)
    args = parser.parse_args()
    if (args.config or args.status or args.compare) and (args.dataset or args.k is not None):
        parser.error("--dataset and --k are only available in direct mode")
    if args.status:
        print(json.dumps(read_run(args.status), indent=2))
    elif args.compare:
        print(json.dumps(compare(*(read_run(key) for key in args.compare)), indent=2))
    else:
        record = submit(config=args.config, dataset=args.dataset, k=args.k)
        print(*record["summary"], sep="\n")


if __name__ == "__main__":
    main()

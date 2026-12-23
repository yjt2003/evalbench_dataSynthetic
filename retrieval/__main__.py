import argparse
import csv
import json
import platform
import subprocess
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from statistics import mean
from uuid import uuid4

import numpy as np

from . import campus, model
from .data import load_dataset
from .metrics import evaluate
from .retrievers import BM25, MiniLM


def benchmark(docs, queries, labels, k, engines, groups=None):
    rows, rankings, summary, grouped = [], [], [], []
    ids = sorted(docs)
    for name, engine in engines.items():
        index = engine([docs[i] for i in ids])
        scores = []
        for qid, text in queries.items():
            values = index.scores(text)
            if len(values) != len(ids) or not np.isfinite(values).all():
                raise ValueError(f"{name}: invalid scores for {qid}")
            # Stable sort breaks score ties by document ID.
            top = sorted(zip(ids, values), key=lambda x: -x[1])[:k]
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("datasets/synthetic_retrieval/v1"))
    parser.add_argument("--k", type=int, default=3)
    args = parser.parse_args()
    docs, queries, labels, dataset = load_dataset(args.dataset)
    if not 1 <= args.k <= len(docs):
        parser.error("k must be between 1 and the corpus size")
    run = Path("results/retrieval") / str(uuid4())
    manifest = {
        "run_id": run.name, "started": datetime.now(timezone.utc).isoformat(),
        "dataset": dataset, "path": str(args.dataset), "k": args.k,
        "model": model.MODEL, "revision": model.REVISION, "python": platform.python_version(),
        "packages": {p: version(p) for p in ("numpy", "rank-bm25", "onnxruntime", "tokenizers")},
    }
    if Path(".git").exists():
        manifest["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        manifest["dirty"] = bool(subprocess.check_output(["git", "status", "--porcelain"]))
    groups = None
    if dataset.get("generator") == "campus":
        _, metadata = campus.generate(dataset["split"], dataset["seed"])
        groups = {key: item["group"] for key, item in metadata.items()}
    results = benchmark(docs, queries, labels, args.k, {"bm25": BM25, "minilm": MiniLM}, groups)
    run.mkdir(parents=True)
    for name, rows in results.items():
        with (run / f"{name}.csv").open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    manifest.update(finished=datetime.now(timezone.utc).isoformat(), summary=results["summary"])
    (run / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    print(run, *results["summary"], sep="\n")


if __name__ == "__main__":
    main()

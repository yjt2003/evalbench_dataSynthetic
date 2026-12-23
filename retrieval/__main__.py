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

from . import model
from .data import load_dataset
from .metrics import evaluate
from .retrievers import BM25, MiniLM


def benchmark(docs, queries, labels, k, engines):
    rows, rankings, summary = [], [], []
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
            rows.append(dict(model=name, query=qid, **metrics))
            for rank, (did, value) in enumerate(top, 1):
                rankings.append(dict(model=name, query=qid, rank=rank, document=did,
                                     score=float(value), grade=labels[qid].get(did, 0)))
        summary.append(dict(model=name, **{
            key: mean(m[key] for m in scores) for key in scores[0]
        }))
    return {"summary": summary, "per_query": rows, "rankings": rankings}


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
    results = benchmark(docs, queries, labels, args.k, {"bm25": BM25, "minilm": MiniLM})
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

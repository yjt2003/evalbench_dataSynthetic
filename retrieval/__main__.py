import argparse
import csv
import hashlib
import json
import platform
import subprocess
from functools import partial
from time import perf_counter
from importlib.metadata import version
from pathlib import Path

import numpy as np
from filelock import FileLock

from . import campus, model, recovery
from .analysis import artifact_hashes, verify
from .data import load_dataset
from .experiment import DENSE, ExperimentSpec, Run, compare, history, read_run
from .metrics import score_predictions
from .retrievers import BM25, MiniLM, Hybrid, Scoped, SCOPED_WEIGHTS


def benchmark(docs, queries, labels, k, engines, groups=None, on_scoring=None, progress=None):
    ids = sorted(docs)
    predictions = {}
    for name, engine in engines.items():
        index = None
        latencies = []
        index_ms = None
        predictions[name] = {}
        for qid, text in queries.items():
            if progress:
                cached = progress.get(name, qid, docs, k)
                if cached is not None:
                    predictions[name][qid] = cached
                    continue
            if index is None:
                start = perf_counter()
                index = engine([docs[i] for i in ids])
                index_ms = (perf_counter() - start) * 1000
            start = perf_counter()
            values = progress.query(index, name, qid, text) if progress else index.scores(text)
            if len(values) != len(ids) or not np.isfinite(values).all():
                raise ValueError(f"{name}: invalid scores for {qid}")
            # Stable sort breaks score ties by document ID.
            top = sorted(zip(ids, values), key=lambda x: -x[1])[:k]
            latencies.append((perf_counter() - start) * 1000)
            predictions[name][qid] = top
            if progress:
                progress.put(name, qid, top)
        if progress:
            progress.timings[name] = {
                "index_ms": index_ms, "fresh_queries": len(latencies),
                "p50_ms": float(np.percentile(latencies, 50)) if latencies else None,
                "p95_ms": float(np.percentile(latencies, 95)) if latencies else None,
            }
    if on_scoring:
        on_scoring()
    return score_predictions(predictions, labels, k, groups, progress)


def execute(run, progress, config=None, dataset=None, k=None, approved_sha256=None, parent=None):
    source = {"config": str(config)} if config else {"dataset": str(dataset or "datasets/synthetic_retrieval/v1"),
                                                     "k": 3 if k is None else k}
    if approved_sha256 is not None:
        source["approved_sha256"] = approved_sha256
    run.transition("VALIDATING", source=source, resumed_from=parent["run_id"] if parent else None)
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
    if DENSE.intersection(spec.retrievers):
        packages.extend(["onnxruntime", "tokenizers"])
    manifest = {
        "metric_revision": hashlib.sha256(Path(__file__).with_name("metrics.py").read_bytes()).hexdigest(),
        "retrieval_revision": recovery.retrieval_revision(),
        "python": platform.python_version(),
        "packages": {p: version(p) for p in packages},
    }
    if DENSE.intersection(spec.retrievers):
        manifest.update(model=model.MODEL, revision=model.REVISION)
    scoped = {name: SCOPED_WEIGHTS[name] for name in spec.retrievers if name in SCOPED_WEIGHTS}
    if scoped:
        manifest["scoped"] = dict(dense_weights=scoped, boost=2, normalization="minmax",
                                  features=["site", "period"], lexical="BM25Plus(delta=0)")
    if "hybrid" in spec.retrievers:
        manifest["fusion"] = {"method": "RRF", "offset": Hybrid.OFFSET, "ties": "mean rank"}
    if Path(".git").exists():
        manifest["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        manifest["dirty"] = bool(subprocess.check_output(["git", "status", "--porcelain"]))
    groups = None
    if dataset.get("generator") == "campus":
        _, metadata = campus.from_manifest(dataset)
        groups = {key: item["group"] for key, item in metadata.items()}
    if parent:
        recovery.validate_parent(parent, manifest, spec, dataset)
    run.ready(spec, dataset, **manifest)
    engines = {"bm25": BM25, "minilm": MiniLM, "hybrid": Hybrid}
    engines.update({name: partial(Scoped, dense_weight=w) for name, w in scoped.items()})
    run.transition("RUNNING")
    with progress.open(parent):
        results = benchmark(docs, queries, labels, spec.k,
                            {key: engines[key] for key in spec.retrievers}, groups,
                            on_scoring=lambda: run.transition("SCORING", **progress.stats()),
                            progress=progress)
    artifacts = []
    for name, rows in results.items():
        progress.check()
        path = run.path / f"{name}.csv"
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        artifacts.append(path.name)
    primary = f"{spec.primary}@{spec.k}"
    progress.check()
    run.transition("COMPLETED", summary=results["summary"], artifacts=artifacts,
                   artifact_sha256=artifact_hashes(run.path, artifacts),
                   primary_metric=primary,
                   primary_scores={row["model"]: row[primary] for row in results["summary"]})
    return run.record


def submit(*, key=None, resume=None, timeout=None, **options):
    if timeout is not None and (not np.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be finite and positive")
    if key is not None and (not options.get("config") or resume):
        raise ValueError("submission key requires a pinned YAML configuration")
    with recovery.parent_lock(resume):
        if resume:
            options = recovery.restart_inputs(resume)
        try:
            run = Run(key)
        except FileExistsError:
            if key is None:
                raise
            return recovery.previous_submission(key, options["config"], options.get("approved_sha256"))
        with FileLock(run.path / "active.lock"):
            print(run.path, flush=True)
            progress = recovery.Progress(run, timeout)
            run.record["timeout_seconds"] = timeout
            return _guarded_execute(run, progress, options)


def _guarded_execute(run, progress, options):
    try:
        return execute(run, progress, **options)
    except (KeyboardInterrupt, recovery.Cancelled):
        run.transition("CANCELLED", **progress.stats())
        raise
    except Exception as exc:
        stage = run.record["state"]
        run.transition("FAILED", **progress.stats(), error={
            "stage": stage, "type": type(exc).__name__, "message": str(exc),
            "category": recovery.classify(stage, exc),
        })
        raise


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--config", type=Path)
    mode.add_argument("--resume", metavar="RUN_ID")
    mode.add_argument("--cancel", metavar="RUN_ID")
    parser.add_argument("--key", help="Idempotency key for a YAML submission")
    parser.add_argument("--timeout", type=float, help="Cooperative time budget in seconds")
    mode.add_argument("--status", metavar="RUN_ID")
    mode.add_argument("--history", action="store_true")
    mode.add_argument("--compare", nargs=2, metavar=("BASE", "NEW"))
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--k", type=int)
    args = parser.parse_args()
    if args.key is not None and not args.config:
        parser.error("--key requires --config")
    if args.timeout is not None and (args.status or args.compare or args.cancel or args.history):
        parser.error("--timeout only applies to execution")
    if (args.config or args.status or args.compare or args.resume or args.cancel or args.history) and (
            args.dataset or args.k is not None):
        parser.error("--dataset and --k are only available in direct mode")
    if args.history:
        print(json.dumps(history(), indent=2, ensure_ascii=False))
    elif args.cancel:
        recovery.request_cancel(args.cancel)
    elif args.status:
        print(json.dumps(read_run(args.status), indent=2))
    elif args.compare:
        from .experiment import run_path
        records = [read_run(key) for key in args.compare]
        for key, record in zip(args.compare, records):
            verify(record, run_path(key))
        print(json.dumps(compare(*records), indent=2))
    else:
        record = submit(config=args.config, dataset=args.dataset, k=args.k,
                        key=args.key, resume=args.resume, timeout=args.timeout)
        print(record["run_id"])
        print(*record["summary"], sep="\n")


if __name__ == "__main__":
    main()

"""Offline replay of ranking metrics and paired comparison of campus services."""
import csv
import hashlib
import math
import random
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from statistics import mean, quantiles

from . import campus
from .data import load_dataset
from .experiment import ExperimentSpec, spec_digest
from .metrics import score_predictions


def rows_from(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def verify(record, folder):
    """Recompute grading and aggregation without invoking either retriever."""
    if record.get("state") != "COMPLETED" or record.get("run_id") != folder.name:
        raise ValueError("expected a completed run matching the artifact directory")
    spec = ExperimentSpec.model_validate(record["spec"])
    if record["spec_sha256"] != spec_digest(spec.model_dump()):
        raise ValueError("manifest spec digest mismatch")
    if spec.k != record["k"] or spec.dataset != record["path"]:
        raise ValueError("manifest inputs differ from spec")
    if record.get("primary_metric", f"{spec.primary}@{spec.k}") != f"{spec.primary}@{spec.k}":
        raise ValueError("primary metric differs from spec")
    source = record.get("source")
    if (not isinstance(source, dict) or not record.get("primary_metric")
            or ("config" in source) == ("dataset" in source)):
        raise ValueError("missing run provenance; replay with the current runner")
    if "config" in source:
        raw = (folder / "experiment.yaml").read_text(encoding="utf8")
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if (digest != source["sha256"] or source.get("approved_sha256", digest) != digest
                or ExperimentSpec.parse_yaml(raw) != spec):
            raise ValueError("configuration snapshot differs from reviewed spec")
    elif (source != {"dataset": spec.dataset, "k": spec.k}
          or (folder / "experiment.yaml").exists() or spec.sha256 is not None):
        raise ValueError("direct dataset source differs from run")
    docs, queries, labels, dataset = load_dataset(Path(record["path"]))
    spec.check(dataset)
    if dataset != record["dataset"]:
        raise ValueError("dataset snapshot mismatch")
    k = record["k"]
    predictions = {name: {qid: [] for qid in queries} for name in record["spec"]["retrievers"]}
    for row in rows_from(folder, "rankings"):
        did = row["document"]
        top = predictions[row["model"]][row["query"]]
        score = float(row["score"])
        if (did not in docs or not math.isfinite(score) or int(row["rank"]) != len(top) + 1
                or (top and (-score, did) < (-top[-1][1], top[-1][0]))):
            raise ValueError(f"invalid ranking for {row['query']}")
        top.append((did, score))
    if any(len(top) != k for model in predictions.values() for top in model.values()):
        raise ValueError("incomplete rankings")
    groups = None
    if dataset.get("generator") == "campus":
        _, metadata = campus.from_manifest(dataset)
        groups = {qid: item["group"] for qid, item in metadata.items()}
    results = score_predictions(predictions, labels, k, groups)
    if record["artifacts"] != [f"{name}.csv" for name in results]:
        raise ValueError("artifact list differs from expected tables")
    if "artifact_sha256" in record or "metric_revision" in record:
        if record.get("artifact_sha256") != artifact_hashes(folder, record["artifacts"]):
            raise ValueError("artifact digest differs from recorded result")
    if results["summary"] != record["summary"]:
        raise ValueError("manifest summary differs from rankings")
    primary = record.get("primary_metric")
    if primary and record["primary_scores"] != {r["model"]: r[primary] for r in results["summary"]}:
        raise ValueError("primary scores differ from rankings")
    for name, rows in results.items():
        expected = [{key: str(v) for key, v in row.items()} for row in rows]
        if rows_from(folder, name) != expected:
            raise ValueError(f"{name}.csv differs from recomputed results")


def artifact_hashes(folder, filenames):
    hashes = {}
    for name in filenames:
        with (folder / name).open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def paired_summary(record, rows):
    """Compare every pair, keeping repeated campus templates together."""
    names = [r["model"] for r in record["summary"]]
    return [line for baseline, target in combinations(names, 2)
            for line in _pair(record, rows, baseline, target)]


def _pair(record, rows, baseline, target):
    metric = record["primary_metric"]
    scores = {baseline: {}, target: {}}
    for row in rows:
        if row["model"] not in scores:
            continue
        values = scores[row["model"]]
        if row["query"] in values:
            raise ValueError("duplicate query in paired comparison")
        values[row["query"]] = float(row[metric])
    if (scores[baseline].keys() != scores[target].keys()
            or len(scores[baseline]) != record["dataset"]["queries"]):
        raise ValueError("paired query IDs do not match")
    delta = {qid: scores[target][qid] - value for qid, value in scores[baseline].items()}
    wins = sum(v > 0 for v in delta.values())
    losses = sum(v < 0 for v in delta.values())
    lines = [f"## 逐查询配对比较 · {target} / {baseline} · {metric}", "",
             f"{target} 减 {baseline} 的平均差为 {mean(delta.values()):+.4f}。"
             f"{target} 领先 {wins} 条，持平 {len(delta)-wins-losses} 条，落后 {losses} 条。", ""]
    for title, sign in [("提升", 1), ("下降", -1)]:
        items = sorted((sign * v, qid) for qid, v in delta.items() if sign * v > 0)
        if items:
            lines.append(f"- {title}最大的查询（最多 3 条） " + "、".join(
                f"{qid} ({sign * d:+.4f})" for d, qid in reversed(items[-3:])))
    dataset = record["dataset"]
    if dataset.get("generator") == "campus" and dataset["version"] in campus.LAYOUTS:
        _, queries = campus.from_manifest(dataset)
        clusters = defaultdict(list)
        for qid, diff in delta.items():
            clusters[queries[qid]["service"]].append(diff)
        if len({len(v) for v in clusters.values()}) != 1:
            raise ValueError("unbalanced campus service clusters")
        means = [mean(v) for v in clusters.values()]
        rng = random.Random(42)
        samples = [sum(rng.choices(means, k=len(means))) / len(means) for _ in range(2000)]
        cutoffs = quantiles(samples, n=40, method="inclusive")
        lines.extend(["", f"按 {len(means)} 个服务类别整组配对重采样，均值差的 95% 百分位区间为 "
                      f"[{cutoffs[0]:+.4f}, {cutoffs[-1]:+.4f}]（2000 次，种子 42）。"
                      "该区间仅描述改变服务类别组合时的波动，不能外推到真实用户。"])
    return lines + [""]

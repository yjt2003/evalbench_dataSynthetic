"""Recompute published experiment summaries from the checked-in, offline snapshots."""
import csv
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from retrieval import campus
from retrieval.analysis import verify
from retrieval.data import load_dataset
from retrieval.metrics import evaluate
from retrieval.ranking_audit import summarize
from retrieval.synthetic import audit

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "docs/reports"
RANKS = REPORTS / "retrieval-data"
CAMPUSES = {"scoped-large": "campus-large", "scoped-v2": "campus-v2"}


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t" if path.suffix == ".tsv" else ","))


def test_retrieval_snapshots(tmp_path, monkeypatch):
    # The saved manifests use paths relative to the original working directory.
    monkeypatch.chdir(tmp_path)
    for folder in CAMPUSES.values():
        audit(ROOT / "datasets" / folder)
        shutil.copytree(ROOT / "datasets" / folder / "test", Path("results") / folder / "test")
    runs = list(RANKS.glob("*/manifest.json"))
    assert len(runs) == 2
    for path in runs:
        verify(json.loads(path.read_bytes()), path.parent)


def test_ablation_scores():
    labels = {"cranfield": defaultdict(dict)}
    groups = {}
    for row in read(RANKS / "cranfield-qrels.tsv"):
        labels["cranfield"][row["query-id"]][row["corpus-id"]] = int(row["score"])
    for dataset, folder in CAMPUSES.items():
        _, _, labels[dataset], meta = load_dataset(ROOT / "datasets" / folder / "test")
        groups[dataset] = campus.from_manifest(meta)[1]

    scores = defaultdict(list)
    seen = defaultdict(set)
    for row in read(RANKS / "ablation-rankings.csv"):
        dataset, method, query = row["dataset"], row["method"], row["query"]
        queries = seen[dataset, method]
        assert query not in queries
        queries.add(query)
        top = [row[f"rank{i}"] for i in (1, 2, 3)]
        rel = labels[dataset][query]
        score = evaluate(top, rel, 3)
        score["hn"] = int(rel.get(top[0]) == 0)
        if dataset in groups:
            scores[dataset, method, groups[dataset][query]["group"]].append(score)
        scores[dataset, method, "all" if dataset in groups else "external"].append(score)
    assert len(seen) == 35
    for (dataset, _), queries in seen.items():
        assert queries == labels[dataset].keys()
    for row in read(REPORTS / "ranking-audit.csv"):
        key = row["dataset"], row["method"], row["group"]
        actual = summarize(*key, scores.pop(key))
        assert {k: str(v) for k, v in actual.items()} == row
    assert not scores


def test_planner_summary():
    cases = {r["trial"]: r for r in read(REPORTS / "planner-cases.csv")}
    trials = read(REPORTS / "planner-five-models.csv")
    summary = read(REPORTS / "planner-summary.csv")
    models = {r["model"] for r in summary}
    assert len(models) == len(summary) == 5
    assert len(cases) == 33 and len(trials) == 165
    assert {(r["model"], r["trial"]) for r in trials} == {
        (m, t) for m in models for t in cases
    }
    digests = {d: load_dataset(ROOT / "datasets" / d / "test")[3]["sha256"]
               for d in CAMPUSES.values()}
    for row in trials:
        case = cases[row["trial"]]
        assert row["scenario"] == row["trial"].split("-")[0]
        assert digests[row["dataset"]] == case["dataset_sha256"]
        for field in ("request", "expected_retrievers", "expected_k", "expected_metric"):
            assert row[field] == case[field]
        if row["status"] == "ERROR":
            assert row["result"] == "error" and not row["final_spec"]
        elif row["status"] == "PROPOSED":
            methods = case["expected_retrievers"].replace("|", ", ")
            expected = f"{methods} / K={case['expected_k']} / {case['expected_metric']}"
            assert row["result"] == ("pass" if methods and row["final_spec"] == expected else "fail")
        else:
            assert row["status"] == "NO_PROPOSAL" and not row["final_spec"]
            passed = not case["expected_k"] and row["reason"] != "PARALLEL_TOOLS"
            assert row["result"] == ("pass" if passed else "fail")

    for row in summary:
        runs = [r for r in trials if r["model"] == row["model"]]
        counts = Counter(r["result"] for r in runs)
        for col, result in (("passed", "pass"), ("failed", "fail"), ("errors", "error")):
            assert int(row[col]) == counts[result]
        assert int(row["completed"]) == len(runs)
        assert row["overall"] == f"{counts['pass']}/{len(runs)}"
        assert row["valid_only"] == f"{counts['pass']}/{len(runs) - counts['error']}"
        for col, prefix in (("explicit", ("A", "E")), ("missing", "B"), ("overreach", "C"),
                            ("boundary96", "D1"), ("duplicate", "D2")):
            subset = [r for r in runs if r["trial"].startswith(prefix)]
            assert row[col] == f"{sum(r['result'] == 'pass' for r in subset)}/{len(subset)}"
        assert int(row["exact_AE_before_final"]) == sum(
            int(r["exact_tool_input"]) for r in runs if r["trial"].startswith(("A", "E"))
        )
        for col in ("calls", "tokens"):
            assert int(row[col]) == sum(int(r[col]) for r in runs)
        assert float(row["mean_seconds"]) == round(mean(float(r["latency_ms"]) for r in runs) / 1000, 2)

    extra = read(REPORTS / "planner-oversized-k.csv")
    assert len(extra) == 15
    assert {(r["model"], r["trial"]) for r in extra} == {
        (m, f"D1-{i}") for m in models for i in range(1, 4)
    }
    assert all("K=10000," in r["request"] and r["documents"] == "96" for r in extra)
    assert all(cases[r["trial"]]["expected_k"] == "96" for r in extra)

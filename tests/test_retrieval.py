from math import log2
from pathlib import Path
from shutil import copytree

import pytest

from retrieval.__main__ import benchmark
from retrieval.data import load_dataset
from retrieval.metrics import evaluate
from retrieval.retrievers import BM25

ROOT = Path("datasets/synthetic_retrieval/v1")


def test_graded_relevance_with_cutoff():
    result = evaluate(["x", "a", "b"], {"a": 1, "b": 2}, 2)
    assert result == pytest.approx({
        "precision@2": .5, "recall@2": .5, "mrr@2": .5,
        "ndcg@2": (1 / log2(3)) / (3 + 1 / log2(3)),
    })


def test_empty_and_short_results():
    assert not any(evaluate([], {"a": 1}, 3).values())
    assert evaluate(["a"], {"a": 1}, 3)["precision@3"] == 1 / 3


@pytest.mark.parametrize("ranking,labels,k", [
    (["a", "a"], {"a": 1}, 2), ([], {}, 1), ([], {"a": 1}, 0)
])
def test_invalid_inputs(ranking, labels, k):
    with pytest.raises(ValueError):
        evaluate(ranking, labels, k)


@pytest.mark.parametrize("file,extra,reason", [
    ("corpus.jsonl", '{"_id":"D1","text":"another"}', "duplicate"),
    ("queries.jsonl", '{"_id":"Q9","text":"  "}', "missing"),
    ("qrels.tsv", "Q1\tD0\t1", "unknown"),
    ("qrels.tsv", "Q1\tD2\t1", "duplicate"),
    ("qrels.tsv", "Q1\tD3\t5", "invalid"),
])
def test_bad_dataset(tmp_path, file, extra, reason):
    root = copytree(ROOT, tmp_path / "data")
    with (root / file).open("a", encoding="utf8") as f:
        f.write(extra + "\n")
    with pytest.raises(ValueError, match=reason):
        load_dataset(root)


def test_repeatable_bm25():
    docs, queries, labels, manifest = load_dataset(ROOT)
    assert len(manifest["sha256"]) == 64
    args = docs, queries, labels, 3, {"bm25": BM25}
    result = benchmark(*args)
    assert result == benchmark(*args)
    assert len(result["rankings"]) == 24
    assert result["summary"][0]["recall@3"] == .75


def test_ties_and_macro_average():
    class Fake:
        def __init__(self, texts):
            assert texts == ["first", "second"]

        def scores(self, text):
            return [1, 1]

    result = benchmark({"B": "second", "A": "first"}, {"q": "x", "r": "y"},
                       {"q": {"A": 1}, "r": {"B": 1}}, 1, {"fake": Fake})
    assert result["summary"][0]["recall@1"] == .5
    assert all(r["document"] == "A" for r in result["rankings"])

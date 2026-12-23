import csv
import json

import pytest

from retrieval import blind, campus, crosscheck
from retrieval.__main__ import benchmark
from retrieval.data import load_dataset
from retrieval.synthetic import audit, build, check_overlap, write_review


def test_seeded_generation(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    for path in (first, second):
        build(path, 42)
        write_review(path)
    assert audit(first) == audit(second)
    assert (first / "review.csv").read_bytes() == (second / "review.csv").read_bytes()
    with (first / "review.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert {(r["split"], r["group"]) for r in rows} == {
        (s, g) for s in campus.SITES for g in campus.GROUPS
    }
    assert not any(r["human_grade"] for r in rows)
    with pytest.raises(FileExistsError):
        build(first, 17)
    assert campus.generate("dev", 17)[0] != campus.generate("dev", 42)[0]


def test_visible_text_independent_of_ids():
    docs = {"a": "Oak campus offers laptop loans in the morning at desk 200.",
            "b": "Oak campus offers laptop loans in the afternoon at desk 300.",
            "c": "Pine campus offers laptop loans in the afternoon at desk 400."}
    queries = {"q": "At Oak, I need a portable PC on loan. Which desk can help before noon?"}
    labels = {"q": {"a": 1, "b": 0}}
    assert crosscheck.check(docs, queries, labels)["unjudged"] == 1
    queries["q"] = queries["q"].replace("before", "after")
    with pytest.raises(ValueError, match="disagree"):
        crosscheck.check(docs, queries, labels)


def test_blind_review_omits_reference_labels(tmp_path):
    root = tmp_path / "data"
    build(root, 42)
    write_review(root)
    path = root / "blind.html"
    blind.export(root, root / "review.csv", path)
    raw = path.read_text(encoding="utf8")
    payload, _ = json.JSONDecoder().raw_decode(raw.split("const {version,rows}=")[1])
    assert len(payload["rows"]) == 36
    assert all(row["human_grade"] == "" and "grade" not in row for row in payload["rows"])
    with pytest.raises(FileExistsError):
        blind.export(root, root / "review.csv", path)


@pytest.mark.parametrize("split", ["dev", "test"])
def test_label_semantics(split):
    docs, queries = campus.generate(split, 42)
    for q in queries.values():
        labels = campus.judgments(docs, q)
        assert sum(labels.values()) == (2 if q["group"] == "multi" else 1)
        for did, d in docs.items():
            matches = (d["site"] == q["site"] and d["service"] == q["service"]
                       and q["period"] in (None, d["period"]))
            assert (labels.get(did) == 1) == matches
            if labels.get(did) == 0:
                assert d["service"] == q["service"]
                assert (d["site"] == q["site"]) != (q["period"] in (None, d["period"]))
        assert 0 in labels.values()


@pytest.mark.parametrize("change", ["flip", "remove", "group", "text"])
def test_corruption_rejected(tmp_path, change):
    root = tmp_path / "data"
    build(root, 42)
    dev = root / "dev"
    if change in ("flip", "remove"):
        path = dev / "qrels.tsv"
        rows = path.read_text().splitlines()
        i = next(i for i, line in enumerate(rows) if line.endswith("\t0"))
        if change == "flip":
            rows[i] = rows[i][:-1] + "1"
        else:
            rows.pop(i)
    else:
        path = dev / "queries.jsonl"
        rows = path.read_text().splitlines()
        record = json.loads(rows[0])
        record[change] = "changed"
        rows[0] = json.dumps(record)
    path.write_text("\n".join(rows) + "\n")
    with pytest.raises(ValueError, match="inconsistent"):
        load_dataset(dev)


@pytest.mark.parametrize("test", [{"id": "other"}, {"q": "Example  QUERY "}])
def test_leakage(test):
    with pytest.raises(ValueError, match="overlap"):
        check_overlap({"id": "example query"}, test)


def test_grouped_near_miss_excludes_unjudged():
    class Fixed:
        def __init__(self, texts):
            pass

        def scores(self, query):
            return [1, 0]

    results = benchmark({"a": "a", "b": "b"}, {"q": "x", "r": "y", "s": "z"},
                        {"q": {"a": 0, "b": 1}, "r": {"b": 1}, "s": {"a": 1}},
                        1, {"fixed": Fixed}, {"q": "hard", "r": "hard", "s": "easy"})
    easy, hard = results["by_group"]
    assert hard["hard_negative_at_1"] == .5
    assert hard["recall@1"] == 0
    assert easy["recall@1"] == 1
    assert [r["judged"] for r in results["rankings"]] == [True, False, True]


def test_human_review_counts_missing_and_disagreement(tmp_path):
    from retrieval.synthetic import review_status, review_pairs

    root = tmp_path / "campus"
    build(root, 42)
    write_review(root)
    file = root / "review.csv"
    initial = review_status(root, file)
    assert initial["pending"] == 36 and initial["agreement"] is None
    with file.open(encoding="utf-8-sig", newline="") as f:
        header, *rows = list(csv.reader(f))
    grades = [grade for _, grade in review_pairs(root)]
    rows[0][-2] = str(grades[0])
    rows[1][-2] = str(1 - grades[1])

    def save():
        with file.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([header, *rows])

    save()
    report = review_status(root, file)
    assert report["agreement"] == .5 and report["pending"] == 34
    assert report["disagreements"][0]["did"] == rows[1][3]
    rows.pop()
    save()
    with pytest.raises(ValueError, match="missing"):
        review_status(root, file)
    rows.append(rows[0])
    save()
    with pytest.raises(ValueError, match="repeated"):
        review_status(root, file)

from pathlib import Path

import pytest

from retrieval import experiment
from retrieval.__main__ import submit
from retrieval.experiment import ExperimentSpec, Run, compare, read_run


@pytest.fixture(autouse=True)
def local_history(monkeypatch, tmp_path):
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")


@pytest.mark.parametrize("change", [
    "k: 4", "unknown: true", "retrievers: [bm25, bm25]", "primary: map",
])
def test_ambiguous_or_unknown_config(change):
    text = Path("experiments/campus.yaml").read_text()
    key = change.split(":")[0]
    if key not in ("k", "unknown"):
        text = "\n".join(line for line in text.splitlines() if not line.startswith(key + ":"))
    with pytest.raises(ValueError):
        ExperimentSpec.parse_yaml(text + "\n" + change)


def test_validation_failure(tmp_path):
    cfg = tmp_path / "bad.yaml"
    cfg.write_text('name: v1\ndataset: datasets/synthetic_retrieval/v1\nversion: "1.0.0"\n'
                   'retrievers: [bm25]\nk: 3\nsha256: "' + "a" * 64 + '"')
    with pytest.raises(ValueError, match="sha256 mismatch"):
        submit(config=cfg)
    run = read_run(next(experiment.ROOT.iterdir()).name)
    assert run["state"] == "FAILED"
    assert run["error"]["stage"] == "VALIDATING"
    assert "summary" not in run


def test_interrupted_run(monkeypatch):
    def cancel(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr("retrieval.__main__.load_dataset", cancel)
    with pytest.raises(KeyboardInterrupt):
        submit()
    assert read_run(next(experiment.ROOT.iterdir()).name)["state"] == "CANCELLED"


def test_illegal_transitions():
    run = Run()
    with pytest.raises(ValueError):
        run.transition("COMPLETED")
    run.transition("FAILED")
    with pytest.raises(ValueError):
        run.transition("RUNNING")


def test_history_and_comparison(tmp_path):
    from retrieval.data import load_dataset

    dataset = Path("datasets/synthetic_retrieval/v1")
    digest = load_dataset(dataset)[3]["sha256"]
    cfg = tmp_path / "run.yaml"
    cfg.write_text(f'name: quick\ndataset: {dataset.as_posix()}\nversion: "1.0.0"\n'
                   f'retrievers: [bm25]\nk: 3\nsha256: "{digest}"\nprimary: recall')
    a, b = submit(config=cfg), submit(config=cfg)
    assert a["run_id"] != b["run_id"]
    assert a["spec_sha256"] == b["spec_sha256"]
    assert a["primary_scores"] == {"bm25": .75}
    assert read_run(a["run_id"]) == a
    assert [x["state"] for x in a["history"]] == [*experiment.NEXT, "COMPLETED"]
    assert not any(compare(a, b)["bm25"].values())
    for change in ({"k": 4}, {"state": "FAILED"}, {"dataset": {"sha256": "changed"}}):
        with pytest.raises(ValueError):
            compare(a, {**b, **change})

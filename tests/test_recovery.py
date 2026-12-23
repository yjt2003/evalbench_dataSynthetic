import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from filelock import FileLock

from retrieval import experiment, recovery
from retrieval.__main__ import submit
from retrieval.experiment import read_run, run_path
from retrieval.retrievers import BM25


@pytest.fixture(autouse=True)
def small_run(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    from retrieval.data import load_dataset

    digest = load_dataset(Path("datasets/synthetic_retrieval/v1"))[3]["sha256"]
    config = tmp_path / "test.yaml"
    config.write_text(f'name: demo\ndataset: datasets/synthetic_retrieval/v1\nversion: "1.0.0"\n'
                      f'sha256: "{digest}"\nk: 3\nretrievers: [bm25]\n')
    return config


def test_idempotency_and_conflict(small_run):
    first = submit(config=small_run, key="batch")
    assert submit(config=small_run, key="batch") == first
    small_run.write_text(small_run.read_text().replace("k: 3", "k: 2"))
    with pytest.raises(ValueError, match="different inputs"):
        submit(config=small_run, key="batch")
    assert len(list(experiment.ROOT.iterdir())) == 1


def interrupt(config, monkeypatch):
    original = BM25.scores
    calls = []

    def cancel(index, text):
        calls.append(text)
        run_id = next(experiment.ROOT.iterdir()).name
        if len(calls) == 3:
            recovery.request_cancel(run_id)
        return original(index, text)

    with monkeypatch.context() as patch:
        patch.setattr(BM25, "scores", cancel)
        with pytest.raises(recovery.Cancelled):
            submit(config=config)
    run_id = next(experiment.ROOT.iterdir()).name
    parent = read_run(run_id)
    assert parent["state"] == "CANCELLED" and parent["completed_queries"] == 3
    return run_id


def test_resume_skips_completed_and_matches_clean(small_run, monkeypatch):
    run_id = interrupt(small_run, monkeypatch)
    with FileLock(run_path(run_id) / "active.lock"):
        with pytest.raises(ValueError, match="still active"):
            submit(resume=run_id)
    resumed = submit(resume=run_id)
    assert resumed["resumed_from"] == run_id
    assert resumed["checkpoint_hits"] == 3 and resumed["completed_queries"] == 8
    assert read_run(run_id)["state"] == "CANCELLED"
    assert experiment.history()[0]["parent"] == run_id
    fresh = submit(config=small_run)
    for file in fresh["artifacts"]:
        assert (run_path(fresh["run_id"]) / file).read_bytes() == (
            run_path(resumed["run_id"]) / file).read_bytes()
    with pytest.raises(ValueError, match="only interrupted"):
        submit(resume=resumed["run_id"])


def test_corrupt_checkpoint(small_run, monkeypatch):
    run_id = interrupt(small_run, monkeypatch)
    with closing(sqlite3.connect(run_path(run_id) / "predictions.db")) as db:
        db.execute("UPDATE predictions SET data='[]'")
        db.commit()
    with pytest.raises(ValueError, match="checkpoint corrupted"):
        submit(resume=run_id)


def test_changed_code(small_run, monkeypatch):
    run_id = interrupt(small_run, monkeypatch)
    monkeypatch.setattr(recovery, "retrieval_revision", lambda: "different")
    with pytest.raises(ValueError, match="environment changed"):
        submit(resume=run_id)


def test_retry_is_bounded_and_recorded(small_run, monkeypatch):
    original = BM25.scores
    calls = []

    def flaky(index, text):
        calls.append(text)
        if len(calls) <= 2:
            raise TimeoutError()
        return original(index, text)

    monkeypatch.setattr(BM25, "scores", flaky)
    result = submit(config=small_run)
    assert len(calls) == 10
    assert [r["attempt"] for r in result["retries"]] == [1, 2]
    calls.clear()

    def unavailable(index, text):
        calls.append(text)
        raise ConnectionError()

    monkeypatch.setattr(BM25, "scores", unavailable)
    with pytest.raises(ConnectionError):
        submit(config=small_run)
    assert len(calls) == 3


def test_budget_and_resume(small_run):
    with pytest.raises(recovery.BudgetExceeded):
        submit(config=small_run, timeout=1e-10)
    run_id = next(experiment.ROOT.iterdir()).name
    assert read_run(run_id)["error"]["type"] == "BudgetExceeded"
    assert submit(resume=run_id)["state"] == "COMPLETED"

import pytest

from retrieval import experiment, team
from retrieval.__main__ import submit
from retrieval.agent import Planner
from retrieval.report import write_report
from retrieval.retrievers import BM25


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(team, "ROOT", tmp_path / "teams")
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    actor = ["a" * 64]
    monkeypatch.setattr(team, "identity", lambda: actor[0])
    team.initialize("one", 90)
    team.initialize("two", 30)
    team.grant("one", "b" * 64, "reviewer")
    team.grant("one", "c" * 64, "reader")
    planner = Planner("datasets/synthetic_retrieval/v1", "test")
    planner.inspect_dataset()
    planner.propose_experiment(["bm25"], 3, "recall")
    import yaml
    path = tmp_path / "input.yaml"
    path.write_text(yaml.safe_dump(planner.spec.model_dump()))
    return actor, path


def test_review_boundaries_and_report(workspace):
    actor, path = workspace
    run = submit(config=path)
    key = run["run_id"]
    card = team.propose("one", "evidence", key, "V1 smoke", "testing", paper="bm25")
    assert not team.records("one", "evidence")
    with pytest.raises(PermissionError):
        team.decide("one", card, "approved", "self")
    actor[0] = "b" * 64
    with pytest.raises(PermissionError):
        team.records("two", "evidence")
    assert len(team.records("one", "evidence", pending=True)) == 1
    team.decide("one", card, "approved", "independent check")
    assert not team.records("one", "evidence", dataset="unrelated")
    actor[0] = "c" * 64
    with pytest.raises(PermissionError):
        team.propose("one", "experience", key, "scope", "untrusted")
    folder = experiment.run_path(key)
    bundle = write_report(run, folder, query="BM25", team="one")
    assert bundle["reviewed"][0]["reviewer"] == "b" * 64
    assert "https://doi.org" in bundle["reviewed"][0]["text"]
    assert not (folder / "evidence.json").exists()
    assert (team.ROOT / "reports" / "one" / key / "report.md").exists()
    actor[0] = "b" * 64
    team.decide("one", card, "revoked", "scope revised")
    assert not team.records("one", "evidence")
    assert team.history("one")["retention_days"] == 90


def test_feedback_and_expiry(workspace, monkeypatch):
    actor, path = workspace
    with monkeypatch.context() as patch:
        def fail(self, text):
            raise ValueError("invalid scores")
        patch.setattr(BM25, "scores", fail)
        with pytest.raises(ValueError):
            submit(config=path)
    key = next(experiment.ROOT.iterdir()).name
    advice = team.triage("one", key)
    assert advice["state"] == "NEEDS_HUMAN" and "resume" not in advice["options"]
    fixed = submit(resume=key)
    with pytest.raises(ValueError, match="requires"):
        team.propose("one", "evidence", key, "bad", "failed")
    entry = team.propose("one", "experience", key, "test", "resolved", "resume", fixed["run_id"])
    actor[0] = "b" * 64
    team.decide("one", entry, "approved", "checked")
    assert team.statistics("one")["RETRIEVER/resume"]["completion_rate"] == 1
    assert not list(team.evidence("one", fixed["dataset"]["sha256"]))
    monkeypatch.setattr(team, "now", lambda: "2999-01-01")
    assert not team.records("one", "experience")


def test_researcher_needs_explicit_source(workspace):
    actor, path = workspace
    key = submit(config=path)["run_id"]
    team.grant("one", "d" * 64, "researcher")
    actor[0] = "d" * 64
    with pytest.raises(PermissionError):
        team.propose("one", "evidence", key, "test", "pilot")
    actor[0] = "a" * 64
    team.admit("one", key)
    actor[0] = "d" * 64
    assert team.propose("one", "evidence", key, "test", "pilot")


def test_reject_orphan_or_modified_source(workspace):
    actor, path = workspace
    run = submit(config=path)
    key = run["run_id"]
    with pytest.raises(ValueError):
        team.location("../two")
    with pytest.raises(ValueError):
        team.propose("one", "experience", key, "x", "api_key=test")
    entry = team.propose("one", "evidence", key, "x", "BM25")
    actor[0] = "b" * 64
    (experiment.run_path(key) / "summary.csv").write_text("changed")
    with pytest.raises(ValueError):
        team.decide("one", entry, "approved", "bad")
    team.decide("one", entry, "rejected", "changed")
    assert not team.records("one", "evidence")

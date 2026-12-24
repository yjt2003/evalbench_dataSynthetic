import numpy as np
import pytest

from retrieval import campus, experiment, synthetic
from retrieval.__main__ import submit
from retrieval.analysis import verify
from retrieval.probe import DATA
from retrieval.retrievers import Scoped, normalise, period
from retrieval.tune import sweep


def test_text_only_scope_handles_time_site_and_absent_constraints():
    texts = ["Pine campus offers laptop loans in the morning.",
             "Pine campus offers laptop loans in the afternoon.",
             "Maple campus offers laptop loans in the morning."]
    engine = Scoped(texts, dense_weight=0)
    assert engine.candidates("At Pine, help before noon?").tolist() == [True, False, False]
    assert engine.candidates("pine after noon").tolist() == [False, True, False]
    assert engine.candidates("At Pine, all time slots").tolist() == [True, True, False]
    assert engine.candidates("Maple in the afternoon").all()
    assert engine.candidates("Pine or Maple").all()
    assert period("morning and afternoon") is None
    assert period("morningstar") is None
    assert normalise(np.ones(5)).tolist() == [0] * 5
    assert np.argmax(engine.scores("At Pine, help after noon?")) == 1


def test_scoped_run_is_verified_and_domain_restricted(tmp_path, monkeypatch):
    from retrieval.agent import Planner
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    monkeypatch.setattr("retrieval.agent.PLANS", tmp_path / "agent")
    planner = Planner(DATA, "invalid")
    planner.inspect_dataset()
    assert "error" in planner.propose_experiment(["bm25_scoped"], 3, "ndcg")
    root = tmp_path / "campus"
    synthetic.build(root, 42, campus.VERSION)
    planner = Planner(root / "test", "scoped")
    planner.inspect_dataset()
    planner.propose_experiment(["bm25", "bm25_scoped"], 3, "ndcg")
    config, _ = planner.save("offline-draft")
    record = submit(config=config)
    verify(record, experiment.run_path(record["run_id"]))
    assert record["primary_scores"]["bm25_scoped"] > record["primary_scores"]["bm25"]
    with pytest.raises(ValueError, match="dev"):
        sweep(root / "test")

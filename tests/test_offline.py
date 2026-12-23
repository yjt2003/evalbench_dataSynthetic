import sys

import pytest

from retrieval import agent, experiment, model
from retrieval.__main__ import submit
from retrieval.report import render


def test_draft_and_report_without_model(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(model, "verify", lambda: pytest.fail("unexpected model load"))
    monkeypatch.setattr(sys, "argv", ["agent", "draft", "--name", "local", "--dataset",
                                      "datasets/synthetic_retrieval/v1", "--retrievers", "bm25",
                                      "--primary", "recall", "--k", "3"])
    agent.main()
    assert not experiment.ROOT.exists()
    path = next(agent.PLANS.glob("*/experiment.yaml"))
    record = submit(config=path)
    assert "onnxruntime" not in record["packages"]
    report = render(record, experiment.ROOT / record["run_id"])
    assert "0.7500" in report and "Q4, Q6" in report


def test_failed_report(tmp_path):
    error = {"stage": "VALIDATING", "type": "ValueError", "message": "k exceeds corpus size"}
    result = render({"run_id": "example", "state": "FAILED", "error": error}, tmp_path)
    assert "K 超过" in result and "总体指标" not in result

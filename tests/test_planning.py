import asyncio
import json
import sys

import pytest

from retrieval import agent, experiment, probe
from retrieval.planning import Limits, StopPlanning, preflight, reason


def test_scripted_provider_scenarios(tmp_path, monkeypatch):
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    results = asyncio.run(probe.run())
    assert len(results) == len(probe.SCENARIOS)
    assert not [r for r in results if not r["passed"]]
    assert not experiment.ROOT.exists() and not agent.PLANS.exists()
    usage = results[0]["usage"]
    assert usage["estimated_usd"] == pytest.approx(0.0003)
    assert usage["usage_complete"] and len(usage["calls"]) == 3


@pytest.mark.parametrize("change", [
    {"max_calls": 5}, {"timeout_seconds": float("nan")}, {"usd_per_million": 0},
    {"max_usd": 0.001}, {"max_output_tokens": "512"}, {"extra": True},
])
def test_invalid_limits(change):
    with pytest.raises(ValueError):
        Limits.model_validate({**Limits.load(probe.PROFILE).model_dump(), **change})


def test_preflight_does_not_run_provider(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    monkeypatch.setattr(agent, "plan", lambda *a, **kw: pytest.fail("contacted provider"))
    cmd = ["agent", "plan", "--name", "local", "--dataset", str(probe.DATA), "--model",
           "offline-script", "--budget", str(probe.PROFILE), "--dry-run", "--request", "BM25"]
    monkeypatch.setattr(sys, "argv", cmd)
    agent.main()
    assert not json.loads(capsys.readouterr().out)["provider_contacted"]
    assert not agent.PLANS.exists()
    cmd[-1] = "token=not_a_real_secret"
    with pytest.raises(SystemExit):
        agent.main()
    trace, = agent.PLANS.glob("*/trace.json")
    raw = trace.read_text()
    assert cmd[-1] not in raw and cmd[-1] not in capsys.readouterr().err
    assert json.loads(raw)["reason"] == "SENSITIVE_INPUT"
    assert not (trace.parent / "experiment.yaml").exists()


def test_model_binding_and_error_redaction():
    with pytest.raises(StopPlanning, match="MODEL_MISMATCH"):
        preflight("BM25", "unknown", Limits.load(probe.PROFILE))
    assert reason(Exception("private")) == "UNKNOWN"
    for status, label in [(401, "AUTH"), (429, "RATE_LIMIT"), (500, "PROVIDER")]:
        exc = RuntimeError("sensitive error")
        exc.status_code = status
        assert reason(exc) == label

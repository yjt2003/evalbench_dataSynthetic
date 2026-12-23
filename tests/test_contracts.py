import json
from pathlib import Path

import jsonschema
import pytest

from retrieval import agent, experiment
from retrieval.contracts import schemas, validate_call, validate_result
from retrieval.probe import compare_cases


def test_contracts_generated_and_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    schema = schemas()
    for name, value in schema.items():
        assert json.loads(Path(f"docs/contracts/{name}.json").read_text()) == value
    planner = agent.Planner("datasets/synthetic_retrieval/v1", "test")
    planner.inspect_dataset()
    planner.propose_experiment(["bm25"], 3, "ndcg")
    path, digest = planner.save("offline-draft")
    result = agent.approve_local(path, digest, 30)
    for value, name in [(result, "RunManifest"), (result["dataset"], "DatasetManifest"),
                        (result["spec"], "ExperimentSpec")]:
        jsonschema.validate(value, schema[name])
    key = result["run_id"]
    assert agent.replay(key)["replay"] == "MATCH"
    link = experiment.run_path(key) / "agent.json"
    data = json.loads(link.read_text())
    data["trace"]["events"] = []
    link.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="changed"):
        agent.replay(key)


def test_tool_boundary():
    for name, args in [("approve", {}), ("inspect_dataset", {"path": "other"}),
                       ("propose_experiment", dict(k=True, retrievers=["bm25"], primary="mrr"))]:
        with pytest.raises(ValueError):
            validate_call(name, args)
    with pytest.raises(ValueError):
        validate_result("inspect_dataset", dict(documents=1, queries=2, text="secret"))


def test_regression_diff():
    def case(name, ok):
        return dict(scenario=name, passed=ok, actual="OK" if ok else "FAIL", expected="OK",
                    usage=dict(calls=[], reported_tokens=0))
    delta = compare_cases([case("x", True), case("y", False), case("z", True)],
                          [case("x", False), case("y", True), case("n", True)])
    assert {k: v["status"] for k, v in delta.items()} == dict(
        x="regressed", y="improved", z="removed", n="added")

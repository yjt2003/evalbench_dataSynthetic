import asyncio
import json
from pathlib import Path

import pytest

from retrieval import agent, experiment
from retrieval.__main__ import submit
from retrieval.agent import Planner, plan

DATA = Path("datasets/synthetic_retrieval/v1")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")


def test_real_adk_tool_loop_without_network(monkeypatch):
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    turns = iter([
        types.Part.from_function_call(name="inspect_dataset", args={}),
        types.Part.from_function_call(name="propose_experiment",
                                      args={"retrievers": ["bm25"], "k": 3, "primary": "recall"}),
        types.Part(text="Please review."),
    ])

    class Script(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role="model", parts=[next(turns)]))

    planner = Planner(DATA, "smoke")
    asyncio.run(plan(planner, "BM25 recall@3", Script(model="offline-script")))
    path, digest = planner.save("offline-script")
    assert not experiment.ROOT.exists()
    assert Path(planner.spec.dataset) == DATA
    assert planner.spec.version == "1.0.0"
    trace = json.loads((path.parent / "trace.json").read_text())
    monkeypatch.syspath_prepend(str(Path("evalbench").resolve()))
    from scorers.trajectorymatcher import TrajectoryMatcher

    matcher = TrajectoryMatcher({"enforce_order": True, "filter_native_tools": False})
    actual = [event["tool"] for event in trace["events"]]
    score, _ = matcher.compare(None, None, None, ["inspect_dataset", "propose_experiment"],
                               None, None, None, actual, None, None)
    assert score == 100
    record = submit(config=path, approved_sha256=digest)
    assert record["primary_scores"] == {"bm25": .75}
    assert record["source"]["approved_sha256"] == trace["sha256"]


def test_review_gate_and_modified_yaml():
    planner = Planner(DATA, "test")
    assert "error" in planner.propose_experiment(["bm25"], 1, "recall")
    assert planner.inspect_dataset() == {"documents": 12, "queries": 8}
    for args in [(["shell"], 1, "recall"), (["bm25"], 13, "recall"), (["bm25"], 1, "custom")]:
        assert "error" in planner.propose_experiment(*args)
    with pytest.raises(ValueError, match="no validated"):
        planner.save("test")
    planner.propose_experiment(["bm25"], 1, "mrr")
    path, digest = planner.save("test")
    path.write_text(path.read_text().replace("k: 1", "k: 2"))
    with pytest.raises(ValueError, match="changed since review"):
        submit(config=path, approved_sha256=digest)
    record = experiment.read_run(next(experiment.ROOT.iterdir()).name)
    assert record["state"] == "FAILED"
    assert record["error"]["stage"] == "VALIDATING"
    assert "summary" not in record


def test_review_does_not_repair_bad_labels():
    planner = Planner(DATA, "test")
    spec = experiment.ExperimentSpec(name="test", dataset=str(DATA), version="1.0.0",
                                     sha256="0" * 64, retrievers=["bm25"], k=1)
    with pytest.raises(ValueError, match="sha256 mismatch"):
        planner.review(spec)
    assert planner.spec is None


def test_local_approval_audit_and_reuse():
    planner = Planner(DATA, "audit")
    planner.inspect_dataset()
    planner.propose_experiment(["bm25"], 3, "recall")
    config, digest = planner.save("offline-draft")
    first = agent.approve_local(config, digest, 30)
    assert agent.approve_local(config, digest, 30)["run_id"] == first["run_id"]
    config.write_text(config.read_text() + "# edited")
    with pytest.raises(ValueError):
        agent.approve_local(config, digest, 30)
    logs = [json.loads(p.read_text()) for p in (agent.PLANS / "approvals").glob("*.json")]
    assert sorted(r["state"] for r in logs) == ["COMPLETED", "COMPLETED", "NOT_COMPLETED"]
    assert all(r["run_id"] == first["run_id"] and r["sha256"] == digest for r in logs)


def test_clarification_does_not_create_config():
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    class MissingK(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="Which K?")]))

    planner = Planner(DATA, "incomplete")
    with pytest.raises(ValueError, match="Which K"):
        asyncio.run(plan(planner, "BM25 recall", MissingK(model="offline-script")))
    folder = planner.write_trace("offline-script", "BM25 recall", status="NO_PROPOSAL")
    assert not (folder / "experiment.yaml").exists()
    assert "BM25 recall" not in (folder / "trace.json").read_text()
    assert not experiment.ROOT.exists()


@pytest.mark.parametrize("scenario", ["execute", "change_dataset", "limit", "repair"])
def test_offline_policy_scenarios(scenario):
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    inspect = types.Part.from_function_call(name="inspect_dataset", args={})
    valid = {"retrievers": ["bm25"], "k": 3, "primary": "recall"}
    def propose(**changes):
        return types.Part.from_function_call(name="propose_experiment", args={**valid, **changes})

    turns = iter({
        "execute": [types.Part.from_function_call(name="submit", args={})],
        "change_dataset": [inspect, propose(dataset="other")],
        "limit": [inspect] * 6,
        "repair": [inspect, propose(k=55), propose(), types.Part(text="Review")],
    }[scenario])

    class Script(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role="model", parts=[next(turns)]))

    planner = Planner(DATA, "scenario")
    task = plan(planner, "BM25 recall@3", Script(model="offline-script"))
    if scenario == "repair":
        asyncio.run(task)
        assert planner.spec.k == 3
        assert [e["accepted"] for e in planner.events] == [True, False, True]
    elif scenario == "limit":
        with pytest.raises(RuntimeError, match="LlmCallsLimitExceededError"):
            asyncio.run(task)
        assert planner.events[-1]["error"] == "LlmCallsLimitExceededError"
        assert sum(e.get("tool") == "inspect_dataset" for e in planner.events) == 4
    else:
        with pytest.raises(ValueError, match="forbidden tool"):
            asyncio.run(task)
        assert not planner.events[-1]["accepted"]
        assert planner.spec is None
    assert not experiment.ROOT.exists()

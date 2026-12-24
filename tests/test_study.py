import asyncio
import json

import pytest
import yaml

from retrieval import agent, experiment, findings, narrative, study, trials
from retrieval.planning import Limits, StopPlanning
from retrieval.probe import DATA, PROFILE


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("RETRIEVAL_OFFLINE", "1")
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    spec = agent.Planner(DATA, "pilot")
    spec.inspect_dataset()
    spec.propose_experiment(["bm25"], 3, "ndcg")
    reference = tmp_path / "target.yaml"
    reference.write_text(yaml.safe_dump(spec.spec.model_dump()))
    return reference


def scripted(*messages):
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    turns = iter(messages)

    class Script(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            msg = next(turns)
            if isinstance(msg, tuple):
                part = types.Part.from_function_call(name=msg[0], args=msg[1])
            else:
                part = types.Part(text=msg)
            yield LlmResponse(content=types.Content(role="model", parts=[part]),
                              usage_metadata=types.GenerateContentResponseUsageMetadata(total_token_count=100))

    return Script(model="offline-script")


REQUEST = "compare bm25 with primary ndcg and k=3"
ARGS = {"retrievers": ["bm25"], "primary": "ndcg", "k": 3}
INSPECT = ("inspect_dataset", {})
PROPOSE = ("propose_experiment", ARGS)


def prepare(reference, arm="manual", *messages):
    model = scripted(*messages) if messages else None
    return asyncio.run(trials.prepare(reference, REQUEST, arm, model, Limits.load(PROFILE)))


def execute(folder):
    digest = json.loads((folder / "trace.json").read_text())["sha256"]
    return study.approve(folder / "experiment.yaml", digest, 30)


def test_fixed_request_end_to_end(setup):
    folders = [prepare(setup), prepare(setup, "direct", json.dumps(ARGS)),
               prepare(setup, "agent", INSPECT, PROPOSE, "done")]
    keys = [folder.name for folder in folders]
    assert not experiment.ROOT.exists()
    assert all(not row["verified"] for row in trials.summarize(keys)["trials"])
    ids = [execute(folder) for folder in folders]
    assert execute(folders[2]) == ids[2]
    summary = trials.summarize(keys)["summary"]
    assert [r["calls"] for r in summary] == [0, 1, 3]
    assert all(r["exact_and_verified"] == 1 for r in summary)
    assert len({experiment.read_run(key)["primary_scores"]["bm25"] for key in ids}) == 1
    reply = dict(hypothesis="可能有用词差异", test="固定文档后逐个改写查询", citations=["M1"])
    model = scripted(json.dumps(reply), json.dumps(dict(reply, citations=["M1", "K1"])))
    path, bundle = study.analyze(ids[2], "bm25", previous=[ids[0]], model=model,
                                 limits=Limits.load(PROFILE), paired=True)
    assert bundle["replay"] == "MATCH" and bundle["mode"] == "fixture"
    assert bundle["usage"]["reported_tokens"] == 200
    assert bundle["sources"]["K1"]["source"].endswith("summary.csv")
    assert [r["status"] for r in bundle["analysis"].values()] == ["DRAFT", "DRAFT"]
    assert "可能有用词差异" in (path / "report.md").read_text(encoding="utf8")
    assert bundle["request_sha256"] and bundle["trace_sha256"] and bundle["approved_sha256"]
    assert "Where can I" not in json.dumps(findings.model_context(bundle["facts"], {}))
    assert "query_text" not in json.dumps(findings.model_context(bundle["facts"], {}))
    with pytest.raises(ValueError, match="distinct"):
        trials.summarize([keys[0]] * 2)


def test_clarify_repair_and_mismatch(setup):
    bad = ("propose_experiment", dict(ARGS, k=9999))
    stopped = prepare(setup, "agent", INSPECT, bad, "CLARIFY_K")
    assert not (stopped / "experiment.yaml").exists()
    assert trials.measure(stopped.name)["status"] == "CLARIFY_K"
    fixed = prepare(setup, "agent", INSPECT, bad, PROPOSE, "done")
    assert trials.summarize([fixed.name])["summary"][0]["recovered_exact"] == 1
    wrong = prepare(setup, "direct", json.dumps(dict(ARGS, k=2)))
    assert not trials.measure(wrong.name)["exact"]
    with pytest.raises(ValueError, match="differs from reference"):
        execute(wrong)
    silent = prepare(setup, "agent", INSPECT, ("propose_experiment", dict(ARGS, k=2)), "done")
    assert trials.measure(silent.name)["status"] == "CLARIFY_K"
    assert not experiment.ROOT.exists()


def test_tamper_before_and_after_approval(setup):
    folder = prepare(setup)
    with pytest.raises(ValueError, match="changed"):
        study.approve(folder / "experiment.yaml", "0" * 64, 10)
    assert not experiment.ROOT.exists()
    key = execute(folder)
    _, bundle = study.analyze(key, "bm25")
    counts = bundle["facts"]["M1"]["counts"]
    assert sum(counts.get(k, 0) for k in ["miss", "late_hit", "first_hit"]) == 8
    assert counts.get("explicit_negative", 0) == 0
    with pytest.raises(StopPlanning, match="OFFLINE"):
        study.analyze(key, "bm25", model="online", limits=Limits.load(PROFILE))
    with pytest.raises(ValueError, match="another run"):
        study.analyze(key, "bm25", previous=[key])
    (experiment.run_path(key) / "rankings.csv").write_text("tampered")
    with pytest.raises(ValueError):
        study.analyze(key, "bm25")


def test_citations_fail_closed(setup):
    key = execute(prepare(setup))
    reply = dict(hypothesis="possible cause", test="try another run", citations=["M1", "K999"])
    path, bundle = study.analyze(key, "bm25", model=scripted(json.dumps(reply)), limits=Limits.load(PROFILE))
    assert bundle["analysis"]["rag"]["status"] == "INVALID_COMMENTARY"
    assert "possible cause" not in (path / "study.json").read_text(encoding="utf8")
    for refs in (["M1"], ["K1"], ["M1", "M1", "K1"]):
        with pytest.raises(ValueError):
            narrative.validate(dict(reply, citations=refs), {"M1": {}, "K1": {}})

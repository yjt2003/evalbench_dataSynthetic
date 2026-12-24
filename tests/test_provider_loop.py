"""Exercise the optional SDK and ADK adapters with HTTP intercepted in memory."""
import asyncio
import json

import pytest

from retrieval import agent, experiment, study
from retrieval.planning import Limits
from retrieval.probe import DATA


def test_openai_protocol_through_approved_report(monkeypatch, tmp_path):
    openai = pytest.importorskip("openai")
    if openai.__version__.startswith("2."):
        import httpx
    else:
        import httpx2 as httpx
    from google.adk.integrations.openai import _openai_llm

    monkeypatch.setenv("RETRIEVAL_OFFLINE", "0")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    monkeypatch.setattr(agent, "PLANS", tmp_path / "plans")
    model = "gpt-5.4-nano"
    limits = Limits(model=model, usd_per_million=1, max_usd=0.1)
    calls = []

    async def intercept(request):
        assert request.url.host == "provider.invalid"
        body = json.loads(request.content)
        assert body["model"] == model and body["max_completion_tokens"] == limits.max_output_tokens
        calls.append(body)
        idx = len(calls)
        msg = dict(role="assistant", content=None)
        if idx <= 2:
            name, args = ("inspect_dataset", {}) if idx == 1 else (
                "propose_experiment", dict(retrievers=["bm25"], k=3, primary="ndcg"))
            msg["tool_calls"] = [dict(id=f"call_{idx}", type="function",
                                      function=dict(name=name, arguments=json.dumps(args)))]
        elif idx == 3:
            msg["content"] = "Ready for review"
        else:
            assert not body.get("tools")
            assert "Where can I borrow laptops?" not in str(body)
            msg["content"] = json.dumps(dict(hypothesis="词汇差异可能影响匹配", test="使用同义改写复测",
                                             citations=["M1", "K1"]))
        return httpx.Response(200, request=request, json={
            "id": f"completion_{idx}", "model": model, "created": 1234567890, "object": "chat.completion",
            "choices": [dict(index=0, message=msg, finish_reason="tool_calls" if idx <= 2 else "stop")],
            "usage": dict(prompt_tokens=60, completion_tokens=40, total_tokens=100),
        })

    def client(**kwargs):
        transport = httpx.MockTransport(intercept)
        return openai.AsyncOpenAI(**kwargs, max_retries=0, http_client=httpx.AsyncClient(
            transport=transport, trust_env=False))

    monkeypatch.setattr(_openai_llm, "AsyncOpenAI", client)
    planner = agent.Planner(DATA, "protocol")
    request = "Run BM25 with K=3 and primary ndcg"
    asyncio.run(agent.plan(planner, request, model, limits=limits))
    path, digest = planner.save(model, request)
    assert len(calls) == 3 and not experiment.ROOT.exists()
    assert planner.usage["reported_tokens"] == 300
    key = study.approve(path, digest, 20)
    _, bundle = study.analyze(key, "bm25", model=model, limits=limits)
    assert bundle["replay"] == "MATCH" and bundle["analysis"]["rag"]["status"] == "DRAFT"
    assert len(calls) == 4 and bundle["usage"]["reported_tokens"] == 100

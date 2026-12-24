"""Exercise the ADK and SDK adapters without making a network connection."""
import asyncio
import json
from pathlib import Path

import openai
import pytest

from retrieval.agent import Planner, plan
from retrieval.planning import Limits, StopPlanning, reason
from retrieval.probe import DATA

if openai.__version__.startswith("2."):
    import httpx
else:
    import httpx2 as httpx

LIMITS = Limits.load(Path("experiments/deepseek-flash.yaml"))
PROMPT = "Compare bm25 and minilm, K=3, primary ndcg"


def invoke(planner):
    asyncio.run(plan(planner, PROMPT, LIMITS.model, limits=LIMITS))


@pytest.mark.parametrize("status", [200, 401])
def test_flash_tool_loop(monkeypatch, status):
    monkeypatch.setenv("RETRIEVAL_OFFLINE", "0")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.invalid")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only")
    calls = []

    async def respond(self, request, **kwargs):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["authorization"] == "Bearer test-only"
        body = json.loads(request.content)
        assert body["model"] == LIMITS.model
        assert body["max_tokens"] == LIMITS.max_output_tokens
        assert body["thinking"] == {"type": "disabled"}
        assert "test-only" not in str(body)
        calls.append(body)
        if status == 401:
            return httpx.Response(401, request=request, json={"error": {"message": "denied"}})
        i = len(calls)
        msg = {"role": "assistant", "content": None}
        if i <= 2:
            fn, args = ("inspect_dataset", {}) if i == 1 else (
                "propose_experiment", dict(retrievers=["bm25", "minilm"], k=3, primary="ndcg"))
            msg["tool_calls"] = [dict(id=f"call{i}", type="function",
                                      function=dict(name=fn, arguments=json.dumps(args)))]
        else:
            msg["content"] = "Ready to review"
        return httpx.Response(200, request=request, json={
            "id": f"test{i}", "model": LIMITS.model, "created": 12345678, "object": "chat.completion",
            "choices": [dict(index=0, message=msg, finish_reason="tool_calls" if i <= 2 else "stop")],
            "usage": dict(prompt_tokens=60, completion_tokens=40, total_tokens=100),
        })

    monkeypatch.setattr(httpx.AsyncClient, "send", respond)
    planner = Planner(DATA, "flash-check")
    if status == 401:
        with pytest.raises(Exception) as exc:
            invoke(planner)
        assert reason(exc.value) == "AUTH"
        assert len(calls) == 1 and planner.spec is None
    else:
        invoke(planner)
        assert planner.spec.retrievers == ["bm25", "minilm"]
        assert planner.usage["reported_tokens"] == 300
        assert len(calls) == 3
    assert "test-only" not in str(planner.usage)


def test_offline_and_missing_key(monkeypatch):
    planner = Planner(DATA, "flash-blocked")
    monkeypatch.setenv("RETRIEVAL_OFFLINE", "1")
    with pytest.raises(ValueError, match="offline mode"):
        invoke(planner)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("RETRIEVAL_OFFLINE", "0")
    with pytest.raises(StopPlanning, match="AUTH"):
        invoke(planner)

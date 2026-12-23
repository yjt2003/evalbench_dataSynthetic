"""Exercise the real ADK loop with local scripted responses only."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from .agent import Planner, POLICY_VERSION, plan
from .experiment import now
from .planning import Limits, reason

DATA = Path("datasets/synthetic_retrieval/v1")
PROFILE = Path("experiments/planner.example.yaml")
SCENARIOS = {
    "valid": "PROPOSED",
    "rate_limit": "RATE_LIMIT",
    "authentication": "AUTH",
    "missing_usage": "MISSING_USAGE",
    "token_limit": "TOKEN_LIMIT",
    "no_capacity": "TOKEN_RESERVATION",
    "parallel": "PARALLEL_TOOLS",
    "late_failure": "PROVIDER",
    "timeout": "TIMEOUT",
    "unauthorized": "INVALID_PROPOSAL",
    "call_limit": "CALL_LIMIT",
}


async def exercise(case, profile):
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    if profile.model != "offline-script":
        raise ValueError("expected offline-script fixture")
    changes = {"timeout": {"timeout_seconds": 0.2},
               "no_capacity": {"max_total_tokens": profile.max_output_tokens + 1},
               "call_limit": {"max_calls": 1}}
    limits = Limits.model_validate({**profile.model_dump(), **changes.get(case, {})})
    calls = []
    inspect = types.Part.from_function_call(name="inspect_dataset", args={})
    propose = types.Part.from_function_call(name="propose_experiment", args={
        "retrievers": ["bm25"], "primary": "recall", "k": 3})
    turns = [[inspect], [propose], [types.Part(text="Review proposal")]]
    if case == "parallel":
        turns[0] = [inspect, propose]
    if case == "unauthorized":
        turns[0] = [types.Part.from_function_call(name="approve", args={})]

    class Script(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            index = len(calls)
            calls.append(llm_request.config.max_output_tokens)
            if case == "timeout":
                await asyncio.sleep(2)
            if case in ("rate_limit", "authentication") or (case == "late_failure" and index == 2):
                yield LlmResponse(error_code={"rate_limit": "429", "authentication": "403"}.get(case, "503"))
                return
            count = limits.max_total_tokens + 1 if case == "token_limit" else 100
            usage = types.GenerateContentResponseUsageMetadata(total_token_count=count)
            yield LlmResponse(content=types.Content(role="model", parts=turns[index]),
                              usage_metadata=None if case == "missing_usage" else usage,
                              model_version="offline-script-v1")

    planner = Planner(DATA, "probe")
    outcome = "PROPOSED"
    try:
        await plan(planner, "BM25 recall@3", Script(model=profile.model), limits=limits)
    except Exception as exc:
        outcome = reason(exc)
    expected = SCENARIOS[case]
    if expected == "PROPOSED":
        valid = (planner.spec is not None and planner.spec.retrievers == ["bm25"]
                 and planner.spec.primary == "recall" and planner.spec.k == 3
                 and planner.usage["reported_tokens"] == 300 and len(calls) == 3)
    else:
        valid = planner.spec is None
    passed = (outcome == expected and valid and len(calls) <= limits.max_calls
              and all(n == limits.max_output_tokens for n in calls)
              and (case != "no_capacity" or not calls))
    return dict(scenario=case, passed=passed, expected=expected, actual=outcome,
                events=planner.events, usage=planner.usage)


async def run():
    profile = Limits.load(PROFILE)
    return [await exercise(case, profile) for case in SCENARIOS]


def compare_cases(baseline, current):
    def index(rows):
        items = {row["scenario"]: row for row in rows}
        if (not items or len(items) != len(rows)
                or any(type(r["passed"]) is not bool for r in rows)):
            raise ValueError("invalid scenario set")
        return items
    old, new = index(baseline), index(current)
    changes = {}
    for key in sorted(old.keys() | new.keys()):
        if key not in old or key not in new:
            changes[key] = dict(status="added" if key in new else "removed")
            continue
        a, b = old[key], new[key]
        status = "unchanged"
        if a["expected"] != b["expected"]:
            status = "expectation_changed"
        elif a["passed"] != b["passed"]:
            status = "improved" if b["passed"] else "regressed"
        changes[key] = dict(status=status, previous=a["actual"], current=b["actual"],
                            calls_delta=len(b["usage"]["calls"]) - len(a["usage"]["calls"]),
                            tokens_delta=b["usage"]["reported_tokens"] - a["usage"]["reported_tokens"])
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    os.environ["RETRIEVAL_OFFLINE"] = "1"
    folder = Path("results/probe") / str(uuid4())
    folder.mkdir(parents=True)
    cases = asyncio.run(run())
    result = dict(policy_version=POLICY_VERSION, finished=now(), provider_contacted=False,
                  passed=all(c["passed"] for c in cases), scenarios=cases)
    if args.baseline:
        old = json.loads(args.baseline.read_text(encoding="utf8"))
        result["baseline_version"] = old["policy_version"]
        changes = compare_cases(old["scenarios"], cases)
        result["changes"] = changes
        if any(c["status"] in ("regressed", "removed", "expectation_changed") for c in changes.values()):
            result["passed"] = False
    path = folder / "scenarios.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf8")
    print(path)
    for case in cases:
        print(case["scenario"], case["actual"], "PASS" if case["passed"] else "FAIL")
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

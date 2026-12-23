"""Propose and review experiments. Only the separate CLI approval invokes the runner."""
import argparse
import asyncio
import hashlib
import inspect
import json
import os
from pathlib import Path
from uuid import uuid4

import yaml
from pydantic import ValidationError

from .data import load_dataset
from .experiment import ExperimentSpec, now

PLANS = Path("results/agent")
POLICY_VERSION = "1.0.0"
MAX_LLM_CALLS = 4
INSTRUCTION = """Translate the researcher's request into one retrieval proposal.
First call inspect_dataset. Then call propose_experiment with exactly the requested
retrievers (bm25, minilm or hybrid), primary metric (precision, recall, mrr or ndcg) and k.
Never substitute a different experiment. If any parameter is missing, conflicting
or impossible, ask for clarification instead. You cannot approve or run a job.
Do not claim that an experiment has run."""


class Planner:
    def __init__(self, dataset, name):
        self.path = Path(dataset)
        self.name = name
        self.metadata = None
        self.spec = None
        self.events = []

    def inspect_dataset(self) -> dict:
        """Validate the fixed dataset and return counts without document contents."""
        event = {"tool": "inspect_dataset", "time": now(), "accepted": False}
        self.events.append(event)
        if self.metadata is None:
            self.metadata = load_dataset(self.path)[3]
        event["accepted"] = True
        return {key: self.metadata[key] for key in ("documents", "queries")}

    def propose_experiment(self, retrievers: list[str], k: int, primary: str) -> dict:
        """Propose the requested retrievers, cutoff and primary metric for human review."""
        event = {"tool": "propose_experiment", "time": now(), "accepted": False}
        self.events.append(event)
        if self.metadata is None:
            return {"error": "inspect_dataset first"}
        if self.spec is not None:
            raise ValueError("multiple proposals in the same request")
        try:
            candidate = ExperimentSpec(
                name=self.name, dataset=self.path.as_posix(), version=self.metadata["version"],
                sha256=self.metadata["sha256"], retrievers=retrievers, k=k, primary=primary,
            )
            candidate.check(self.metadata)
        except ValidationError as exc:
            return {"error": [e["msg"] for e in exc.errors()]}
        except ValueError as exc:
            return {"error": str(exc)}
        self.spec = candidate
        event["accepted"] = True
        return {"status": "awaiting human review"}

    def review(self, spec):
        self.inspect_dataset()
        if Path(spec.dataset) != self.path or spec.name != self.name:
            raise ValueError("review target changed")
        spec.check(self.metadata)
        self.spec = spec
        self.events.append({"tool": "review_spec", "time": now(), "accepted": True})

    def write_trace(self, model_name, request, **outcome):
        return self.persist_trace(self.events, model_name, request, **outcome)

    @staticmethod
    def persist_trace(events, model_name, request, **outcome):
        folder = PLANS / str(uuid4())
        folder.mkdir(parents=True)
        trace = {"model": model_name, "policy_version": POLICY_VERSION,
                 "events": events, **outcome}
        if request is not None:
            trace["request_sha256"] = hashlib.sha256(request.encode()).hexdigest()
            trace["instruction_sha256"] = hashlib.sha256(INSTRUCTION.encode()).hexdigest()
        (folder / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf8")
        return folder

    def save(self, model_name, request=None):
        if not self.spec:
            raise ValueError("no validated proposal")
        raw = yaml.safe_dump(self.spec.model_dump(), sort_keys=False, allow_unicode=True)
        if ExperimentSpec.parse_yaml(raw) != self.spec:
            raise ValueError("configuration failed round-trip")
        digest = hashlib.sha256(raw.encode()).hexdigest()
        folder = self.write_trace(model_name, request, sha256=digest, status="PROPOSED")
        config = folder / "experiment.yaml"
        config.write_text(raw, encoding="utf8")
        return config, digest


async def plan(planner, request, model):
    if isinstance(model, str) and os.environ.get("RETRIEVAL_OFFLINE") == "1":
        raise ValueError("offline mode: use draft or review")
    # Keep the heavy ADK imports out of offline review and execution.
    from google.adk.agents import LlmAgent, RunConfig
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    if not request.strip():
        raise ValueError("empty research request")
    tools = [planner.inspect_dataset, planner.propose_experiment]
    allowed = {fn.__name__: inspect.signature(fn) for fn in tools}
    agent = LlmAgent(name="experiment_planner", model=model, instruction=INSTRUCTION, tools=tools)
    message = types.Content(role="user", parts=[types.Part(text=request)])
    async with InMemoryRunner(agent=agent, app_name="retrieval") as runner:
        session = await runner.session_service.create_session(app_name="retrieval", user_id="local")
        async for event in runner.run_async(
            user_id="local", session_id=session.id, new_message=message,
            run_config=RunConfig(max_llm_calls=MAX_LLM_CALLS),
        ):
            if event.error_code:
                planner.events.append({"error": event.error_code, "time": now()})
                raise RuntimeError(event.error_code)
            for call in event.get_function_calls():
                try:
                    allowed[call.name].bind(**(call.args or {}))
                except (KeyError, TypeError) as exc:
                    planner.events.append({"tool": call.name, "time": now(), "accepted": False})
                    raise ValueError("forbidden tool or invalid argument list") from exc
            if event.is_final_response() and planner.spec is None:
                text = "".join(p.text or "" for p in event.content.parts) if event.content else ""
                raise ValueError(f"No proposal. Model response: {text[:500]}")
    if not planner.spec:
        raise ValueError("no validated proposal")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    propose = commands.add_parser("plan", help="Send the request and counts to the selected ADK model")
    for field in ("dataset", "request", "model", "name"):
        propose.add_argument("--" + field, required=True)
    commands.add_parser("review", help="Offline preflight").add_argument("config", type=Path)
    draft = commands.add_parser("draft", help="Create a validated proposal offline")
    draft.add_argument("--dataset", type=Path, required=True)
    draft.add_argument("--name", required=True)
    draft.add_argument("--retrievers", nargs="+", required=True)
    draft.add_argument("--k", type=int, required=True)
    draft.add_argument("--primary", required=True)
    approve = commands.add_parser("approve", help="Run the reviewed YAML locally")
    approve.add_argument("config", type=Path)
    approve.add_argument("--sha256", required=True)
    approve.add_argument("--timeout", type=float)
    args = parser.parse_args()
    if args.command == "approve":
        from .__main__ import submit
        key = "approve:" + str(args.config.resolve()) + ":" + args.sha256
        record = submit(config=args.config, approved_sha256=args.sha256, key=key,
                        timeout=args.timeout)
        print(record["run_id"])
        print(record["primary_metric"], record["primary_scores"])
        return
    if args.command == "draft":
        planner = Planner(args.dataset, args.name)
        try:
            planner.inspect_dataset()
            result = planner.propose_experiment(args.retrievers, args.k, args.primary)
            if "error" in result:
                raise ValueError(str(result["error"]))
        except (OSError, ValueError) as exc:
            folder = planner.write_trace("offline-draft", None, status="NO_PROPOSAL",
                                         error=type(exc).__name__)
            parser.error(f"{exc} (trace: {folder / 'trace.json'})")
        path, digest = planner.save("offline-draft")
    elif args.command == "review":
        planner = None
        try:
            spec = ExperimentSpec.parse_yaml(args.config.read_text(encoding="utf8"))
            planner = Planner(spec.dataset, spec.name)
            planner.review(spec)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            folder = Planner.persist_trace(planner.events if planner else [], "offline-review",
                                           None, status="NO_PROPOSAL", error=type(exc).__name__)
            parser.error(f"{exc} (trace: {folder / 'trace.json'})")
        path, digest = planner.save("offline-review")
    else:
        planner = Planner(args.dataset, args.name)
        try:
            asyncio.run(plan(planner, args.request, args.model))
        except Exception as exc:
            folder = planner.write_trace(args.model, args.request, status="NO_PROPOSAL",
                                         error=type(exc).__name__)
            print("No executable configuration. Trace:", folder / "trace.json")
            raise
        path, digest = planner.save(args.model, args.request)
    print("Review before execution:", path)
    print(path.read_text(encoding="utf8"))
    print("SHA256:", digest)


if __name__ == "__main__":
    main()

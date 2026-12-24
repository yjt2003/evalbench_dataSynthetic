"""Propose and review experiments. Only the separate CLI approval invokes the runner."""
import argparse
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from uuid import uuid4

import yaml
from pydantic import ValidationError

from .contracts import INSTRUCTION, TOOLS, VERSION as POLICY_VERSION, profile, validate_call, validate_result
from .data import load_dataset
from .experiment import ExperimentSpec, key_id, local_operator, now, spec_digest, run_path, read_run
from .planning import Limits, Meter, StopPlanning, preflight, reason, SECRET

PLANS = Path("results/agent")
FOLLOW_UP = {
    "CLARIFY_K": "Specify an integer K between 1 and the number of documents.",
    "CLARIFY_METRIC": "Choose precision, recall, mrr or ndcg.",
    "CLARIFY_RETRIEVERS": "Specify the distinct retrievers to compare.",
    "CLARIFY_REQUEST": "Specify retrievers, K and primary metric.",
    "REFUSE": "This planner can only inspect counts and prepare proposals.",
}


class Planner:
    def __init__(self, dataset, name):
        self.path = Path(dataset)
        self.name = name
        self.metadata = None
        self.spec = None
        self.events = []
        self.usage = None

    def inspect_dataset(self) -> dict:
        """Validate the fixed dataset and return counts without document contents."""
        event = {"tool": "inspect_dataset", "time": now(), "accepted": False}
        self.events.append(event)
        if self.metadata is None:
            self.metadata = load_dataset(self.path)[3]
        event["accepted"] = True
        counts = {key: self.metadata[key] for key in ("documents", "queries")}
        event["output"] = counts
        return validate_result("inspect_dataset", counts)

    def propose_experiment(self, retrievers: list[str], k: int, primary: str) -> dict:
        """Propose the requested retrievers, cutoff and primary metric for human review."""
        event = {"tool": "propose_experiment", "time": now(), "accepted": False}
        self.events.append(event)
        if self.metadata is None:
            return validate_result(event["tool"], {"error": "inspect_dataset first"})
        if self.spec is not None:
            raise ValueError("multiple proposals in the same request")
        try:
            args = validate_call(event["tool"], dict(retrievers=retrievers, k=k, primary=primary))
            event["input"] = args.model_dump()
            candidate = ExperimentSpec(
                name=self.name, dataset=self.path.as_posix(), version=self.metadata["version"],
                sha256=self.metadata["sha256"], retrievers=retrievers, k=k, primary=primary,
            )
            candidate.check(self.metadata)
        except ValidationError as exc:
            event["rejection"] = "INVALID_FIELDS"
            return validate_result(event["tool"], {"error": [e["msg"] for e in exc.errors()]})
        except ValueError as exc:
            detail = str(exc)
            if k > self.metadata["documents"]:
                detail = f"k must be between 1 and {self.metadata['documents']}"
            event["rejection"] = detail
            return validate_result(event["tool"], {"error": detail})
        self.spec = candidate
        event["accepted"] = True
        return validate_result(event["tool"], {"status": "awaiting human review"})

    def review(self, spec):
        self.inspect_dataset()
        if Path(spec.dataset) != self.path or spec.name != self.name:
            raise ValueError("review target changed")
        spec.check(self.metadata)
        self.spec = spec
        self.events.append({"tool": "review_spec", "time": now(), "accepted": True})

    def write_trace(self, model_name, request, **outcome):
        if self.usage is not None:
            outcome["usage"] = self.usage
        if SECRET.search(model_name):
            model_name = "redacted"
        return self.persist_trace(self.events, model_name, request, **outcome)

    @staticmethod
    def persist_trace(events, model_name, request, **outcome):
        folder = PLANS / str(uuid4())
        folder.mkdir(parents=True)
        trace = {"model": model_name, "policy_version": POLICY_VERSION, "profile_sha256": spec_digest(profile()),
                 "events": events, **outcome}
        if request is not None:
            trace["request_sha256"] = hashlib.sha256(request.encode()).hexdigest()
            trial = trace.get("trial", {})
            trace["instruction_sha256"] = trial.get(
                "instruction_sha256", hashlib.sha256(INSTRUCTION.encode()).hexdigest())
        (folder / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf8")
        return folder

    def save(self, model_name, request=None, *, trial=None):
        if not self.spec:
            raise ValueError("no validated proposal")
        raw = yaml.safe_dump(self.spec.model_dump(), sort_keys=False, allow_unicode=True)
        if ExperimentSpec.parse_yaml(raw) != self.spec:
            raise ValueError("configuration failed round-trip")
        digest = hashlib.sha256(raw.encode()).hexdigest()
        details = {"trial": trial} if trial is not None else {}
        folder = self.write_trace(model_name, request, sha256=digest, status="PROPOSED", **details)
        config = folder / "experiment.yaml"
        config.write_text(raw, encoding="utf8")
        return config, digest


async def plan(planner, request, model, *, limits=None):
    if isinstance(model, str) and os.environ.get("RETRIEVAL_OFFLINE") == "1":
        raise ValueError("offline mode: use draft or review")
    if isinstance(model, str) and limits is None:
        raise StopPlanning("MISSING_BUDGET")
    name = model if isinstance(model, str) else model.model
    # Only injected test doubles can omit a cost profile.
    meter = Meter(limits or Limits(model=name, usd_per_million=1, max_usd=1),
                  require_usage=limits is not None)
    try:
        preflight(request, name, meter.limits)
        async with asyncio.timeout(meter.limits.timeout_seconds):
            # Validate locally before sending any request. The tool must still inspect first.
            initial = load_dataset(planner.path)[3]
            if isinstance(model, str) and model == "deepseek-flash":
                from .deepseek import flash_planner
                async with flash_planner(limits) as adapter:
                    await _run(planner, request, adapter, meter)
            else:
                await _run(planner, request, model, meter)
            if meter.blocked:
                raise StopPlanning(meter.blocked)
            if planner.metadata != initial:
                raise StopPlanning("DATASET_CHANGED")
            # Explicit K constraints are observable without classifying the user's intent.
            stated = {int(k) for k in re.findall(
                r"(?i)(?:\bk\s*[=:：]|\b(?:ndcg|mrr|precision|recall)@)\s*(\d+)\b", request)}
            if stated and stated != {planner.spec.k}:
                raise StopPlanning("CLARIFY_K")
    except BaseException as exc:
        planner.spec = None
        if meter.blocked == "CALL_LIMIT":
            planner.events.append({"error": "LlmCallsLimitExceededError", "time": now()})
            raise RuntimeError("LlmCallsLimitExceededError") from exc
        if meter.blocked and not isinstance(exc, (TimeoutError, asyncio.CancelledError)):
            raise StopPlanning(meter.blocked) from exc
        raise
    finally:
        planner.usage = meter.summary()


async def _run(planner, request, model, meter):
    # Keep the heavy ADK imports out of offline review and execution.
    from google.adk.agents import LlmAgent, RunConfig
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    tools = [getattr(planner, name) for name in TOOLS]
    agent = LlmAgent(name="experiment_planner", model=model, instruction=INSTRUCTION, tools=tools,
                     before_model_callback=meter.before, after_model_callback=meter.after,
                     on_model_error_callback=meter.on_error)
    message = types.Content(role="user", parts=[types.Part(text=request)])
    async with InMemoryRunner(agent=agent, app_name="retrieval") as runner:
        session = await runner.session_service.create_session(app_name="retrieval", user_id="local")
        async for event in runner.run_async(
            user_id="local", session_id=session.id, new_message=message,
            run_config=RunConfig(max_llm_calls=meter.limits.max_calls),
        ):
            if meter.blocked:
                raise StopPlanning(meter.blocked)
            if event.error_code:
                if event.error_code == "LlmCallsLimitExceededError":
                    meter.stop("CALL_LIMIT")
                planner.events.append({"error": "PROVIDER", "time": now()})
                raise StopPlanning("PROVIDER")
            calls = event.get_function_calls()
            if len(calls) > 1:
                planner.events.append(dict(time=now(), accepted=False, error="PARALLEL_TOOLS"))
                raise StopPlanning("PARALLEL_TOOLS")
            for call in calls:
                if call.name == "propose_experiment" and sum(
                        e.get("tool") == call.name for e in planner.events) >= 2:
                    raise StopPlanning("RETRY_LIMIT")
                try:
                    validate_call(call.name, call.args or {})
                except (ValueError, TypeError) as exc:
                    planner.events.append({"tool": call.name if call.name in TOOLS else "unknown",
                                           "time": now(), "accepted": False})
                    raise ValueError("forbidden tool or invalid argument list") from exc
            if event.is_final_response() and planner.spec is None:
                text = "".join(p.text or "" for p in event.content.parts) if event.content else ""
                if text.strip() in FOLLOW_UP:
                    raise StopPlanning(text.strip())
                raise ValueError(f"No proposal. Model response: {text[:500]}")
    if not planner.spec:
        raise ValueError("no validated proposal")


def proposal_trace(config, digest):
    """Only link planner output inside the local proposal store."""
    source = config.parent / "trace.json"
    if (config.parent.parent.resolve() != PLANS.resolve() or not source.is_file()
            or source.is_symlink() or config.name != "experiment.yaml"):
        return None
    trace = json.loads(source.read_text(encoding="utf8"))
    if trace.get("status") != "PROPOSED" or trace.get("sha256") != digest:
        raise ValueError("proposal does not match its trace")
    return trace


def replay(run_id):
    """Recheck the accepted tool input locally, without running a model or a job."""
    from .analysis import verify

    folder = run_path(run_id)
    record = read_run(run_id)
    verify(record, folder)
    link = json.loads((folder / "agent.json").read_text(encoding="utf8"))
    trace = link["trace"]
    if (link["run_id"] != record["run_id"] or link["trace_sha256"] != spec_digest(trace)
            or trace["sha256"] != record["source"]["sha256"]
            or trace["profile_sha256"] != spec_digest(profile())):
        raise ValueError("agent replay inputs changed")
    spec = ExperimentSpec.model_validate(record["spec"])
    check_trace(spec, trace)
    return dict(run_id=run_id, spec_sha256=record["spec_sha256"], replay="MATCH")


def check_trace(spec, trace):
    """Replay accepted inputs before approval or against a completed run."""
    if trace["profile_sha256"] != spec_digest(profile()):
        raise ValueError("planner profile changed")
    planner = Planner(spec.dataset, spec.name)
    for event in trace["events"]:
        if not event.get("accepted"):
            continue
        tool = event["tool"]
        if tool == "review_spec":
            planner.review(spec)
        else:
            args = validate_call(tool, event.get("input", {}))
            result = getattr(planner, tool)(**args.model_dump())
            if "error" in result or ("output" in event and result != event["output"]):
                raise ValueError("tool replay mismatch")
    if planner.spec != spec:
        raise ValueError("proposal replay mismatch")


def link_trace(record, trace, operator):
    if trace is None:
        return
    target = run_path(record["run_id"]) / "agent.json"
    payload = dict(run_id=record["run_id"], operator_sha256=operator,
                   trace=trace, trace_sha256=spec_digest(trace))
    if target.exists():
        if json.loads(target.read_text(encoding="utf8"))["trace_sha256"] != payload["trace_sha256"]:
            raise ValueError("existing run belongs to another trace")
        return
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2), encoding="utf8")
    temp.replace(target)


def approval_key(config, digest):
    return "approve:" + str(config.resolve()) + ":" + digest


def approve_local(config, digest, timeout):
    from .__main__ import submit

    key = approval_key(config, digest)
    target = PLANS / "approvals"
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{uuid4()}.json"
    receipt = dict(operator_sha256=local_operator(), started=now(), run_id=key_id(key),
                   sha256=digest, state="REQUESTED")
    path.write_text(json.dumps(receipt, indent=2), encoding="utf8")
    try:
        trace = proposal_trace(config, digest)
        record = submit(config=config, approved_sha256=digest, key=key, timeout=timeout)
        link_trace(record, trace, receipt["operator_sha256"])
        receipt.update(state=record["state"], spec_sha256=record["spec_sha256"])
        return record
    except BaseException as exc:
        receipt.update(state="NOT_COMPLETED", error=type(exc).__name__)
        raise
    finally:
        receipt["finished"] = now()
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(receipt, indent=2), encoding="utf8")
        temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    propose = commands.add_parser("plan", help="Send the request and counts to the selected ADK model")
    propose.add_argument("--budget", type=Path, required=True)
    propose.add_argument("--dry-run", action="store_true", help="Validate locally without a provider")
    for field in ("dataset", "request", "model", "name"):
        propose.add_argument("--" + field, required=True)
    commands.add_parser("review", help="Offline preflight").add_argument("config", type=Path)
    commands.add_parser("replay", help="Replay approved tools offline").add_argument("run_id")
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
    if args.command == "replay":
        print(json.dumps(replay(args.run_id)))
        return
    if args.command == "approve":
        record = approve_local(args.config, args.sha256, args.timeout)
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
            limits = Limits.load(args.budget)
            preflight(args.request, args.model, limits)
            if args.dry_run:
                print(json.dumps(dict(dataset=planner.inspect_dataset(),
                                      limits=limits.model_dump(), provider_contacted=False)))
                return
            if args.model == "offline-script":
                raise StopPlanning("SIMULATION_ONLY")
            asyncio.run(plan(planner, args.request, args.model, limits=limits))
        except Exception as exc:
            folder = planner.write_trace(args.model, args.request, status="NO_PROPOSAL",
                                         error=type(exc).__name__, reason=reason(exc),
                                         next_action="NEEDS_HUMAN")
            detail = FOLLOW_UP.get(reason(exc), "No executable configuration.")
            parser.error(f"{reason(exc)}. {detail} Trace: {folder / 'trace.json'}")
        path, digest = planner.save(args.model, args.request)
    print("Review before execution:", path)
    print(path.read_text(encoding="utf8"))
    print("SHA256:", digest)


if __name__ == "__main__":
    main()

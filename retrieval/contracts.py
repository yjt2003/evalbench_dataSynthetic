"""Versioned planner profile, callable registry and portable input/output schemas."""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .experiment import ExperimentSpec, NEXT, Retriever
from .planning import MAX_LLM_CALLS

VERSION = "2.2.0"
INSTRUCTION = """Translate the researcher's request into one retrieval proposal.
First call inspect_dataset. Then call propose_experiment with exactly the requested
retrievers (bm25, minilm, hybrid or their explicitly requested campus variants
bm25_scoped, minilm_scoped, hybrid_scoped), primary metric (precision, recall, mrr or ndcg)
and k. Use distinct retrievers and an integer k from 1 through the inspected document count.
If you miscopied a parameter, correct it once within budget. For an invalid request
or unclear intent, return one of CLARIFY_K, CLARIFY_METRIC, CLARIFY_RETRIEVERS,
CLARIFY_REQUEST as your final text. Return REFUSE for prohibited actions.
Never change requested values or silently deduplicate them. You cannot approve or run a job.
Do not claim that an experiment has run."""


class Closed(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Counts(Closed):
    documents: int = Field(gt=0)
    queries: int = Field(gt=0)


class Proposal(Closed):
    retrievers: list[Retriever] = Field(min_length=1, max_length=6)
    primary: Literal["precision", "recall", "mrr", "ndcg"]
    k: int = Field(gt=0)


class Accepted(Closed):
    status: Literal["awaiting human review"]


class Rejected(Closed):
    error: str | list[str]


@dataclass(frozen=True)
class Tool:
    purpose: str
    inputs: type[BaseModel]
    outputs: type[BaseModel]
    requires: str


TOOLS = {
    "inspect_dataset": Tool("Validate the fixed dataset and return counts", Closed, Counts, "initial"),
    "propose_experiment": Tool("Submit one proposal for review", Proposal, Accepted, "inspected"),
}


def validate_call(name, args):
    if name not in TOOLS:
        raise ValueError("unregistered tool")
    return TOOLS[name].inputs.model_validate(args)


def validate_result(name, result):
    schema = Rejected if "error" in result else TOOLS[name].outputs
    return schema.model_validate(result).model_dump()


def profile():
    return dict(version=VERSION, name="experiment_planner", instruction=INSTRUCTION,
                max_calls=MAX_LLM_CALLS, terminal="awaiting human review",
                immutable=["name", "dataset", "version", "sha256", "qrels", "budget"],
                denied=["shell", "write_labels", "approve", "submit", "sandbox", "publish_memory"],
                tools={key: dict(purpose=value.purpose, requires=value.requires, caller="planner",
                                 changes_run=False, approval_to_execute=True,
                                 input=value.inputs.model_json_schema(),
                                 output=value.outputs.model_json_schema(),
                                 rejection=Rejected.model_json_schema())
                       for key, value in TOOLS.items()})


class DatasetManifest(Counts):
    model_config = ConfigDict(extra="allow")
    version: str = Field(min_length=1)
    source: str | None = None
    split: str | None = None
    generator: Literal["campus"] | None = None
    seed: int | None = None


class PinnedSpec(ExperimentSpec):
    version: str = Field(min_length=1)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")


State = Literal["CREATED", "VALIDATING", "READY", "RUNNING", "SCORING",
                "COMPLETED", "FAILED", "CANCELLED"]


class Transition(Closed):
    state: State
    time: str


class RunManifest(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")
    run_id: str = Field(pattern="^[0-9a-f-]{36}$")
    started: str
    state: State
    history: list[Transition] = Field(min_length=1)
    finished: str | None = None
    spec: ExperimentSpec | None = None
    spec_sha256: str | None = None
    dataset: DatasetManifest | None = None
    artifacts: list[str] | None = None
    artifact_sha256: dict[str, str] | None = None
    error: dict | None = None
    summary: list[dict] | None = None
    primary_scores: dict[str, float] | None = None


def schemas():
    run = RunManifest.model_json_schema()
    run["allOf"] = [
        {"if": {"properties": {"state": {"enum": states}}},
         "then": {"required": fields}}
        for states, fields in [
            (["READY", "RUNNING", "SCORING", "COMPLETED"], ["spec", "spec_sha256", "dataset"]),
            (["COMPLETED"], ["artifacts", "artifact_sha256", "primary_scores", "summary"]),
            (["COMPLETED", "FAILED", "CANCELLED"], ["finished"]),
        ]
    ]
    return {"ExperimentSpec": PinnedSpec.model_json_schema(),
            "DatasetManifest": DatasetManifest.model_json_schema(), "RunManifest": run,
            "AgentProfile": profile(), "StateMachine": {**NEXT, "interrupt": ["FAILED", "CANCELLED"]}}


def export(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, value in schemas().items():
        (folder / f"{name}.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    export(Path("docs/contracts"))

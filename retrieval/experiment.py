"""Local experiment configuration and atomic history records."""
import hashlib
import getpass
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

ROOT = Path("results/retrieval")
Retriever = Literal["bm25", "minilm", "hybrid", "bm25_scoped", "minilm_scoped", "hybrid_scoped"]
DENSE = {"minilm", "hybrid", "minilm_scoped", "hybrid_scoped"}
NEXT = {
    "CREATED": "VALIDATING", "VALIDATING": "READY", "READY": "RUNNING",
    "RUNNING": "SCORING", "SCORING": "COMPLETED",
}


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(k) for k, _ in node.value]
        if not all(isinstance(k, str) for k in keys) or len(set(keys)) != len(keys):
            raise ValueError("Expected unique string keys in YAML")
        return super().construct_mapping(node, deep)


class ExperimentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    dataset: str = Field(min_length=1)
    version: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    retrievers: list[Retriever] = Field(min_length=1, max_length=6)
    k: int = Field(ge=1)
    primary: Literal["precision", "recall", "mrr", "ndcg"] = "ndcg"

    @field_validator("retrievers")
    @classmethod
    def unique(cls, names):
        if len(set(names)) != len(names):
            raise ValueError("duplicate retriever")
        return names

    @classmethod
    def parse_yaml(cls, raw):
        spec = cls.model_validate(yaml.load(raw, Loader=UniqueLoader))
        if not spec.version or not spec.sha256:
            raise ValueError("YAML requires dataset version and sha256")
        return spec

    def check(self, dataset):
        if dataset.get("generator") != "campus" and any(r.endswith("_scoped") for r in self.retrievers):
            raise ValueError("scoped ranking requires a campus dataset")
        if self.k > dataset["documents"]:
            raise ValueError("k exceeds corpus size")
        for key in ("version", "sha256"):
            if getattr(self, key) is not None and getattr(self, key) != dataset[key]:
                raise ValueError(f"dataset {key} mismatch")


def now():
    return datetime.now(timezone.utc).isoformat()


def local_operator():
    """Pseudonymous OS login for audit correlation only, not an identity check."""
    try:
        login = getpass.getuser()
    except (OSError, KeyError, ImportError):
        return None
    return hashlib.sha256(("retrieval:local:" + login).encode()).hexdigest()


class Run:
    def __init__(self, key=None):
        from .contracts import VERSION, profile

        self.path = ROOT / (key_id(key) if key is not None else str(uuid4()))
        self.path.mkdir(parents=True)
        self.record = dict(run_id=self.path.name, started=now(), history=[],
                           policy_version=VERSION, profile_sha256=spec_digest(profile()))
        self.transition("CREATED")

    def transition(self, state, **fields):
        from .contracts import RunManifest

        current = self.record.get("state")
        expected = NEXT.get(current) if current else "CREATED"
        if state != expected and not (current in NEXT and state in ("FAILED", "CANCELLED")):
            raise ValueError(f"invalid transition {current} -> {state}")
        timestamp = now()
        if state not in NEXT:
            fields["finished"] = timestamp
        history = self.record["history"] + [dict(state=state, time=timestamp)]
        record = dict(self.record, **fields, state=state, history=history)
        RunManifest.model_validate(record)
        tmp = self.path / "manifest.tmp"
        tmp.write_text(json.dumps(record, indent=2, allow_nan=False), encoding="utf8")
        tmp.replace(self.path / "manifest.json")
        self.record = record

    def ready(self, spec, dataset, **environment):
        spec.check(dataset)
        data = spec.model_dump()
        digest = spec_digest(data)
        self.transition("READY", spec=data, spec_sha256=digest, dataset=dataset,
                        k=spec.k, path=spec.dataset, **environment)


def spec_digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def key_id(key):
    if not key.strip():
        raise ValueError("empty submission key")
    return str(uuid5(NAMESPACE_URL, "evalbench/retrieval/" + key))


def run_path(run_id):
    return ROOT / str(UUID(run_id))


def read_run(run_id):
    path = run_path(run_id) / "manifest.json"
    record = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(record, dict) or record.get("run_id") != path.parent.name:
        raise ValueError("run identity does not match directory")
    return record


def history():
    """List local attempts, including runs predating lifecycle tracking."""
    entries = []
    for path in ROOT.glob("*/manifest.json"):
        try:
            record = read_run(path.parent.name)
            entries.append(dict(run_id=path.parent.name, state=record.get("state", "LEGACY"),
                                started=record.get("started", ""), k=record.get("k"),
                                name=record.get("spec", {}).get("name"),
                                parent=record.get("resumed_from"),
                                error=record.get("error", {}).get("category")))
        except (ValueError, OSError, AttributeError):
            entries.append(dict(run_id=path.parent.name, state="UNREADABLE", started=""))
    return sorted(entries, key=lambda row: str(row["started"]), reverse=True)


def compare(left, right):
    for run in (left, right):
        if run.get("state") != "COMPLETED":
            raise ValueError("comparison requires two completed lifecycle runs")
    if left["dataset"]["sha256"] != right["dataset"]["sha256"] or left["k"] != right["k"]:
        raise ValueError("comparison requires identical dataset and k")
    if (left.get("metric_revision") and right.get("metric_revision")
            and left["metric_revision"] != right["metric_revision"]):
        raise ValueError("comparison requires identical metric implementations")
    baseline = {row["model"]: row for row in left["summary"]}
    delta = {}
    for row in right["summary"]:
        name = row["model"]
        if name in baseline:
            delta[name] = {key: value - baseline[name][key] for key, value in row.items()
                           if key != "model"}
    if not delta:
        raise ValueError("no common retrievers")
    return delta

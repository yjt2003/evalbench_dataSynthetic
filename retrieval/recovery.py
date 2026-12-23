"""Local query checkpoints. Every restart writes to a fresh run directory."""
import hashlib
import json
import math
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

import backoff
from filelock import FileLock, Timeout

from .analysis import verify
from .experiment import ExperimentSpec, key_id, now, read_run, run_path, spec_digest


class Cancelled(Exception):
    pass


class BudgetExceeded(Exception):
    pass


def classify(stage, exc):
    """Only diagnose recognized signals."""
    text = str(exc)
    if isinstance(exc, BudgetExceeded):
        return "TIME_BUDGET"
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "TRANSIENT_EXHAUSTED"
    if isinstance(exc, OSError):
        return "LOCAL_IO"
    if "checkpoint" in text:
        return "CHECKPOINT"
    if "changed since review" in text:
        return "APPROVAL"
    if "retrieval.model" in text or "Offline mode prevents download" in text:
        return "MODEL_CACHE"
    if stage == "VALIDATING":
        if any(word in text for word in ("qrels", "record", "grade", "dataset sha256",
                                         "dataset version", "judgment", "manifest", ".jsonl")):
            return "DATASET"
        if isinstance(exc, ValueError):
            return "SPEC"
    if stage == "SCORING":
        return "SCORING"
    if "invalid scores" in text:
        return "RETRIEVER"
    return "UNKNOWN"


def retrieval_revision():
    base = Path(__file__).parent
    return hashlib.sha256(b"".join((base / name).read_bytes() for name in
                                   ("retrievers.py", "model.py", "__main__.py"))).hexdigest()


def previous_submission(key, config, approval):
    try:
        record = read_run(key_id(key))
    except FileNotFoundError as exc:
        raise ValueError("submission is being initialized") from exc
    digest = hashlib.sha256(config.read_text(encoding="utf8").encode()).hexdigest()
    source = record.get("source", {})
    if source.get("sha256") != digest or source.get("approved_sha256") != approval:
        if record.get("state") in ("CREATED", "VALIDATING"):
            raise ValueError(f"existing run {record['run_id']} is being validated")
        raise ValueError("submission key already used with different inputs")
    if record["state"] != "COMPLETED":
        raise ValueError(f"existing run {record['run_id']} is {record['state']}")
    verify(record, run_path(key_id(key)))
    return record


def restart_inputs(run_id):
    parent = read_run(run_id)
    if run_path(parent["run_id"]) != run_path(run_id):
        raise ValueError("parent identity changed")
    if parent.get("state") not in ("FAILED", "CANCELLED", "RUNNING", "SCORING", "READY"):
        raise ValueError("only interrupted or failed runs can resume")
    if "retrieval_revision" not in parent or "spec" not in parent:
        raise ValueError("no validated checkpoint context; correct inputs and submit again")
    spec = ExperimentSpec.model_validate(parent["spec"])
    if spec_digest(spec.model_dump()) != parent["spec_sha256"]:
        raise ValueError("parent spec changed")
    source = parent["source"]
    if "config" in source:
        config = run_path(run_id) / "experiment.yaml"
        raw = config.read_text(encoding="utf8")
        if (hashlib.sha256(raw.encode()).hexdigest() != source["sha256"]
                or ExperimentSpec.parse_yaml(raw) != spec):
            raise ValueError("parent configuration changed")
        return dict(config=config, approved_sha256=source.get("approved_sha256"), parent=parent)
    return dict(dataset=spec.dataset, k=spec.k, parent=parent)


def validate_parent(parent, manifest, spec, dataset):
    if parent["dataset"]["sha256"] != dataset["sha256"] or parent["spec"] != spec.model_dump():
        raise ValueError("checkpoint inputs changed")
    for key in ("packages", "retrieval_revision", "revision", "python"):
        if manifest.get(key) != parent.get(key):
            raise ValueError(f"checkpoint environment changed: {key}")


def request_cancel(run_id):
    if read_run(run_id).get("state") not in ("READY", "RUNNING", "SCORING"):
        raise ValueError("run is not active")
    (run_path(run_id) / "cancel.request").touch()


@contextmanager
def parent_lock(run_id):
    if not run_id:
        yield
        return
    path = run_path(run_id)
    if not path.is_dir():
        raise ValueError("unknown parent run")
    lock = FileLock(path / "active.lock", timeout=0)
    try:
        lock.acquire()
    except Timeout as exc:
        raise ValueError("parent run is still active") from exc
    try:
        yield
    finally:
        lock.release()


class Progress:
    def __init__(self, run, timeout):
        self.run = run
        self.deadline = None if timeout is None else time.monotonic() + timeout
        self.reused = 0
        self.completed = 0
        self.retries = []
        self.timings = {}
        self.query = backoff.on_exception(
            backoff.expo, (TimeoutError, ConnectionError), max_tries=3, factor=0.1,
            jitter=None, on_backoff=self._retry, logger=None,
        )(self._query)

    def _retry(self, details):
        _, name, qid, _ = details["args"]
        self.retries.append(dict(model=name, query=qid, time=now(), attempt=details["tries"],
                                 error=type(details["exception"]).__name__))

    def check(self):
        if (self.run.path / "cancel.request").exists():
            raise Cancelled("cancellation requested")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise BudgetExceeded("execution time budget exceeded")

    def _query(self, index, name, qid, text):
        self.check()
        return index.scores(text)

    def stats(self):
        return dict(checkpoint_hits=self.reused, completed_queries=self.completed,
                    retries=self.retries, timings=self.timings)

    @contextmanager
    def open(self, parent):
        with closing(sqlite3.connect(self.run.path / "predictions.db", isolation_level=None)) as db:
            self.db = db
            if parent:
                previous = run_path(parent["run_id"]) / "predictions.db"
                if previous.is_file():
                    with closing(sqlite3.connect(previous.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                        old.backup(db)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("CREATE TABLE IF NOT EXISTS predictions "
                       "(model TEXT, qid TEXT, data TEXT, checksum TEXT, PRIMARY KEY(model,qid))")
            yield

    def get(self, name, qid, docs, k):
        self.check()
        row = self.db.execute("SELECT data,checksum FROM predictions WHERE model=? AND qid=?",
                              (name, qid)).fetchone()
        if row is None:
            return None
        data, checksum = row
        if spec_digest([name, qid, data]) != checksum:
            raise ValueError(f"checkpoint corrupted: {name}/{qid}")
        top = json.loads(data)
        if (len(top) != k or len({d for d, _ in top}) != k
                or any(d not in docs or not math.isfinite(score) for d, score in top)):
            raise ValueError(f"invalid ranking: {name}/{qid}")
        self.reused += 1
        self.completed += 1
        return top

    def put(self, name, qid, top):
        data = json.dumps([(d, float(v)) for d, v in top], allow_nan=False)
        self.db.execute("INSERT INTO predictions VALUES (?,?,?,?)",
                        (name, qid, data, spec_digest([name, qid, data])))
        self.completed += 1

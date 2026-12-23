"""Local team review queue. OS accounts and filesystem ACLs are the trust boundary."""
import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .analysis import verify
from .experiment import now, read_run, run_path, spec_digest
from .planning import SECRET

ROOT = Path("results/teams")
ROLES = ("admin", "researcher", "reviewer", "reader")
KINDS = ("experience", "evidence")
ACTIONS = ("retry", "resume", "resubmit", "escalate", "stop", "document")


def identity():
    if os.name == "nt":
        result = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"])
        sid = next(csv.reader(result.decode("ascii", errors="ignore").splitlines()))[-1]
        if not re.fullmatch(r"S-\d+(-\d+)+", sid):
            raise PermissionError("missing Windows SID")
        principal = "sid:" + sid
    else:
        principal = "uid:" + str(os.getuid())
    return hashlib.sha256(principal.encode()).hexdigest()


def location(team):
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", team):
        raise ValueError("expected a lowercase team slug")
    path = ROOT / (team + ".sqlite")
    if path.is_symlink():
        raise ValueError("unexpected team link")
    return path


def audit(db, actor, action, target, detail=""):
    db.execute("INSERT INTO audit VALUES(?,?,?,?,?)", (now(), actor, action, target, detail))


def initialize(team, days):
    if type(days) is not int or not 1 <= days <= 3650:
        raise ValueError("retention days must be 1..3650")
    actor = identity()
    path = location(team)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.touch(exist_ok=False, mode=0o600)
    db = sqlite3.connect(path)
    try:
        with db:
            db.executescript("""
                CREATE TABLE members(actor TEXT PRIMARY KEY, role TEXT NOT NULL);
                CREATE TABLE settings(retention INTEGER NOT NULL);
                CREATE TABLE allowed_runs(run_id TEXT PRIMARY KEY, revision TEXT NOT NULL);
                CREATE TABLE audit(at TEXT, actor TEXT, action TEXT, target TEXT, detail TEXT);
                CREATE TABLE cards(id TEXT PRIMARY KEY, kind TEXT, run_id TEXT,
                    revision TEXT, category TEXT, dataset TEXT, scope TEXT, text TEXT,
                    action TEXT, resolution TEXT, resolution_revision TEXT,
                    author TEXT, created TEXT, expires TEXT, state TEXT, reviewer TEXT, reviewed TEXT);
            """)
            db.execute("INSERT INTO members VALUES(?, 'admin')", (actor,))
            db.execute("INSERT INTO settings VALUES(?)", (days,))
            audit(db, actor, "init", team, str(days))
    finally:
        db.close()


@contextmanager
def access(team, *roles):
    actor = identity()
    path = location(team)
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT role FROM members WHERE actor=?", (actor,)).fetchone()
            if not row or row["role"] not in ("admin", *roles):
                raise PermissionError("team role required")
            yield db, actor
    finally:
        db.close()


def grant(team, account, role):
    if role not in (*ROLES, "disabled") or not re.fullmatch("[0-9a-f]{64}", account):
        raise ValueError("invalid account or role")
    with access(team) as (db, actor):
        if account == actor:
            raise PermissionError("cannot change your own role")
        db.execute("INSERT OR REPLACE INTO members VALUES(?,?)", (account, role))
        audit(db, actor, "grant", account, role)


def source(key):
    record = read_run(key)
    if record["state"] == "COMPLETED":
        verify(record, run_path(key))
    elif record["state"] != "FAILED":
        raise ValueError("source must be completed or failed")
    return record, spec_digest(record)


def admit(team, run_id):
    """Register a specific immutable run for proposals by non-admin researchers."""
    with access(team) as (db, actor):
        record, revision = source(run_id)
        db.execute("INSERT INTO allowed_runs VALUES(?,?)", (record["run_id"], revision))
        audit(db, actor, "admit", record["run_id"], revision)


def authorized_source(db, actor, key):
    admin = db.execute("SELECT role FROM members WHERE actor=?", (actor,)).fetchone()[0] == "admin"
    row = db.execute("SELECT revision FROM allowed_runs WHERE run_id=?", (key,)).fetchone()
    if not admin and not row:
        raise PermissionError("team admin must admit this run")
    record, digest = source(key)
    if row and digest != row["revision"]:
        raise ValueError("admitted run changed")
    return record, digest


def triage(team, run_id):
    from .report import diagnosis

    with access(team, "researcher") as (db, actor):
        record, revision = authorized_source(db, actor, run_id)
        if record["state"] != "FAILED":
            raise ValueError("expected a failed run")
        error = record["error"]
        category = error["category"]
        audit(db, actor, "triage", run_id, category)
    options = ["stop", "escalate", "resubmit"]
    if "spec" in record and category in ("TIME_BUDGET", "TRANSIENT_EXHAUSTED", "LOCAL_IO"):
        options.append("resume")
    dataset = record.get("dataset", {}).get("sha256")
    prior = records(team, "experience", dataset=dataset, category=category) if dataset else []
    return dict(run_id=run_id, revision=revision, state="NEEDS_HUMAN", category=category,
                stage=error["stage"], signal=error["type"], retries=len(record.get("retries", [])),
                advice=diagnosis(error), options=options, reviewed_history=prior)


def clean(value):
    if not value.strip() or len(value) > 1500 or SECRET.search(value):
        raise ValueError("empty, oversized or potentially sensitive text")
    return value.strip()


def propose(team, kind, run_id, scope, text, action="document", resolution=None, paper=None):
    if kind not in KINDS or action not in ACTIONS:
        raise ValueError("unknown kind or action")
    with access(team, "researcher") as (db, actor):
        record, revision = authorized_source(db, actor, run_id)
        if kind == "evidence" and (record["state"] != "COMPLETED" or action != "document"):
            raise ValueError("report evidence requires a verified measurement")
        if paper:
            if kind != "evidence" or paper not in ("bm25", "rrf", "ndcg"):
                raise ValueError("method cards belong to evidence")
            raw = Path(f"docs/methods/{paper}.md").read_text(encoding="utf8")
            text = f"{raw.strip()}\n\nSHA256 {hashlib.sha256(raw.encode()).hexdigest()}\n{text}"
        fixed_revision = None
        if resolution:
            fixed, fixed_revision = authorized_source(db, actor, resolution)
            if (kind != "experience" or record["state"] != "FAILED"
                    or fixed.get("resumed_from") != record["run_id"]):
                raise ValueError("resolution must be a direct retry of the failed run")
        category = record.get("error", {}).get("category", "MEASUREMENT")
        days = db.execute("SELECT retention FROM settings").fetchone()[0]
        entry = str(uuid4())
        expiry = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
        db.execute("""INSERT INTO cards VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',NULL,NULL)""",
                   (entry, kind, run_id, revision, category, record.get("dataset", {}).get("sha256"),
                    clean(scope), clean(text), action, resolution, fixed_revision, actor, now(), expiry))
        audit(db, actor, "propose", entry, run_id)
        return entry


def check_source(row):
    if source(row["run_id"])[1] != row["revision"]:
        raise ValueError("source manifest changed")
    if row["resolution"] and source(row["resolution"])[1] != row["resolution_revision"]:
        raise ValueError("resolution changed")


def decide(team, entry, decision, note):
    if decision not in ("approved", "rejected", "revoked"):
        raise ValueError("invalid decision")
    with access(team, "reviewer") as (db, actor):
        row = db.execute("SELECT * FROM cards WHERE id=?", (entry,)).fetchone()
        expected = "approved" if decision == "revoked" else "pending"
        if not row or row["state"] != expected or row["expires"] <= now():
            raise ValueError("wrong review state or expired")
        if row["author"] == actor:
            raise PermissionError("a second account must review")
        if decision == "approved":
            check_source(row)
            if row["resolution"] and db.execute(
                    "SELECT 1 FROM cards WHERE resolution=? AND state='approved' AND expires>?",
                    (row["resolution"], now())).fetchone():
                raise ValueError("resolution already counted")
        db.execute("UPDATE cards SET state=?, reviewer=?, reviewed=? WHERE id=?",
                   (decision, actor, now(), entry))
        audit(db, actor, decision, entry, clean(note))


def records(team, kind, *, dataset=None, category=None, pending=False):
    if kind not in KINDS:
        raise ValueError("unknown knowledge collection")
    allowed = ("reviewer",) if pending else ROLES
    with access(team, *allowed) as (db, actor):
        state = "pending" if pending else "approved"
        rows = db.execute("SELECT * FROM cards WHERE state=? AND kind=? AND expires>? ORDER BY created",
                          (state, kind, now())).fetchall()
        result = []
        for row in rows:
            if dataset and row["dataset"] != dataset or category and row["category"] != category:
                continue
            if not pending:
                check_source(row)
            result.append(dict(row))
        audit(db, actor, "list:" + state, kind, str(len(result)))
        return result


def evidence(team, dataset):
    for row in records(team, "evidence", dataset=dataset):
        yield dict(source=f"team/{team}/{row['id']}", revision=spec_digest(row),
                   text=f"{row['scope']} — {row['text']}", run_id=row["run_id"],
                   reviewer=row["reviewer"], reviewed=row["reviewed"], expires=row["expires"])


def statistics(team):
    groups = {}
    seen = set()
    for row in records(team, "experience"):
        if not row["resolution"] or row["resolution"] in seen:
            continue
        seen.add(row["resolution"])
        key = row["category"] + "/" + row["action"]
        counts = groups.setdefault(key, dict(attempts=0, completed=0))
        counts["attempts"] += 1
        counts["completed"] += int(read_run(row["resolution"])["state"] == "COMPLETED")
        counts["completion_rate"] = counts["completed"] / counts["attempts"]
    return groups


def history(team):
    with access(team, "reviewer") as (db, actor):
        days = db.execute("SELECT retention FROM settings").fetchone()[0]
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        return dict(retention_days=days, events=[dict(row) for row in db.execute(
            "SELECT * FROM audit WHERE at>=? ORDER BY rowid", (cutoff,))])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("identity")
    commands.add_parser("init").add_argument("--days", required=True, type=int)
    commands.add_parser("admit").add_argument("run_id")
    commands.add_parser("triage").add_argument("run_id")
    assign = commands.add_parser("grant")
    assign.add_argument("account")
    assign.add_argument("role", choices=(*ROLES, "disabled"))
    add = commands.add_parser("propose")
    add.add_argument("kind", choices=KINDS)
    add.add_argument("run_id")
    add.add_argument("--text", required=True)
    add.add_argument("--scope", required=True)
    add.add_argument("--action", choices=ACTIONS, default="document")
    add.add_argument("--resolution")
    add.add_argument("--paper", choices=["bm25", "rrf", "ndcg"])
    review = commands.add_parser("decide")
    review.add_argument("entry")
    review.add_argument("decision", choices=["approved", "rejected", "revoked"])
    review.add_argument("--note", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("kind", choices=KINDS)
    listing.add_argument("--dataset")
    listing.add_argument("--category")
    listing.add_argument("--pending", action="store_true")
    commands.add_parser("history")
    commands.add_parser("statistics")
    args = vars(parser.parse_args())
    command = args.pop("command")
    if command == "identity":
        print(identity())
        return
    if not args["team"]:
        parser.error("--team is required")
    handler = dict(init=initialize, grant=grant, admit=admit, triage=triage, propose=propose, decide=decide,
                   list=records, history=history, statistics=statistics)[command]
    print(json.dumps(handler(**args), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

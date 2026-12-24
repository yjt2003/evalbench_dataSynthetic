"""Describe verified ranking errors without inferring their causes."""
from collections import Counter, defaultdict
from pathlib import Path

from . import campus, knowledge, team
from .analysis import rows_from, verify
from .data import load_dataset
from .experiment import read_run, run_path


def cases(record, folder):
    """Separate a missed positive from a late hit and an unjudged first result."""
    docs, queries, labels, meta = load_dataset(Path(record["path"]))
    if meta != record["dataset"]:
        raise ValueError("changed dataset")
    campus_data = meta.get("generator") == "campus"
    if campus_data:
        fields, intents = campus.from_manifest(meta)
    top = defaultdict(list)
    for row in rows_from(folder, "rankings"):
        top[row["model"], row["query"]].append(row["document"])
    counts = defaultdict(Counter)
    examples = {}
    for row in rows_from(folder, "per_query"):
        model, qid = row["model"], row["query"]
        ranked = top[model, qid]
        grades = labels[qid]
        first = ranked[0]
        hit = next((i for i, did in enumerate(ranked, 1) if grades.get(did, 0) > 0), None)
        if hit == 1:
            counts[model]["first_hit"] += 1
            continue
        outcome = "miss" if hit is None else "late_hit"
        status = "unjudged" if first not in grades else "explicit_negative"
        mismatches = []
        if campus_data:
            q = intents[qid]
            mismatches = [f for f in ("service", "site", "period")
                          if q[f] is not None and q[f] != fields[first][f]]
        counter = counts[model]
        counter[outcome] += 1
        counter[status] += 1
        counter.update(mismatches)
        # Select one deterministic example per outcome and type, without an LLM.
        key = model, outcome, status
        if key in examples:
            continue
        positive = next(did for did, grade in sorted(grades.items()) if grade > 0)
        examples[key] = dict(model=model, query=qid, group=row.get("group"), outcome=outcome,
                             first=first, status=status, first_hit=hit, mismatches=mismatches,
                             score=float(row[record["primary_metric"]]), positive=positive,
                             query_text=queries[qid][:320], first_text=docs[first][:320],
                             positive_text=docs[positive][:320])
    return dict(counts=dict(counts), examples=list(examples.values()))


def sources(record, question, previous, team_name):
    """Keep project guidance distinct from verified history and peer-reviewed cards."""
    sources = []
    if team_name:
        sources.extend(knowledge.search(question, team.evidence(team_name, record["dataset"]["sha256"]), 2))
    for key in dict.fromkeys(previous):
        old = read_run(key)
        if (old["run_id"] == record["run_id"] or old["dataset"] != record["dataset"]
                or old["primary_metric"] != record["primary_metric"]
                or old.get("metric_revision") != record.get("metric_revision")):
            raise ValueError("history requires another run on the same dataset and metric revision")
        sources.extend(knowledge.search(question, knowledge.evidence(old), 1))
    sources.extend(knowledge.search(question, knowledge.notes(), 2))
    return [{**item, "text": item["text"][:550]} for item in sources]


def collect(run_id, question, previous=(), team_name=None):
    record = read_run(run_id)
    folder = run_path(run_id)
    verify(record, folder)
    if not knowledge.tokenize(question) or len(previous) > 3:
        raise ValueError("provide a search query and at most three previous runs")
    findings = cases(record, folder)
    facts = {}
    for i, row in enumerate(record["summary"], 1):
        model = row["model"]
        facts[f"M{i}"] = dict(source="summary.csv + rankings.csv", scores=row,
                              counts=findings["counts"][model])
    for i, example in enumerate(findings["examples"], 1):
        facts[f"Q{i}"] = dict(source="per_query.csv + rankings.csv + qrels.tsv", **example)
    if "by_group.csv" in record["artifacts"]:
        for row in rows_from(folder, "by_group"):
            facts[f"M{len(facts) + 1}"] = dict(source="by_group.csv", scores=row)
    hits = sources(record, question, previous, team_name)
    return record, facts, {f"K{i}": hit for i, hit in enumerate(hits, 1)}


def model_context(facts, hits):
    """Only send public aggregate fields and opaque case aliases, never corpus/query text."""
    data = {}
    for key, row in facts.items():
        if key.startswith("M"):
            data[key] = row
        else:
            data[key] = {field: row[field] for field in
                         ("model", "group", "outcome", "status", "first_hit", "mismatches", "score")}
    for key, hit in hits.items():
        data[key] = {"excerpt": hit["text"]}
    return data

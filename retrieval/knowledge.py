"""Local BM25+ search over explicit project notes and completed experiment evidence."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from rank_bm25 import BM25Plus

from .analysis import rows_from, verify
from .experiment import history, read_run, run_path

GUIDES = ("offline-retrieval.md", "experiment-agent.md", "research.md", "technical-overview.md")


def tokenize(text):
    terms = []
    for word in re.findall(r"[a-z0-9]+(?:@[0-9]+)?|[\u4e00-\u9fff]+", text.casefold()):
        if "\u4e00" <= word[0] <= "\u9fff" and len(word) > 1:
            terms.extend(word[i:i+2] for i in range(len(word)-1))
        else:
            terms.append(word)
    return terms


def notes():
    sources = [Path("docs") / name for name in GUIDES]
    for source in sources + sorted(Path("docs/modules").glob("*.md")):
        if not source.is_file():
            continue
        raw = source.read_text(encoding="utf8")
        digest = hashlib.sha256(raw.encode()).hexdigest()
        for block in re.split(r"(?m)(?=^## )", raw):
            if block.strip():
                yield dict(source=source.as_posix(), revision=digest, text=block.strip())


def evidence(record):
    folder = run_path(record["run_id"])
    verify(record, folder)
    for name in ("summary", "by_group"):
        if name + ".csv" not in record["artifacts"]:
            continue
        source = folder / (name + ".csv")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        for row in rows_from(folder, name):
            yield dict(source=source.as_posix(), revision=digest,
                       text=f"{record['spec']['name']} {record['dataset']['version']} "
                            + " ".join(f"{k}={v}" for k, v in row.items()))


def search(query, records, limit=5):
    docs = list(records)
    tokens = tokenize(query)
    if not tokens or not docs:
        return []
    corpus = [tokenize(doc["text"]) for doc in docs]
    scores = BM25Plus(corpus, delta=0).get_scores(tokens)
    return [dict(docs[i], relevance=float(scores[i])) for i in scores.argsort()[::-1]
            if scores[i] > 0][:limit]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--run", action="append")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit must be positive")
    sources = list(notes())
    ids = args.run or [r["run_id"] for r in history() if r["state"] == "COMPLETED"]
    for key in ids:
        try:
            record = read_run(key)
            if record.get("state") != "COMPLETED":
                raise ValueError("run not complete")
            hits = list(evidence(record))
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            if args.run:
                parser.error(f"{key}: {exc}")
            print(f"Skipped unverified run {key}: {exc}", file=sys.stderr)
            continue
        sources.extend(hits)
    print(json.dumps(search(args.query, sources, args.limit), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

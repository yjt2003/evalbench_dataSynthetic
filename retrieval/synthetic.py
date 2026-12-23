"""Create or audit the offline campus dataset without calling a model."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from . import campus, crosscheck
from .data import load_dataset


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf8")


def build(root, seed, version=campus.VERSION):
    root.mkdir(parents=True, exist_ok=False)
    for split in campus.SITES:
        folder = root / split
        folder.mkdir()
        docs, queries = campus.generate(split, seed, version)
        for filename, items in [("corpus", docs), ("queries", queries)]:
            with (folder / f"{filename}.jsonl").open("w", encoding="utf8") as f:
                for key, item in items.items():
                    print(json.dumps({"_id": key, **item}), file=f)
        with (folder / "qrels.tsv").open("w", encoding="utf8", newline="") as f:
            writer = csv.writer(f, delimiter="\t")
            writer.writerow(["query-id", "corpus-id", "score"])
            for qid, query in queries.items():
                for did, grade in campus.judgments(docs, query).items():
                    writer.writerow([qid, did, grade])
        dump(folder / "manifest.json", {
            "version": version, "generator": "campus", "seed": seed,
            "split": split, "documents": len(docs), "queries": len(queries),
            "source": "English campus service templates and constraint-based labels",
        })


def check_overlap(dev, test):
    normalized = {" ".join(v.casefold().split()): k for k, v in dev.items()}
    for key, value in test.items():
        match = normalized.get(" ".join(value.casefold().split()))
        if key in dev or match:
            raise ValueError(f"split overlap: {key}, {match or key}")


def audit(root):
    splits = {}
    report = {}
    for split in campus.SITES:
        docs, queries, labels, manifest = load_dataset(root / split)
        if manifest.get("generator") != "campus" or manifest["split"] != split:
            raise ValueError(f"unexpected manifest for {split}")
        splits[split] = docs, queries, manifest["seed"]
        _, metadata = campus.from_manifest(manifest)
        counts = Counter(g for rel in labels.values() for g in rel.values())
        report[split] = {
            "visible_text_check": crosscheck.check(docs, queries, labels),
            **manifest, "positive_pairs": counts[1], "hard_negative_pairs": counts[0],
            "groups": dict(Counter(q["group"] for q in metadata.values())),
            "mean_query_words": round(mean(len(q.split()) for q in queries.values()), 2),
            "mean_document_words": round(mean(len(d.split()) for d in docs.values()), 2),
            "positive_counts": dict(Counter(sum(rel.values()) for rel in labels.values())),
        }
    if report["dev"]["version"] != report["test"]["version"]:
        raise ValueError("split version mismatch")
    dev, test = splits["dev"], splits["test"]
    if dev[2] != test[2]:
        raise ValueError("split seed mismatch")
    check_overlap(dev[0], test[0])
    check_overlap(dev[1], test[1])
    return {"splits": report, "exact_split_overlap": 0, "shared_templates": True}


REVIEW_COLUMNS = ["split", "group", "qid", "did", "query", "document", "human_grade", "notes"]


def review_pairs(root):
    """Reproduce the original review sample with its reference labels."""
    for split in campus.SITES:
        docs, queries, labels, manifest = load_dataset(root / split)
        _, metadata = campus.from_manifest(manifest)
        for i, group in enumerate(campus.GROUPS):
            ids = [key for key, q in metadata.items() if q["group"] == group]
            qid = ids[(manifest["seed"] + i * 7) % len(ids)]
            for did, grade in labels[qid].items():
                yield (split, group, qid, did, queries[qid], docs[did]), grade


def write_review(root):
    with (root / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(REVIEW_COLUMNS)
        for values, _ in review_pairs(root):
            writer.writerow([*values, "", ""])


def review_status(root, file):
    expected = dict(review_pairs(root))
    total = len(expected)
    disagreements = []
    reviewed = 0
    with file.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != REVIEW_COLUMNS:
            raise ValueError("invalid review header")
        for row in reader:
            key = tuple(row[c] for c in REVIEW_COLUMNS[:6])
            if key not in expected or None in row or None in row.values():
                raise ValueError(f"unknown, changed or repeated pair at line {reader.line_num}")
            grade = expected.pop(key)
            value = row["human_grade"].strip()
            if not value:
                continue
            if value not in ("0", "1"):
                raise ValueError(f"invalid human_grade at line {reader.line_num}")
            reviewed += 1
            if int(value) != grade:
                disagreements.append(dict(split=row["split"], qid=row["qid"], did=row["did"],
                                          human=int(value), generated=grade))
    if expected:
        raise ValueError(f"missing {len(expected)} review pairs")
    return dict(total=total, reviewed=reviewed, pending=total-reviewed,
                agreement=(reviewed-len(disagreements))/reviewed if reviewed else None,
                disagreements=disagreements)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("results/campus-v2"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--large", action="store_true", help="Use the 20-campus v2.1 layout")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--review", type=Path, help="Check a filled or partial review CSV")
    mode.add_argument("--check", action="store_true", help="Verify existing data without writing")
    args = parser.parse_args()
    if args.review:
        audit(args.output)
        print(json.dumps(review_status(args.output, args.review), indent=2))
        return
    if not args.check:
        if args.output.exists():
            parser.error("Output exists. Use --check or choose a new --output directory.")
        build(args.output, args.seed, campus.LARGE_VERSION if args.large else campus.VERSION)
    report = audit(args.output)
    if not args.check:
        dump(args.output / "quality.json", report)
        write_review(args.output)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

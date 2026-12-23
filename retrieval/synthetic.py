"""Create or audit the offline campus dataset without calling a model."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from . import campus
from .data import load_dataset


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf8")


def build(root, seed):
    root.mkdir(parents=True, exist_ok=False)
    for split in campus.SITES:
        folder = root / split
        folder.mkdir()
        docs, queries = campus.generate(split, seed)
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
            "version": campus.VERSION, "generator": "campus", "seed": seed,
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
        _, metadata = campus.generate(split, manifest["seed"])
        counts = Counter(g for rel in labels.values() for g in rel.values())
        report[split] = {
            **manifest, "positive_pairs": counts[1], "hard_negative_pairs": counts[0],
            "groups": dict(Counter(q["group"] for q in metadata.values())),
            "mean_query_words": round(mean(len(q.split()) for q in queries.values()), 2),
            "mean_document_words": round(mean(len(d.split()) for d in docs.values()), 2),
            "positive_counts": dict(Counter(sum(rel.values()) for rel in labels.values())),
        }
    dev, test = splits["dev"], splits["test"]
    if dev[2] != test[2]:
        raise ValueError("split seed mismatch")
    check_overlap(dev[0], test[0])
    check_overlap(dev[1], test[1])
    return {"splits": report, "exact_split_overlap": 0, "shared_templates": True}


def write_review(root):
    """Sample both positive and near-miss pairs for each wording group."""
    with (root / "review.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["split", "group", "qid", "did", "query", "document", "human_grade", "notes"])
        for split in campus.SITES:
            docs, queries, labels, manifest = load_dataset(root / split)
            _, metadata = campus.generate(split, manifest["seed"])
            for i, group in enumerate(campus.GROUPS):
                ids = [key for key, q in metadata.items() if q["group"] == group]
                qid = ids[(manifest["seed"] + i * 7) % len(ids)]
                for did, grade in labels[qid].items():
                    writer.writerow([split, group, qid, did, queries[qid], docs[did], "", ""])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("results/campus-v2"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--check", action="store_true", help="Verify existing data without writing")
    args = parser.parse_args()
    if not args.check:
        if args.output.exists():
            parser.error("Output exists. Use --check or choose a new --output directory.")
        build(args.output, args.seed)
    report = audit(args.output)
    if not args.check:
        dump(args.output / "quality.json", report)
        write_review(args.output)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

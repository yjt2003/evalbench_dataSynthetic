import csv
import hashlib
import json


def read_items(path):
    items = {}
    seen = set()
    for line, row in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
        item = json.loads(row)
        key, text = item.get("_id"), item.get("text")
        if not all(isinstance(x, str) and x.strip() for x in (key, text)):
            raise ValueError(f"{path}:{line}: missing _id or text")
        normalized = " ".join(text.casefold().split())
        if key in items or normalized in seen:
            raise ValueError(f"{path}:{line}: duplicate ID or text ({key})")
        items[key] = text
        seen.add(normalized)
    if not items:
        raise ValueError(f"{path}: empty")
    return items


def load_dataset(root):
    docs = read_items(root / "corpus.jsonl")
    queries = read_items(root / "queries.jsonl")
    labels = {qid: {} for qid in queries}
    with (root / "qrels.tsv").open(encoding="utf8", newline="") as f:
        rows = csv.reader(f, delimiter="\t")
        if next(rows, []) != ["query-id", "corpus-id", "score"]:
            raise ValueError("invalid qrels header")
        for qid, did, grade in rows:
            if qid not in queries or did not in docs:
                raise ValueError(f"unknown qrels reference: {qid}, {did}")
            if did in labels[qid] or grade not in ("0", "1", "2", "3"):
                raise ValueError(f"duplicate or invalid grade: {qid}, {did}")
            labels[qid][did] = int(grade)
    for qid, rel in labels.items():
        if not any(rel.values()):
            raise ValueError(f"{qid}: no positive judgment")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    if (manifest["documents"], manifest["queries"]) != (len(docs), len(queries)):
        raise ValueError("manifest count mismatch")
    content = json.dumps([manifest, docs, queries, labels], sort_keys=True)
    manifest["sha256"] = hashlib.sha256(content.encode()).hexdigest()
    return docs, queries, labels, manifest

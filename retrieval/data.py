import csv
import hashlib
import json

from . import campus


def read_items(path, expected=None):
    items = {}
    seen = set()
    for line, row in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
        item = json.loads(row)
        if not isinstance(item, dict):
            raise ValueError(f"{path}:{line}: expected a JSON object")
        key, text = item.pop("_id", None), item.get("text")
        if not all(isinstance(x, str) and x.strip() for x in (key, text)):
            raise ValueError(f"{path}:{line}: missing _id or text")
        normalized = " ".join(text.casefold().split())
        if key in items or normalized in seen:
            raise ValueError(f"{path}:{line}: duplicate ID or text ({key})")
        if expected is not None and expected.get(key) != item:
            raise ValueError(f"{path}:{line}: inconsistent generated record {key}")
        items[key] = text
        seen.add(normalized)
    if not items:
        raise ValueError(f"{path}: empty")
    if expected is not None and items.keys() != expected.keys():
        raise ValueError(f"{path}: missing records {sorted(expected.keys() - items.keys())}")
    return items


def load_dataset(root):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    expected_docs = expected_queries = None
    if "generator" in manifest:
        if (manifest["generator"] != "campus" or manifest.get("version") != campus.VERSION
                or manifest.get("split") not in campus.SITES or type(manifest.get("seed")) is not int):
            raise ValueError("unsupported generator or invalid manifest")
        expected_docs, expected_queries = campus.generate(manifest["split"], manifest["seed"])
    docs = read_items(root / "corpus.jsonl", expected_docs)
    queries = read_items(root / "queries.jsonl", expected_queries)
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
        if expected_queries is not None:
            expected = campus.judgments(expected_docs, expected_queries[qid])
            if rel != expected:
                changed = sorted(d for d in rel.keys() | expected.keys() if rel.get(d) != expected.get(d))
                raise ValueError(f"{qid}: inconsistent judgments for {changed}")
    if (manifest["documents"], manifest["queries"]) != (len(docs), len(queries)):
        raise ValueError("manifest count mismatch")
    content = json.dumps([manifest, docs, queries, labels], sort_keys=True)
    manifest["sha256"] = hashlib.sha256(content.encode()).hexdigest()
    return docs, queries, labels, manifest

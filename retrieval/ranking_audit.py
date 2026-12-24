"""Reproduce the paper's fixed-weight ablation without changing production retrievers."""
import argparse
import csv
from pathlib import Path
from statistics import mean

import numpy as np
import yaml

from . import campus, model
from .data import load_dataset
from .metrics import evaluate
from .retrievers import BM25, Hybrid, MiniLM, Scoped, mean_ranks, normalise, words

CONFIGS = ("scoped-large", "scoped-v2", "cranfield")


def variants(okapi, plus, dense, eligible):
    """Factor lexical scorer, fusion rule and campus bonus at fixed alpha."""
    scaled = normalise(dense)
    channels = {"MiniLM": dense}
    for label, scores in (("Okapi", okapi), ("Plus", plus)):
        channels[label] = scores
        channels[label + "-RRF"] = sum(
            1 / (Hybrid.OFFSET + mean_ranks(s)) for s in (scores, dense)
        )
        channels[label + "-Mix"] = 0.1 * normalise(scores) + 0.9 * scaled
    for name, values in channels.items():
        yield name, values
        if eligible is not None:
            if name in ("Okapi", "Plus", "MiniLM"):
                values = normalise(values).astype(float)
            yield name + "+C", values + 2 * eligible


def summarize(dataset, name, group, rows):
    result = dict(dataset=dataset, method=name, group=group, n=len(rows))
    for key in ("ndcg@3", "recall@3", "mrr@3"):
        result[key] = f"{mean(r[key] for r in rows):.8f}"
    result["misses"] = sum(r["recall@3"] == 0 for r in rows)
    result["hnr@1"] = (f"{mean(r['hn'] for r in rows):.8f}" if group != "external" else "")
    return result


def run(root, config, writer, single_thread=False):
    spec = yaml.safe_load((Path("experiments") / f"{config}.yaml").read_text())
    docs, queries, labels, meta = load_dataset(root / Path(spec["dataset"]).relative_to("results"))
    if spec["sha256"] != meta["sha256"] or spec["k"] != 3:
        raise ValueError("unmatched evaluation corpus or cutoff")
    internal = meta.get("generator") == "campus"
    details = campus.from_manifest(meta)[1] if internal else {}
    ids = sorted(docs)
    texts = [docs[i] for i in ids]
    lexical, encoder = BM25(texts), MiniLM(texts, single_thread=single_thread)
    # On Cranfield only BM25Plus is used. No campus constraint is evaluated.
    plus = Scoped(texts, dense_weight=0)
    results = {}
    for qid, query in queries.items():
        relevance = labels[qid]
        eligible = plus.candidates(query) if internal else None
        for name, scores in variants(lexical.scores(query), plus.lexical.get_scores(words(query)),
                                     encoder.scores(query), eligible):
            if not np.isfinite(scores).all():
                raise ValueError("nonfinite score")
            order = np.argsort(-scores, kind="stable")[:3]
            top = [ids[i] for i in order]
            row = evaluate(top, relevance, 3)
            row["hn"] = int(relevance.get(top[0]) == 0)
            row["group"] = details[qid]["group"] if internal else "external"
            results.setdefault(name, []).append(row)
            writer.writerow([config, name, qid, *top])
    for method, rows in results.items():
        yield summarize(config, method, "all" if internal else "external", rows)
        if internal:
            for group in sorted({r["group"] for r in rows}):
                yield summarize(config, method, group, [r for r in rows if r["group"] == group])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results"))
    parser.add_argument("--out", type=Path, default=Path("results/ranking-audit"))
    parser.add_argument("--datasets", nargs="+", choices=CONFIGS, default=CONFIGS)
    parser.add_argument("--single-thread", action="store_true", help="Use one ONNX intra/inter-op thread")
    args = parser.parse_args()
    model.CACHE = args.root / "minilm"
    args.out.mkdir(exist_ok=True, parents=True)
    with (args.out / "rankings.csv").open("w", newline="") as ranks, (
        args.out / "summary.csv"
    ).open("w", newline="") as summary:
        writer = csv.writer(ranks)
        writer.writerow(["dataset", "method", "query", "rank1", "rank2", "rank3"])
        table = None
        for config in args.datasets:
            print(config, flush=True)
            for row in run(args.root, config, writer, args.single_thread):
                if table is None:
                    table = csv.DictWriter(summary, fieldnames=row, lineterminator="\n")
                    table.writeheader()
                table.writerow(row)
            summary.flush()


if __name__ == "__main__":
    main()

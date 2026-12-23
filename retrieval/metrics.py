from statistics import mean
from math import log2


def evaluate(ranking, labels, k):
    """Binary relevance for precision/recall/MRR and exponential gains for nDCG."""
    if k < 1 or len(set(ranking)) != len(ranking):
        raise ValueError("expected positive k and unique document IDs")
    positives = sum(g > 0 for g in labels.values())
    if not positives:
        raise ValueError("no positive judgment")
    grades = [labels.get(d, 0) for d in ranking[:k]]
    hits = [i for i, g in enumerate(grades, 1) if g > 0]

    def dcg(values):
        return sum((2 ** g - 1) / log2(i + 2) for i, g in enumerate(values))

    ideal = sorted(labels.values(), reverse=True)[:k]
    return {
        f"precision@{k}": len(hits) / k,
        f"recall@{k}": len(hits) / positives,
        f"mrr@{k}": 1 / hits[0] if hits else 0.0,
        f"ndcg@{k}": dcg(grades) / dcg(ideal),
    }


def score_predictions(predictions, labels, k, groups=None, progress=None):
    rows, rankings, summary, grouped = [], [], [], []
    for name, predictions_by_id in predictions.items():
        scores = []
        for qid, top in predictions_by_id.items():
            if progress:
                progress.check()
            metrics = evaluate([did for did, _ in top], labels[qid], k)
            scores.append(metrics)
            row = dict(model=name, query=qid, **metrics)
            if groups:
                row["group"] = groups[qid]
                row["hard_negative_at_1"] = int(labels[qid].get(top[0][0]) == 0)
            rows.append(row)
            for rank, (did, value) in enumerate(top, 1):
                pair = dict(model=name, query=qid, rank=rank, document=did,
                            score=float(value), grade=labels[qid].get(did, 0))
                if groups:
                    pair["judged"] = did in labels[qid]
                rankings.append(pair)
        summary.append(dict(model=name, **{
            key: mean(m[key] for m in scores) for key in scores[0]
        }))
        if groups:
            for group in sorted(set(groups.values())):
                subset = [r for r in rows if r["model"] == name and r["group"] == group]
                averages = {key: mean(r[key] for r in subset)
                            for key in [*scores[0], "hard_negative_at_1"]}
                grouped.append(dict(model=name, group=group, queries=len(subset), **averages))
    results = {"summary": summary, "per_query": rows, "rankings": rankings}
    if groups:
        results["by_group"] = grouped
    return results

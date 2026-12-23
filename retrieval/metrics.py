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

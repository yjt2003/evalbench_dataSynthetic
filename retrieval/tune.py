"""Select a campus fusion weight on development data only, with cached component scores."""
import argparse
import json
from pathlib import Path
from statistics import mean

from .data import load_dataset
from .metrics import evaluate
from .retrievers import Scoped, normalise, words

WEIGHTS = (0.0, 0.25, 0.5, 0.75, 0.9, 1.0)


def sweep(path):
    docs, queries, labels, meta = load_dataset(path)
    if meta.get("split") != "dev" or meta.get("generator") != "campus":
        raise ValueError("tuning requires campus dev")
    ids = sorted(docs)
    index = Scoped([docs[key] for key in ids], dense_weight=0.5)
    scores = {w: [] for w in WEIGHTS}
    for qid, query in queries.items():
        lexical = normalise(index.lexical.get_scores(words(query)))
        dense = normalise(index.dense.scores(query))
        boost = 2 * index.candidates(query)
        for weight in WEIGHTS:
            values = (1 - weight) * lexical + weight * dense + boost
            ranking = sorted(range(len(ids)), key=lambda i: -values[i])[:3]
            scores[weight].append(evaluate([ids[i] for i in ranking], labels[qid], 3)["ndcg@3"])
    averages = {w: mean(values) for w, values in scores.items()}
    # Endpoints are single retrievers. Tie-break in favour of less dense weight.
    winner = max(WEIGHTS[1:-1], key=averages.get)
    return dict(dataset=meta, metric="ndcg@3", scores=averages, hybrid_dense_weight=winner)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dev", type=Path)
    print(json.dumps(sweep(parser.parse_args().dev), indent=2))

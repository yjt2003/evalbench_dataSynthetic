import numpy as np
import pytest

from retrieval.ranking_audit import summarize, variants
from retrieval.retrievers import Hybrid, normalise


def example(mask):
    okapi = np.array([1., 4., 4.])
    plus = np.array([4., 5., 6.])
    dense = np.array([.1, .5, .2])
    return dict(variants(okapi, plus, dense, mask))


def test_factorial_comparisons_hold_other_scores_fixed():
    mask = np.array([True, False, False])
    scores = example(mask)
    assert len(scores) == 14
    assert scores["Okapi-RRF"][1] == pytest.approx(
        1 / (Hybrid.OFFSET + 1.5) + 1 / (Hybrid.OFFSET + 1)
    )
    np.testing.assert_allclose(scores["Plus-Mix"], [0, .95, .325])
    for name in example(None):
        base = scores[name]
        if name in ("MiniLM", "Okapi", "Plus"):
            base = normalise(base)
        np.testing.assert_allclose(scores[name + "+C"], base + 2 * mask)
        assert np.argmax(scores[name + "+C"]) == 0


def test_external_audit_keeps_campus_rules_and_hnr_out():
    methods = example(None)
    assert len(methods) == 7 and all("+C" not in name for name in methods)
    row = {"ndcg@3": 0, "recall@3": 0, "mrr@3": 0, "hn": 1}
    result = summarize("cranfield", "MiniLM", "external", [row])
    assert result["hnr@1"] == "" and result["misses"] == 1

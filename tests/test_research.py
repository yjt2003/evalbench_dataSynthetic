import numpy as np

from retrieval import campus, synthetic
from retrieval.retrievers import Hybrid, mean_ranks


def test_rrf_honors_ties():
    assert mean_ranks([0, 2, 2, 1]).tolist() == [4, 1.5, 1.5, 3]

    class Fixed:
        def __init__(self, values):
            self.values = values

        def scores(self, text):
            return self.values

    engine = Hybrid.__new__(Hybrid)
    engine.engines = Fixed([0, 0, 0]), Fixed([1, 3, 2])
    assert np.argmax(engine.scores("query")) == 1


def test_large_is_versioned(tmp_path):
    root = tmp_path / "large"
    synthetic.build(root, 42, campus.LARGE_VERSION)
    report = synthetic.audit(root)
    assert report["splits"]["test"]["queries"] == 1344
    assert report["splits"]["test"]["documents"] == 384
    assert report["exact_split_overlap"] == 0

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


def test_knowledge_search():
    from retrieval.knowledge import search
    documents = [{"text": "检索实验 BM25"}, {"text": "模型对比"}]
    assert search("检索", documents)[0]["text"] == documents[0]["text"]
    assert search("no_such_word", documents) == []


def test_dashboard_and_container_input(tmp_path, monkeypatch):
    import hashlib
    import pytest
    from pathlib import Path
    from retrieval import experiment
    from retrieval.__main__ import submit
    from retrieval.dashboard import snapshot
    from retrieval.data import load_dataset
    from retrieval.sandbox import stage

    monkeypatch.setattr(experiment, "ROOT", tmp_path / "runs")
    digest = load_dataset(Path("datasets/synthetic_retrieval/v1"))[3]["sha256"]
    config = tmp_path / "experiment.yaml"
    raw = (f"name: small\ndataset: datasets/synthetic_retrieval/v1\nversion: 1.0.0\n"
           f"sha256: {digest}\nretrievers: [bm25]\nk: 3\n")
    config.write_text(raw)
    with pytest.raises(ValueError, match="changed"):
        stage(config, "wrong", tmp_path)
    mounts = stage(config, hashlib.sha256(raw.encode()).hexdigest(), tmp_path)
    assert len(mounts) == 2
    assert len(list(mounts[0][0].iterdir())) == 4
    record = submit(config=config)
    data = snapshot(record["run_id"])
    assert len(data["queries"]) == 8
    assert len(data["queries"]["Q1"]["ranks"]["bm25"]) == 3

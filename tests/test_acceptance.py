import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest

from retrieval import acceptance, agent, experiment, knowledge, model
from retrieval.analysis import verify
from retrieval.data import load_dataset
from retrieval.__main__ import submit


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "experiments").mkdir()
    shutil.copy("experiments/campus-bm25.yaml", tmp_path / "experiments")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RETRIEVAL_OFFLINE", "1")
    return tmp_path


def test_offline_acceptance(workspace, monkeypatch):
    monkeypatch.setattr(model, "verify", lambda: pytest.fail("no weights needed"))
    result = acceptance.accept(Path("accept"), False)
    assert result["state"] == "PASSED"
    assert result["runs"][0]["review"]["agreement"] is None
    assert (workspace / "accept/dashboard.html").is_file()
    record = experiment.read_run(result["runs"][0]["run_id"])
    timings = record["timings"]["bm25"]
    assert timings["fresh_queries"] == 336 and timings["p95_ms"] >= timings["p50_ms"]
    assert len(record["artifact_sha256"]) == 4
    with pytest.raises(FileExistsError):
        acceptance.accept(Path("accept"), False)


def test_full_requires_local_model(workspace, monkeypatch):
    monkeypatch.setattr(model, "urlopen", lambda *a, **k: pytest.fail("attempted download"))
    with pytest.raises(ValueError, match="Offline mode"):
        model.verify(download=True)
    with pytest.raises(ValueError, match="Offline mode"):
        acceptance.accept(Path("failed"), True)
    assert json.loads(Path("failed/acceptance.json").read_text())["state"] == "FAILED"
    with pytest.raises(ValueError, match="offline mode"):
        asyncio.run(agent.plan(agent.Planner(Path("none"), "test"), "test", "disabled"))


def test_replay_integrity(workspace):
    config = Path("experiments/campus-bm25.yaml")
    spec = experiment.ExperimentSpec.parse_yaml(config.read_text())
    acceptance.prepare(spec)
    record = submit(config=config, key="integrity")
    folder = experiment.run_path(record["run_id"])
    verify(record, folder)
    with pytest.raises(ValueError, match="artifact digest"):
        verify({k: v for k, v in record.items() if k != "artifact_sha256"}, folder)
    with pytest.raises(ValueError, match="metric implementations"):
        experiment.compare(record, dict(record, metric_revision="other"))
    with pytest.raises(ValueError, match="primary metric"):
        verify(dict(record, primary_metric="recall@3"), folder)
    snapshot = folder / "experiment.yaml"
    snapshot.write_text(snapshot.read_text() + "# changed")
    with pytest.raises(ValueError, match="configuration snapshot"):
        verify(record, folder)
    shutil.copyfile(config, snapshot)
    ranking = folder / "rankings.csv"
    lines = ranking.read_text().splitlines()
    fields = lines[1].split(",")
    fields[4] = "99999"
    lines[1] = ",".join(fields)
    ranking.write_text("\n".join(lines) + "\n")
    with pytest.raises(ValueError, match="artifact digest"):
        list(knowledge.evidence(record))
    with pytest.raises(ValueError, match="artifact digest"):
        submit(config=config, key="integrity")


def test_legacy_history_quarantined(workspace, monkeypatch, capsys):
    config = Path("experiments/campus-bm25.yaml")
    acceptance.prepare(experiment.ExperimentSpec.parse_yaml(config.read_text()))
    current = submit(config=config)
    old = submit(config=config)
    old.pop("source")
    path = experiment.run_path(old["run_id"]) / "manifest.json"
    path.write_text(json.dumps(old), encoding="utf8")
    monkeypatch.setattr(sys, "argv", ["knowledge", "ndcg@3"])
    capsys.readouterr()
    knowledge.main()
    out = capsys.readouterr()
    assert old["run_id"] in out.err and old["run_id"] not in out.out
    assert current["run_id"] in out.out
    sys.argv.extend(["--run", old["run_id"]])
    with pytest.raises(SystemExit) as exc:
        knowledge.main()
    assert exc.value.code == 2 and "missing run provenance" in capsys.readouterr().err


def test_strict_json_and_qrels(tmp_path):
    root = tmp_path / "data"
    shutil.copytree("datasets/synthetic_retrieval/v1", root)
    path = root / "manifest.json"
    original = path.read_text()
    for raw in ('{"version":"bad",' + original[1:], '{"version":1}', '[]'):
        path.write_text(raw)
        with pytest.raises(ValueError):
            load_dataset(root)
    path.write_text(original)
    with (root / "qrels.tsv").open("a") as f:
        f.write("bad\n")
    with pytest.raises(ValueError, match="qrels row"):
        load_dataset(root)

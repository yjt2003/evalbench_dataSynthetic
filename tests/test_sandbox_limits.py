from pathlib import Path

import pytest
from filelock import FileLock, Timeout

from retrieval import sandbox, worker


def test_bounded_export(tmp_path):
    root = tmp_path / "runs"
    folder = root / "run"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_bytes(b"{}")
    (folder / "ignored").write_bytes(b"do not export")
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ValueError, match="quota"):
        worker.export(root, dest, 1)
    assert not list(dest.iterdir())
    assert worker.export(root, dest, 2) == 2
    assert not (dest / "run/ignored").exists()


def test_concurrency_and_range(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = Path("results/sandbox")
    root.mkdir(parents=True)
    for limit in (0, 513):
        with pytest.raises(ValueError):
            sandbox.launch(Path("example.yaml"), "digest", 10, limit)
    with FileLock(root / "active.lock"), pytest.raises(Timeout):
        sandbox.launch(Path("example.yaml"), "digest", 10)


def test_source_check():
    assert len(worker.check_code()) == 64

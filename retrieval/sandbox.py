"""Launch the fixed retrieval CLI with read-only inputs in a local Linux container."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from . import model
from .analysis import verify
from .data import load_dataset
from .experiment import ExperimentSpec, local_operator, now, run_path

IMAGE = "ais6002-retrieval:local"


def stage(config, digest, temp):
    raw = config.read_text(encoding="utf8")
    if hashlib.sha256(raw.encode()).hexdigest() != digest:
        raise ValueError("configuration changed since review")
    spec = ExperimentSpec.parse_yaml(raw)
    root = Path(spec.dataset)
    if (not root.parts or root.parts[0] not in ("datasets", "results") or ".." in root.parts
            or "," in spec.dataset or "\\" in spec.dataset
            or not root.resolve().is_relative_to(Path.cwd().resolve())
            or root.parts[:2] in (("results", "retrieval"), ("results", "minilm"))
            or len(root.parts) < 2 or root.as_posix() != spec.dataset):
        raise ValueError("expected a project-relative dataset path with forward slashes")
    inputs = temp / "data"
    inputs.mkdir()
    for name in ("manifest.json", "corpus.jsonl", "queries.jsonl", "qrels.tsv"):
        src = root / name
        if not src.resolve().is_relative_to(root.resolve()) or not src.is_file():
            raise ValueError(f"invalid dataset file {name}")
        shutil.copyfile(src, inputs / name)
    spec.check(load_dataset(inputs)[3])
    (temp / "input.yaml").write_text(raw, encoding="utf8")
    mounts = [(inputs, spec.dataset), (temp / "input.yaml", "input.yaml")]
    if set(spec.retrievers) & {"minilm", "hybrid"}:
        model.verify()
        cache = temp / "model"
        cache.mkdir()
        for name in model.FILES:
            shutil.copyfile(model.CACHE / Path(name).name, cache / Path(name).name)
        mounts.append((cache, "results/minilm"))
    return mounts


def launch(config, digest, timeout):
    if timeout < 1:
        raise ValueError("timeout must be positive")
    image = subprocess.check_output(
        ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True).strip()
    name = "retrieval-" + uuid4().hex
    work = Path("results/sandbox") / name
    out = work / "output"
    out.mkdir(parents=True)
    log = dict(image=image, started=now(), timeout=timeout, sha256=digest, state="FAILED",
               operator_sha256=local_operator())
    print(work, flush=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        args = ["docker", "run", "--rm", "--name", name, "--network", "none", "--read-only",
                "--env", "RETRIEVAL_OFFLINE=1",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
                "--cpus=2", "--memory=2g", "--memory-swap=2g", "--tmpfs", "/tmp:size=64m,noexec"]
        if os.name == "posix" and os.getuid() != 0:
            args += ["--user", f"{os.getuid()}:{os.getgid()}"]
        try:
            for src, dest in stage(config, digest, Path(tmp)):
                args += ["--mount", f"type=bind,src={src.resolve()},dst=/app/{dest},readonly"]
            args += ["--mount", f"type=bind,src={out.resolve()},dst=/app/results/retrieval", image]
            with (work / "runner.log").open("wb") as stream:
                result = subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            log["exit_code"] = result.returncode
            result.check_returncode()
            manifest, = out.glob("*/manifest.json")
            record = json.loads(manifest.read_text(encoding="utf8"))
            if record["state"] != "COMPLETED" or record["source"]["sha256"] != digest:
                raise ValueError("container result did not match approved configuration")
            verify(record, manifest.parent)
            dest = run_path(record["run_id"])
            dest.parent.mkdir(exist_ok=True, parents=True)
            if dest.exists():
                raise FileExistsError(dest)
            manifest.parent.rename(dest)
            log.update(state="COMPLETED", run_id=dest.name)
            print(dest)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            log["state"] = "TIMEOUT" if isinstance(exc, subprocess.TimeoutExpired) else "CANCELLED"
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
            raise
        finally:
            log["finished"] = now()
            (work / "execution.json").write_text(json.dumps(log, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    launch(args.config, args.sha256, args.timeout)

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
from time import perf_counter

from filelock import FileLock

from . import model
from .analysis import verify
from .data import load_dataset
from .experiment import ExperimentSpec, local_operator, now, run_path
from .worker import check_code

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


def preflight(config, digest):
    with tempfile.TemporaryDirectory() as tmp:
        mounts = stage(config, digest, Path(tmp))
        return dict(runner_sha256=check_code(), config_sha256=digest,
                    readonly_inputs=[dest for _, dest in mounts])


def launch(config, digest, timeout, output_mib=128):
    if timeout < 1 or not 1 <= output_mib <= 512:
        raise ValueError("positive timeout and 1..512 MiB output required")
    root = Path("results/sandbox")
    root.mkdir(exist_ok=True, parents=True)
    with FileLock(root / "active.lock", timeout=0):
        return _launch(config, digest, timeout, output_mib)


def _launch(config, digest, timeout, output_mib):
    from .agent import link_trace, proposal_trace

    start = perf_counter()
    trace = proposal_trace(config, digest)
    images = subprocess.check_output(
        ["docker", "image", "ls", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}"],
        text=True, timeout=20)
    image, = [line.split()[1] for line in images.splitlines() if line.split()[0] == IMAGE]
    entrypoint = subprocess.check_output(
        ["docker", "image", "inspect", image, "--format", "{{json .Config.Entrypoint}}"],
        text=True, timeout=20)
    if json.loads(entrypoint) != ["python", "-m", "retrieval.worker"]:
        raise ValueError("unexpected entrypoint, rebuild the sandbox image")
    revision = check_code()
    name = "retrieval-" + uuid4().hex
    work = Path("results/sandbox") / name
    out = work / "output"
    out.mkdir(parents=True)
    log = dict(image=image, started=now(), timeout=timeout, sha256=digest, state="FAILED",
               operator_sha256=local_operator(), runner_sha256=revision, output_mib=output_mib,
               limits=dict(cpus=2, memory_mib=2048, pids=128, tmp_mib=64, concurrency=1))
    print(work, flush=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        args = ["docker", "run", "--rm", "--name", name, "--network", "none", "--read-only",
                "--env", "RETRIEVAL_OFFLINE=1",
                "--env", f"RUNNER_SHA256={revision}", "--env", f"OUTPUT_MIB={output_mib}",
                "--tmpfs", f"/app/results/retrieval:size={output_mib}m,noexec,nosuid,mode=1777",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
                "--cpus=2", "--memory=2g", "--memory-swap=2g", "--tmpfs", "/tmp:size=64m,noexec"]
        if os.name == "posix" and os.getuid() != 0:
            args += ["--user", f"{os.getuid()}:{os.getgid()}"]
        try:
            for src, dest in stage(config, digest, Path(tmp)):
                args += ["--mount", f"type=bind,src={src.resolve()},dst=/app/{dest},readonly"]
            args += ["--mount", f"type=bind,src={out.resolve()},dst=/app/export", image]
            with (work / "docker.log").open("wb") as stream:
                result = subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout)
            log["exit_code"] = result.returncode
            if (out / "resources.json").is_file():
                log["resources"] = json.loads((out / "resources.json").read_text(encoding="utf8"))
            if (out / "runner.log").is_file():
                (out / "runner.log").rename(work / "runner.log")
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
            link_trace(record, trace, log["operator_sha256"])
            log.update(state="COMPLETED", run_id=dest.name)
            print(dest)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            log["state"] = "TIMEOUT" if isinstance(exc, subprocess.TimeoutExpired) else "CANCELLED"
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
            raise
        except Exception as exc:
            log["error"] = type(exc).__name__
            raise
        finally:
            log["finished"] = now()
            log["elapsed_seconds"] = perf_counter() - start
            (work / "execution.json").write_text(json.dumps(log, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--output-mib", type=int, default=128)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run:
        print(json.dumps(preflight(args.config, args.sha256), indent=2))
    else:
        launch(args.config, args.sha256, args.timeout, args.output_mib)

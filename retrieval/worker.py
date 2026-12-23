"""Fixed Docker worker. The evaluated process writes only to bounded tmpfs."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from time import perf_counter

OUTPUTS = {"manifest.json", "experiment.yaml", "predictions.db", "predictions.db-shm",
           "predictions.db-wal", "summary.csv", "per_query.csv", "rankings.csv", "by_group.csv"}


def check_code():
    """Compile without execution and fingerprint the exact runner shipped in the image."""
    root = Path(__file__).parent
    digest = hashlib.sha256()
    for source in sorted(root.glob("*.py")):
        raw = source.read_text(encoding="utf8")
        compile(raw, source.name, "exec")
        digest.update(source.name.encode() + b"\0" + raw.encode() + b"\0")
    return digest.hexdigest()


def export(root, target, limit):
    manifest, = root.glob("*/manifest.json")
    source = manifest.parent
    selected = [source / name for name in sorted(OUTPUTS) if (source / name).exists()]
    if source.is_symlink() or any(p.is_symlink() or not p.is_file() for p in selected):
        raise ValueError("unexpected output link or type")
    size = sum(p.stat().st_size for p in selected)
    if size > limit:
        raise ValueError("output quota exceeded")
    dest = target / source.name
    dest.mkdir()
    for path in selected:
        shutil.copyfile(path, dest / path.name)
    return size


def main():
    import resource

    if check_code() != os.environ["RUNNER_SHA256"]:
        raise ValueError("image source mismatch, rebuild the sandbox")
    start = perf_counter()
    target = Path("/app/export")
    root = Path("results/retrieval")
    limit = int(os.environ["OUTPUT_MIB"]) * 1024 * 1024
    log = Path("/tmp/runner.log")
    with log.open("wb") as stream:
        child = subprocess.run([sys.executable, "-m", "retrieval", "--config", "/app/input.yaml"],
                               stdout=stream, stderr=subprocess.STDOUT)
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    stats = dict(wall_seconds=perf_counter() - start, user_seconds=usage.ru_utime,
                 system_seconds=usage.ru_stime, peak_rss_kib=usage.ru_maxrss,
                 exit_code=child.returncode, log_bytes=log.stat().st_size)
    with log.open("rb") as stream:
        stream.seek(max(0, stats["log_bytes"] - 1048576))
        tail = stream.read()
        (target / "runner.log").write_bytes(tail)
    if b"No space left on device" in tail or b"database or disk is full" in tail:
        stats["failure"] = "DISK_QUOTA"
    elif child.returncode == -9:
        stats["failure"] = "SIGKILL"
    try:
        if not child.returncode:
            stats["output_bytes"] = export(root, target, limit)
    finally:
        (target / "resources.json").write_text(json.dumps(stats, indent=2), encoding="utf8")
    return child.returncode if child.returncode >= 0 else 128 - child.returncode


if __name__ == "__main__":
    sys.exit(main())

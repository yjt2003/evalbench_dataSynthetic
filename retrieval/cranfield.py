"""Offline conversion of the pinned Glasgow Cranfield test collection."""
import argparse
import csv
import hashlib
import json
import re
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

from .data import load_dataset
from .synthetic import dump

SOURCE = "https://ir.dcs.gla.ac.uk/resources/test_collections/cran/cran.tar.gz"
DIGEST = "8c48a8412e4a7e6e0dd5af99c959f8d75fdf88135602adc1a56aa22770652d64"
OUTPUT = Path("results/cranfield-v1")


def records(raw, queries=False):
    # cranqrel uses one-based query positions, not the non-contiguous .I values.
    for index, entry in enumerate(re.split(r"(?m)^\.I +", raw)[1:], 1):
        lines = entry.splitlines()
        body = lines[lines.index(".W") + 1:]
        if not queries:
            body = lines[lines.index(".T") + 1:lines.index(".A")] + body
        yield str(index) if queries else lines[0].strip(), " ".join(" ".join(body).split())


def convert(archive, output):
    if output.exists():
        raise FileExistsError(output)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != DIGEST:
            raise ValueError("unexpected Cranfield archive digest")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:gz") as source:
            def read(name):
                return source.extractfile(name).read().decode("ascii")
            docs = dict(records(read("cran.all.1400")))
            queries = dict(records(read("cran.qry"), queries=True))
            pairs = [line.split() for line in read("cranqrel").splitlines() if line.strip()]
    empty = [key for key, text in docs.items() if not text]
    if (len(docs), len(queries), len(pairs), empty) != (1400, 225, 1837, ["471", "995"]):
        raise ValueError("unexpected Cranfield layout")
    for did in empty:
        del docs[did]
    manifest = dict(version="1.0.0", collection="cranfield-binary", split="test",
                    source=SOURCE, archive_sha256=DIGEST, documents=len(docs), queries=len(queries),
                    omitted_empty=empty, omitted_qrels=[row for row in pairs if row[1] in empty],
                    query_ids="one-based file order", text="title and abstract",
                    grades={"-1": 0, "1": 1, "2": 1, "3": 1, "4": 1})
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        staging = Path(tmp) / "test"
        staging.mkdir()
        for name, items in (("corpus", docs), ("queries", queries)):
            with (staging / f"{name}.jsonl").open("w", encoding="utf8") as f:
                for key, text in items.items():
                    print(json.dumps(dict(_id=key, text=text)), file=f)
        with (staging / "qrels.tsv").open("w", encoding="utf8", newline="") as f:
            writer = csv.writer(f, delimiter="\t")
            writer.writerow(["query-id", "corpus-id", "score"])
            for qid, did, grade in pairs:
                if did not in empty:
                    writer.writerow([qid, did, manifest["grades"][grade]])
        dump(staging / "manifest.json", manifest)
        result = load_dataset(staging)[3]
        staging.rename(output)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("results/sources/cran.tar.gz"))
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    print(json.dumps(convert(args.archive, args.output), indent=2))


if __name__ == "__main__":
    main()

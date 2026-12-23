"""Create a self-contained review form containing no generated labels."""
import argparse
import csv
import json
from pathlib import Path

from .synthetic import audit, review_status


def export(root, file, output):
    report = audit(root)
    review_status(root, file)
    with file.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    data = json.dumps(dict(version=report["splits"]["test"]["version"], rows=rows),
                      ensure_ascii=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("blind.html").read_text(encoding="utf8")
    with output.open("x", encoding="utf8") as stream:
        stream.write(template.replace("__REVIEW__", data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    target = args.output or args.root / "blind-review.html"
    export(args.root, args.review or args.root / "review.csv", target)
    print(target)


if __name__ == "__main__":
    main()

"""Create a self-contained, offline dashboard from explicitly selected runs."""
import argparse
import json
from pathlib import Path

from .analysis import rows_from, verify
from .data import load_dataset
from .experiment import read_run, run_path


def snapshot(run_id):
    record = read_run(run_id)
    if record.get("state") != "COMPLETED":
        raise ValueError(f"expected completed run: {run_id}")
    folder = run_path(run_id)
    verify(record, folder)
    docs, queries, _, meta = load_dataset(Path(record["path"]))
    query_data = {qid: dict(text=text, scores={}, ranks={}) for qid, text in queries.items()}
    for row in rows_from(folder, "per_query"):
        item = query_data[row.pop("query")]
        item["group"] = row.pop("group", "")
        model = row.pop("model")
        item["scores"][model] = {key: float(value) for key, value in row.items()}
    for row in rows_from(folder, "rankings"):
        item = query_data[row["query"]]
        item["ranks"].setdefault(row["model"], []).append([row["document"], int(row["grade"])])
    return dict(id=run_id, name=record["spec"]["name"], version=meta["version"],
                primary=record["primary_metric"], docs=docs, queries=query_data,
                summary=record["summary"], groups=rows_from(folder, "by_group")
                if "by_group.csv" in record["artifacts"] else [])


def export(ids, output):
    data = json.dumps([snapshot(key) for key in ids], ensure_ascii=False, allow_nan=False)
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf8")
    output.write_text(template.replace("__RUN_DATA__", data.replace("<", "\\u003c")), encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="+")
    parser.add_argument("--output", type=Path, default=Path("results/dashboard.html"))
    args = parser.parse_args()
    export(args.ids, args.output)
    print(args.output)


if __name__ == "__main__":
    main()

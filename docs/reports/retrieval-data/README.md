# Retrieval data for Tables 6–8

| Table | Collection | Queries | Methods | Saved rankings |
| --- | --- | ---: | ---: | ---: |
| 6 | [Campus v2.1](f6db5e30-b634-4982-b4a5-dd6b1976e02a/) | 1,344 | 6 | 8,064 |
| 6 | [Campus v2.0](6d84d97d-7a49-4eba-b9c0-5256aeef1944/) | 336 | 6 | 2,016 |
| 7–8 | [Campus v2.1, Campus v2.0 and Cranfield](ablation-rankings.csv) | 1,344 / 336 / 225 | 14 / 14 / 7 | 25,095 |

Each Table 6 directory preserves the original configuration, manifest, top-three rankings, per-query metrics, group scores and summary. The manifests record uncommitted working-tree changes at run time. Use the saved rankings and dataset digests to check the scores. The recorded base revision alone does not capture those changes.

For Tables 7–8, each CSV row contains the three document IDs in rank order for one dataset, method and query. [Aggregate and group scores](../ranking-audit.csv) use the same dataset and method names. The [audit implementation](../../../retrieval/ranking_audit.py) defines each variant.

## Check Table 6 offline

Run from the repository root with the retrieval dependencies installed. Generate the two datasets in a clean checkout. If the output directories already exist, append `--check` to each generation command.

```powershell
python -m retrieval.synthetic --output results/campus-v2 --seed 42
python -m retrieval.synthetic --output results/campus-large --large --seed 42
python -c "import json,pathlib; from retrieval.analysis import verify; runs=list(pathlib.Path('docs/reports/retrieval-data').glob('*/manifest.json')); assert len(runs)==2; [verify(json.loads(p.read_bytes()), p.parent) for p in runs]; print('Both runs verified')"
```

The check recomputes scores from saved document IDs and relevance labels, then verifies CSV digests. It requires no model inference.

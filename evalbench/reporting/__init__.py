from .csv import CsvReporter
from .report import Reporter


def get_reporters(reporting_config, job_id, run_time) -> list[Reporter]:
    """Returns the reporters enabled in a run config.

    This fork keeps only the CSV reporter. The BigQuery, GCS artifact and
    delegated (gRPC) reporters from upstream were removed.
    """
    reporters: list[Reporter] = []
    if not reporting_config:
        return reporters

    if "csv" in reporting_config:
        reporters.append(CsvReporter(
            reporting_config["csv"], job_id, run_time))
    return reporters

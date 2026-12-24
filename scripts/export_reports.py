"""Export the reports of the latest completed run again."""

import argparse
from pathlib import Path

from audit_monitor.config import REPORTS_DIR, DatabaseSettings
from audit_monitor.database import create_engine
from audit_monitor.reporting import export_reports, latest_run_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports", type=Path, default=REPORTS_DIR)
    args = parser.parse_args()

    engine = create_engine(DatabaseSettings())
    run_id = latest_run_id(engine)
    export_reports(engine, run_id, args.reports)
    print(f"Run {run_id} exported to {args.reports}")


if __name__ == "__main__":
    main()

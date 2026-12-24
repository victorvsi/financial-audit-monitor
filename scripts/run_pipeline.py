"""Load the source files, run the audit rules, measure detection quality and export reports."""

import argparse
import logging
from pathlib import Path

from audit_monitor.config import (
    CONFIG_DIR,
    REPORTS_DIR,
    SOURCE_DIR,
    AuditRules,
    DatabaseSettings,
)
from audit_monitor.database import create_engine, initialize_schema, reset_data
from audit_monitor.metrics import Metrics, evaluate_run
from audit_monitor.pipeline import run_pipeline
from audit_monitor.reporting import export_reports


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE_DIR)
    parser.add_argument("--rules", type=Path, default=CONFIG_DIR / "audit_rules.yaml")
    parser.add_argument("--reports", type=Path, default=REPORTS_DIR)
    parser.add_argument(
        "--reset", action="store_true", help="delete all stored records before loading"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    rules = AuditRules.from_yaml(args.rules)
    engine = create_engine(DatabaseSettings())
    initialize_schema(engine)
    if args.reset:
        reset_data(engine)

    run_id = run_pipeline(engine, args.source, rules)
    export_reports(engine, run_id, args.reports)

    evaluation = evaluate_run(engine, run_id)
    print(f"\n{'Rule':<20}{'TP':>5}{'FP':>5}{'FN':>5}{'Precision':>11}{'Recall':>9}{'F1':>8}")
    for rule, metrics in evaluation.by_rule.items():
        print(_format_row(rule, metrics))
    print(_format_row("OVERALL", evaluation.overall))
    print(f"\nReports written to {args.reports}")


def _format_row(name: str, metrics: Metrics) -> str:
    ratios = [
        "n/a" if value is None else f"{value:.1%}"
        for value in (metrics.precision, metrics.recall, metrics.f1_score)
    ]
    return (
        f"{name:<20}{metrics.true_positives:>5}{metrics.false_positives:>5}"
        f"{metrics.false_negatives:>5}{ratios[0]:>11}{ratios[1]:>9}{ratios[2]:>8}"
    )


if __name__ == "__main__":
    main()

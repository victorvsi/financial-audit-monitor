"""Compare settings of the supplier deviation rule on seeds that are not used in the reports.

The published results come from the seed in config/generator.yaml. Choosing thresholds on that
same data would make the metrics look better than they are, so this script leaves it out.
"""

from itertools import product

from audit_monitor.audit import run_audit
from audit_monitor.config import (
    CONFIG_DIR,
    AuditRules,
    DatabaseSettings,
    GeneratorSettings,
    RuleCode,
)
from audit_monitor.database import reset_data, start_run, temporary_database
from audit_monitor.etl import SOURCE_COLUMNS, load, validate_source
from audit_monitor.generator import generate_dataset
from audit_monitor.metrics import evaluate_run

CALIBRATION_SEEDS = range(1, 9)
MINIMUM_HISTORY = (5, 8, 10)
DEVIATION_THRESHOLD = (2.5, 3.5, 5.0)
MINIMUM_SCALE_RATIO = (0.05, 0.10)


def main() -> None:
    rules = AuditRules.from_yaml(CONFIG_DIR / "audit_rules.yaml")
    generator = GeneratorSettings.from_yaml(CONFIG_DIR / "generator.yaml")
    if generator.seed in CALIBRATION_SEEDS:
        raise SystemExit("The reported seed must not be a calibration seed")

    grid = list(product(MINIMUM_HISTORY, DEVIATION_THRESHOLD, MINIMUM_SCALE_RATIO))
    totals = {setting: [0, 0, 0] for setting in grid}
    with temporary_database(DatabaseSettings(), "audit_monitor_calibration") as engine:
        for seed in CALIBRATION_SEEDS:
            dataset = generate_dataset(generator.model_copy(update={"seed": seed}))
            source = {table: getattr(dataset, table) for table in SOURCE_COLUMNS}
            reset_data(engine)
            load(engine, start_run(engine), validate_source(source))
            for setting in grid:
                run_id = start_run(engine)
                run_audit(engine, run_id, _with_deviation(rules, *setting))
                metrics = evaluate_run(engine, run_id).by_rule[RuleCode.SUPPLIER_DEVIATION]
                totals[setting][0] += metrics.true_positives
                totals[setting][1] += metrics.false_positives
                totals[setting][2] += metrics.false_negatives

    print(f"Seeds {CALIBRATION_SEEDS.start} to {CALIBRATION_SEEDS.stop - 1}, added together\n")
    print("history  threshold  scale floor     TP    FP    FN  precision  recall     F1")
    for (history, threshold, ratio), (tp, fp, fn) in totals.items():
        print(
            f"{history:>7}{threshold:>11}{ratio:>13.2f}{tp:>7}{fp:>6}{fn:>6}"
            f"{tp / (tp + fp):>11.1%}{tp / (tp + fn):>8.1%}{2 * tp / (2 * tp + fp + fn):>7.1%}"
        )


def _with_deviation(rules: AuditRules, history: int, threshold: float, ratio: float) -> AuditRules:
    values = rules.supplier_deviation.model_dump() | {
        "minimum_history": history,
        "deviation_threshold": threshold,
        "minimum_scale_ratio": ratio,
    }
    return AuditRules.model_validate(rules.model_dump() | {"supplier_deviation": values})


if __name__ == "__main__":
    main()

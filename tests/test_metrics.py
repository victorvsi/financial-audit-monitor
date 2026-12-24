import json

import pandas as pd
import pytest
import sqlalchemy as sa

from audit_monitor.config import CONFIG_DIR, AuditRules
from audit_monitor.etl import SourceSchemaError
from audit_monitor.metrics import AnomalyKey, evaluate, evaluate_run, measure
from audit_monitor.pipeline import run_pipeline
from audit_monitor.reporting import NoCompletedRunError, export_reports, latest_run_id

RULES = AuditRules.from_yaml(CONFIG_DIR / "audit_rules.yaml")


def key(entity_id: int, rule: str = "DUPLICATE_INVOICE") -> AnomalyKey:
    return AnomalyKey(rule, "invoice", str(entity_id))


def test_counts_and_ratios():
    metrics = measure(expected={key(1), key(2), key(3), key(4)}, detected={key(1), key(2), key(9)})

    assert (metrics.true_positives, metrics.false_positives, metrics.false_negatives) == (2, 1, 2)
    assert metrics.precision == 0.6667
    assert metrics.recall == 0.5
    assert metrics.f1_score == 0.5714


def test_equal_totals_do_not_hide_wrong_findings():
    metrics = measure(expected={key(1), key(2)}, detected={key(3), key(4)})

    assert metrics.expected == metrics.detected
    assert (metrics.precision, metrics.recall, metrics.f1_score) == (0, 0, 0)


@pytest.mark.parametrize(
    ("expected", "detected", "ratios"),
    [
        (set(), set(), (None, None, None)),
        ({key(1)}, set(), (None, 0, 0)),
        (set(), {key(1)}, (0, None, 0)),
    ],
)
def test_a_ratio_without_a_denominator_is_undefined(expected, detected, ratios):
    metrics = measure(expected, detected)

    assert (metrics.precision, metrics.recall, metrics.f1_score) == ratios


def test_two_anomalies_of_one_invoice_are_evaluated_separately():
    both = [key(1, "DUPLICATE_INVOICE"), key(1, "UNKNOWN_SUPPLIER")]

    evaluation = evaluate(expected=both, detected=both[:1])

    assert evaluation.overall.true_positives == 1
    assert evaluation.false_negatives == [key(1, "UNKNOWN_SUPPLIER")]


def test_the_same_finding_is_counted_once():
    evaluation = evaluate(expected=[key(1)], detected=[key(1), key(1)])

    assert evaluation.overall.detected == 1
    assert evaluation.overall.precision == 1


def test_sql_view_and_python_agree_on_the_full_dataset(engine, source_dir):
    run_id = run_pipeline(engine, source_dir, RULES)
    evaluation = evaluate_run(engine, run_id)

    with engine.connect() as connection:
        rows = connection.execute(
            sa.text("SELECT * FROM vw_audit_metrics WHERE run_id = :run_id"), {"run_id": run_id}
        ).all()

    assert len(rows) == 4
    for row in rows:
        metrics = evaluation.by_rule[row.rule_code]
        assert row.true_positives == metrics.true_positives
        assert row.false_positives == metrics.false_positives
        assert row.false_negatives == metrics.false_negatives
        assert float(row.precision) == metrics.precision
        assert float(row.recall) == metrics.recall
        assert float(row.f1_score) == metrics.f1_score


def test_two_runs_over_the_same_data_give_the_same_metrics(engine, source_dir):
    first = evaluate_run(engine, run_pipeline(engine, source_dir, RULES))
    second = evaluate_run(engine, run_pipeline(engine, source_dir, RULES))

    assert first == second


def test_reports_count_each_affected_invoice_once(engine, source_dir, tmp_path):
    export_reports(engine, run_pipeline(engine, source_dir, RULES), tmp_path)

    monthly = pd.read_csv(tmp_path / "monthly_exceptions.csv")
    invoices = pd.read_csv(tmp_path / "model" / "invoices.csv")
    bridge = pd.read_csv(tmp_path / "model" / "finding_invoices.csv")
    affected = invoices[invoices["invoice_id"].isin(bridge["invoice_id"])]
    summary = pd.read_csv(tmp_path / "audit_summary.csv")

    assert monthly["invoices"].sum() == 1000
    assert monthly["affected_invoices"].sum() == len(affected)
    assert monthly["potential_exposure"].sum() == pytest.approx(affected["amount"].sum())
    # Some invoices break two rules, so adding the rules together would overstate the exposure.
    assert summary["potential_exposure"].sum() > affected["amount"].sum()

    latest_run = json.loads((tmp_path / "latest_run.json").read_text())
    assert latest_run["records_rejected"] == 22
    assert latest_run["findings_count"] == summary["findings"].sum()


def test_a_failed_run_is_recorded_and_never_reported(engine, tmp_path):
    for table in ("vendors", "invoices", "payments", "expected_anomalies"):
        (tmp_path / f"{table}.csv").write_text("wrong_column\n1\n")

    with pytest.raises(SourceSchemaError):
        run_pipeline(engine, tmp_path, RULES)

    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT status FROM audit_runs")) == "FAILED"
    with pytest.raises(NoCompletedRunError):
        latest_run_id(engine)

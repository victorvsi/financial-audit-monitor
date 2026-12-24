"""Exports the results of one run to CSV and JSON files."""

import json
from pathlib import Path
from uuid import UUID

import pandas as pd
import sqlalchemy as sa
from sqlalchemy import Connection, Engine

from audit_monitor.metrics import evaluate_run

# Reports for people and other tools.
REPORTS = {
    "audit_findings": """
        SELECT finding_id, rule_code, entity_type, entity_id, severity, detected_amount,
               description, evidence ->> 'supplier' AS supplier, detected_at, investigation_status
        FROM audit_findings WHERE run_id = :run_id ORDER BY finding_id""",
    "audit_summary": """
        SELECT rule_code, severity, findings, affected_invoices, potential_exposure
        FROM vw_audit_summary WHERE run_id = :run_id ORDER BY rule_code""",
    "monthly_exceptions": """
        SELECT month, invoices, findings, affected_invoices, potential_exposure
        FROM vw_monthly_exceptions WHERE run_id = :run_id ORDER BY month""",
    "supplier_risk": """
        SELECT vendor_reference, vendor_name, findings, affected_invoices, potential_exposure, rules
        FROM vw_vendor_risk WHERE run_id = :run_id
        ORDER BY potential_exposure DESC, vendor_reference""",
}

# Tables of the Power BI model, at the grain of the database.
MODEL_TABLES = {
    "suppliers": """
        SELECT vendor_id, vendor_code, vendor_name, approval_limit, status
        FROM vendors ORDER BY vendor_id""",
    "invoices": """
        SELECT invoice_id, vendor_id, vendor_reference, invoice_number, amount, issue_date, due_date
        FROM invoices ORDER BY invoice_id""",
    "payments": """
        SELECT payment_id, invoice_id, vendor_id, obligation_reference, amount, payment_date,
               approval_status
        FROM payments ORDER BY payment_id""",
    "expected_anomalies": """
        SELECT expected_anomaly_id, rule_code, entity_type, entity_id, expected_amount, scenario_id
        FROM expected_anomalies ORDER BY expected_anomaly_id""",
    "finding_invoices": """
        SELECT finding_id, invoice_id FROM vw_finding_invoices
        WHERE run_id = :run_id ORDER BY finding_id, invoice_id""",
    "etl_rejections": """
        SELECT rejection_id, source_table, source_record_id, rejection_reason
        FROM etl_rejections WHERE run_id = :run_id ORDER BY rejection_id""",
}


class NoCompletedRunError(RuntimeError):
    """There is no completed run to report on."""


def latest_run_id(engine: Engine) -> UUID:
    query = sa.text(
        "SELECT run_id FROM audit_runs WHERE status = 'COMPLETED'"
        " ORDER BY completed_at DESC LIMIT 1"
    )
    with engine.connect() as connection:
        run_id = connection.scalar(query)
    if run_id is None:
        raise NoCompletedRunError("No completed run found. Run scripts/run_pipeline.py first.")
    return run_id


def export_reports(engine: Engine, run_id: UUID, directory: Path) -> None:
    model_directory = directory / "model"
    model_directory.mkdir(parents=True, exist_ok=True)

    with engine.connect() as connection:
        for name, query in REPORTS.items():
            _export_csv(connection, query, run_id, directory / f"{name}.csv")
        for name, query in MODEL_TABLES.items():
            _export_csv(connection, query, run_id, model_directory / f"{name}.csv")
        run = connection.execute(
            sa.text("SELECT * FROM audit_runs WHERE run_id = :run_id"), {"run_id": run_id}
        ).one()

    evaluation = evaluate_run(engine, run_id).as_dict()
    _export_json({"run_id": str(run_id)} | evaluation, directory / "detection_metrics.json")
    _export_json(
        {
            "run_id": str(run.run_id),
            "status": run.status,
            "started_at": run.started_at.isoformat(timespec="seconds"),
            "completed_at": run.completed_at.isoformat(timespec="seconds"),
            "execution_duration_seconds": float(run.execution_duration_seconds),
            "records_processed": run.records_processed,
            "records_rejected": run.records_rejected,
            "findings_count": run.findings_count,
        },
        directory / "latest_run.json",
    )


def _export_csv(connection: Connection, query: str, run_id: UUID, path: Path) -> None:
    result = connection.execute(sa.text(query), {"run_id": run_id} if ":run_id" in query else {})
    # dtype=object keeps Decimal and integer values exactly as the database returned them.
    frame = pd.DataFrame(result.all(), columns=list(result.keys()), dtype=object)
    if "detected_at" in frame:
        frame["detected_at"] = [
            value.isoformat(timespec="seconds") for value in frame["detected_at"]
        ]
    frame.to_csv(path, index=False, lineterminator="\n")


def _export_json(content: dict, path: Path) -> None:
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8", newline="\n")

"""Reads the source files, separates valid from invalid records and loads both."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import pandas as pd
import sqlalchemy as sa
from sqlalchemy import Engine

from audit_monitor.database import append_new_rows, table_for
from audit_monitor.validators import (
    RawRecord,
    RejectedRecordError,
    Row,
    validate_expected_anomaly,
    validate_invoice,
    validate_payment,
    validate_vendor,
)

SOURCE_COLUMNS = {
    "vendors": {"vendor_id", "vendor_code", "vendor_name", "tax_identifier",
                "average_invoice_amount", "approval_limit", "status", "created_at"},
    "invoices": {"invoice_id", "vendor_code", "invoice_number", "barcode", "amount",
                 "issue_date", "due_date", "description", "replaces_invoice_id"},
    "payments": {"payment_id", "invoice_id", "vendor_code", "obligation_reference", "amount",
                 "payment_date", "payment_reference", "approval_status",
                 "approval_limit_snapshot"},
    "expected_anomalies": {"expected_anomaly_id", "entity_type", "entity_id", "rule_code",
                           "expected_severity", "expected_amount", "scenario_id"},
}  # fmt: skip


class SourceSchemaError(ValueError):
    """A source file does not have the expected columns."""


@dataclass(frozen=True)
class Rejection:
    source_table: str
    source_record_id: str
    rejection_reason: str
    raw_payload: str


@dataclass
class ValidatedData:
    vendors: list[Row] = field(default_factory=list)
    invoices: list[Row] = field(default_factory=list)
    payments: list[Row] = field(default_factory=list)
    expected_anomalies: list[Row] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)


@dataclass(frozen=True)
class LoadResult:
    processed: int
    rejected: int
    inserted: dict[str, int]


def read_source(directory: Path) -> dict[str, list[dict[str, str]]]:
    """Read every file as text, so that no value is converted before it is validated."""
    source = {}
    for table, expected in SOURCE_COLUMNS.items():
        frame = pd.read_csv(directory / f"{table}.csv", dtype=str, keep_default_na=False)
        if missing := expected - set(frame.columns):
            raise SourceSchemaError(f"{table}.csv has no column {', '.join(sorted(missing))}")
        source[table] = frame.to_dict(orient="records")
    return source


def validate_source(source: dict[str, list[dict[str, str]]]) -> ValidatedData:
    data = ValidatedData()

    def collect(
        table: str, key: str, target: list[Row], validate: Callable[[RawRecord], Row]
    ) -> None:
        for raw in source[table]:
            try:
                target.append(validate(raw))
            except RejectedRecordError as error:
                data.rejections.append(
                    Rejection(table, raw.get(key, ""), str(error), json.dumps(raw))
                )

    vendor_ids: dict[str, int] = {}

    def vendor(raw: RawRecord) -> Row:
        row = validate_vendor(raw, set(vendor_ids.values()), set(vendor_ids))
        vendor_ids[row["vendor_code"]] = row["vendor_id"]
        return row

    collect("vendors", "vendor_id", data.vendors, vendor)

    invoice_ids: set[int] = set()

    def invoice(raw: RawRecord) -> Row:
        row = validate_invoice(raw, vendor_ids, invoice_ids)
        invoice_ids.add(row["invoice_id"])
        return row

    collect("invoices", "invoice_id", data.invoices, invoice)
    invoices = {row["invoice_id"]: row for row in data.invoices}

    payment_ids: set[int] = set()
    payment_references: set[str] = set()

    def payment(raw: RawRecord) -> Row:
        row = validate_payment(raw, invoices, payment_ids, payment_references)
        payment_ids.add(row["payment_id"])
        payment_references.add(row["payment_reference"])
        return row

    collect("payments", "payment_id", data.payments, payment)
    collect(
        "expected_anomalies",
        "expected_anomaly_id",
        data.expected_anomalies,
        validate_expected_anomaly,
    )
    return data


def load(engine: Engine, run_id: UUID, data: ValidatedData) -> dict[str, int]:
    """Load everything in one transaction: a failure leaves no partial data behind."""
    rejections: list[dict[str, Any]] = [{"run_id": run_id} | vars(r) for r in data.rejections]
    with engine.begin() as connection:
        inserted = {
            "vendors": append_new_rows(connection, "vendors", "vendor_id", data.vendors),
            "invoices": append_new_rows(
                connection, "invoices", "invoice_id", data.invoices, {"source_run_id": run_id}
            ),
            "payments": append_new_rows(connection, "payments", "payment_id", data.payments),
            "expected_anomalies": append_new_rows(
                connection, "expected_anomalies", "expected_anomaly_id", data.expected_anomalies
            ),
        }
        if rejections:
            table = table_for("etl_rejections", list(rejections[0]))
            payload = sa.cast(sa.bindparam("raw_payload"), sa.dialects.postgresql.JSONB)
            connection.execute(sa.insert(table).values(raw_payload=payload), rejections)
    return inserted


def run_etl(engine: Engine, run_id: UUID, directory: Path) -> LoadResult:
    source = read_source(directory)
    data = validate_source(source)
    inserted = load(engine, run_id, data)
    return LoadResult(
        processed=sum(len(records) for records in source.values()),
        rejected=len(data.rejections),
        inserted=inserted,
    )

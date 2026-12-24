"""Validation and normalization of raw text records.

Each validator returns either a typed row or every reason why the record was refused.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

type RawRecord = Mapping[str, str]
type Row = dict[str, Any]

BARCODE_LENGTH = 20
CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999999.99")
VENDOR_STATUSES = frozenset({"ACTIVE", "INACTIVE"})
APPROVAL_STATUSES = frozenset({"PENDING", "APPROVED", "ESCALATED"})


class RejectedRecordError(ValueError):
    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))


@dataclass
class _Reader:
    """Reads the fields of one record and collects the problems found on the way."""

    raw: RawRecord
    problems: list[str] = field(default_factory=list)

    def text(self, name: str) -> str:
        value = self.optional_text(name)
        if value is None:
            self.problems.append(f"{name} is required")
            return ""
        return value

    def optional_text(self, name: str) -> str | None:
        return self.raw.get(name, "").strip() or None

    def choice(self, name: str, allowed: frozenset[str]) -> str:
        value = self.text(name)
        if value and value not in allowed:
            self.problems.append(f"{name} must be one of {', '.join(sorted(allowed))}")
        return value

    def parsed[T](
        self, name: str, parser: Callable[[str], T], *, required: bool = True
    ) -> T | None:
        value = self.text(name) if required else self.optional_text(name)
        if not value:
            return None
        try:
            return parser(value)
        except ValueError as error:
            self.problems.append(f"{name} {error}")
            return None

    def finish(self) -> None:
        if self.problems:
            raise RejectedRecordError(self.problems)


def parse_amount(value: str) -> Decimal:
    # Decimal() alone would also accept "1_000", "1e3" and "NaN".
    if not re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", value):
        raise ValueError("is not a number")
    amount = Decimal(value)
    if amount < 0:
        raise ValueError("must not be negative")
    if amount > MAX_AMOUNT:
        raise ValueError("is too large")
    if amount != amount.quantize(CENT):
        raise ValueError("has more than two decimal places")
    return amount.quantize(CENT)


def parse_id(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,18}", value):
        raise ValueError("is not a valid identifier")
    return int(value)


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("is not a valid date") from None


def parse_timestamp(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("is not a valid timestamp") from None
    if timestamp.tzinfo is None:
        raise ValueError("has no time zone")
    return timestamp


def normalize_barcode(value: str) -> str:
    digits = re.sub(r"[\s.\-]", "", value)
    if not re.fullmatch(rf"[0-9]{{{BARCODE_LENGTH}}}", digits):
        raise ValueError(f"must have {BARCODE_LENGTH} digits")
    return digits


def validate_vendor(raw: RawRecord, accepted_ids: set[int], accepted_codes: set[str]) -> Row:
    reader = _Reader(raw)
    row = {
        "vendor_id": reader.parsed("vendor_id", parse_id),
        "vendor_code": reader.text("vendor_code").upper(),
        "vendor_name": reader.text("vendor_name"),
        "tax_identifier": reader.optional_text("tax_identifier"),
        "average_invoice_amount": reader.parsed(
            "average_invoice_amount", parse_amount, required=False
        ),
        "approval_limit": reader.parsed("approval_limit", parse_amount),
        "status": reader.choice("status", VENDOR_STATUSES),
        "created_at": reader.parsed("created_at", parse_timestamp),
    }
    if row["approval_limit"] == 0:
        reader.problems.append("approval_limit must be positive")
    if row["vendor_id"] in accepted_ids:
        reader.problems.append("vendor_id was already received")
    if row["vendor_code"] in accepted_codes:
        reader.problems.append("vendor_code was already received")
    reader.finish()
    return row


def validate_invoice(raw: RawRecord, vendor_ids: Mapping[str, int], accepted: set[int]) -> Row:
    """Validate an invoice. ``accepted`` holds the invoice identifiers validated so far.

    An unregistered supplier is not a data error: the invoice is kept without a vendor_id and
    left for the audit rules to report.
    """
    reader = _Reader(raw)
    vendor_reference = reader.text("vendor_code").upper()
    row = {
        "invoice_id": reader.parsed("invoice_id", parse_id),
        "vendor_id": vendor_ids.get(vendor_reference),
        "vendor_reference": vendor_reference,
        "invoice_number": reader.text("invoice_number").upper(),
        "normalized_barcode": reader.parsed("barcode", normalize_barcode),
        "amount": reader.parsed("amount", parse_amount),
        "issue_date": reader.parsed("issue_date", parse_date),
        "due_date": reader.parsed("due_date", parse_date),
        "description": reader.optional_text("description"),
        "replaces_invoice_id": reader.parsed("replaces_invoice_id", parse_id, required=False),
    }
    if row["issue_date"] and row["due_date"] and row["due_date"] < row["issue_date"]:
        reader.problems.append("due_date is before issue_date")
    if row["invoice_id"] in accepted:
        reader.problems.append("invoice_id was already received")
    if row["replaces_invoice_id"] is not None and row["replaces_invoice_id"] not in accepted:
        reader.problems.append("replaces_invoice_id does not refer to an accepted invoice")
    reader.finish()
    return row


def validate_payment(
    raw: RawRecord,
    invoices: Mapping[int, Row],
    accepted_ids: set[int],
    accepted_references: set[str],
) -> Row:
    reader = _Reader(raw)
    payment_id = reader.parsed("payment_id", parse_id)
    invoice_id = reader.parsed("invoice_id", parse_id)
    vendor_reference = reader.text("vendor_code").upper()
    invoice = invoices.get(invoice_id) if invoice_id is not None else None
    row = {
        "payment_id": payment_id,
        "invoice_id": invoice_id,
        "vendor_id": invoice["vendor_id"] if invoice else None,
        "obligation_reference": reader.text("obligation_reference"),
        "amount": reader.parsed("amount", parse_amount),
        "payment_date": reader.parsed("payment_date", parse_date),
        "payment_reference": reader.text("payment_reference"),
        "approval_status": reader.choice("approval_status", APPROVAL_STATUSES),
        "approval_limit_snapshot": reader.parsed("approval_limit_snapshot", parse_amount),
    }
    if invoice_id is not None and invoice is None:
        reader.problems.append("invoice_id does not refer to an accepted invoice")
    if invoice and vendor_reference != invoice["vendor_reference"]:
        reader.problems.append("vendor_code differs from the invoice")
    if row["approval_limit_snapshot"] == 0:
        reader.problems.append("approval_limit_snapshot must be positive")
    if payment_id in accepted_ids:
        reader.problems.append("payment_id was already received")
    if row["payment_reference"] in accepted_references:
        reader.problems.append("payment_reference was already received")
    reader.finish()
    return row


def validate_expected_anomaly(raw: RawRecord) -> Row:
    reader = _Reader(raw)
    row = {
        "expected_anomaly_id": reader.parsed("expected_anomaly_id", parse_id),
        "entity_type": reader.text("entity_type"),
        "entity_id": reader.text("entity_id"),
        "rule_code": reader.text("rule_code"),
        "expected_severity": reader.text("expected_severity"),
        "expected_amount": reader.parsed("expected_amount", parse_amount),
        "scenario_id": reader.text("scenario_id"),
    }
    reader.finish()
    return row

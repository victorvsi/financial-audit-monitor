from decimal import Decimal

import pytest

from audit_monitor.validators import (
    RejectedRecordError,
    normalize_barcode,
    parse_amount,
    validate_invoice,
    validate_payment,
    validate_vendor,
)

VENDOR_IDS = {"VND-0001": 1}
VENDOR = {
    "vendor_id": "1",
    "vendor_code": "VND-0001",
    "vendor_name": "Demo",
    "tax_identifier": "",
    "average_invoice_amount": "",
    "approval_limit": "100",
    "status": "ACTIVE",
    "created_at": "2025-01-01T00:00:00+00:00",
}
INVOICE = {
    "invoice_id": "10",
    "vendor_code": "VND-0001",
    "invoice_number": "INV-1",
    "barcode": "99900 00000 00000 00001",
    "amount": "150.10",
    "issue_date": "2026-01-10",
    "due_date": "2026-02-10",
    "description": "",
    "replaces_invoice_id": "",
}
PAYMENT = {
    "payment_id": "1",
    "invoice_id": "10",
    "vendor_code": "VND-0001",
    "obligation_reference": "PO-1",
    "amount": "150.10",
    "payment_date": "2026-02-10",
    "payment_reference": "PAY-1",
    "approval_status": "APPROVED",
    "approval_limit_snapshot": "500.00",
}


def reject_invoice(**changes) -> str:
    with pytest.raises(RejectedRecordError) as error:
        validate_invoice(INVOICE | changes, VENDOR_IDS, accepted={7})
    return str(error.value)


def reject_payment(**changes) -> str:
    invoices = {10: validate_invoice(INVOICE, VENDOR_IDS, set())}
    with pytest.raises(RejectedRecordError) as error:
        validate_payment(PAYMENT | changes, invoices, {5}, {"PAY-5"})
    return str(error.value)


def test_valid_invoice_is_normalized():
    row = validate_invoice(INVOICE | {"invoice_number": " inv-1 "}, VENDOR_IDS, set())

    assert row["vendor_id"] == 1
    assert row["invoice_number"] == "INV-1"
    assert row["normalized_barcode"] == "99900000000000000001"
    assert row["amount"] == Decimal("150.10")


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("-0.01", "must not be negative"),
        ("10.001", "more than two decimal places"),
        ("abc", "is not a number"),
        ("NaN", "is not a number"),
        ("Infinity", "is not a number"),
        ("1_000", "is not a number"),
        ("1e3", "is not a number"),
        ("10000000000000.00", "is too large"),
    ],
)
def test_invalid_amounts_are_refused(value, reason):
    with pytest.raises(ValueError, match=reason):
        parse_amount(value)


def test_amounts_keep_exact_decimal_values():
    assert parse_amount("0.10") + parse_amount("0.20") == Decimal("0.30")
    assert str(parse_amount("5")) == "5.00"


@pytest.mark.parametrize("value", ["9990000000000000000", "9990000000000000000X", "999/00000"])
def test_invalid_barcodes_are_refused(value):
    with pytest.raises(ValueError, match="20 digits"):
        normalize_barcode(value)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"invoice_number": "  "}, "invoice_number is required"),
        ({"vendor_code": ""}, "vendor_code is required"),
        ({"issue_date": "2026-02-30"}, "issue_date is not a valid date"),
        ({"due_date": "2026-01-09"}, "due_date is before issue_date"),
        ({"invoice_id": "7"}, "invoice_id was already received"),
        ({"replaces_invoice_id": "8"}, "does not refer to an accepted invoice"),
    ],
)
def test_invalid_invoices_are_rejected_with_the_reason(changes, reason):
    assert reason in reject_invoice(**changes)


def test_all_problems_of_a_record_are_reported_together():
    reasons = reject_invoice(amount="-1", invoice_number="")

    assert "amount must not be negative" in reasons
    assert "invoice_number is required" in reasons


def test_invoice_from_an_unregistered_supplier_is_kept_for_the_audit():
    row = validate_invoice(INVOICE | {"vendor_code": "VND-9000"}, VENDOR_IDS, set())

    assert row["vendor_id"] is None
    assert row["vendor_reference"] == "VND-9000"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"invoice_id": "11"}, "does not refer to an accepted invoice"),
        ({"vendor_code": "VND-0002"}, "vendor_code differs from the invoice"),
        ({"approval_status": "MAYBE"}, "approval_status must be one of"),
        ({"approval_limit_snapshot": "0"}, "approval_limit_snapshot must be positive"),
        ({"payment_id": "5"}, "payment_id was already received"),
        ({"payment_reference": "PAY-5"}, "payment_reference was already received"),
    ],
)
def test_invalid_payments_are_rejected_with_the_reason(changes, reason):
    assert reason in reject_payment(**changes)


def test_vendor_with_missing_optional_metadata_is_valid():
    row = validate_vendor(VENDOR, set(), set())

    assert row["tax_identifier"] is None
    assert row["average_invoice_amount"] is None


def test_vendor_code_is_normalized_like_the_invoice_reference():
    vendor = validate_vendor(VENDOR | {"vendor_code": "vnd-0001"}, set(), set())
    invoice = validate_invoice(INVOICE | {"vendor_code": "vnd-0001"}, VENDOR_IDS, set())

    assert vendor["vendor_code"] == invoice["vendor_reference"] == "VND-0001"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"vendor_id": "5"}, "vendor_id was already received"),
        ({"vendor_code": "vnd-0005"}, "vendor_code was already received"),
    ],
)
def test_repeated_vendors_are_rejected_with_the_reason(changes, reason):
    with pytest.raises(RejectedRecordError, match=reason):
        validate_vendor(VENDOR | changes, {5}, {"VND-0005"})

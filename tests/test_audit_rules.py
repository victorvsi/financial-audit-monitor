"""Each test builds the smallest set of invoices and payments that triggers a rule or must not."""

from datetime import date, timedelta
from decimal import Decimal
from itertools import count

import pytest
import sqlalchemy as sa

from audit_monitor.audit import run_audit
from audit_monitor.config import CONFIG_DIR, AuditRules, RuleCode
from audit_monitor.database import append_new_rows

RULES = AuditRules.from_yaml(CONFIG_DIR / "audit_rules.yaml")
START = date(2026, 1, 5)


class Ledger:
    """Adds records with valid defaults, so each test states only what matters to it."""

    def __init__(self, engine, run_id):
        self.engine = engine
        self.run_id = run_id
        self.ids = count(1)
        for vendor_id in (1, 2):
            self._add(
                "vendors",
                "vendor_id",
                vendor_id=vendor_id,
                vendor_code=f"VND-000{vendor_id}",
                vendor_name=f"Demo {vendor_id}",
                approval_limit=Decimal(1000),
                status="ACTIVE",
                created_at=START,
            )

    def _add(self, table, key, **row):
        with self.engine.begin() as connection:
            append_new_rows(connection, table, key, [row])

    def invoice(self, amount="100", day=0, vendor=1, reference=None, barcode=None, replaces=None):
        invoice_id = next(self.ids)
        self._add(
            "invoices",
            "invoice_id",
            invoice_id=invoice_id,
            vendor_id=vendor,
            vendor_reference=reference or f"VND-000{vendor}",
            invoice_number=f"INV-{invoice_id}",
            normalized_barcode=barcode or f"{invoice_id:020d}",
            amount=Decimal(amount),
            issue_date=START + timedelta(days=day),
            due_date=START + timedelta(days=day + 30),
            replaces_invoice_id=replaces,
            source_run_id=self.run_id,
        )
        return invoice_id

    def payment(self, amount, day=0, vendor=1, obligation="PO-1", status="APPROVED"):
        payment_id = next(self.ids)
        self._add(
            "payments",
            "payment_id",
            payment_id=payment_id,
            invoice_id=self.invoice(vendor=vendor),
            vendor_id=vendor,
            obligation_reference=obligation,
            amount=Decimal(amount),
            payment_date=START + timedelta(days=day),
            payment_reference=f"PAY-{payment_id}",
            approval_status=status,
            approval_limit_snapshot=Decimal(1000),
        )
        return payment_id

    def findings(self, code, rules=RULES):
        run_audit(self.engine, self.run_id, rules)
        with self.engine.connect() as connection:
            return connection.execute(
                sa.text("SELECT * FROM audit_findings WHERE rule_code = :code ORDER BY finding_id"),
                {"code": code},
            ).all()


@pytest.fixture
def ledger(engine, run_id):
    return Ledger(engine, run_id)


# Duplicate invoices


def test_every_repetition_of_a_barcode_is_reported_except_the_first(ledger):
    first = ledger.invoice(barcode="9" * 20, day=0, amount="100")
    second = ledger.invoice(barcode="9" * 20, day=3, amount="100")
    third = ledger.invoice(barcode="9" * 20, day=5, amount="120")

    findings = ledger.findings(RuleCode.DUPLICATE_INVOICE)

    assert [f.entity_id for f in findings] == [str(second), str(third)]
    assert findings[0].evidence["invoice_ids"] == [first, second, third]
    assert findings[0].evidence["potentially_duplicated_amount"] == 220
    assert "appears on 3 invoices" in findings[0].description


def test_equal_amounts_with_different_barcodes_are_not_duplicates(ledger):
    ledger.invoice(amount="100")
    ledger.invoice(amount="100")

    assert ledger.findings(RuleCode.DUPLICATE_INVOICE) == []


def test_a_corrected_invoice_is_not_a_duplicate_of_the_one_it_replaces(ledger):
    original = ledger.invoice(barcode="9" * 20)
    ledger.invoice(barcode="9" * 20, day=5, replaces=original)

    assert ledger.findings(RuleCode.DUPLICATE_INVOICE) == []


# Unusual supplier amounts


def test_an_amount_far_from_the_supplier_history_is_reported(ledger):
    for day, amount in enumerate(("1000", "1100", "900", "1050", "950")):
        ledger.invoice(amount, day)
    unusual = ledger.invoice("3000", day=10)

    findings = ledger.findings(RuleCode.SUPPLIER_DEVIATION)

    assert [f.entity_id for f in findings] == [str(unusual)]
    assert findings[0].evidence["median_amount"] == 1000
    assert findings[0].evidence["observations"] == 5


def test_a_supplier_without_enough_history_is_not_judged(ledger):
    for day in range(4):
        ledger.invoice("1000", day)
    ledger.invoice("9000", day=10)

    assert ledger.findings(RuleCode.SUPPLIER_DEVIATION) == []


def test_later_invoices_do_not_change_the_baseline(ledger):
    unusual_at_the_time = ledger.invoice("3000", day=5)
    for day in range(5):
        ledger.invoice("1000", day)
    for day in range(6, 20):
        ledger.invoice("3000", day)

    ids = [f.entity_id for f in ledger.findings(RuleCode.SUPPLIER_DEVIATION)]

    assert str(unusual_at_the_time) in ids


def test_invoices_of_the_same_day_are_not_history(ledger):
    for _ in range(5):
        ledger.invoice("1000", day=0)
    ledger.invoice("9000", day=0)

    assert ledger.findings(RuleCode.SUPPLIER_DEVIATION) == []


def test_a_small_readjustment_of_a_fixed_amount_is_not_reported(ledger):
    for day in range(6):
        ledger.invoice("5000", day)
    ledger.invoice("5250", day=10)

    assert ledger.findings(RuleCode.SUPPLIER_DEVIATION) == []


def test_a_large_deviation_of_a_tiny_amount_is_not_reported(ledger):
    for day in range(6):
        ledger.invoice("20", day)
    ledger.invoice("200", day=10)

    assert ledger.findings(RuleCode.SUPPLIER_DEVIATION) == []


# Unknown suppliers


def test_unregistered_and_invalid_references_are_told_apart(ledger):
    ledger.invoice(vendor=None, reference="VND-9000")
    ledger.invoice(vendor=None, reference="TEMP01")

    reasons = [f.evidence["reason"] for f in ledger.findings(RuleCode.UNKNOWN_SUPPLIER)]

    assert reasons == ["MISSING_REGISTRATION", "INVALID_REFERENCE"]


def test_a_supplier_with_missing_optional_metadata_is_known(ledger):
    # The suppliers of the ledger have no tax identifier and no average amount.
    ledger.invoice(vendor=1)

    assert ledger.findings(RuleCode.UNKNOWN_SUPPLIER) == []


# Payment splitting


def test_payments_that_exceed_the_limit_together_are_reported_with_their_ids(ledger):
    payments = [ledger.payment("600", day) for day in (0, 3, 7)]

    findings = ledger.findings(RuleCode.PAYMENT_SPLITTING)

    assert [f.entity_id for f in findings] == ["PO-1"]
    assert findings[0].evidence["payment_ids"] == payments
    assert findings[0].detected_amount == Decimal(1800)


def test_payments_just_outside_the_window_are_not_grouped(ledger):
    ledger.payment("600", day=0)
    ledger.payment("600", day=RULES.payment_splitting.window_days + 1)

    assert ledger.findings(RuleCode.PAYMENT_SPLITTING) == []


def test_a_total_equal_to_the_limit_is_allowed(ledger):
    ledger.payment("500", day=0)
    ledger.payment("500", day=1)

    assert ledger.findings(RuleCode.PAYMENT_SPLITTING) == []


def test_unrelated_payments_to_the_same_supplier_are_not_grouped(ledger):
    ledger.payment("900", day=0, obligation="PO-1")
    ledger.payment("900", day=0, obligation="PO-2")

    assert ledger.findings(RuleCode.PAYMENT_SPLITTING) == []


def test_escalated_payments_did_not_avoid_the_control(ledger):
    ledger.payment("900", day=0, status="ESCALATED")
    ledger.payment("900", day=1, status="ESCALATED")

    assert ledger.findings(RuleCode.PAYMENT_SPLITTING) == []


# Rule execution


def test_running_the_rules_twice_in_one_run_cannot_duplicate_findings(ledger):
    ledger.invoice(vendor=None, reference="VND-9000")
    ledger.findings(RuleCode.UNKNOWN_SUPPLIER)

    with pytest.raises(sa.exc.IntegrityError):
        ledger.findings(RuleCode.UNKNOWN_SUPPLIER)


def test_a_disabled_rule_does_not_run(ledger):
    ledger.invoice(vendor=None, reference="VND-9000")
    disabled = RULES.unknown_supplier.model_copy(update={"enabled": False})

    rules = RULES.model_copy(update={"unknown_supplier": disabled})

    assert ledger.findings(RuleCode.UNKNOWN_SUPPLIER, rules) == []

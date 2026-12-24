from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

import pytest

from audit_monitor.config import CONFIG_DIR, GeneratorSettings
from audit_monitor.generator import generate_dataset

SETTINGS = GeneratorSettings.from_yaml(CONFIG_DIR / "generator.yaml")


@pytest.fixture(scope="module")
def dataset():
    return generate_dataset(SETTINGS)


def test_same_seed_produces_identical_records(dataset):
    assert generate_dataset(SETTINGS) == dataset


def test_different_seed_produces_different_records(dataset):
    other = generate_dataset(SETTINGS.model_copy(update={"seed": 43}))

    assert other.invoices != dataset.invoices


def test_record_counts_follow_the_configuration(dataset):
    assert len(dataset.vendors) == SETTINGS.vendor_count
    assert len(dataset.invoices) == SETTINGS.invoice_count + SETTINGS.malformed_invoice_count
    assert len(dataset.payments) == SETTINGS.payment_count + SETTINGS.malformed_payment_count


def test_every_planted_anomaly_points_to_a_generated_entity(dataset):
    entities = {
        "invoice": {i["invoice_id"] for i in dataset.invoices[: SETTINGS.invoice_count]},
        "obligation": {p["obligation_reference"] for p in dataset.payments},
    }

    assert all(a["entity_id"] in entities[a["entity_type"]] for a in dataset.expected_anomalies)


def test_a_duplicate_of_an_unknown_supplier_invoice_carries_both_anomalies(dataset):
    rules_by_entity = defaultdict(set)
    for anomaly in dataset.expected_anomalies:
        rules_by_entity[anomaly["entity_id"]].add(anomaly["rule_code"])

    assert {"DUPLICATE_INVOICE", "UNKNOWN_SUPPLIER"} in rules_by_entity.values()


def test_split_payments_stay_below_the_limit_and_exceed_it_together(dataset):
    splits = {
        a["entity_id"] for a in dataset.expected_anomalies if a["rule_code"] == "PAYMENT_SPLITTING"
    }
    assert len(splits) == round(SETTINGS.invoice_count * SETTINGS.split_rate)

    for obligation in splits:
        parts = [
            p
            for p in dataset.payments[: SETTINGS.payment_count]
            if p["obligation_reference"] == obligation
        ]
        limit = Decimal(parts[0]["approval_limit_snapshot"])
        assert all(Decimal(p["amount"]) < limit for p in parts)
        assert sum(Decimal(p["amount"]) for p in parts) > limit


def test_legitimate_records_include_repeated_amounts_and_corrected_invoices(dataset):
    planted = {a["entity_id"] for a in dataset.expected_anomalies}
    legitimate = [
        i for i in dataset.invoices[: SETTINGS.invoice_count] if i["invoice_id"] not in planted
    ]
    repeated = Counter((i["vendor_code"], i["amount"]) for i in legitimate)

    assert max(repeated.values()) > 5
    assert any(i["replaces_invoice_id"] for i in legitimate)


def test_invoices_stay_within_the_simulated_period(dataset):
    dates = [i["issue_date"] for i in dataset.invoices[: SETTINGS.invoice_count]]

    assert date.fromisoformat(min(dates)) >= date(2026, 1, 1)
    assert date.fromisoformat(max(dates)) <= date(2026, 6, 30)


def test_identifiers_are_visibly_fictional(dataset):
    assert all(v["vendor_name"].startswith("Demo ") for v in dataset.vendors)
    assert all(
        v["tax_identifier"].startswith("FICTIONAL-") for v in dataset.vendors if v["tax_identifier"]
    )

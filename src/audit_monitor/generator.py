"""Deterministic synthetic data: legitimate activity, planted anomalies and malformed records.

Every anomaly planted here is registered as an expected anomaly. The generator knows the
business scenarios, but not the thresholds of the audit rules, so some planted anomalies are
out of reach for the rules and some legitimate records look suspicious.
"""

import calendar
import random
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd

from audit_monitor.config import GeneratorSettings, RuleCode, Severity

type Record = dict[str, str]

TABLES = ("vendors", "invoices", "payments", "expected_anomalies")

CATEGORIES = ("Packaging", "Logistics", "Cleaning", "Software", "Maintenance", "Utilities")
CENT = Decimal("0.01")
# Applied to suppliers without a registration, which have no limit of their own.
DEFAULT_APPROVAL_LIMIT = Decimal("5000.00")
# An amount is only unusual compared to earlier activity, so none is planted before this.
HISTORY_DAYS = 60

CORRECTED_INVOICES = 6
BLANKET_ORDERS = 5
ESCALATED_ORDERS = 4
STAGED_DELIVERIES = 3

EXPECTED_SEVERITY = {
    RuleCode.DUPLICATE_INVOICE: Severity.HIGH,
    RuleCode.SUPPLIER_DEVIATION: Severity.MEDIUM,
    RuleCode.UNKNOWN_SUPPLIER: Severity.HIGH,
    RuleCode.PAYMENT_SPLITTING: Severity.HIGH,
}


@dataclass(frozen=True)
class Dataset:
    vendors: list[Record]
    invoices: list[Record]
    payments: list[Record]
    expected_anomalies: list[Record]


@dataclass(frozen=True)
class _Vendor:
    vendor_id: int
    code: str
    name: str
    category: str
    typical_amount: Decimal
    variation: float
    seasonal: bool
    approval_limit: Decimal
    active: bool


@dataclass(frozen=True)
class _Payment:
    amount: Decimal
    payment_date: date
    status: str = "APPROVED"


@dataclass(frozen=True)
class _Invoice:
    """Invoice before identifiers exist. ``key`` links drafts to each other."""

    key: int
    vendor_code: str
    vendor: _Vendor | None
    invoice_number: str
    barcode: str
    amount: Decimal
    issue_date: date
    due_date: date
    description: str
    obligation: str
    replaces_key: int | None = None
    is_paid: bool = True
    payments: tuple[_Payment, ...] = ()
    # Rule code and scenario of each anomaly planted on this invoice.
    anomalies: tuple[tuple[RuleCode, str], ...] = ()


@dataclass
class _State:
    settings: GeneratorSettings
    rng: random.Random
    vendors: list[_Vendor]
    invoices: list[_Invoice] = field(default_factory=list)
    # Obligation reference -> scenario of the planted payment split.
    splits: dict[str, str] = field(default_factory=dict)

    @property
    def end_date(self) -> date:
        month_index = self.settings.start_date.month - 1 + self.settings.months
        year = self.settings.start_date.year + month_index // 12
        month = month_index % 12 + 1
        day = min(self.settings.start_date.day, calendar.monthrange(year, month)[1])
        return date(year, month, day) - timedelta(days=1)

    @property
    def active_vendors(self) -> list[_Vendor]:
        return [vendor for vendor in self.vendors if vendor.active]

    def update(self, invoice: _Invoice) -> None:
        self.invoices[invoice.key] = invoice


def generate_dataset(settings: GeneratorSettings) -> Dataset:
    # Seeding with text keeps the stream identical across Python versions and platforms.
    rng = random.Random(f"financial-audit-monitor:{settings.seed}")
    state = _State(settings, rng, _build_vendors(settings, rng))

    unknown_count = round(settings.invoice_count * settings.unknown_vendor_rate)
    duplicate_count = round(settings.invoice_count * settings.duplicate_rate)
    split_count = round(settings.invoice_count * settings.split_rate)
    unusual_count = round(settings.invoice_count * settings.unusual_amount_rate)

    _add_unknown_vendor_invoices(state, unknown_count)
    _add_split_obligations(state, split_count)
    _add_legitimate_payment_groups(state)

    regular_count = (
        settings.invoice_count - len(state.invoices) - duplicate_count - CORRECTED_INVOICES
    )
    regular_keys = [_add_regular_invoice(state).key for _ in range(regular_count)]

    _plant_unusual_amounts(state, regular_keys, unusual_count)
    _add_corrected_invoices(state, regular_keys)
    _add_duplicates(state, regular_keys, duplicate_count)
    _schedule_payments(state, regular_keys)

    return _finalize(state)


def _money(value: float | Decimal) -> Decimal:
    return Decimal(value).quantize(CENT)


def _build_vendors(settings: GeneratorSettings, rng: random.Random) -> list[_Vendor]:
    vendors = []
    for vendor_id in range(1, settings.vendor_count + 1):
        category = rng.choice(CATEGORIES)
        typical_amount = _money(round(rng.lognormvariate(8.3, 0.7), -1))
        # One supplier in five bills a fixed amount, such as a subscription.
        variation = 0.0 if vendor_id % 5 == 0 else rng.uniform(0.05, 0.18)
        vendors.append(
            _Vendor(
                vendor_id=vendor_id,
                code=f"VND-{vendor_id:04d}",
                name=f"Demo {category} {vendor_id:03d}",
                category=category,
                typical_amount=typical_amount,
                variation=variation,
                seasonal=vendor_id % 7 == 0,
                approval_limit=_money(typical_amount * Decimal("1.6")),
                active=vendor_id % 25 != 0,
            )
        )
    return vendors


def _random_workday(
    state: _State, earliest: date | None = None, latest: date | None = None
) -> date:
    start = earliest or state.settings.start_date
    end = latest or state.end_date
    day = start + timedelta(days=state.rng.randint(0, (end - start).days))
    # Weekend dates move back to Friday, unless that leaves the period.
    shifted = day - timedelta(days=max(0, day.weekday() - 4))
    return shifted if shifted >= start else day


def _typical_amount(state: _State, vendor: _Vendor, issue_date: date) -> Decimal:
    factor = max(0.5, state.rng.gauss(1.0, vendor.variation)) if vendor.variation else 1.0
    period_days = (state.end_date - state.settings.start_date).days
    in_peak_season = (issue_date - state.settings.start_date).days > period_days * 2 / 3
    if vendor.seasonal and in_peak_season:
        factor *= 1.3
    return _money(vendor.typical_amount * Decimal(str(round(factor, 4))))


def _new_barcode(state: _State) -> str:
    # Prefix 999 is not an assigned bank code, so the number cannot match a real bill.
    return "999" + "".join(str(state.rng.randint(0, 9)) for _ in range(17))


def _add_invoice(
    state: _State,
    vendor: _Vendor | None,
    issue_date: date,
    amount: Decimal,
    *,
    vendor_code: str | None = None,
    obligation: str | None = None,
    terms_days: int | None = None,
) -> _Invoice:
    key = len(state.invoices)
    invoice = _Invoice(
        key=key,
        vendor_code=vendor_code or (vendor.code if vendor else ""),
        vendor=vendor,
        invoice_number=f"INV-{state.rng.randint(100000, 999999)}",
        barcode=_new_barcode(state),
        amount=amount,
        issue_date=issue_date,
        due_date=issue_date + timedelta(days=terms_days or state.rng.choice((15, 30, 45))),
        description=f"{vendor.category if vendor else 'General'} services",
        obligation=obligation or f"PO-{key + 1:05d}",
    )
    state.invoices.append(invoice)
    return invoice


def _add_regular_invoice(state: _State) -> _Invoice:
    vendor = state.rng.choice(state.active_vendors)
    issue_date = _random_workday(state)
    return _add_invoice(state, vendor, issue_date, _typical_amount(state, vendor, issue_date))


def _add_unknown_vendor_invoices(state: _State, count: int) -> None:
    for index in range(count):
        # Most references look valid but are not registered; one in four is malformed.
        is_malformed = index % 4 == 3
        code = f"TEMP{index:02d}" if is_malformed else f"VND-{9000 + index:04d}"
        amount = _money(round(state.rng.uniform(300, 4500), 2))
        invoice = _add_invoice(state, None, _random_workday(state), amount, vendor_code=code)
        scenario = (RuleCode.UNKNOWN_SUPPLIER, f"UNK-{index + 1:03d}")
        state.update(replace(invoice, anomalies=(scenario,)))


def _add_order(
    state: _State, share: tuple[float, float], day_offsets: tuple[int, ...], status: str
) -> str:
    """Add one obligation billed and paid in parts, each worth a share of the usual amount."""
    vendor = state.rng.choice([v for v in state.active_vendors if not v.seasonal])
    latest = state.end_date - timedelta(days=max(day_offsets))
    first_day = _random_workday(state, latest=latest)
    obligation = f"PO-{len(state.invoices) + 1:05d}"
    for offset in day_offsets:
        issue_date = first_day + timedelta(days=offset)
        factor = Decimal(str(round(state.rng.uniform(*share), 4)))
        invoice = _add_invoice(
            state,
            vendor,
            issue_date,
            _money(vendor.typical_amount * factor),
            obligation=obligation,
            terms_days=30,
        )
        payment = _Payment(invoice.amount, invoice.due_date, status)
        state.update(replace(invoice, payments=(payment,)))
    return obligation


def _add_split_obligations(state: _State, count: int) -> None:
    for index in range(count):
        # One split in five is spread over more days than the others.
        offsets = (0, 9, 18) if index % 5 == 4 else (0, *sorted(state.rng.sample(range(1, 7), 2)))
        obligation = _add_order(state, (0.85, 0.98), offsets, "APPROVED")
        state.splits[obligation] = f"SPL-{index + 1:03d}"


def _add_legitimate_payment_groups(state: _State) -> None:
    for _ in range(BLANKET_ORDERS):
        _add_order(state, (0.9, 1.05), (0, 30), "APPROVED")
    for _ in range(ESCALATED_ORDERS):
        _add_order(state, (0.9, 1.05), (0, 3), "ESCALATED")
    # Legitimate, but nothing in the data tells these apart from a split.
    for _ in range(STAGED_DELIVERIES):
        _add_order(state, (0.9, 1.05), (0, 4), "APPROVED")


def _plant_unusual_amounts(state: _State, regular_keys: list[int], count: int) -> None:
    earliest = state.settings.start_date + timedelta(days=HISTORY_DAYS)
    candidates = [key for key in regular_keys if state.invoices[key].issue_date >= earliest]
    for index, key in enumerate(state.rng.sample(candidates, count)):
        invoice = state.invoices[key]
        # One in five is unusually low, the others are unusually high.
        low, high = (0.1, 0.4) if index % 5 == 4 else (1.5, 5.0)
        factor = Decimal(str(round(state.rng.uniform(low, high), 4)))
        scenario = (RuleCode.SUPPLIER_DEVIATION, f"AMT-{index + 1:03d}")
        state.update(
            replace(invoice, amount=_money(invoice.amount * factor), anomalies=(scenario,))
        )


def _add_corrected_invoices(state: _State, regular_keys: list[int]) -> None:
    """Replace invoices with corrected versions that keep the same billing identifier."""
    latest = state.end_date - timedelta(days=10)
    candidates = [
        key
        for key in regular_keys
        if state.invoices[key].issue_date <= latest and not state.invoices[key].anomalies
    ]
    for key in state.rng.sample(candidates, CORRECTED_INVOICES):
        original = state.invoices[key]
        correction = replace(
            original,
            key=len(state.invoices),
            invoice_number=f"{original.invoice_number}-R1",
            amount=_money(original.amount * Decimal("0.97")),
            issue_date=original.issue_date + timedelta(days=5),
            due_date=original.due_date + timedelta(days=5),
            description=f"{original.description} (corrected)",
            replaces_key=key,
        )
        state.invoices.append(correction)
        state.update(replace(original, is_paid=False))


def _add_duplicates(state: _State, regular_keys: list[int], count: int) -> None:
    """Enter invoices a second time. A copy inherits the other anomalies of its source."""
    latest = state.end_date - timedelta(days=20)
    unknown_keys = [i.key for i in state.invoices if i.vendor is None]
    replaced_keys = {i.replaces_key for i in state.invoices}

    def is_candidate(key: int) -> bool:
        return state.invoices[key].issue_date <= latest and key not in replaced_keys

    regular = [key for key in regular_keys if is_candidate(key)]
    unknown = [key for key in unknown_keys if is_candidate(key)]
    unknown_share = min(len(unknown), count // 10)
    sources = state.rng.sample(unknown, unknown_share)
    sources += state.rng.sample(regular, count - unknown_share)

    for index, key in enumerate(sources):
        source = state.invoices[key]
        delay = timedelta(days=state.rng.randint(1, 20))
        # One copy in ten has a mistyped barcode.
        barcode = _mistype(state, source.barcode) if index % 10 == 9 else source.barcode
        copy = replace(
            source,
            key=len(state.invoices),
            invoice_number=source.invoice_number.replace("-", " ").lower(),
            barcode=barcode,
            issue_date=source.issue_date + delay,
            due_date=source.due_date + delay,
            is_paid=False,
            anomalies=(*source.anomalies, (RuleCode.DUPLICATE_INVOICE, f"DUP-{index + 1:03d}")),
        )
        state.invoices.append(copy)


def _mistype(state: _State, barcode: str) -> str:
    position = state.rng.randrange(3, len(barcode))
    wrong_digit = str((int(barcode[position]) + state.rng.randint(1, 9)) % 10)
    return barcode[:position] + wrong_digit + barcode[position + 1 :]


def _schedule_payments(state: _State, regular_keys: list[int]) -> None:
    """Pay invoices in one or two parts until payment_count is reached."""
    unpaid = [i.key for i in state.invoices if i.is_paid and not i.payments]
    scheduled = sum(len(i.payments) for i in state.invoices)
    difference = state.settings.payment_count - scheduled - len(unpaid)

    in_two_parts = [key for key in unpaid if key in set(regular_keys)]
    if difference > len(in_two_parts) or -difference > len(unpaid):
        raise ValueError("payment_count is not reachable with the configured invoice_count")
    installments = set(state.rng.sample(in_two_parts, max(0, difference)))
    left_open = set(state.rng.sample(unpaid, max(0, -difference)))

    for key in unpaid:
        invoice = state.invoices[key]
        if key in left_open:
            continue
        limit = invoice.vendor.approval_limit if invoice.vendor else DEFAULT_APPROVAL_LIMIT
        amounts = (invoice.amount,)
        if key in installments:
            half = _money(invoice.amount / 2)
            amounts = (half, invoice.amount - half)
        interval = timedelta(days=state.rng.choice((5, 30)))
        payments = tuple(
            _Payment(
                amount,
                invoice.due_date + interval * part,
                "ESCALATED" if max(amounts) >= limit or invoice.amount > limit else "APPROVED",
            )
            for part, amount in enumerate(amounts)
        )
        state.update(replace(invoice, payments=payments))


def _finalize(state: _State) -> Dataset:
    """Assign identifiers in chronological order and convert drafts to raw text records."""
    ordered = sorted(state.invoices, key=lambda invoice: (invoice.issue_date, invoice.key))
    invoice_ids = {invoice.key: position for position, invoice in enumerate(ordered, start=1)}

    invoices = [_invoice_record(state, invoice, invoice_ids) for invoice in ordered]
    payments = _payment_records(ordered, invoice_ids)
    expected = _expected_records(state, ordered, invoice_ids)
    return Dataset(
        vendors=[_vendor_record(state, vendor) for vendor in state.vendors],
        invoices=invoices + _malformed_invoices(state, invoices),
        payments=payments + _malformed_payments(state, payments),
        expected_anomalies=expected,
    )


def _vendor_record(state: _State, vendor: _Vendor) -> Record:
    # Optional metadata is missing for some registered suppliers.
    has_tax_identifier = vendor.vendor_id % 9 != 0
    has_average = vendor.vendor_id % 11 != 0
    registered_on = state.settings.start_date - timedelta(days=state.rng.randint(90, 1500))
    return {
        "vendor_id": str(vendor.vendor_id),
        "vendor_code": vendor.code,
        "vendor_name": vendor.name,
        "tax_identifier": f"FICTIONAL-{vendor.vendor_id:06d}" if has_tax_identifier else "",
        "average_invoice_amount": str(vendor.typical_amount) if has_average else "",
        "approval_limit": str(vendor.approval_limit),
        "status": "ACTIVE" if vendor.active else "INACTIVE",
        "created_at": datetime.combine(registered_on, time(12), UTC).isoformat(),
    }


def _invoice_record(state: _State, invoice: _Invoice, invoice_ids: dict[int, int]) -> Record:
    digits = invoice.barcode
    grouped = " ".join(digits[i : i + 5] for i in range(0, len(digits), 5))
    replaces = invoice.replaces_key
    return {
        "invoice_id": str(invoice_ids[invoice.key]),
        "vendor_code": invoice.vendor_code,
        "invoice_number": invoice.invoice_number,
        # Different entry habits: the same barcode arrives with or without separators.
        "barcode": state.rng.choice((digits, grouped, grouped.replace(" ", "."))),
        "amount": str(invoice.amount),
        "issue_date": invoice.issue_date.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "description": invoice.description,
        "replaces_invoice_id": "" if replaces is None else str(invoice_ids[replaces]),
    }


def _payment_records(ordered: list[_Invoice], invoice_ids: dict[int, int]) -> list[Record]:
    drafts = [(payment, invoice) for invoice in ordered for payment in invoice.payments]
    drafts.sort(key=lambda draft: (draft[0].payment_date, invoice_ids[draft[1].key]))
    return [
        {
            "payment_id": str(payment_id),
            "invoice_id": str(invoice_ids[invoice.key]),
            "vendor_code": invoice.vendor_code,
            "obligation_reference": invoice.obligation,
            "amount": str(payment.amount),
            "payment_date": payment.payment_date.isoformat(),
            "payment_reference": f"PAY-{payment_id:06d}",
            "approval_status": payment.status,
            "approval_limit_snapshot": str(
                invoice.vendor.approval_limit if invoice.vendor else DEFAULT_APPROVAL_LIMIT
            ),
        }
        for payment_id, (payment, invoice) in enumerate(drafts, start=1)
    ]


def _expected_records(
    state: _State, ordered: list[_Invoice], invoice_ids: dict[int, int]
) -> list[Record]:
    planted = [
        (rule, "invoice", str(invoice_ids[invoice.key]), invoice.amount, scenario)
        for invoice in ordered
        for rule, scenario in invoice.anomalies
    ]
    for obligation, scenario in state.splits.items():
        total = sum((i.amount for i in ordered if i.obligation == obligation), Decimal(0))
        planted.append((RuleCode.PAYMENT_SPLITTING, "obligation", obligation, total, scenario))
    return [
        {
            "expected_anomaly_id": str(anomaly_id),
            "entity_type": entity_type,
            "entity_id": entity_id,
            "rule_code": rule.value,
            "expected_severity": EXPECTED_SEVERITY[rule].value,
            "expected_amount": str(amount),
            "scenario_id": scenario,
        }
        for anomaly_id, (rule, entity_type, entity_id, amount, scenario) in enumerate(
            sorted(planted, key=lambda item: item[4]), start=1
        )
    ]


def _malformed_invoices(state: _State, invoices: list[Record]) -> list[Record]:
    defects: list[Callable[[Record], Record]] = [
        lambda r: r | {"invoice_number": ""},
        lambda r: r | {"amount": f"-{r['amount']}"},
        lambda r: r | {"due_date": "2020-01-01"},
        lambda r: r | {"issue_date": "2026-02-30"},
        lambda r: r | {"amount": f"{r['amount']}5"},
        lambda r: r | {"vendor_code": ""},
        # The same source record delivered twice.
        lambda r: r | {"invoice_id": invoices[0]["invoice_id"]},
    ]
    return _malformed(
        state, invoices, "invoice_id", defects, state.settings.malformed_invoice_count
    )


def _malformed_payments(state: _State, payments: list[Record]) -> list[Record]:
    defects: list[Callable[[Record], Record]] = [
        lambda r: r | {"invoice_id": "999999"},
        lambda r: r | {"amount": "not-a-number"},
        lambda r: r | {"payment_reference": payments[0]["payment_reference"]},
        lambda r: r | {"vendor_code": "VND-9999"},
    ]
    return _malformed(
        state, payments, "payment_id", defects, state.settings.malformed_payment_count
    )


def _malformed(
    state: _State,
    records: list[Record],
    key: str,
    defects: list[Callable[[Record], Record]],
    count: int,
) -> list[Record]:
    result = []
    for index, template in enumerate(state.rng.sample(records, count)):
        record = template | {key: str(len(records) + index + 1), "replaces_invoice_id": ""}
        if key == "payment_id":
            del record["replaces_invoice_id"]
            record["payment_reference"] = f"PAY-{len(records) + index + 1:06d}"
        result.append(defects[index % len(defects)](record))
    return result


def write_dataset(dataset: Dataset, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for table in TABLES:
        frame = pd.DataFrame(getattr(dataset, table))
        frame.to_csv(directory / f"{table}.csv", index=False, lineterminator="\n")

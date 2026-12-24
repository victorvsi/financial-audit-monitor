"""Detection quality: compares findings with the anomalies planted by the generator."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any, NamedTuple
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Engine

from audit_monitor.config import RuleCode


class AnomalyKey(NamedTuple):
    """Identity of one anomaly occurrence. An entity may have one anomaly per rule."""

    rule_code: str
    entity_type: str
    entity_id: str


@dataclass(frozen=True)
class Metrics:
    """A ratio is None when its denominator is zero: "nothing to measure" is not a score."""

    expected: int
    detected: int
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float | None
    recall: float | None
    f1_score: float | None


@dataclass(frozen=True)
class Evaluation:
    overall: Metrics
    by_rule: dict[str, Metrics]
    false_positives: list[AnomalyKey]
    false_negatives: list[AnomalyKey]

    def as_dict(self) -> dict[str, Any]:
        return {
            "overall": asdict(self.overall),
            "by_rule": {rule: asdict(metrics) for rule, metrics in self.by_rule.items()},
            "false_positives": [key._asdict() for key in self.false_positives],
            "false_negatives": [key._asdict() for key in self.false_negatives],
        }


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def measure(expected: set[AnomalyKey], detected: set[AnomalyKey]) -> Metrics:
    tp = len(expected & detected)
    fp = len(detected - expected)
    fn = len(expected - detected)
    return Metrics(
        expected=len(expected),
        detected=len(detected),
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=_ratio(tp, tp + fp),
        recall=_ratio(tp, tp + fn),
        # Same value as 2PR / (P + R), but defined when only one of the ratios is.
        f1_score=_ratio(2 * tp, 2 * tp + fp + fn),
    )


def evaluate(expected: Iterable[AnomalyKey], detected: Iterable[AnomalyKey]) -> Evaluation:
    expected_keys, detected_keys = set(expected), set(detected)

    def of_rule(keys: set[AnomalyKey], rule: str) -> set[AnomalyKey]:
        return {key for key in keys if key.rule_code == rule}

    return Evaluation(
        overall=measure(expected_keys, detected_keys),
        by_rule={
            rule.value: measure(of_rule(expected_keys, rule), of_rule(detected_keys, rule))
            for rule in RuleCode
        },
        false_positives=sorted(detected_keys - expected_keys),
        false_negatives=sorted(expected_keys - detected_keys),
    )


def evaluate_run(engine: Engine, run_id: UUID) -> Evaluation:
    with engine.connect() as connection:
        expected = connection.execute(
            sa.text("SELECT rule_code, entity_type, entity_id FROM expected_anomalies")
        ).all()
        detected = connection.execute(
            sa.text(
                "SELECT rule_code, entity_type, entity_id FROM audit_findings"
                " WHERE run_id = :run_id"
            ),
            {"run_id": run_id},
        ).all()
    return evaluate((AnomalyKey(*row) for row in expected), (AnomalyKey(*row) for row in detected))

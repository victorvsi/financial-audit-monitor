"""Runs the SQL audit rules. The detection logic lives in database/audit_rules."""

from pathlib import Path
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy import Connection, Engine

from audit_monitor.config import DATABASE_DIR, AuditRules, RuleCode, RuleSettings

RULE_FILES = {
    RuleCode.DUPLICATE_INVOICE: "001_duplicate_invoices.sql",
    RuleCode.SUPPLIER_DEVIATION: "002_vendor_deviation.sql",
    RuleCode.UNKNOWN_SUPPLIER: "003_unknown_vendor.sql",
    RuleCode.PAYMENT_SPLITTING: "004_payment_splitting.sql",
}

FINDING_COLUMNS = (
    "rule_code, entity_type, entity_id, severity, detected_amount, description, evidence"
)


def run_audit(
    engine: Engine, run_id: UUID, rules: AuditRules, directory: Path = DATABASE_DIR
) -> dict[RuleCode, int]:
    """Run every enabled rule in one transaction and return the number of findings of each."""
    with engine.begin() as connection:
        return {
            code: _run_rule(connection, run_id, directory / "audit_rules" / file, settings)
            for code, file in RULE_FILES.items()
            if (settings := _settings_for(rules, code)).enabled
        }


def _settings_for(rules: AuditRules, code: RuleCode) -> RuleSettings:
    return getattr(rules, code.value.lower())


def _run_rule(connection: Connection, run_id: UUID, file: Path, settings: RuleSettings) -> int:
    # Only the reviewed SQL file is part of the statement; every setting is a bind parameter.
    statement = sa.text(
        f"INSERT INTO audit_findings (run_id, {FINDING_COLUMNS})"  # noqa: S608
        f" SELECT :run_id, {FINDING_COLUMNS} FROM ({file.read_text(encoding='utf-8')}) AS rule"
        # Keeps finding identifiers in the same order on every execution.
        " ORDER BY LENGTH(entity_id), entity_id"
    )
    parameters = settings.model_dump(mode="python", exclude={"enabled"})
    return connection.execute(statement, {"run_id": run_id} | parameters).rowcount

"""Runs ETL and audit as one recorded execution."""

import logging
import time
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine

from audit_monitor.audit import run_audit
from audit_monitor.config import AuditRules
from audit_monitor.database import finish_run, start_run
from audit_monitor.etl import run_etl

logger = logging.getLogger(__name__)


def run_pipeline(engine: Engine, source: Path, rules: AuditRules) -> UUID:
    """Load the source files and audit all stored records. A failure is recorded and re-raised."""
    started = time.perf_counter()
    run_id = start_run(engine)
    logger.info("Run %s started", run_id)
    try:
        loaded = run_etl(engine, run_id, source)
        logger.info(
            "ETL: %d records read, %d rejected, %d inserted",
            loaded.processed,
            loaded.rejected,
            sum(loaded.inserted.values()),
        )
        findings = run_audit(engine, run_id, rules)
        for rule, count in findings.items():
            logger.info("Rule %s: %d findings", rule.value, count)
    except Exception:
        finish_run(engine, run_id, "FAILED", time.perf_counter() - started)
        raise
    finish_run(
        engine,
        run_id,
        "COMPLETED",
        time.perf_counter() - started,
        processed=loaded.processed,
        rejected=loaded.rejected,
        findings=sum(findings.values()),
    )
    return run_id

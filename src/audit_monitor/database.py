"""Database access: schema setup, append-only loads and execution history."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Connection, Engine

from audit_monitor.config import DATABASE_DIR, DatabaseSettings

# Views that read other views come after them.
VIEWS = (
    "vw_finding_invoices",
    "vw_audit_summary",
    "vw_monthly_exceptions",
    "vw_vendor_risk",
    "vw_audit_metrics",
)
ALL_TABLES = (
    "audit_findings",
    "etl_rejections",
    "expected_anomalies",
    "payments",
    "invoices",
    "vendors",
    "audit_runs",
)


class SourceConflictError(RuntimeError):
    """A source record came back with different content under an identifier already stored."""


def create_engine(settings: DatabaseSettings, database: str | None = None) -> Engine:
    return sa.create_engine(settings.url(database), connect_args={"options": "-c timezone=UTC"})


def initialize_schema(engine: Engine, directory: Path = DATABASE_DIR) -> None:
    files = [directory / "schema.sql", *(directory / "views" / f"{name}.sql" for name in VIEWS)]
    with engine.begin() as connection:
        for file in files:
            connection.exec_driver_sql(file.read_text(encoding="utf-8"))


@contextmanager
def temporary_database(settings: DatabaseSettings, name: str) -> Iterator[Engine]:
    """Create an empty database with the schema applied and drop it at the end."""
    server = create_engine(settings, "postgres").execution_options(isolation_level="AUTOCOMMIT")
    quoted = server.dialect.identifier_preparer.quote(name)
    drop = sa.text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)")
    engine = create_engine(settings, name)
    try:
        with server.connect() as connection:
            connection.execute(drop)
            connection.execute(sa.text(f"CREATE DATABASE {quoted}"))
        initialize_schema(engine)
        yield engine
    finally:
        engine.dispose()
        with server.connect() as connection:
            connection.execute(drop)
        server.dispose()


def reset_data(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(sa.text(f"TRUNCATE {', '.join(ALL_TABLES)} RESTART IDENTITY"))


def table_for(name: str, columns: Sequence[str]) -> sa.TableClause:
    return sa.table(name, *(sa.column(column) for column in columns))


def append_new_rows(
    connection: Connection,
    name: str,
    key: str,
    rows: Sequence[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> int:
    """Insert rows whose key is not stored yet and return how many were inserted.

    Identical rows are skipped, which makes a repeated load harmless. A stored financial record
    is never overwritten: different content under the same key raises SourceConflictError.
    ``extra`` columns are written but do not take part in the comparison.
    """
    if not rows:
        return 0
    table = table_for(name, list(rows[0]))
    keys = [row[key] for row in rows]
    query = sa.select(table).where(table.c[key].in_(keys))
    stored = {row[key]: dict(row) for row in connection.execute(query).mappings()}

    conflicts = [row[key] for row in rows if row[key] in stored and stored[row[key]] != row]
    if conflicts:
        raise SourceConflictError(
            f"{len(conflicts)} records of {name} differ from the stored version, "
            f"starting with {key} {conflicts[0]}. Use --reset to load another dataset."
        )
    new_rows = [row | (extra or {}) for row in rows if row[key] not in stored]
    if new_rows:
        connection.execute(sa.insert(table_for(name, list(new_rows[0]))), new_rows)
    return len(new_rows)


def start_run(engine: Engine) -> UUID:
    run_id = uuid4()
    columns = ("run_id", "started_at", "status")
    with engine.begin() as connection:
        connection.execute(
            sa.insert(table_for("audit_runs", columns)),
            {"run_id": run_id, "started_at": datetime.now(UTC), "status": "RUNNING"},
        )
    return run_id


def finish_run(
    engine: Engine,
    run_id: UUID,
    status: str,
    duration_seconds: float,
    *,
    processed: int = 0,
    rejected: int = 0,
    findings: int = 0,
) -> None:
    values = {
        "completed_at": datetime.now(UTC),
        "status": status,
        "records_processed": processed,
        "records_rejected": rejected,
        "findings_count": findings,
        "execution_duration_seconds": Decimal(str(round(duration_seconds, 3))),
    }
    runs = table_for("audit_runs", ("run_id", *values))
    with engine.begin() as connection:
        connection.execute(sa.update(runs).where(runs.c.run_id == run_id).values(values))

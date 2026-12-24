import pandas as pd
import pytest
import sqlalchemy as sa

from audit_monitor.database import SourceConflictError, start_run
from audit_monitor.etl import (
    SourceSchemaError,
    load,
    read_source,
    run_etl,
    validate_source,
)


def count(engine, table: str) -> int:
    with engine.connect() as connection:
        return connection.scalar(sa.select(sa.func.count()).select_from(sa.table(table)))


def test_valid_records_are_stored_and_invalid_ones_are_registered(engine, run_id, source_dir):
    result = run_etl(engine, run_id, source_dir)

    assert result.rejected == 22
    assert count(engine, "vendors") == 50
    assert count(engine, "invoices") == 1000
    assert count(engine, "payments") == 1000
    assert count(engine, "etl_rejections") == 22


def test_rejections_keep_the_reason_and_the_original_record(engine, run_id, source_dir):
    run_etl(engine, run_id, source_dir)

    with engine.connect() as connection:
        row = connection.execute(
            sa.text(
                "SELECT source_record_id, raw_payload FROM etl_rejections"
                " WHERE rejection_reason = 'amount must not be negative' LIMIT 1"
            )
        ).one()
    assert row.raw_payload["amount"].startswith("-")
    assert row.raw_payload["invoice_id"] == row.source_record_id


def test_loading_the_same_source_twice_adds_nothing(engine, run_id, source_dir):
    run_etl(engine, run_id, source_dir)

    second = run_etl(engine, start_run(engine), source_dir)

    assert set(second.inserted.values()) == {0}
    assert count(engine, "invoices") == 1000


def test_changed_content_under_a_known_identifier_is_refused(engine, run_id, source_dir):
    source = read_source(source_dir)
    load(engine, run_id, validate_source(source))
    source["invoices"][0]["amount"] = "1.00"

    with pytest.raises(SourceConflictError, match="invoice_id 1"):
        load(engine, start_run(engine), validate_source(source))


def test_a_failed_load_leaves_no_partial_data(engine, run_id, source_dir):
    data = validate_source(read_source(source_dir))
    # Passes validation, but violates a constraint after vendors and invoices were inserted.
    data.payments[-1]["approval_status"] = "INVALID"

    with pytest.raises(sa.exc.IntegrityError):
        load(engine, run_id, data)

    assert count(engine, "vendors") == 0
    assert count(engine, "invoices") == 0


def test_a_source_file_without_a_required_column_is_refused(tmp_path, source_dir):
    for file in source_dir.glob("*.csv"):
        frame = pd.read_csv(file, dtype=str, keep_default_na=False)
        frame.drop(columns="barcode", errors="ignore").to_csv(tmp_path / file.name, index=False)

    with pytest.raises(SourceSchemaError, match=r"invoices\.csv has no column barcode"):
        read_source(tmp_path)

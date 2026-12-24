-- Idempotent: safe to run on every pipeline execution.

CREATE TABLE IF NOT EXISTS audit_runs (
    run_id                     UUID PRIMARY KEY,
    started_at                 TIMESTAMPTZ NOT NULL,
    completed_at               TIMESTAMPTZ,
    status                     TEXT NOT NULL CHECK (status IN ('RUNNING', 'COMPLETED', 'FAILED')),
    records_processed          INTEGER NOT NULL DEFAULT 0 CHECK (records_processed >= 0),
    records_rejected           INTEGER NOT NULL DEFAULT 0 CHECK (records_rejected >= 0),
    findings_count             INTEGER NOT NULL DEFAULT 0 CHECK (findings_count >= 0),
    execution_duration_seconds NUMERIC(10, 3)
);

CREATE TABLE IF NOT EXISTS vendors (
    vendor_id              BIGINT PRIMARY KEY,
    vendor_code            TEXT NOT NULL UNIQUE,
    vendor_name            TEXT NOT NULL,
    tax_identifier         TEXT UNIQUE,
    average_invoice_amount NUMERIC(15, 2) CHECK (average_invoice_amount >= 0),
    approval_limit         NUMERIC(15, 2) NOT NULL CHECK (approval_limit > 0),
    status                 TEXT NOT NULL CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at             TIMESTAMPTZ NOT NULL
);

-- normalized_barcode is deliberately not unique: repeated values are what the
-- duplicate rule looks for, so they must reach the database.
CREATE TABLE IF NOT EXISTS invoices (
    invoice_id          BIGINT PRIMARY KEY,
    vendor_id           BIGINT REFERENCES vendors (vendor_id),
    vendor_reference    TEXT NOT NULL,
    invoice_number      TEXT NOT NULL,
    normalized_barcode  TEXT NOT NULL,
    amount              NUMERIC(15, 2) NOT NULL CHECK (amount >= 0),
    issue_date          DATE NOT NULL,
    due_date            DATE NOT NULL,
    description         TEXT,
    replaces_invoice_id BIGINT REFERENCES invoices (invoice_id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    source_run_id       UUID NOT NULL REFERENCES audit_runs (run_id),
    CHECK (due_date >= issue_date),
    CHECK (replaces_invoice_id <> invoice_id)
);

CREATE INDEX IF NOT EXISTS ix_invoices_barcode ON invoices (normalized_barcode);
CREATE INDEX IF NOT EXISTS ix_invoices_vendor_date ON invoices (vendor_id, issue_date);
CREATE INDEX IF NOT EXISTS ix_invoices_replaces ON invoices (replaces_invoice_id);

CREATE TABLE IF NOT EXISTS payments (
    payment_id              BIGINT PRIMARY KEY,
    invoice_id              BIGINT NOT NULL REFERENCES invoices (invoice_id),
    vendor_id               BIGINT REFERENCES vendors (vendor_id),
    obligation_reference    TEXT NOT NULL,
    amount                  NUMERIC(15, 2) NOT NULL CHECK (amount >= 0),
    payment_date            DATE NOT NULL,
    payment_reference       TEXT NOT NULL UNIQUE,
    approval_status         TEXT NOT NULL
                            CHECK (approval_status IN ('PENDING', 'APPROVED', 'ESCALATED')),
    approval_limit_snapshot NUMERIC(15, 2) NOT NULL CHECK (approval_limit_snapshot > 0),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_payments_invoice ON payments (invoice_id);
CREATE INDEX IF NOT EXISTS ix_payments_obligation ON payments (obligation_reference, payment_date);

CREATE TABLE IF NOT EXISTS expected_anomalies (
    expected_anomaly_id BIGINT PRIMARY KEY,
    entity_type         TEXT NOT NULL CHECK (entity_type IN ('invoice', 'obligation')),
    entity_id           TEXT NOT NULL,
    rule_code           TEXT NOT NULL,
    expected_severity   TEXT NOT NULL CHECK (expected_severity IN ('LOW', 'MEDIUM', 'HIGH')),
    expected_amount     NUMERIC(15, 2) NOT NULL CHECK (expected_amount >= 0),
    scenario_id         TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (rule_code, entity_type, entity_id)
);

CREATE TABLE IF NOT EXISTS audit_findings (
    finding_id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id               UUID NOT NULL REFERENCES audit_runs (run_id),
    rule_code            TEXT NOT NULL,
    entity_type          TEXT NOT NULL CHECK (entity_type IN ('invoice', 'obligation')),
    entity_id            TEXT NOT NULL,
    severity             TEXT NOT NULL CHECK (severity IN ('LOW', 'MEDIUM', 'HIGH')),
    detected_amount      NUMERIC(15, 2) NOT NULL CHECK (detected_amount >= 0),
    description          TEXT NOT NULL,
    evidence             JSONB NOT NULL,
    detected_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    investigation_status TEXT NOT NULL DEFAULT 'OPEN'
                         CHECK (investigation_status IN ('OPEN', 'IN_REVIEW', 'CONFIRMED', 'DISMISSED')),
    UNIQUE (run_id, rule_code, entity_type, entity_id)
);

CREATE TABLE IF NOT EXISTS etl_rejections (
    rejection_id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id           UUID NOT NULL REFERENCES audit_runs (run_id),
    source_table     TEXT NOT NULL,
    source_record_id TEXT NOT NULL,
    rejection_reason TEXT NOT NULL,
    raw_payload      JSONB NOT NULL,
    rejected_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_rejections_run ON etl_rejections (run_id);

# Architecture

[Back to the README](../../README.md)

## Data flow

```mermaid
flowchart LR
    G[generator.py] -->|CSV files| V[validators.py]
    V -->|valid rows| DB[(PostgreSQL)]
    V -->|reason and payload| R[etl_rejections]
    DB --> A[SQL audit rules]
    A --> F[audit_findings]
    F --> M[metrics.py and SQL views]
    E[expected_anomalies] --> M
    M --> C[CSV and JSON reports]
    C --> P[Power BI model]
```

| Module | Responsibility |
|---|---|
| `generator.py` | Creates legitimate records, planted anomalies and malformed records from a seed |
| `validators.py` | Parses and normalizes one record, or returns every reason to refuse it |
| `etl.py` | Reads the source files and loads valid and rejected records in one transaction |
| `audit.py` | Runs the SQL files in `database/audit_rules` and stores the findings |
| `metrics.py` | Matches findings to planted anomalies and calculates the ratios |
| `reporting.py` | Exports the results of one run |
| `pipeline.py` | Records the start, the end and the failure of each run |
| `database.py` | Creates the schema and owns the append-only load |

## Database model

```mermaid
erDiagram
    vendors |o--o{ invoices : bills
    vendors |o--o{ payments : receives
    invoices ||--o{ payments : "is paid by"
    invoices |o--o{ invoices : replaces
    audit_runs ||--o{ invoices : "first loaded"
    audit_runs ||--o{ audit_findings : produces
    audit_runs ||--o{ etl_rejections : registers

    vendors {
        bigint vendor_id PK
        text vendor_code UK
        numeric approval_limit
        text status
    }
    invoices {
        bigint invoice_id PK
        bigint vendor_id FK "null when unregistered"
        text vendor_reference
        text normalized_barcode
        numeric amount
        date issue_date
        bigint replaces_invoice_id FK
        uuid source_run_id FK
    }
    payments {
        bigint payment_id PK
        bigint invoice_id FK
        bigint vendor_id FK
        text obligation_reference
        numeric amount
        date payment_date
        text approval_status
        numeric approval_limit_snapshot
    }
    expected_anomalies {
        bigint expected_anomaly_id PK
        text rule_code
        text entity_type
        text entity_id
        text scenario_id
    }
    audit_findings {
        bigint finding_id PK
        uuid run_id FK
        text rule_code
        text entity_type
        text entity_id
        numeric detected_amount
        jsonb evidence
    }
    audit_runs {
        uuid run_id PK
        text status
        integer records_processed
    }
    etl_rejections {
        bigint rejection_id PK
        uuid run_id FK
        text rejection_reason
        jsonb raw_payload
    }
```

`expected_anomalies` and `audit_findings` have no foreign key between them. They are independent answers to the same question and are compared by rule code, entity type and entity identifier.

Columns that support a specific rule:

| Column | Used for |
|---|---|
| `invoices.vendor_reference` | Keeps the supplier code as received, so that an unregistered code can be told apart from an invalid one |
| `invoices.replaces_invoice_id` | Marks a corrected invoice, which repeats a billing identifier legitimately |
| `payments.obligation_reference` | Links payments that belong to the same purchase order |
| `payments.approval_limit_snapshot` | Keeps the limit in force at the time of the payment |
| `audit_findings.evidence` | Lists the invoices, payments and values behind the finding |

## Design decisions

**Detection logic in SQL.** Each rule is a single `SELECT` with a fixed set of output columns. Python only binds the parameters and stores the result, so a rule can be read, run and tested without the application.

**One schema file, no migrations.** `database/schema.sql` is idempotent and runs at the start of every execution. There is no deployed database to migrate.

**Append-only load.** Loading the same source twice inserts nothing. A record that returns with different content under a known identifier stops the load with an error, because replacing a financial record silently would hide a change that matters.

**One transaction per load.** Suppliers, invoices, payments and rejections are stored together or not at all. The run is recorded in a separate transaction, so a failure remains visible as `FAILED`.

**Exact money.** Amounts are `Decimal` in Python and `NUMERIC(15,2)` in PostgreSQL. An amount with more than two decimal places is rejected instead of rounded. The deviation rule uses `PERCENTILE_DISC` because `PERCENTILE_CONT` returns `double precision`.

**Metrics calculated twice.** `metrics.py` and `vw_audit_metrics` implement the same comparison independently, and a test requires them to agree on the full dataset.

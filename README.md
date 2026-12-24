<div align="center">

# Financial Audit Monitor

Finds accounts payable exceptions with SQL audit rules and measures how reliable each rule is.

[![CI](https://github.com/victorvsi/financial-audit-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/victorvsi/financial-audit-monitor/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.12-0A84FF)](https://www.python.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-0A84FF)](https://www.postgresql.org/)
[![Power BI](https://img.shields.io/badge/Power%20BI-Desktop-0A84FF)](powerbi/README.md)
[![License](https://img.shields.io/badge/license-MIT-0A84FF)](LICENSE)

</div>

## Overview

An accounts payable department can pay the same invoice twice, accept a bill from a supplier nobody registered, or approve several small payments that should have been one large payment with a second signature. This project loads invoices and payments into PostgreSQL, looks for these situations with SQL rules before the money leaves, and shows the exceptions in Power BI for manual review.

The data is synthetic and the anomalies are planted on purpose. That makes it possible to check each finding against a known answer instead of assuming that the rules work.

<div align="center">
<img src="docs/media/dashboard.png" alt="Power BI dashboard with 1,000 invoices, 70 exceptions, detection precision of 95.7% and recall of 93.1%, findings by rule, monthly trend, top suppliers and invoices to review" width="1036">
</div>

## Results

Run with 1,000 invoices, 1,000 payments and 72 planted anomalies (seed 42):

| Rule | Found | False alerts | Missed | Precision | Recall | F1 |
|---|---|---|---|---|---|---|
| Duplicate invoice | 18 | 0 | 2 | 100.0% | 90.0% | 94.7% |
| Unusual supplier amount | 24 | 0 | 1 | 100.0% | 96.0% | 98.0% |
| Unknown supplier | 17 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| Payment splitting | 8 | 3 | 2 | 72.7% | 80.0% | 76.2% |
| **Overall** | **67** | **3** | **5** | **95.7%** | **93.1%** | **94.4%** |

The findings cover 87 distinct invoices worth 480,128.02. This is the amount under review, not a loss. The ETL refused 22 malformed records.

The thresholds were calibrated on other seeds. [Audit rules and detection quality](docs/audit-rules.md) explains the calibration and the cause of each of the 8 errors.

## Features

- Reproducible generator: the same seed always produces the same records.
- Legitimate cases that resemble anomalies, such as corrected invoices, recurring amounts and staged deliveries.
- Validation that keeps the reason and the original content of every rejected record.
- Repeated loads that never duplicate or overwrite a financial record.
- Four audit rules in plain SQL, with thresholds in a YAML file.
- Findings with the invoices, payments and values that support them.
- Precision, recall and F1 per rule.
- CSV and JSON reports, and a Power BI dashboard with 13 documented measures.

## Tech stack

| Category | Technology |
|---|---|
| Language | Python 3.12 |
| Database | PostgreSQL 17 |
| Data processing | Pandas, SQLAlchemy, psycopg |
| Configuration | Pydantic Settings, YAML |
| Business intelligence | Power BI Desktop, DAX, Power Query |
| Testing and linting | Pytest, Ruff |
| Infrastructure | Docker Compose, GitHub Actions, uv |

## Architecture

```mermaid
flowchart LR
    G[Synthetic data] --> E[Validation and ETL]
    E --> DB[(PostgreSQL)]
    E --> R[Rejected records]
    DB --> A[SQL audit rules]
    A --> F[Findings]
    F --> M[Detection metrics]
    M --> C[CSV and JSON reports]
    C --> P[Power BI]
```

Python orchestrates and validates, SQL decides what is an exception, and Power BI presents the result.

See [Architecture](docs/architecture/README.md) for the database model and the design decisions.

## Audit rules

| Rule | Reports | Does not report |
|---|---|---|
| Duplicate invoice | A billing identifier repeated on a later invoice | Equal amounts, or a corrected invoice that replaces another |
| Unusual supplier amount | An amount far from the earlier median of the supplier | Suppliers with fewer than 5 earlier invoices |
| Unknown supplier | A supplier code missing from the registry | Registered suppliers with incomplete optional data |
| Payment splitting | Payments of one obligation that exceed the approval limit together within 7 days | Unrelated payments, or payments approved at a second level |

A finding is a signal for manual review, not proof of fraud.

## Requirements

- [Docker](https://docs.docker.com/get-docker/) with Compose
- [uv](https://docs.astral.sh/uv/) to run the scripts and tests outside the container
- Power BI Desktop to open the dashboard (Windows only)

## Installation

```bash
git clone https://github.com/victorvsi/financial-audit-monitor.git
cd financial-audit-monitor
cp .env.example .env
```

Set `POSTGRES_PASSWORD` in `.env` before the first start.

## Configuration

| Variable | Description | Required | Default |
|---|---|---|---|
| `POSTGRES_PASSWORD` | Database password | Yes | — |
| `POSTGRES_DB` | Database name | No | `audit_monitor` |
| `POSTGRES_USER` | Database user | No | `audit_monitor` |
| `POSTGRES_HOST` | Database host for the scripts | No | `localhost` |
| `POSTGRES_PORT` | Port published on `127.0.0.1` | No | `5432` |

Rule thresholds are in [`config/audit_rules.yaml`](config/audit_rules.yaml). Seed, volumes and anomaly rates are in [`config/generator.yaml`](config/generator.yaml).

## Usage

Run everything in containers:

```bash
docker compose --profile app run --rm --build app
```

Or keep only the database in a container:

```bash
docker compose up -d --wait
uv sync
uv run python scripts/generate_data.py
uv run python scripts/run_pipeline.py
```

Both write the results to `reports/`:

| File | Content |
|---|---|
| `audit_findings.csv` | One row per finding |
| `audit_summary.csv` | Findings and exposure per rule |
| `monthly_exceptions.csv` | Invoices, findings and exposure per month |
| `supplier_risk.csv` | Findings and exposure per supplier |
| `detection_metrics.json` | Metrics per rule and the list of errors |
| `latest_run.json` | Status, duration and record counts |
| `model/` | Tables of the Power BI model |

To try another dataset, generate it with a different seed and replace the stored records. `--reset` deletes everything in the database:

```bash
uv run python scripts/generate_data.py --seed 7
uv run python scripts/run_pipeline.py --reset
```

`uv run python scripts/export_reports.py` exports the latest run again. `docker compose down` stops the database, and `docker compose down --volumes` also deletes its data.

## Power BI dashboard

The dashboard is a Power BI project with a star schema, Power Query transformations and DAX measures stored as text. Open `powerbi/dashboard.pbip`, set the `ReportsFolder` parameter and refresh.

See [Power BI dashboard](powerbi/README.md) for the data model, the measures and the refresh steps.

## Testing

```bash
docker compose up -d --wait
uv run pytest
uv run ruff check .
```

The tests cover the generator, the validation, the load, each audit rule with its legitimate exceptions, and the metrics. Integration tests create a separate database and drop it at the end.

## Automation

| Workflow | Trigger | Result |
|---|---|---|
| [CI](.github/workflows/ci.yml) | Push to `main` and pull requests | Linting, unit tests and integration tests |
| [Daily audit](.github/workflows/daily-audit.yml) | Every day at 06:00 UTC, or manually | Complete pipeline, with the reports as an artifact for 14 days |

The daily workflow starts with an empty database each time. It proves that the results can be reproduced and does not build up history.

## Project structure

```text
config/        Rule thresholds and generator settings
database/      Schema, audit rules and reporting views
docs/          Architecture, audit rules and media
powerbi/       Dashboard project
reports/       Results of the run described above
scripts/       Command-line entry points
src/           Python package
tests/         Unit and integration tests
```

## Documentation

- [Architecture](docs/architecture/README.md)
- [Audit rules and detection quality](docs/audit-rules.md)
- [Power BI dashboard](powerbi/README.md)
- [Changelog](CHANGELOG.md)

## Known limitations

- The metrics describe the rules on synthetic data and do not predict results on real data.
- A duplicate with a mistyped barcode is not found.
- Payments split over more than 7 days are not grouped.
- Staged deliveries cannot be told apart from payment splitting and generate false alerts.
- An invoice from a registered but inactive supplier is not reported.
- The dashboard was validated with the CSV exports. The PostgreSQL connector is documented but was not tested.
- This is a demonstration project, not a certified auditing product. It has no user access control or monitoring.

## Synthetic data

All data used in this project is synthetically generated. No real company, supplier, employee, invoice or financial transaction data is included.

## License

Licensed under the [MIT License](LICENSE).

## Author

**VictorVSI**

[GitHub](https://github.com/victorvsi)

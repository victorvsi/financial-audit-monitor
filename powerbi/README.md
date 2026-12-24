# Power BI dashboard

[Back to the README](../README.md)

| File | Content |
|---|---|
| `dashboard.pbix` | Dashboard with the data of the reported run |
| `dashboard.pbip` | The same dashboard as a Power BI project, without data |
| `dashboard.SemanticModel/` | Tables, Power Query, relationships and DAX measures in TMDL |
| `dashboard.Report/` | Page, visuals and theme in JSON |

## Opening the dashboard

Open `dashboard.pbix` in Power BI Desktop. No refresh is needed to see the reported run.

To load another run, or to open `dashboard.pbip`:

1. Run the pipeline, or use the exports already in the `reports` folder.
2. Open the file and go to **Transform data > Edit parameters**.
3. Set `ReportsFolder` to the full path of the `reports` folder in your clone.
4. Select **Refresh**.

Number and date separators follow the regional settings of Windows.

### Reading from PostgreSQL

The dashboard reads the CSV exports, so it opens without a running database. To read from PostgreSQL, change the source of a table to the native connector and keep the remaining steps:

```powerquery
Source = PostgreSQL.Database("localhost:5432", "audit_monitor"){[Schema = "public", Item = "invoices"]}[Data]
```

Tables that belong to one run (`audit_findings`, `etl_rejections` and `vw_finding_invoices`) also need a filter on `run_id`. This alternative was not tested in the published dashboard.

## Data model

```mermaid
erDiagram
    DimSupplier ||--o{ FactInvoices : SupplierKey
    DimSupplier ||--o{ FactPayments : SupplierKey
    DimDate ||--o{ FactInvoices : IssueDate
    DimDate ||--o{ FactPayments : PaymentDate
    DimAuditRule ||--o{ FactAuditFindings : RuleCode
    DimAuditRule ||--o{ FactExpectedAnomalies : RuleCode
    FactAuditFindings ||--o{ BridgeFindingInvoice : FindingID
    FactInvoices ||--o{ BridgeFindingInvoice : InvoiceID
```

Every relationship is one-to-many with a single filter direction, from the "one" side to the "many" side.

- `BridgeFindingInvoice` exists because a payment splitting finding covers several invoices and an invoice can have several findings. Rule, supplier and month filters all reach it.
- `DimSupplier` has a "Not in registry" row for invoices without a registered supplier.
- `EtlRejections` is not related to other tables, because rejected records never became invoices or payments.
- `Metrics` only holds the measures.

## Power Query

`LoadCsv` reads a file as text and each table sets its own types with the `en-US` culture, so that the result does not depend on the regional settings. Power Query also renames columns, builds the calendar and adds the "Not in registry" row. The audit rules are not repeated there.

## DAX measures

| Measure | Definition |
|---|---|
| Total Invoices | Rows of `FactInvoices` |
| Total Payments | Rows of `FactPayments` |
| Total Findings | Distinct findings in the bridge |
| Distinct Affected Invoices | Distinct invoices in the bridge |
| Potential Exposure | Amount of the distinct invoices in the bridge |
| Monthly Findings | Total Findings for a single month, blank in totals |
| True Positives | Keys present in both findings and expected anomalies |
| False Positives | Keys present only in findings |
| False Negatives | Keys present only in expected anomalies |
| Detection Precision | `DIVIDE(TP, TP + FP)` |
| Detection Recall | `DIVIDE(TP, TP + FN)` |
| F1 Score | `DIVIDE(2 * TP, 2 * TP + FP + FN)` |
| Rejected Records | Rows of `EtlRejections` |

Two helper measures support the charts: `Potential Exposure (Thousands)` and `Findings Rank`, which breaks ties in the top 10. The full definitions are in [`Metrics.tmdl`](dashboard.SemanticModel/definition/tables/Metrics.tmdl).

`Potential Exposure` goes through the distinct invoices of the bridge, so an invoice with two findings adds its amount once:

```dax
Potential Exposure =
CALCULATE(
    SUM(FactInvoices[Amount]),
    TREATAS(VALUES(BridgeFindingInvoice[InvoiceID]), FactInvoices[InvoiceID])
)
```

Detection quality responds to the rule, but not to the supplier or the month. Planted anomalies have no supplier of their own, and filtering only the findings would distort the ratios.

## Validation

The measures were queried in the open model and compared with the PostgreSQL views for the reported run. Totals, 4 rules, 6 months and 34 suppliers matched. With a filter that returns no data, the measures are blank.

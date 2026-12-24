-- Invoice volume and exceptions by issue month. Each invoice adds its amount to
-- the exposure once, no matter how many rules flagged it. A finding that covers
-- invoices of two months counts in both.
CREATE OR REPLACE VIEW vw_monthly_exceptions AS
WITH flagged AS (
    SELECT DISTINCT run_id, invoice_id
    FROM vw_finding_invoices
),
monthly_findings AS (
    SELECT
        fi.run_id,
        DATE_TRUNC('month', i.issue_date) AS month_start,
        COUNT(DISTINCT fi.finding_id) AS findings
    FROM vw_finding_invoices AS fi
    INNER JOIN invoices AS i ON i.invoice_id = fi.invoice_id
    GROUP BY fi.run_id, DATE_TRUNC('month', i.issue_date)
)
SELECT
    r.run_id,
    CAST(DATE_TRUNC('month', i.issue_date) AS DATE) AS month,
    COUNT(*) AS invoices,
    COALESCE(MAX(m.findings), 0) AS findings,
    COUNT(f.invoice_id) AS affected_invoices,
    COALESCE(SUM(i.amount) FILTER (WHERE f.invoice_id IS NOT NULL), 0) AS potential_exposure
FROM audit_runs AS r
CROSS JOIN invoices AS i
LEFT JOIN flagged AS f ON f.run_id = r.run_id AND f.invoice_id = i.invoice_id
LEFT JOIN monthly_findings AS m
    ON m.run_id = r.run_id AND m.month_start = DATE_TRUNC('month', i.issue_date)
GROUP BY r.run_id, DATE_TRUNC('month', i.issue_date);

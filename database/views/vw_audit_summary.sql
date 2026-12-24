-- Findings per rule. An invoice counts once per rule, but may appear under several
-- rules, so the exposures of different rules must not be added together.
CREATE OR REPLACE VIEW vw_audit_summary AS
WITH affected AS (
    SELECT DISTINCT run_id, rule_code, invoice_id
    FROM vw_finding_invoices
),
exposure AS (
    SELECT
        a.run_id,
        a.rule_code,
        COUNT(*) AS affected_invoices,
        SUM(i.amount) AS potential_exposure
    FROM affected AS a
    INNER JOIN invoices AS i ON i.invoice_id = a.invoice_id
    GROUP BY a.run_id, a.rule_code
)
SELECT
    f.run_id,
    f.rule_code,
    f.severity,
    COUNT(*) AS findings,
    e.affected_invoices,
    e.potential_exposure
FROM audit_findings AS f
INNER JOIN exposure AS e ON e.run_id = f.run_id AND e.rule_code = f.rule_code
GROUP BY f.run_id, f.rule_code, f.severity, e.affected_invoices, e.potential_exposure;

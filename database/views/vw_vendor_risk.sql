-- Findings by supplier reference, including references missing from the registry.
CREATE OR REPLACE VIEW vw_vendor_risk AS
WITH affected AS (
    SELECT DISTINCT fi.run_id, i.invoice_id, i.vendor_reference, i.amount
    FROM vw_finding_invoices AS fi
    INNER JOIN invoices AS i ON i.invoice_id = fi.invoice_id
),
exposure AS (
    SELECT
        run_id,
        vendor_reference,
        COUNT(*) AS affected_invoices,
        SUM(amount) AS potential_exposure
    FROM affected
    GROUP BY run_id, vendor_reference
)
SELECT
    fi.run_id,
    i.vendor_reference,
    COALESCE(v.vendor_name, 'Not in registry') AS vendor_name,
    COUNT(DISTINCT fi.finding_id) AS findings,
    e.affected_invoices,
    e.potential_exposure,
    STRING_AGG(DISTINCT fi.rule_code, ', ' ORDER BY fi.rule_code) AS rules
FROM vw_finding_invoices AS fi
INNER JOIN invoices AS i ON i.invoice_id = fi.invoice_id
INNER JOIN exposure AS e ON e.run_id = fi.run_id AND e.vendor_reference = i.vendor_reference
LEFT JOIN vendors AS v ON v.vendor_code = i.vendor_reference
GROUP BY
    fi.run_id, i.vendor_reference, v.vendor_name, e.affected_invoices, e.potential_exposure;

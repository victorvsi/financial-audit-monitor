-- One row per finding and affected invoice. Obligation findings reach their
-- invoices through the payments listed as evidence.
CREATE OR REPLACE VIEW vw_finding_invoices AS
SELECT f.run_id, f.finding_id, f.rule_code, i.invoice_id
FROM audit_findings AS f
INNER JOIN invoices AS i ON CAST(i.invoice_id AS TEXT) = f.entity_id
WHERE f.entity_type = 'invoice'
UNION
SELECT f.run_id, f.finding_id, f.rule_code, p.invoice_id
FROM audit_findings AS f
CROSS JOIN LATERAL JSONB_ARRAY_ELEMENTS_TEXT(f.evidence -> 'payment_ids') AS e (payment_id)
INNER JOIN payments AS p ON p.payment_id = CAST(e.payment_id AS BIGINT)
WHERE f.entity_type = 'obligation';

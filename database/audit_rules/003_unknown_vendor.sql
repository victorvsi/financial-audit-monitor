-- Invoices whose supplier reference is absent from the official registry.
--
-- Only the reference is checked. A registered supplier with missing optional
-- metadata (tax identifier, average amount) joins normally and is not reported.
SELECT
    'UNKNOWN_SUPPLIER' AS rule_code,
    'invoice' AS entity_type,
    CAST(i.invoice_id AS TEXT) AS entity_id,
    :severity AS severity,
    i.amount AS detected_amount,
    CASE
        WHEN i.vendor_reference ~ :vendor_code_pattern
            THEN FORMAT('Supplier %s is not in the registry.', i.vendor_reference)
        ELSE FORMAT('Supplier reference "%s" is not a valid supplier code.', i.vendor_reference)
    END AS description,
    JSONB_BUILD_OBJECT(
        'supplier', i.vendor_reference,
        'reason', CASE
            WHEN i.vendor_reference ~ :vendor_code_pattern THEN 'MISSING_REGISTRATION'
            ELSE 'INVALID_REFERENCE'
        END
    ) AS evidence
FROM invoices AS i
LEFT JOIN vendors AS v ON v.vendor_code = i.vendor_reference
WHERE v.vendor_id IS NULL

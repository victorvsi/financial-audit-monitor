-- Invoices that repeat the billing identifier of an earlier invoice.
--
-- The earliest invoice of a group is treated as the original and every later one
-- becomes a finding. Amounts are not compared: equal amounts are normal for
-- recurring bills, and a duplicate may have been re-entered with another amount.
--
-- Legitimate exception: an invoice formally replaced by a corrected one keeps the
-- same billing identifier, so replaced invoices leave the comparison.
WITH active_invoices AS (
    SELECT i.*
    FROM invoices AS i
    WHERE NOT EXISTS (
        SELECT 1
        FROM invoices AS replacement
        WHERE replacement.replaces_invoice_id = i.invoice_id
    )
),
barcode_groups AS (
    SELECT
        normalized_barcode,
        COUNT(*) AS occurrences,
        SUM(amount) AS group_amount,
        ARRAY_AGG(invoice_id ORDER BY issue_date, invoice_id) AS invoice_ids
    FROM active_invoices
    GROUP BY normalized_barcode
    HAVING COUNT(*) > 1
)
SELECT
    'DUPLICATE_INVOICE' AS rule_code,
    'invoice' AS entity_type,
    CAST(i.invoice_id AS TEXT) AS entity_id,
    :severity AS severity,
    i.amount AS detected_amount,
    FORMAT(
        'Billing identifier %s of supplier %s appears on %s invoices (%s). Invoice %s was issued first.',
        g.normalized_barcode, i.vendor_reference, g.occurrences,
        ARRAY_TO_STRING(g.invoice_ids, ', '), g.invoice_ids[1]
    ) AS description,
    JSONB_BUILD_OBJECT(
        'billing_identifier', g.normalized_barcode,
        'invoice_ids', g.invoice_ids,
        'supplier', i.vendor_reference,
        'occurrences', g.occurrences,
        'potentially_duplicated_amount', g.group_amount - original.amount
    ) AS evidence
FROM barcode_groups AS g
INNER JOIN active_invoices AS i ON i.normalized_barcode = g.normalized_barcode
INNER JOIN active_invoices AS original ON original.invoice_id = g.invoice_ids[1]
WHERE i.invoice_id <> g.invoice_ids[1]

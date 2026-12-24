-- Invoice amounts far from what the same supplier billed before.
--
-- The baseline is the median and the median absolute deviation (MAD) of the
-- invoices issued on earlier dates, so an invoice never belongs to its own
-- baseline and one past outlier barely moves it.
--
-- PERCENTILE_DISC returns an observed NUMERIC value. PERCENTILE_CONT would return
-- double precision, which is unsuitable for monetary comparisons.
WITH baseline AS (
    SELECT
        i.invoice_id,
        i.vendor_reference,
        i.amount,
        center.observations,
        center.median_amount,
        -- 1.4826 makes the MAD comparable to a standard deviation.
        GREATEST(
            1.4826 * spread.mad,
            CAST(:minimum_scale_ratio AS NUMERIC) * center.median_amount
        ) AS scale
    FROM invoices AS i
    CROSS JOIN LATERAL (
        SELECT
            COUNT(*) AS observations,
            PERCENTILE_DISC(0.5) WITHIN GROUP (ORDER BY past.amount) AS median_amount
        FROM invoices AS past
        WHERE past.vendor_id = i.vendor_id AND past.issue_date < i.issue_date
    ) AS center
    CROSS JOIN LATERAL (
        SELECT
            PERCENTILE_DISC(0.5) WITHIN GROUP (
                ORDER BY ABS(past.amount - center.median_amount)
            ) AS mad
        FROM invoices AS past
        WHERE past.vendor_id = i.vendor_id AND past.issue_date < i.issue_date
    ) AS spread
    WHERE center.observations >= :minimum_history
),
scored AS (
    SELECT
        *,
        ABS(amount - median_amount) AS difference,
        ABS(amount - median_amount) / NULLIF(scale, 0) AS deviation
    FROM baseline
)
SELECT
    'SUPPLIER_DEVIATION' AS rule_code,
    'invoice' AS entity_type,
    CAST(invoice_id AS TEXT) AS entity_id,
    :severity AS severity,
    amount AS detected_amount,
    FORMAT(
        'Amount %s is %s deviations away from %s, the median of %s earlier invoices of supplier %s.',
        amount, ROUND(deviation, 1), median_amount, observations, vendor_reference
    ) AS description,
    JSONB_BUILD_OBJECT(
        'supplier', vendor_reference,
        'observations', observations,
        'median_amount', median_amount,
        'scale', ROUND(scale, 2),
        'deviation', ROUND(deviation, 2)
    ) AS evidence
FROM scored
WHERE
    deviation > CAST(:deviation_threshold AS NUMERIC)
    AND difference >= CAST(:minimum_absolute_difference AS NUMERIC)

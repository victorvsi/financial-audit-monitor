-- Payments for one obligation that are individually below the approval limit but
-- exceed it together within a few days.
--
-- Grouping by obligation keeps unrelated payments to the same supplier apart.
-- ESCALATED payments already went through a second-level approver, so they did not
-- avoid the control and are ignored. One finding is reported per obligation, using
-- the window with the largest total.
WITH payment_windows AS (
    SELECT
        vendor_id,
        obligation_reference,
        COUNT(*) OVER following_days AS payment_count,
        SUM(amount) OVER following_days AS total_amount,
        MAX(approval_limit_snapshot) OVER following_days AS approval_limit,
        MIN(payment_date) OVER following_days AS first_payment_date,
        MAX(payment_date) OVER following_days AS last_payment_date,
        ARRAY_AGG(payment_id) OVER following_days AS payment_ids
    FROM payments
    WHERE amount < approval_limit_snapshot AND approval_status <> 'ESCALATED'
    WINDOW following_days AS (
        PARTITION BY vendor_id, obligation_reference
        ORDER BY payment_date
        RANGE BETWEEN CURRENT ROW AND MAKE_INTERVAL(days => :window_days) FOLLOWING
    )
),
largest_window AS (
    SELECT DISTINCT ON (obligation_reference) *
    FROM payment_windows
    WHERE payment_count > 1 AND total_amount > approval_limit
    ORDER BY obligation_reference, total_amount DESC, first_payment_date
)
SELECT
    'PAYMENT_SPLITTING' AS rule_code,
    'obligation' AS entity_type,
    w.obligation_reference AS entity_id,
    :severity AS severity,
    w.total_amount AS detected_amount,
    FORMAT(
        '%s payments for %s between %s and %s total %s. Each one is below the approval limit of %s.',
        w.payment_count, w.obligation_reference, w.first_payment_date, w.last_payment_date,
        w.total_amount, w.approval_limit
    ) AS description,
    JSONB_BUILD_OBJECT(
        'supplier', v.vendor_code,
        'payment_ids', w.payment_ids,
        'first_payment_date', w.first_payment_date,
        'last_payment_date', w.last_payment_date,
        'approval_limit', w.approval_limit
    ) AS evidence
FROM largest_window AS w
LEFT JOIN vendors AS v ON v.vendor_id = w.vendor_id

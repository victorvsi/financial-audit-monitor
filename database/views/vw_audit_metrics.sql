-- Detection quality per run and rule. Findings and planted anomalies are matched
-- one to one by rule and entity. A ratio without a denominator is NULL, not zero.
CREATE OR REPLACE VIEW vw_audit_metrics AS
WITH expected AS (
    SELECT r.run_id, e.rule_code, e.entity_type, e.entity_id
    FROM audit_runs AS r
    CROSS JOIN expected_anomalies AS e
),
outcomes AS (
    SELECT
        run_id,
        rule_code,
        COUNT(*) FILTER (WHERE e.entity_id IS NOT NULL AND f.entity_id IS NOT NULL) AS tp,
        COUNT(*) FILTER (WHERE e.entity_id IS NULL) AS fp,
        COUNT(*) FILTER (WHERE f.entity_id IS NULL) AS fn
    FROM expected AS e
    FULL JOIN audit_findings AS f USING (run_id, rule_code, entity_type, entity_id)
    GROUP BY run_id, rule_code
)
SELECT
    run_id,
    rule_code,
    tp + fn AS expected,
    tp + fp AS detected,
    tp AS true_positives,
    fp AS false_positives,
    fn AS false_negatives,
    ROUND(CAST(tp AS NUMERIC) / NULLIF(tp + fp, 0), 4) AS precision,
    ROUND(CAST(tp AS NUMERIC) / NULLIF(tp + fn, 0), 4) AS recall,
    ROUND(CAST(2 * tp AS NUMERIC) / NULLIF(2 * tp + fp + fn, 0), 4) AS f1_score
FROM outcomes;

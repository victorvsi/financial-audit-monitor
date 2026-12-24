# Audit rules and detection quality

[Back to the README](../README.md)

A finding is a signal for manual review. No rule concludes that a supplier or an employee committed fraud.

Thresholds are in [`config/audit_rules.yaml`](../config/audit_rules.yaml) and reach the SQL files as bind parameters.

## Rules

### Duplicate invoice

[`001_duplicate_invoices.sql`](../database/audit_rules/001_duplicate_invoices.sql) groups invoices by normalized billing identifier. The first invoice of a group is the original and each later one becomes a finding.

- Equal amounts are not evidence, because recurring bills repeat them.
- An invoice formally replaced by a corrected version leaves the comparison.
- A barcode typed with a wrong digit is not detected.

### Unusual supplier amount

[`002_vendor_deviation.sql`](../database/audit_rules/002_vendor_deviation.sql) compares each invoice with the earlier invoices of the same supplier:

```text
scale     = max(1.4826 × MAD, minimum_scale_ratio × median)
deviation = |amount − median| / scale
```

MAD is the median absolute deviation. Median and MAD tolerate past outliers better than mean and standard deviation. An invoice is reported when `deviation` is above `deviation_threshold` and the difference is at least `minimum_absolute_difference`.

- Only invoices with an earlier issue date form the baseline, so an invoice never influences its own evaluation.
- A supplier with fewer than `minimum_history` earlier invoices is not judged.
- With a floor of 10% and a threshold of 5, an amount less than 50% away from the median is never reported.

### Unknown supplier

[`003_unknown_vendor.sql`](../database/audit_rules/003_unknown_vendor.sql) reports invoices whose supplier code is not in the registry. The evidence separates `MISSING_REGISTRATION` (valid code, no registration) from `INVALID_REFERENCE` (malformed code). A registered supplier without a tax identifier or average amount is not reported. The supplier status is not checked.

### Payment splitting

[`004_payment_splitting.sql`](../database/audit_rules/004_payment_splitting.sql) looks for payments of one obligation that are each below the approval limit but exceed it together within `window_days`.

- Payments of different obligations are never grouped, even for the same supplier and week.
- Payments approved at a second level (`ESCALATED`) did not avoid the control and are ignored.
- A split spread over a longer period is not detected.
- A legitimate delivery in stages looks identical in the data and is reported.

## Measuring detection quality

The generator registers every anomaly it plants in `expected_anomalies`. After each run, findings and planted anomalies are matched one to one by rule code, entity type and entity identifier. Comparing totals would hide errors: two wrong findings and two missed anomalies add up to a perfect count.

| Metric | Formula | Undefined when |
|---|---|---|
| Precision | TP / (TP + FP) | Nothing was detected |
| Recall | TP / (TP + FN) | Nothing was planted |
| F1 | 2TP / (2TP + FP + FN) | Both of the above |

An undefined ratio is `null` in JSON, `NULL` in SQL and blank in Power BI. It is never reported as zero.

An invoice can break several rules. A duplicate of an invoice from an unknown supplier counts once in each rule.

## Threshold calibration

Choosing thresholds on the reported dataset would inflate its metrics. [`scripts/calibrate_deviation.py`](../scripts/calibrate_deviation.py) compares 18 settings of the deviation rule on seeds 1 to 8, and the reports use seed 42. Selected rows for a history of 5 invoices:

| Threshold | Scale floor | TP | FP | FN | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| 3.5 | 0.05 | 192 | 277 | 14 | 40.9% | 93.2% | 56.9% |
| 3.5 | 0.10 | 192 | 72 | 14 | 72.7% | 93.2% | 81.7% |
| 5.0 | 0.05 | 191 | 125 | 15 | 60.4% | 92.7% | 73.2% |
| **5.0** | **0.10** | **190** | **11** | **16** | **94.5%** | **92.2%** | **93.4%** |

Requiring 8 or 10 earlier invoices lowered recall to about 80% and 69% without a relevant gain in precision.

## Errors in the reported run

With seed 42 the rules produced 67 true positives, 3 false positives and 5 false negatives.

| Error | Records | Cause |
|---|---|---|
| Missed duplicate | Invoices 123 and 435 | One digit of the barcode differs from the original |
| Missed split | `PO-00028` and `PO-00043` | Payments nine days apart, outside the 7-day window |
| Missed unusual amount | Invoice 921 | 3,268.41 against a median of about 7,800: a drop of 58% that stays below the threshold because this supplier varies more than usual |
| False split alert | `PO-00064`, `PO-00066` and `PO-00068` | Legitimate deliveries in stages, paid within the window |

The data comes from a generator, so these figures describe the rules under known conditions. They are not an estimate for real accounts payable data.

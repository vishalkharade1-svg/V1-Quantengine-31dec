# Admission Test Evidence V1

Suite: `tests/test_admission_gate_v1.py` (20 tests ADM-01…ADM-20) +
existing `tests/test_runtime_admission.py` (5) +
`tests/test_accumulation_sessions.py` (session/health/readiness).

| ID | Scenario | Result |
|---|---|---|
| ADM-01 | <5,000 unique bars | BLOCKED / INSUFFICIENT_HISTORY ✓ |
| ADM-02 | Exactly 5,000, all checks pass | ADMITTED_FOR_RESEARCH ✓ |
| ADM-03 | Duplicate deliveries inflate raw count | unique stays correct, duplicates counted ✓ |
| ADM-04 | Missing intervals (12% gap) | INSUFFICIENT_CONTINUITY ✓ |
| ADM-05 | Incomplete current candle (delivery without raw row) | excluded from unique count ✓ |
| ADM-06 | Invalid OHLCV | DATA_INTEGRITY_FAILED ✓ |
| ADM-07 | Stale latest candle | FRESHNESS_BLOCKED ✓ |
| ADM-08 | Unknown provenance | PROVENANCE_INCOMPLETE ✓ |
| ADM-09 | Mixed incompatible sources | provenance_complete=False ✓ |
| ADM-10 | Out-of-order arrivals | detected + DATA_INTEGRITY_FAILED ✓ |
| ADM-11 | Restart restore | current decision identical after reopen ✓ |
| ADM-12 | Replayed evaluation | idempotent, single row ✓ |
| ADM-13 | Previously consumed (EP1) | classify_window → PREVIOUSLY_CONSUMED ✓ |
| ADM-14 | Overlapping contaminated span | not holdout_clear ✓ |
| ADM-15 | Validator failures (None measurements, bad step) | raise fail-closed ✓ |
| ADM-16 | Missing cost profile | COST_PROFILE_BLOCKED ✓ |
| ADM-17 | 8-thread concurrent record | exactly 1 decision (BEGIN IMMEDIATE dedup) ✓ |
| ADM-18 | Revoke + revalidate corrupted evidence | REVOKED retained; new BLOCKED appended; history intact ✓ |
| ADM-19 | Symbol independence (healthy vs zero-vol) | measurements differ per symbol ✓ |
| ADM-20 | 1m rows on 5m grid | misaligned detected → DATA_INTEGRITY_FAILED ✓ |

First run found 2 real defects in the new `record_current` (dedup race,
revoked-status ordering) — both fixed, suite green (34 passed across
admission+integrity files; 39 with existing runtime-admission tests).

## Genuine runtime verification

`docs/research/admission_runtime_verification_v1.json`: live preview over
ACCUM-E2E-2 canonical journals for all 6 symbols (persisted idempotently
to the canonical store; 18 history rows = 3 evaluations × 6 symbols as
measurement semantics were corrected during verification — see
KNOWN_LIMITATIONS). All BLOCKED (usage COLLECTED_UNASSESSED first gate;
also 436–450 accepted bars, 78% missing under builder-acceptance density,
98.7–100% zero-volume in accepted subset, freshness false). Zero admissions
— valid outcome, nothing forced.

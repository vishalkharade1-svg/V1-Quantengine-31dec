# Research OHLCV Quality Integrity

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

`core/research/acquisition/quality.py::audit_quality` sorted timestamps before computing its monotonicity flag, so out-of-order input could be reported as monotonic. It also accepted NaN and infinity as numeric OHLCV values, and calculated coverage using raw row count, allowing duplicates to inflate coverage above the number of unique observed intervals. Boolean values were accepted through Python's numeric conversion, and negative volume had no explicit invalidity count.

## Change

- Compute monotonicity from the original valid timestamp order; keep sorting only for duplicate, range, and gap calculations.
- Require the expected interval to be finite and positive, and reject booleans.
- Treat boolean, non-numeric, and non-finite OHLCV values as malformed.
- Count negative-volume rows as malformed and expose `invalid_volume` in the integrity summary.
- Calculate coverage percentage from unique timestamp intervals, so duplicate observations cannot inflate it.
- Report fractional/off-grid elapsed intervals separately and only count missing bars when the elapsed interval is an exact multiple of the expected step.
- Cap displayed coverage at 100 percent when malformed interval geometry produces more observations than the rounded span estimate.

The audit remains descriptive. It does not infer venue authenticity, classify flat bars as bad data, delete rows, fill gaps, or make strategy decisions.

## Verification

```text
python -m pytest tests/test_research_quality_integrity_phase1.py tests/test_oos_feasibility_17.py -k 'quality or monotonic or duplicates or invalid_expected_interval' -q
```

Result: **16 passed, 24 deselected**, exit code 0, 2.65 seconds. Snapshot guard reported 2,700 covered files, a pristine start, and no test-created files. Strict manifest verification passed before the run.

The existing Phase19 artifact regression checks were also run:

```text
python -m pytest tests/test_oos_data_extension_19.py -k 'duplicates_gaps_ohlc or flat_and_zero_volume_measured' -q
```

Result: **2 passed, 23 deselected**, exit code 0, 2.18 seconds; snapshot guard remained pristine with 2,700 covered files.

The latest canonical full-suite run predates this change and reported 5,339 passed, 58 failed, 67 skipped, 2 warnings, and 462 subtests passed, exit code 1. The existing failures remain 43 Windows capture failures and 15 unregistered historical strategy identity failures; no full suite was rerun for this research-audit-only change.

## Risks and limitations

- Off-grid timestamp intervals are reported as anomalies but are not discarded from input; downstream research gates must decide whether the anomaly blocks use.
- Numeric strings remain accepted if finite; the report does not prove original provider representation or precision.
- Research data quality results do not certify strategy validity or profitability.

## Changed files

- `core/research/acquisition/quality.py` — correct chronology, numeric validity, negative-volume accounting, unique-interval coverage, and off-grid interval reporting.
- `tests/test_research_quality_integrity_phase1.py` — regression tests for ordering, duplicate coverage, malformed numerics, negative volume, and interval integrity.
- `docs/production/RESEARCH_DATA_QUALITY_INTEGRITY_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

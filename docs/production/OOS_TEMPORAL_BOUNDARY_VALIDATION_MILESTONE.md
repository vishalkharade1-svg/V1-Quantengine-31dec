# OOS Temporal Boundary Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

`validate_freshness` reported boundary status separately from row order and uniqueness, but Phase18/19 artifact builders asserted only `strictly_after`. Since the dataset hash canonicalizes row order, a shuffled input could pass that assertion and then be split by array index. `split_bars` documented ascending input but did not enforce it; duplicates or unsorted timestamps could create overlapping or non-chronological evaluation periods. Period counts were also coerced with `int()`, accepting booleans and fractional values.

## Change

- Added a combined freshness `valid` result requiring non-empty data, strict post-boundary timestamps, ordered unique timestamps, and no malformed time rows.
- Require `valid` in Phase18 and Phase19 artifact builders and the OOS execution-readiness freshness gate.
- Make `split_bars` reject malformed timestamps, non-ascending rows, duplicate timestamps, and non-integer/non-positive period counts.
- Preserve the existing `strictly_after` field as a boundary-only measurement and keep the other component metrics visible.

## Verification

Commands and results:

```text
python -m pytest tests/test_oos_temporal_validation_phase1.py -q
```

**11 passed**, exit code 0, 1.86 seconds.

```text
python -m pytest tests/test_oos_validation_18.py -k 'Boundary or Periods' -q
```

**7 passed, 23 deselected**, exit code 0, 2.04 seconds.

```text
python -m pytest tests/test_oos_execution_readiness.py -q
```

**28 passed**, exit code 0, 5.04 seconds.

All three snapshot-guard starts were pristine with 2,707 covered files and no test-created files. Strict manifest verification passed before the first run. No historical research artifact or dataset was regenerated.

## Limitations

- `validate_freshness` measures ordering on valid timestamp rows and separately counts malformed rows; callers must use the combined `valid` field when authorizing a split.
- Period sizing still assigns any remainder to the final period, and too few bars can yield empty early periods. The existing report marks those periods unavailable; this change does not alter that protocol.

## Changed files

- `core/research/oos_validation/periods.py` — strict timestamp/count validation and combined freshness result.
- `scripts/build_phase18_artifact.py`, `scripts/build_phase19_artifact.py` — require combined temporal validity before splitting.
- `core/research/readiness/oos_execution_readiness.py` — use combined validation result.
- `tests/test_oos_temporal_validation_phase1.py` — boundary, ordering, uniqueness, malformed time, and split regressions.
- `docs/production/OOS_TEMPORAL_BOUNDARY_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

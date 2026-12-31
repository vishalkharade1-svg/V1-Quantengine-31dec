# Research Acquisition Accumulator Row Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

The deterministic acquisition accumulator verified row keys, timestamps, and provenance coverage but did not validate OHLCV values before computing a batch/dataset identity. NaN, infinity, booleans, negative volume, non-positive prices, and impossible OHLC geometry could therefore enter an accepted batch and its hash. Its boundary comparison also coerced booleans, floats, and numeric strings through `int()`.

## Change

- Validate every OHLCV numeric value as finite and non-boolean.
- Require strictly positive OHLC prices and non-negative volume.
- Reject impossible OHLC geometry before identity hashing or accumulation.
- Require an integer, non-boolean discovery boundary.
- Keep raw row values intact for content identity after validation; numeric strings remain accepted when they parse to finite values.
- Update accumulator test fixtures so deliberately changed close prices retain valid OHLC geometry.

The accumulator remains research-only and still does not fetch, fill, interpolate, or authorize trading.

## Verification

```text
python -m pytest tests/test_phase32_acquisition_accumulator.py tests/test_phase37_multi_symbol_acquisition.py -q
```

Result: **15 passed**, exit code 0, 2.42 seconds. Snapshot guard reported 2,705 covered files, a pristine start, and no test-created files. Strict manifest verification passed before the run.

The full-suite result predates this change and remains 5,339 passed, 58 failed, 67 skipped, 2 warnings, and 462 subtests passed; exit code 1.

## Limitations

- Numeric strings are validated through float conversion but retained verbatim in the content hash, so string and numeric representations of the same numerical value intentionally have distinct identities.
- This validates schema and arithmetic plausibility, not venue authenticity, tick precision, or timestamp cadence.

## Changed files

- `core/research/acquisition/accumulator.py` — validate OHLCV values/geometry and strict boundary type.
- `tests/test_phase32_acquisition_accumulator.py` — adversarial values, geometry, and boundary cases; preserve valid fixtures.
- `docs/production/RESEARCH_ACCUMULATOR_ROW_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

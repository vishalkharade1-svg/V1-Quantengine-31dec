# Direct OOS Executor Input Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

`run_frozen_oos` documented that it receives a chronological bar slice but converted rows directly into candles without validating time order, duplicate timestamps, numeric finiteness, OHLC geometry, or volume. Direct callers could bypass the newly hardened splitter and pass shuffled or malformed data into strategy execution. The funding-evidence loader also derived its evidence window from the first and last unvalidated rows.

## Change

- Validate non-empty OOS rows for mapping shape, positive integer timestamps, strictly ascending unique order, finite non-boolean OHLCV values, positive prices, non-negative volume, and valid OHLC geometry before constructing the backtest runtime.
- Validate symbol and optional order-trace container before execution.
- Require ordered, unique timestamp mappings before reading or binding funding evidence, while preserving the funding loader's timestamp-only input contract.
- Keep accepted row values unchanged for the existing candle conversion; numeric strings remain supported when finite.

This remains a research-only replay boundary. It performs no exchange writes and changes no strategy thresholds or execution controls.

## Verification

Commands and results:

```text
python -m pytest tests/test_oos_execution_input_validation_phase1.py tests/test_order_lifecycle_phase26.py tests/test_funding_oos_integration_phase71.py -q
```

**24 passed**, exit code 0, 74.02 seconds.

```text
python -m pytest tests/test_oos_data_extension_19.py tests/test_oos_validation_18.py -k 'future_mutation or small_slice_rerun' -q
```

**4 passed, 51 deselected**, exit code 0, 3.97 seconds.

All snapshot-guard starts were pristine with 2,709 covered files and no test-created files. Strict manifest verification passed before the first run. The first combined run caught an over-broad validation applied to the timestamp-only funding loader; its contract was separated into timestamp-sequence checks and full OHLCV checks, then the complete combined command passed. The canonical full-suite result predates this change.

## Limitations

- Validation establishes timestamp ordering and OHLCV plausibility, not venue authenticity, instrument precision, or gap-free cadence.
- Funding evidence authenticity and interval validation remain owned by the existing evidence loader and funding schedule.

## Changed files

- `core/research/oos_validation/execution.py` — validate OOS bars before execution and funding-window binding.
- `tests/test_oos_execution_input_validation_phase1.py` — malformed, non-finite, impossible geometry, and out-of-order direct-input cases.
- `docs/production/OOS_EXECUTOR_INPUT_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

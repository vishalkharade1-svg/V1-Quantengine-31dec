# Option Position Exposure Input Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

`core/options/position.py::scale_option_position` accepted any `OptionValuation` instance without validating its fields. The frozen dataclass can still be constructed directly with NaN, infinity, booleans, or impossible negative values. Those values could propagate into exposure, model value, and Greek outputs. Very large integer positions could also overflow during conversion to floating-point units.

## Change

- Validate all valuation fields as finite numeric values and reject booleans.
- Require fair value, intrinsic value, time value, gamma, and vega to be non-negative.
- Convert an unrepresentably large integer position into a clear `ValueError`.
- Verify every computed exposure remains finite before returning it.
- Preserve signed contract semantics and existing contract multiplier / lot-size scaling.

This boundary remains research analytics only. It does not add execution authority, margin calculations, or a claim that model values equal executable prices.

## Verification

Focused options command after manifest regeneration:

```text
python -m pytest tests/test_option_position_exposure_phase462.py tests/test_european_options_analytics_phase461.py tests/test_option_scenario_phase464.py tests/test_option_contract_metadata_phase463.py -q
```

Result: **86 passed**, exit code 0, 6.63 seconds. Snapshot guard reported 2,696 covered files, a pristine start, and no test-created files. Strict manifest verification passed before the run.

The latest canonical full-suite run was completed before this options change. It reported 5,339 passed, 58 failed, 67 skipped, 2 warnings, and 462 subtests passed; the failures remain the Windows capture limitation and unregistered historical strategy identity pins recorded in the market-data milestone report. This focused pass does not replace a full-suite run on the current uncommitted tree.

## Risks and limitations

- The Black–Scholes model remains European and excludes fees, margin, early exercise, discrete dividends, volatility smiles, and venue-specific settlement.
- This protects scaling of the supplied valuation object; it does not independently prove the model inputs or contract metadata came from an authentic venue.
- Option analytics remain separate from order authority.

## Changed files

- `core/options/position.py` — reject malformed valuation inputs and non-finite scaled exposures.
- `tests/test_option_position_exposure_phase462.py` — adversarial malformed-valuation and huge-position regression cases.
- `docs/production/OPTION_POSITION_EXPOSURE_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

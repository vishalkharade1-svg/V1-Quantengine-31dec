# OOS Feasibility Input Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

The acquisition feasibility wrapper accepted non-finite and boolean rates through float coercion, allowed invalid period counts and discovery fractions, and did not reject negative available bars. These inputs could yield misleading or non-finite OOS budgets, including a feasible verdict with a zero required-period count.

## Change

- Require finite numeric order/fill rates and discovery fraction; reject booleans.
- Require positive integer trade and period counts; reject booleans and fractional counts.
- Restrict fill rate to `(0, 1]` because it is the completed-fill-per-order proportion.
- Require discovery fraction in `[0, 1)` and positive order rate.
- Reject underflowed/invalid funnel products and non-finite derived sample requirements.
- Require non-negative finite available bars, positive finite bars per period, and positive integer required periods.
- Reject an overflowing available-bars-to-period ratio instead of emitting an invalid budget.

No OOS thresholds, strategy behavior, or source data were changed. Results remain feasibility lower bounds based on caller-supplied measured rates, not a claim of statistical certainty.

## Verification

Commands:

```text
python -m pytest tests/test_research_feasibility_validation_phase1.py -q
python -m pytest tests/test_oos_feasibility_17.py -k 'SampleRequirements' -q
```

Results: **32 passed** in 2.42 seconds and **3 passed, 24 deselected** in 2.16 seconds, both exit code 0. Snapshot guard reported 2,704 covered files, pristine starts, and no test-created files. Strict manifest verification passed before the runs.

The canonical full suite was last run before this validation change and remains 5,339 passed, 58 failed, 67 skipped, 2 warnings, and 462 subtests passed; exit code 1.

## Limitations

- Order rate has no upper bound because more than one order may be minted per bar in some research funnels.
- This validates arithmetic inputs and output domain only; it does not validate how callers measured the rates or whether their sample is statistically adequate.

## Changed files

- `core/research/acquisition/feasibility.py` — validate feasibility inputs and derived numeric domain.
- `tests/test_research_feasibility_validation_phase1.py` — adversarial rate, protocol, and period-budget inputs.
- `docs/production/RESEARCH_FEASIBILITY_INPUT_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

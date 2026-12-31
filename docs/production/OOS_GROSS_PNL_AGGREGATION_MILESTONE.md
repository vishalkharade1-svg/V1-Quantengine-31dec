# OOS Gross P&L Aggregation Validation

**Date:** 2026-11-21  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding and correction

`aggregate_results()` converted each period's `gross_pnl` to `float` and summed without checking finiteness. `NaN` or infinity could therefore enter the aggregate output, and finite period values could overflow to an infinite sum. Boolean values also passed as numeric `1.0`/`0.0`.

Gross P&L aggregation now rejects booleans, unconvertible values, non-finite inputs, and non-finite aggregate sums with `ValueError`. Missing or null gross P&L retains the existing zero default. Valid economic inputs and all OOS decision thresholds are unchanged. Net aggregation remains unavailable (`None`) when complete finite period values cannot be established, per the previous milestone contract.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py::TestSampleAndRR -q
10 passed, 22 subtests passed; exit 0.

python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems), 2713 entries before this report was added.

git diff --check
exit 0.
```

The full OOS module and full repository suite were not run for this aggregation-only change. The latest full OOS module result remains 33 passed, 2 strategy-identity failures, and 15 subtests passed from the prior follow-up. Historical artifacts were not rebuilt.

## Changed paths

- `core/research/oos_validation/report.py` — finite gross P&L checks.
- `tests/test_oos_validation_18.py` — boolean, NaN, infinity, and sum overflow regressions.
- `docs/production/OOS_GROSS_PNL_AGGREGATION_MILESTONE.md` — this record.
- `BUILD_MANIFEST.sha256` — canonical regeneration after adding this report.

No commit or push was made; previous uncommitted changes remain preserved.

## Open risks

- **P0 OPEN:** historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation evidence; LIVE remains NO-GO.
- **P1 OPEN:** strategy identity remains unregistered against the recorded observation because current worktree source differs; review and recertification remain required.
- **P1 OPEN:** Windows Phase 206/207 capture persistence remains fail-closed.

# OOS Final Aggregate Consistency

**Date:** 2026-11-21  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

`decide_final()` validates that count fields are non-negative integers, but can still receive impossible aggregates such as more surviving periods than tested periods, or completed trades with zero tested periods. If optional rejection/inconclusive/unavailable category counts are present, those categories also need to sum with survivors to the tested count. Invalid aggregates could otherwise reach a decision label.

## Change

- Reject survivor counts above tested periods.
- Reject positive completed-trade totals when tested periods is zero.
- When any of `rejected`, `inconclusive`, or `unavailable` category counts are supplied, require all three and require their sum plus `survived` to equal `tested_periods`.
- Preserve the existing supported partial aggregate input where only `total_completed_trades`, `survived`, and `tested_periods` are supplied.
- Keep valid decision thresholds and ladder unchanged: 60 trades, 5 survivors, and at least 6 tested periods for `VALIDATED_RESEARCH_ONLY` under the defaults.

No execution controls, strategy thresholds, identity pins, credentials, or research artifacts were changed.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py::TestSampleAndRR -q
9 passed, 18 subtests passed; exit 0.

python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems), 2712 entries before this report was added.

git diff --check
exit 0.
```

An initial test attempt rejected an established partial aggregate fixture because the validation treated the always-present survivor field as evidence that every other category must be supplied. The guard was narrowed to activate only when one or more of the other three category fields is present, then the focused tests passed. No test assertions were weakened.

The OOS module's previously recorded result was 33 passed, 2 identity failures, 15 subtests passed; it was not rerun for this narrow final-decision change. The full repository suite was not run. The identity failures remain attributable to the worktree strategy-core/runtime byte changes documented in `OOS_AND_STRATEGY_IDENTITY_FOLLOWUP.md`; no pins were changed.

## Changed paths

- `core/research/oos_validation/report.py` — reject internally inconsistent aggregate counts.
- `tests/test_oos_validation_18.py` — verify impossible totals fail closed.
- `docs/production/OOS_FINAL_AGGREGATE_CONSISTENCY_MILESTONE.md` — this record.
- `BUILD_MANIFEST.sha256` — canonical regeneration after adding this report.

Existing uncommitted worktree changes remain preserved. No commit or push was made.

## Open risks

- **P0 OPEN:** historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation evidence; LIVE remains NO-GO.
- **P1 OPEN:** the current worktree identity remains unregistered due to the included `TRADING_MIN_RISK_REWARD` value change and associated byte changes; formal strategy review and recertification remain required.
- **P1 OPEN:** Windows Phase 206/207 capture persistence remains fail-closed.

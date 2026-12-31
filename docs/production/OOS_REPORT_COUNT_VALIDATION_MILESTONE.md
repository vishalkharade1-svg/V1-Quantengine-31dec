# OOS Report Count Validation

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding and change

OOS classification and aggregation previously coerced count inputs through `int(...)`. This silently accepted booleans and truncated fractional counts, which could alter evidence totals and settled-period decisions. The reporting boundary now requires mappings and non-negative integer counts; boolean, fractional, string, and negative counts raise `ValueError`. Aggregation also rejects statuses outside the existing closed period-status vocabulary. Existing missing-field defaults remain zero, and no thresholds or research gates changed.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py -k 'TestSampleAndRR' -q
8 passed, 27 deselected, 11 subtests passed; exit 0.

python -m pytest tests/test_oos_validation_18.py -q
33 passed, 2 failed, 11 subtests passed; exit 1.
```

The two module failures are the known historical strategy identity pin mismatches in `TestStrategyIdentity.test_historical_pin_and_unregistered_identity_are_separate` and `TestStrategyIdentity.test_no_strategy_mutation_after_runs`. Expected and observed strategy digests differ. No pins were rewritten. This was not a full-suite run.

`python scripts/generate_manifest.py --verify --strict` passed before tests with 2,710 entries. `git diff --check` passed. The full canonical suite was not run; its latest recorded result predates this milestone.

## Changed paths

- `core/research/oos_validation/report.py` — strict report count and status validation.
- `tests/test_oos_validation_18.py` — regressions for boolean, negative, fractional, and string counts and unknown statuses.
- `docs/production/OOS_REPORT_COUNT_VALIDATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

No artifact builder was run, no historical output was rewritten, and no commit or push was made. The worktree also contains prior uncommitted milestone changes.

## Open risks

- **P0 OPEN:** historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation evidence; LIVE remains NO-GO.
- **P1 OPEN:** Windows Phase 206/207 capture tests remain fail-closed.
- **P1 OPEN:** historical strategy identity pin mismatches remain unresolved.
- **P1 OPEN:** last recorded full suite predates this milestone and had 58 failures (43 Windows capture failures and 15 identity pin mismatches).

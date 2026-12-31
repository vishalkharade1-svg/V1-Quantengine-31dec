# OOS Net Economics Classification

**Date:** 2026-11-21  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Starting HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged; no commit created)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding and correction

`classify_period()` documented that settled periods are decided by net economics, but selected `gross_pnl`. `run_frozen_oos()` returns `net_pnl = gross_pnl - commission - slippage - funding`; therefore positive gross could produce a PROMISING status even with negative net. The classifier now uses finite `net_pnl` for the settled result, reports settled samples with absent net economics as INCONCLUSIVE, and raises `ValueError` for malformed or non-finite net values. The below-10-trade gate and unavailable-period behavior are unchanged.

Phase 18, 19, and 30 period record builders now carry `net_pnl`; `aggregate_results()` reports a summed net value only when every input period supplies a finite, non-boolean value and the sum itself remains finite. Otherwise the aggregate net value is unavailable (`None`). Historical research artifacts were not rebuilt or rewritten. The current replay's `net_pnl` inherits the existing executor cost model; this correction does not establish that fees, slippage, funding, or notional assumptions are empirically complete.

## Verification

```text
python -m pytest tests/test_oos_validation_18.py -k 'TestSampleAndRR' -q
7 passed, 27 deselected, 3 subtests passed; exit 0.
```

This selection includes the gross-positive/net-negative rejection, net-positive promotion, missing-net inconclusive, NaN/infinity rejection, and aggregate completeness/overflow cases. The broader module was run before the aggregate overflow guard was added:

```text
python -m pytest tests/test_oos_validation_18.py -q
31 passed, 2 failed, 3 subtests passed; exit 1.
```

Both failures are the already-known historical strategy identity pin mismatches (`TestStrategyIdentity.test_historical_pin_and_unregistered_identity_are_separate` and `TestStrategyIdentity.test_no_strategy_mutation_after_runs`); the expected and observed digests differ. The test did not mutate strategy files. This milestone did not rewrite historical identity pins or research artifacts. The full canonical suite was not run for this change; the last full-suite result predates it.

```text
python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256
python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems), 2709 entries.

git diff --check
exit 0.

python scripts/security/scan_secrets.py
SECRET_SCAN_PASS.
```

No history-aware secret scan was run in this milestone. The historical Delta credential remains treated as compromised pending independent provider-side revocation/rotation evidence. No credential was used or printed.

## Changed paths

- `core/research/oos_validation/report.py` — settled classification and complete-net aggregate.
- `scripts/build_phase18_artifact.py` — include period and aggregate net P&L when a future authorized build is run.
- `scripts/build_phase19_artifact.py` — include period and aggregate net P&L when a future authorized build is run.
- `scripts/build_phase30_oos_evidence.py` — include net P&L in future period records.
- `tests/test_oos_validation_18.py` — focused net economics regressions.
- `docs/production/OOS_NET_ECONOMICS_CLASSIFICATION_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

The worktree contains earlier uncommitted milestone changes as well; no commit, push, PR, live-trading change, execution-authority change, or historical artifact rewrite was made here.

## Remaining risks

- **P0 OPEN:** historical Delta credential exposure remains unresolved until independent account-owner evidence confirms provider-side revocation or rotation. LIVE remains NO-GO.
- **P1 OPEN:** Windows Phase 206/207 capture-directory tests remain fail-closed because the compatible secure Windows backend has not been implemented or accepted.
- **P1 OPEN:** historical strategy identity pins remain mismatched for 15 known tests; no recertification was performed.
- **P1 OPEN:** the last full canonical suite had 58 failures (43 Windows capture failures and 15 identity-pin mismatches) and predates this milestone. Do not interpret this focused result as a full-suite pass.
- Net classification correctness still depends on the executor's cost inputs and model accurately representing intended costs. Current inclusion of a `net_pnl` field alone does not validate external execution costs or profitability.

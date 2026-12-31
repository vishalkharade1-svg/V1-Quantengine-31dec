# Runtime Risk Policy Floor and Control Scope

**Date:** 2026-11-20  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Starting and ending HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (uncommitted worktree)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Finding

The source had two competing minima. `config/risk_settings.py::MIN_RISK_REWARD` retained 6.0, while the actual runtime authority in `core/risk/trading_policy.py` defaulted to 1.0, permitted settings down to 1.0, and was consumed by DecisionEngine, RiskEngine, backtesting, paper, and broker gates. The tracked legacy policy file also contains `min_rr: 1.0`. The authenticated API allowed changes under 6.0. Separately, risk-policy POST routes were not protected by the same `_assert_paper_capable` guard as lifecycle controls.

## Changes

- Runtime policy default and hard validation floor are now **6.0**; maximum remains 20.0. Global and exact-symbol policies may require more than 6.0 but cannot set a lower floor.
- Legacy persisted global/instrument values below 6.0 are migrated upward **in memory** when loaded. Loading does not rewrite `data/runtime/risk_policy_overrides.json`; its historic bytes and existing provenance pin are preserved. A later explicit valid policy write persists the effective 6.0-or-higher value.
- `risk_settings.py` compatibility constants and the legacy `core.execution.economics` compatibility constant now agree on a 6.0 minimum.
- Authenticated `/risk-policy` write and reset handlers now call the same PAPER-capability guard used by `/control`; LIVE-configured or non-dry-run runtime requests are refused before policy mutation.
- Existing tests that encoded a 1.0 minimum were revised to check 6.0, one-tick-below rejection, per-symbol stricter overrides, and migration of older persisted values. API tests now prove a LIVE-configured process cannot mutate either global or instrument risk policy.

No order was submitted, no credential was accessed, and LIVE mode was not enabled. The only effective behavior change is stricter entry eligibility and PAPER-only monitoring policy mutation.

## Verification

Focused command:

```text
python -m pytest tests/test_trading_policy.py tests/test_api_server_9pf.py tests/test_policy_authority_guard_phase100.py tests/test_policy_symbol_threading_phase132.py tests/test_phase158_snapshot_neutrality.py tests/test_hardening_stage123.py tests/test_stage123_operational.py -q
```

Result: **151 passed, 13 subtests passed**, exit 0, 12.45s. Snapshot guard reported 2,692 covered files, no start problems, and a pristine start tree. It restored the tracked runtime policy file after 13 tests temporarily rewrote it; the file is preserved at its original bytes.

The first focused run before updating old minimum-1 tests had six failures, all direct expectations that 1:1 or 5:1 passed. No implementation test failed. Those expectations now explicitly test the required 6:1 boundary.

Strict manifest verification passed before the successful test run. The manifest was regenerated only through `scripts/generate_manifest.py`.

The canonical suite was run before the final two test-only updates described below:

```text
python -m pytest tests/ -q
```

Environment: Windows 11, CPython 3.12 (64-bit). HEAD remained `501014b59ce2d325846eb751ea2d407a42f5a49f` with the uncommitted worktree described below. Pytest collected 5,450 tests. Result on that exact pre-final-test-edit worktree: **5,316 passed, 67 failed, 67 skipped, 2 warnings, 462 subtests passed**, exit code 1, in 2,311.90 seconds (38:31). Full output: `C:\Users\Admin\Projects\quantengine-baseline-logs\risk-floor-full-suite.txt`.

Failure classification:

- **43 Phase206/207 Windows capture tests** fail closed with `platform lacks no-follow directory operations`; several symlink attack cases cannot create links in this non-elevated Windows environment (`WinError 1314`). This remains the documented platform limitation. No fallback or skip was added.
- **Strategy identity/provenance failures** report changed current source digests against the Phase206 observation and registered research snapshots. The policy update changes risk eligibility and touches files included in strategy identity inputs. Historical pins and observations were not edited. A valid new registered identity requires explicit versioning and research recertification; this milestone does not claim that recertification.
- **Policy-dependent behavioral fixtures** include tests that expected runtime acceptance below 6R, as well as a replay fixture that produced no setups meeting the new 6R floor. Direct boundary assertions were updated and above-floor fixtures were selected for runtime replay and paper cost tests. The crash-drill restart divergence was retained by checking a specific split point instead of a union that masked the divergence.
- Remaining unrelated/derived failures are listed by exact test name in the preserved full log. They include historical output expectations whose replay outputs differ under the stricter gate; those records are not rewritten here.

The latest focused policy regression command was:

```text
python -m pytest tests/test_level4_rr_exit_policy.py tests/test_versioned_economics_phase6.py -q
```

Result: **24 passed**, exit code 0, 2.27 seconds. The snapshot guard correctly reported the intentional pre-existing worktree modifications at the start of that run; no test-created file changes were reported. The full canonical suite has not been rerun after these final test-only edits.

Combined current-tree focused command:

```text
python -m pytest tests/test_trading_policy.py tests/test_api_server_9pf.py tests/test_policy_authority_guard_phase100.py tests/test_policy_symbol_threading_phase132.py tests/test_phase158_snapshot_neutrality.py tests/test_hardening_stage123.py tests/test_stage123_operational.py tests/test_breakout_policy_erosion_phase99.py tests/test_stage4_paper_certification.py::TestPaperRR tests/test_stage4_paper_certification.py::TestConfigGovernance tests/test_level4_rr_exit_policy.py tests/test_versioned_economics_phase6.py -q
```

Result on the current worktree: **188 passed, 13 subtests passed**, exit code 0, 13.86 seconds. Snapshot guard: 2,693 covered files, no start problems, pristine at session start, and restored the historic runtime override file after 20 test mutations.

Follow-up integration fixtures now use evidence that clears the floor after configured costs. The focused integration command covering runtime-policy admission/rejection, production replay logging, paper cost accounting, and cross-process Gate-A determinism completed with **7 passed**, exit code 0, in 89.75 seconds. The snapshot guard covered 2,693 files and reported no test-created files.

The crash-drill fixture now runs 1,800 candles at seed 6 and checks the `k=400` prefix-plus-resume stream directly against the uninterrupted setup IDs. This avoids combining results from later restart points, which had masked the observed divergence. The complete 10-point crash-drill passed: **1 passed**, exit code 0, 149.35 seconds. Snapshot guard covered 2,693 files, reported no test-created files, and flagged only the intentional test-file modification present before that run.

### Current canonical full-suite result

After the additional market-data validation and dispatcher changes, the canonical suite was rerun on the current application and test files:

```text
python -m pytest tests/ -q
```

Result: **5,335 passed, 59 failed, 67 skipped, 2 warnings, 462 subtests passed**, exit code 1, 2,673.27 seconds (44:33). Pytest collected 5,461 tests. Snapshot guard covered 2,695 files, reported no start problems, and confirmed a pristine start. Full output: `C:\Users\Admin\Projects\quantengine-baseline-logs\market-data-full-suite.txt`.

Current failure categories: **43 Phase206/207 Windows capture tests** remain fail-closed because Windows lacks the required POSIX no-follow directory operations (and unprivileged symlink creation is denied); **15 strategy identity and historical release-record assertions** continue to detect unregistered source identity drift and remain intentionally unchanged; **1 multiprocess ledger timing test** missed its 3-second witness window under host load. The exact failing lock test passed in isolation (**1 passed**, exit 0, 5.03 seconds) after the suite completed, supporting a host-load scheduling flake rather than a reproducible lock defect. No test was skipped or weakened to reduce the full-suite counts.

## Remaining risks

- The canonical suite is not green. Strategy identity recertification and Windows capture support remain blocked; the single lock-contention timeout needs an isolated rerun to determine whether it is a host-load flake. Do not treat this milestone as research or release approval.
- `TestCrashDrills.test_drill_matrix` now retains a specific deterministic warmup-divergence assertion. Durable recovery of indicator state remains unimplemented; the test demonstrates the limitation rather than proving recovery completeness.
- Historical Delta credential remediation remains open P0 pending independent account-owner confirmation. No credential use or rotation was performed.
- Windows capture persistence remains fail-closed; the proposed platform contract remains unadopted.
- The new API guard verifies settings and active runtime `dry_run` flags, not remote gateway deployment identity or external network exposure.
- This raises the minimum policy floor but does not itself establish profitable edge or production readiness.

## Files changed in this milestone

- `core/risk/trading_policy.py` — 6.0 default/floor, upward in-memory migration for legacy lower values.
- `core/monitoring/api_server.py` — PAPER-capability guard on risk-policy mutation routes and updated contract comment.
- `config/risk_settings.py`, `core/execution/economics.py` — aligned compatibility minima at 6.0.
- `tests/test_trading_policy.py`, `tests/test_api_server_9pf.py`, `tests/test_policy_authority_guard_phase100.py`, `tests/test_policy_symbol_threading_phase132.py`, `tests/test_phase158_snapshot_neutrality.py`, `tests/test_hardening_stage123.py`, `tests/test_stage123_operational.py`, `tests/test_breakout_policy_erosion_phase99.py`, `tests/test_stage4_paper_certification.py`, `tests/test_stage4_soak.py`, `tests/test_level4_rr_exit_policy.py`, `tests/test_versioned_economics_phase6.py`, `tests/test_verified_transport_replay_phase24.py`, `tests/test_paper_runtime_boundary_certification.py`, `tests/test_realtime_chain_11c.py` — enforce the updated floor, migration, route guard, above-floor fixtures, and revised boundary contracts.
- `docs/production/RISK_POLICY_FLOOR_MILESTONE.md` — this evidence record.
- `BUILD_MANIFEST.sha256` — canonical regeneration.

No commit or push was made. HEAD remains `501014b59ce2d325846eb751ea2d407a42f5a49f`.

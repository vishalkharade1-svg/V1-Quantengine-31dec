# OOS Validation and Strategy Identity Follow-up

**Date:** 2026-11-21  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Starting and ending HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Working tree preserved

Before this investigation, `git status --short --branch` showed branch `codex/production-hardening-next` at the expected HEAD and a dirty tree. No reset, clean, checkout, commit, or push was used. The starting tracked diff was **60 files, 1,393 insertions, 470 deletions**. The current uncommitted work was preserved.

Starting modified tracked paths:

```text
BUILD_MANIFEST.sha256
config/risk_settings.py
config/trading_profile.py
core/backtesting/accounting.py
core/exchanges/market_data_validation.py
core/exchanges/paper_data_quality_gate.py
core/execution/economics.py
core/execution/order_registry.py
core/live/broker_engine.py
core/live/reconciler.py
core/monitoring/api_server.py
core/options/position.py
core/research/acquisition/accumulator.py
core/research/acquisition/feasibility.py
core/research/acquisition/provenance.py
core/research/acquisition/quality.py
core/research/oos_validation/execution.py
core/research/oos_validation/periods.py
core/research/oos_validation/report.py
core/research/readiness/oos_execution_readiness.py
core/research/strategy_identity.py
core/risk/trading_policy.py
core/runtime/gated_paper_entrypoints.py
core/setup/decision_engine.py
data/delta/candle_session_gate.py
data/delta/market_events.py
data/delta/verified_strategy_dispatch.py
scripts/audit_phase64_strategy_recertification.py
scripts/build_phase17_artifact.py
scripts/build_phase18_artifact.py
scripts/build_phase19_artifact.py
scripts/build_phase30_oos_evidence.py
scripts/recertify_strategy_digest.py
tests/test_api_server_9pf.py
tests/test_breakout_policy_erosion_phase99.py
tests/test_candle_session_gate_phase1.py
tests/test_delta_market_events_phase1.py
tests/test_execution_ack_12.py
tests/test_hardening_stage123.py
tests/test_level4_rr_exit_policy.py
tests/test_oos_feasibility_17.py
tests/test_oos_validation_18.py
tests/test_option_position_exposure_phase462.py
tests/test_paper_runtime_boundary_certification.py
tests/test_phase158_snapshot_neutrality.py
tests/test_phase203_market_data_validation.py
tests/test_phase204_paper_data_quality_gate.py
tests/test_phase206_all_paper_entrypoint_gates.py
tests/test_phase32_acquisition_accumulator.py
tests/test_policy_authority_guard_phase100.py
tests/test_policy_symbol_threading_phase132.py
tests/test_realtime_chain_11c.py
tests/test_stage123_operational.py
tests/test_stage4_paper_certification.py
tests/test_stage4_soak.py
tests/test_trading_policy.py
tests/test_verified_corrections_phase4.py
tests/test_verified_strategy_dispatch_phase5.py
tests/test_verified_transport_replay_phase24.py
tests/test_versioned_economics_phase6.py
```

Starting untracked paths:

```text
docs/production/BASELINE_ISOLATION_AND_WINDOWS_SECURITY_REVIEW.md
docs/production/EXPORTED_TREE_OMITTED_GENERATED_FILES.txt
docs/production/EXPORTED_TREE_RECONCILIATION.md
docs/production/MARKET_DATA_TOLERANCE_VALIDATION_MILESTONE.md
docs/production/OOS_EXECUTOR_INPUT_VALIDATION_MILESTONE.md
docs/production/OOS_NET_ECONOMICS_CLASSIFICATION_MILESTONE.md
docs/production/OOS_REPORT_COUNT_VALIDATION_MILESTONE.md
docs/production/OOS_TEMPORAL_BOUNDARY_VALIDATION_MILESTONE.md
docs/production/OPTION_POSITION_EXPOSURE_VALIDATION_MILESTONE.md
docs/production/ORDER_LIFECYCLE_MILESTONE_2.md
docs/production/PROVENANCE_RESTORATION_BASELINE.md
docs/production/REPOSITORY_FORENSIC_BASELINE.md
docs/production/RESEARCH_ACCUMULATOR_ROW_VALIDATION_MILESTONE.md
docs/production/RESEARCH_DATA_QUALITY_INTEGRITY_MILESTONE.md
docs/production/RESEARCH_FEASIBILITY_INPUT_VALIDATION_MILESTONE.md
docs/production/RESEARCH_IDENTITY_LINE_ENDING_MILESTONE.md
docs/production/RESEARCH_PROVENANCE_VALIDATION_MILESTONE.md
docs/production/RISK_POLICY_FLOOR_MILESTONE.md
docs/production/SECURITY_AND_RELEASE_READINESS_AUDIT.md
docs/production/STRATEGY_IDENTITY_RECERTIFICATION_REVIEW.md
docs/production/WINDOWS_CAPTURE_DIRECTORY_SECURITY_DESIGN.md
docs/production/WINDOWS_PLATFORM_CONTRACT_DECISION.md
tests/test_oos_execution_input_validation_phase1.py
tests/test_oos_temporal_validation_phase1.py
tests/test_research_feasibility_validation_phase1.py
tests/test_research_provenance_validation_phase1.py
tests/test_research_quality_integrity_phase1.py
tests/test_strategy_identity_cross_platform_phase9.py
```

This investigation changed only `core/research/oos_validation/report.py` and `tests/test_oos_validation_18.py` before adding this report. The manifest was then regenerated because this new report is included by the canonical manifest procedure. No other pre-existing file was edited during this investigation.

## OOS count validation review

`classify_period()` accepts a `collections.abc.Mapping`; `aggregate_results()` accepts a list or tuple of mappings. Counts must be native non-boolean Python integers at least zero. This explicitly rejects `bool` despite its subclass relationship to `int`, along with negative integers, floats/fractions, numeric strings, `None`, and other non-integer types. The final decision function applies the same count contract to aggregate counts and caller-supplied minimum thresholds.

Absent count keys retain the previous zero default. An absent period status retains the prior `INCONCLUSIVE` default. Explicit `None` count values are rejected rather than treated as missing. `aggregate_results()` accepts only list/tuple containers; a generator had not been safely supported by the previous multi-pass implementation, which would consume it during its first aggregation pass.

Period statuses are constrained to the existing vocabulary: `PROMISING`, `VALIDATED`, `REJECTED`, `INCONCLUSIVE`, and `UNAVAILABLE`. No gate values or outcomes were changed: the settled period requirement remains 10 completed trades; final defaults remain 60 trades and 5 surviving periods, with the existing six-period robustness condition. Classification still uses net economics, and missing settled net P&L remains inconclusive.

Review found that `wins` and `losses` were validated only after the unsettled and missing-net early returns, unlike aggregation. This could allow malformed win/loss counts through classification in those paths. They are now validated alongside orders and fills before any early return. Regression coverage was added for malformed `wins` and `losses` below the settling gate and in settled input.

## Strategy identity root cause

The Phase 206 evidence report records `identity_source_commit` as `5a539083bdcc0560bbe52ffea1793331889da2c5` and current-unregistered digests as:

| Identity | Recorded observation | Source commit | Expected branch HEAD | Current worktree |
|---|---|---|---|---|
| Strategy core | `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e` | Same | Same | `2fab896a09532bdacc36c3c2fc568f441494af2ad4254de36612fec4a888a678` |
| Runtime infrastructure | `656c376a6ea6948aade92c58a1875c1192eaf4206536263d3821f339a9d674d9` | Same | Same | `9bea86c9da66e09a6c84249e81aae08932e0410b0737428535e07e27f3f996cc` |
| Legacy nine-file | `ab888553092d997a46815a4455f5ddc334b8a2fe6f164a885643af003e6e270d` | Same | Same | `63c712f9d4d6a3966a58fb71ed8db3c0e66b6e2d3b75303a1dad65938ba566b3` |

The controlled comparison computed each digest directly from canonicalized file bytes at the observation commit, at `HEAD`, and in the current worktree. Both the source commit and `HEAD` exactly reproduce all observed hashes. This rules out drift in the historical observation fixture and demonstrates deterministic generation for those snapshots. The hash code uses a fixed ordered file list and normalizes CRLF to LF; no JSON/config serialization or filesystem enumeration ordering is involved.

The current strategy-core digest differs because the worktree edits two included files:

- `config/risk_settings.py`: `TRADING_MIN_RISK_REWARD` changes from `1.0` to `6.0` at two assignments. This is a substantive risk-reward threshold change included in the strategy-core identity.
- `core/setup/decision_engine.py`: a comment changes from a `1:1..1:20` description to `6:1..1:20`, and a final newline was added. The displayed diff contains no executable logic change in this file, but its bytes still affect the digest.

The runtime-infrastructure digest changes because the included `core/backtesting/accounting.py` contains a changed explanatory comment and a final newline difference; the displayed diff contains no executable logic change there. The nine-file digest incorporates these core and runtime differences.

This is a legitimate current source identity change caused by uncommitted worktree content, not unstable ordering, an identity serialization regression, or obsolete historical evidence. The Phase 14 pin `c52e648c...` remains a separate frozen historical digest. The two failing tests reach the Phase 206 assertion that the current bytes must match the recorded unregistered observation; they do not report that the Phase 14 constant itself changed.

Both identity tests fail at the initial observation assertion before the second test runs any replay. A controlled direct 300-bar replay was therefore performed: strategy-core, runtime-infrastructure, and legacy nine-file hashes were identical before and after, with zero fills. That supports the conclusion that replay did not mutate the files; it does not establish that arbitrary runtime monkeypatching is covered by this source-file digest.

No historical pin, observation, execution threshold, or research artifact was changed by this investigation. Because the differing strategy threshold exists in the current worktree before this task, its authorization and eventual strategy recertification remain separate review items. Do not register the new digest automatically.

## Verification and integrity

Commands and exact outcomes:

```text
python scripts/generate_manifest.py --verify --strict
Before this report and the final canonical refresh: MANIFEST_PASS (0 problems), 2711 entries.
After adding this report, the canonical writer produced 2712 entries; final strict verification passed (0 problems).

git diff --check
exit 0.

python -m pytest tests/test_oos_validation_18.py::TestSampleAndRR -q
8 passed, 15 subtests passed; exit 0.

python -m pytest tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate -q
1 failed; exit 1. Actual core digest 2fab896a... differs from recorded observation f79aa68f....

python -m pytest tests/test_oos_validation_18.py::TestStrategyIdentity::test_no_strategy_mutation_after_runs -q
1 failed; exit 1 at the same initial observation guard, before its in-test replay.

python -m pytest tests/test_oos_validation_18.py -q
33 passed, 2 failed, 15 subtests passed; exit 1. The two failures are the exact identity tests above.
```

The direct controlled replay printed unchanged before/after digests for strategy core, runtime infrastructure, and legacy nine-file. The full canonical repository suite was not run because this task requests focused evidence and the known repository-wide baseline includes unrelated Windows capture and identity blockers.

The manifest entry discrepancy is explained by repository state: the preceding recorded verification covered 2,710 entries, then the OOS count-validation milestone report was added and the canonical writer produced 2,711 entries. This follow-up report adds one more manifest-covered file, producing 2,712 entries. Strict verification passes at the final count. No manifest-only discrepancy remains.

## Current-task changes

- `core/research/oos_validation/report.py` — validate wins/losses before all classification early returns.
- `tests/test_oos_validation_18.py` — cover invalid wins/losses on unsettled and settled paths.
- `docs/production/OOS_AND_STRATEGY_IDENTITY_FOLLOWUP.md` — this investigation and evidence.
- `BUILD_MANIFEST.sha256` — regenerated with the canonical writer after adding this report.

## Remaining blockers and recommendation

- **P0 OPEN:** historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation confirmation. Never use the credential; LIVE remains NO-GO.
- **P1 OPEN:** current strategy identity is unregistered and differs from the recorded observation because the worktree changes the risk-reward floor. Do not update pins or use this source snapshot for research claims until an authorized strategy review and recertification reconcile it.
- **P1 OPEN:** Windows Phase 206/207 capture-directory behavior remains fail-closed.
- The two identity tests remain failing for the evidence-supported worktree identity drift described above. The broader module is 33/35 passing; no full suite was run.
- Recommended next action: separately review and authorize the `TRADING_MIN_RISK_REWARD` change and decide whether to revert it or conduct a formal strategy recertification. Keep historical pins unchanged until that review is complete. Separately decide whether comment-only identity changes should remain byte-significant under the existing hash contract; do not alter canonicalization without its own governance review.

No commit, push, PR, artifact build, live-trading change, or credential action was performed.

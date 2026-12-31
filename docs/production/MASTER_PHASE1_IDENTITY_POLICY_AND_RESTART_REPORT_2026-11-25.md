# Master Programme — Phase 1 Identity, Policy, and Restart Report

**Date:** 2026-11-25
**Assessment:** PARTIAL — active identity mismatch guards and restart ownership blocking implemented; canonical strategy metadata/version registry remains incomplete
**Safety:** PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED

## 1. Repository and preservation baseline

Work was performed in the authentic checkout `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`, not the current exported Downloads directory.

- Branch: `codex/production-hardening-next`
- HEAD before and after: `501014b59ce2d325846eb751ea2d407a42f5a49f`
- Initial Git status: 0 staged, 98 modified tracked paths, 97 untracked paths; 0 deleted or renamed paths.
- Phase 1 preservation snapshot: `C:\Users\Admin\Projects\quantengine-master-phase1-preservation-20261125-133700`
- Its inventory listed 195 changed paths. Every path existed at Phase 1 start and its SHA-256 matched the inventory (0 missing, 0 mismatched).
- Python: 3.12.10. Host: Windows 10 build 19045.
- No source checkout test was run.

An isolated validation copy was created at `C:\Users\Admin\Projects\quantengine-phase1-isolated-20261125-142000`. It is a separate sibling directory; neither root contains the other. The copy excluded `.git`, Python environments/caches, `.env*`, and credential/key/certificate-named files. Its manifest was generated inside the copy to permit the repository snapshot guard to validate the copied current source. No test writes reached the source checkout.

## 2. Existing architecture and identity flow

The current production strategy identity is `INSTITUTIONAL_PIPELINE_STRATEGY_ID` in `core/setup/strategy_key.py`. `PipelineRegistry` passes its configured `strategy_id` into each `SymbolPipeline`; `SymbolPipeline.reset()` initializes `PipelineContext.strategy_id`. The `strategy` display/configuration string is not used to derive the ID. The checked-in runtime has one named built-in ID; it does not contain a catalog of separately defined strategy records.

`TradeSetupBuilder` reads the context identity and writes it to `SetupCandidate`. `DecisionEngine` validates candidate policy; `RiskEngine` constructs `OrderIntent` with the resolved identity and policy capture ID. PAPER captures policy from the pipeline context and checks that it matches the registered intent. `TradeSimulator` copies order identity and policy capture ID into `Trade`; the lifecycle store persists the trade snapshot and policy capture linkage.

Before this phase, candidate identity took precedence over context identity without checking for contradiction. Thus a candidate tagged B in a context tagged A could request B’s policy in a no-capture path. The PAPER capture path usually caught the mismatch later, but earlier active decision/risk validation did not provide a uniform identity contract.

## 3. Phase 1 changes

The following files changed during this phase:

- `core/setup/strategy_key.py`: added stable ID format validation and a resolver that rejects missing, malformed, or conflicting active identities. It does not infer identity from symbol, timeframe, entry mode, or display name.
- `core/setup/decision_engine.py`: active policy admission now resolves and validates candidate/context identity before policy lookup. A conflict produces the existing policy-unavailable rejection. The frozen runtime branch remains separate.
- `core/risk/risk_engine.py`: active order creation now rejects missing, malformed, or contradictory candidate/context identity before policy resolution. The frozen branch retains its existing legacy identity handling.
- `core/paper_trading/paper_lifecycle_store.py`: persisted policy/trade identity must match and must use the stable ID format before recovery is accepted.
- `core/runtime/paper_lifecycle_coordinator.py`: after restoring a persisted open Trade, a malformed or changed current pipeline identity sets a sticky halt. The persisted Trade keeps its stored owner; no transfer is attempted. Every subsequent `before_pipeline` also checks open Trade ownership.
- `core/live/broker_engine.py`: dry-run PAPER candle processing checks open Trade ownership before resetting/running the pipeline. This applies with and without the SQLite coordinator; it does not alter non-dry-run live routing.
- `core/paper_trading/paper_trading_engine.py`: standalone PAPER processing performs the same open Trade versus pipeline identity check before policy capture or pipeline execution and halts on mismatch.
- `tests/test_strategy_rr_policy_m10.py`: added resolver edge cases and DecisionEngine/RiskEngine contradictory-ID regressions.
- `tests/test_paper_runtime_h3_lifecycle.py`: added a SQLite restart scenario changing pipeline identity A→B; it asserts the Trade remains owned by A and processing blocks.

No runtime policy JSON, historical pin, frozen artifact, production cost setting, minimum R:R, live safety gate, broker route, shared portfolio code, or credential was changed.

## 4. Restart identity contract

The new focused restart regression establishes that, for the canonical `PaperRuntime` plus `PaperRuntimeLifecycle` SQLite path, a completed open Trade restored under a different pipeline strategy ID remains attributed to its persisted ID and the next candle is blocked by a sticky lifecycle halt.

Static checks also establish guards in the standalone `PaperTradingEngine` and dry-run `BrokerEngine` before the pipeline can manage an existing open Trade. These paths were not all dynamically exercised in this phase.

This is not an operator transfer/reconciliation procedure. No automatic reassignment exists in these new checks; an explicit audited correction/transfer mechanism remains unimplemented. The existing JSON-only PAPER state path already refuses to restore a Trade without linked policy provenance. Restart, OS-crash, and power-loss durability beyond the focused SQLite process-level behavior remain unproven.

The lifecycle store now rejects malformed persisted strategy IDs as well as mismatch between Trade and captured policy. Direct corruption-specific test coverage was not added in this phase.

## 5. Strategy policy registry status

The existing `TradingPolicyManager` supports a schema-v2 global default, per-stable-ID overrides/registration, immutable policy dataclasses, captured policy values, atomic replacement of the JSON file, and timestamped change audit entries. The existing legacy JSON with global/instrument `min_rr`/`max_rr` does not specify a selected strategy target; the active policy manager preserves those bytes and refuses to resolve an existing strategy until a target is explicitly selected. This phase did not save a target or unblock that strategy.

The present manager does **not** satisfy the complete Phase 1 strategy metadata contract:

- No authoritative registry record for strategy name, strategy version, symbol/timeframe association, or lifecycle status.
- `capture_id` is opaque linkage, not a semantic `policy_version`.
- Audit storage is a mutable JSON list truncated to the newest 10,000 events, not immutable append-only history.
- Pipeline IDs currently default to the built-in strategy ID; there is no general strategy catalog that proves each newly authored strategy has a unique registered definition.

These are material Phase 1 gaps. The exact ownership of strategy metadata, version increment rules, allowed symbol/timeframe reassociation, status transitions, and immutable audit retention need an explicit schema/API design before adding another source of authority. No values or migration precedence were invented here.

## 6. Legacy helper review

`core/execution/economics.py::recheck_rr` remains a module-level helper with tests preserving its legacy reason strings. Repository search found no production caller in `core/`; references outside the definition are tests and documentation/comments. The module describes it as not wired. It was not changed. Whether external integrations depend on the helper is UNKNOWN, so it is treated as a compatibility surface rather than declared private.

## 7. Test evidence

All test commands below ran in the disposable isolated copy, not the source checkout. The snapshot guard was not bypassed.

1. Focused Phase 1 regressions:

   `python -m pytest tests/test_strategy_rr_policy_m10.py::test_strategy_identity_resolution_rejects_missing_malformed_and_conflicting_ids tests/test_strategy_rr_policy_m10.py::test_decision_engine_rejects_candidate_identity_conflicting_with_context tests/test_strategy_rr_policy_m10.py::test_risk_engine_rejects_candidate_identity_conflicting_with_context tests/test_paper_runtime_h3_lifecycle.py::TestPaperRuntimeH3Lifecycle::test_restart_with_changed_pipeline_identity_preserves_owner_and_blocks tests/test_paper_runtime_h3_lifecycle.py::TestPaperRuntimeH3Lifecycle::test_fill_is_captured_and_restored_from_sqlite -q`

   Result: 5 passed in 7.74s; snapshot guard: pristine at session start, 5 tests, 0 restores, 0 added files; exit code 0.

2. Broader related group:

   `python -m pytest tests/test_strategy_rr_policy_m10.py tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py -q`

   Result: 61 passed, 20 failed, 6 subtests passed in 25.37s; exit code 1. The 20 failures are in the pre-existing `test_paper_policy_lifecycle_store.py` test module and concern old fixture contracts: symbol strings used as strategy IDs, missing Trade identity/capture provenance, obsolete `min_rr`/`max_rr` policy constructor fields, or legacy manager setup inconsistent with the current selected-target schema. These were not altered because converting this broad legacy fixture suite requires a separate test-contract migration that preserves each lifecycle assertion.

3. Exact lifecycle-store failure nodes were recovered from a fresh isolated run:

   `python -m pytest tests/test_paper_policy_lifecycle_store.py -q --tb=no`

   Result: 16 passed, 20 failed in 15.07s; exit code 1. Failed nodes:

   - `test_completed_fill_recovers_only_with_consistent_linked_records`
   - `test_policy_capture_is_immutable_across_manager_update`
   - `test_policy_update_persistence_failure_keeps_old_effective_value`
   - `test_paper_engine_recovers_open_trade_from_authoritative_store`
   - `test_normal_paper_refusal_is_persisted_as_terminal`
   - `test_policy_update_during_candle_does_not_change_fill_decision`
   - `test_all_normal_refusals_terminalize_registered_intent[expired-memory]`
   - `test_all_normal_refusals_terminalize_registered_intent[expired-sqlite]`
   - `test_all_normal_refusals_terminalize_registered_intent[kill_switch-memory]`
   - `test_all_normal_refusals_terminalize_registered_intent[kill_switch-sqlite]`
   - `test_all_normal_refusals_terminalize_registered_intent[geometry-memory]`
   - `test_all_normal_refusals_terminalize_registered_intent[geometry-sqlite]`
   - `test_all_normal_refusals_terminalize_registered_intent[risk_reward-memory]`
   - `test_all_normal_refusals_terminalize_registered_intent[risk_reward-sqlite]`
   - `test_all_normal_refusals_terminalize_registered_intent[simulator-memory]`
   - `test_all_normal_refusals_terminalize_registered_intent[simulator-sqlite]`
   - `test_failed_registry_rejection_transition_halts_as_unresolved[memory]`
   - `test_failed_registry_rejection_transition_halts_as_unresolved[sqlite]`
   - `test_h2_valid_filled_open_lifecycle_recovers`
   - `test_h2_valid_filled_closed_lifecycle_recovers`

   Snapshot guard: pristine at session start, 36 tests, 0 restores, 0 added files.

One initial isolated run had 4 passes and 1 test-cleanup failure because the test kept a SQLite handle open while a Windows temporary directory was being deleted. The regression test now explicitly retires the restarted runtime. A fresh isolated run then passed all five focused tests. No product behavior failure was observed in that initial run.

No full suite, historical identity test, Phase 33 builder, OOS evaluation, runtime application, PAPER engine outside isolated tests, or live route was run.

## 8. Historical, security, and authorization boundaries

This phase did not recalculate the composite historical strategy digest or run frozen OOS behavior. Historical digest divergence remains unresolved. Phase 33 artifact was not opened or regenerated as part of this implementation. Historical Delta credential exposure remains unresolved pending independent provider-side evidence; no credential was accessed. Runtime-policy identity remains NOT APPROVED. PR5 remains UNDECIDED and shared-portfolio implementation remains NOT AUTHORIZED. OS-crash/power-loss durability is NOT ESTABLISHED.

## 9. Validation and final repository state

`git diff --check` returned exit code 0 for the tracked diff. A separate whitespace/encoding check for newly modified untracked source/test files found no trailing whitespace or missing final newline. The test manifest was refreshed only in the disposable copy using `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256`; that copy reported 2,779 entries and the test-session guard verified the copy. The source repository manifest was not changed by this phase.

Phase 1 added no staged, modified-tracked, deleted, or renamed paths. It modified these nine source/test paths that were already untracked at the start:

- `core/setup/strategy_key.py`
- `core/setup/decision_engine.py`
- `core/risk/risk_engine.py`
- `core/paper_trading/paper_lifecycle_store.py`
- `core/runtime/paper_lifecycle_coordinator.py`
- `core/paper_trading/paper_trading_engine.py`
- `core/live/broker_engine.py`
- `tests/test_strategy_rr_policy_m10.py`
- `tests/test_paper_runtime_h3_lifecycle.py`

This report is one new untracked file under the already-untracked `docs/production/` directory. The file-level inventory therefore ends with one additional untracked file; the top-level short-status directory count is unchanged. Starting status was 0 staged, 98 modified tracked paths, 97 untracked files, 0 deleted/renamed. Final status is 0 staged, 98 modified tracked paths, 98 untracked files, 0 deleted/renamed.

No commit or push occurred.

## 10. Phase verdict and next action

**PHASE 1: PARTIAL.** Active identity mismatch rejection and canonical SQLite restart ownership blocking have focused isolated test evidence. The policy registry still lacks required strategy metadata, semantic versioning, and immutable complete audit history. The legacy lifecycle-store test module also has 20 failures against obsolete identity/policy fixture contracts; its intended regression assertions were not fully validated against corrected fixtures.

Do not begin Phase 2 portfolio implementation yet. The next bounded action is to design and owner-review the strategy-definition/policy-version registry contract and separately migrate the lifecycle-store test fixtures to the current stable strategy ID and selected-policy capture schema, retaining every original lifecycle assertion. Then validate those changes in a fresh disposable checkout. Preserve the existing unresolved OOS, historical digest, and crash-durability status.

## 11. Phase 1 continuation — lifecycle fixture migration

**Date:** 2026-11-25. This additive section supersedes the earlier recommendation to migrate the lifecycle-store fixtures: that bounded test migration is now complete.

The test-only changes in `tests/test_paper_policy_lifecycle_store.py` use the built-in stable strategy ID, include it in valid Trade snapshots and policy capture records, and construct persisted policy values from `TradingPolicy`. PAPER engine tests use a temporary `TradingPolicyManager`, explicitly select the target for the strategy, and use matching target geometry. The persistence failure and manager-update tests now exercise the per-strategy API. Existing rejection, recovery, corruption, and unresolved-transition assertions were retained.

The fresh isolated run of `tests/test_paper_policy_lifecycle_store.py` returned **36 passed** in 31.71s (exit 0). The combined command:

`python -m pytest tests/test_strategy_rr_policy_m10.py tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py -q`

returned **81 passed, 6 subtests passed** in 77.59s (exit 0). The guard reported a pristine session start, no restored files, and no test-added files. Both runs occurred in `C:\Users\Admin\Projects\quantengine-phase1-isolated-fixtures-20261125-150500`; the disposable copy’s manifest had 2,767 entries and was verified at test-session start.

The added identity/policy registry requirements remain unresolved in production code: strategy name/version, symbol/timeframe association, explicit lifecycle status, semantic policy version, and immutable unbounded audit history still have no complete implementation. This is a registry contract gap, not a failing test-fixture issue. Do not treat the Phase 1 registry acceptance criteria as complete or begin portfolio implementation on the strength of these tests.

After removing trailing whitespace from the updated process-crash fixture, the lifecycle-store module was rerun in the same isolated checkout after refreshing only that copy’s manifest: **36 passed** in 27.60s, exit code 0; the snapshot guard again reported a pristine start, no restores, and no test-added files.

At the continuation baseline, the preservation copy is `C:\Users\Admin\Projects\quantengine-phase1-continuation-preservation-20261125-145500`. Hash comparison found the intentional test-fixture update in `tests/test_paper_policy_lifecycle_store.py` and this report’s continuation addendum; the other nine checked pre-existing Phase 1 paths matched. Final source status is **0 staged, 98 modified tracked paths, 98 untracked files, 0 deleted or renamed**. No source repository manifest update was made. `git diff --check` passed, and a separate whitespace/final-newline check passed for the changed test file and this report.

**Updated Phase 1 verdict: PARTIAL.** Identity conflict rejection, the canonical A→B restart block, and current-schema PAPER lifecycle fixtures have focused isolated passing evidence. The metadata/version registry gap remains the Phase 1 blocker. The next safe step is a bounded design/API decision for strategy-definition metadata, version semantics, lifecycle statuses, and immutable audit persistence; implementation should follow only once those storage and compatibility boundaries are explicit.

## 12. Registry contract proposal continuation

The source-backed design proposal is [MASTER_PHASE1_STRATEGY_POLICY_REGISTRY_CONTRACT_PROPOSAL_2026-11-25.md](MASTER_PHASE1_STRATEGY_POLICY_REGISTRY_CONTRACT_PROPOSAL_2026-11-25.md). It separates the fields already supported by `TradingPolicyManager` from required but absent strategy metadata, defines a candidate registration/capture/version/audit contract, maps the affected call paths, and lists the decisions that remain open. It is design documentation only; no runtime source, saved policy JSON, or test code changed in this continuation.

Before the proposal was written, the worktree was snapshotted to `C:\Users\Admin\Projects\quantengine-phase1-registry-preservation-20261125-153000`. That snapshot copied all 196 file paths reported by `git status --short --untracked-files=all`, recorded path hashes and status, and saved the tracked worktree diff. Branch and HEAD matched the required values. The only file added in this continuation is the registry contract proposal, under the already-untracked `docs/production/` directory; final file-level Git counts are 0 staged, 98 modified tracked, 99 untracked, 0 deleted/renamed.

No tests were run because this continuation only prepared a registry design proposal. The registry gap remains unresolved pending explicit decisions about status semantics, strategy-version ownership, association mutability, risk-config scope, audit authority, and migration of the existing built-in strategy. **Phase 1 remains PARTIAL; Phase 2 is not started.**

## 13. Registry implementation follow-up — 2026-11-25

This addendum records a bounded implementation and isolated verification pass after the design proposal. The original audit findings and proposal remain historical evidence; this section supersedes only the registry implementation status.

### Implemented in the current worktree

- `TradingPolicyManager` now supports explicit strategy definitions containing stable ID, name, strategy version, normalized symbol/timeframe scope, descriptive status, timestamps, metadata version, and policy version.
- Registration does not infer metadata or an R:R target. A genuinely new definition inherits the 0.5:20 default. The known built-in strategy cannot be registered from unresolved legacy min/max bounds without an explicit denominator or complete policy.
- `get()` and `capture()` fail closed for an identity without a definition. Captures carry strategy, metadata, and policy versions; capture checks the declared symbol/timeframe scope.
- Policy and metadata changes increment their respective versions. Registration and updates write hash-chained audit rows and persist policy, definition, and audit record together through the existing single-file temporary-write/replace pattern. In-memory state is rolled back if persistence raises.
- Policy schema 3 carries definitions and registry audit history. Loading validates definition-to-registration consistency, audit sequence/hash linkage, required audit fields, and version bounds. The hash chain is in the same file; it is tamper-evident for edits that do not also recompute the chain, not an external or privileged-writer-proof authority.
- OrderIntent and Trade carry semantic versions. Active RiskEngine order creation obtains versions from the captured policy/registered definition; PAPER coordination and SQLite recovery require exact version agreement. Frozen-era RiskEngine evaluation does not require an active registry definition.

The status field remains descriptive and has no execution grant/deny effect. No definition-registration endpoint or frontend metadata-registration workflow was added. The existing `/risk-policy` mutation endpoint can change a policy only after a definition exists; therefore the existing built-in strategy remains blocked until a separate authenticated registration workflow and explicit operator target selection are provided. No target was selected or saved in the project runtime configuration.

### Isolated verification

The worktree was copied to `C:\Users\Admin\Projects\quantengine-phase1-registry-validation-20261125-201314`, excluding `.git`, caches, and credential-bearing paths. The isolated copy had no Git metadata, retained `tests/conftest.py`, and received a regenerated test-only manifest. All pytest commands below ran only in that copy. Each session guard reported a pristine start, zero restores, and zero files added by tests.

| Command | Result | Exit | Duration |
|---|---:|---:|---:|
| `python -m pytest tests/test_trading_policy.py tests/test_strategy_rr_policy_m10.py -q` | 62 passed | 0 | 5.76 s |
| `python -m pytest tests/test_paper_policy_lifecycle_store.py -q` | 36 passed | 0 | 23.59 s |
| `python -m pytest tests/test_paper_runtime_h3_lifecycle.py tests/test_backtester_breakout.py tests/test_api_server_9pf.py::TestRiskPolicyApi -q` | 25 passed, 6 subtests passed | 0 | 12.26 s |

No full suite was run. No broker/live route, frozen OOS evaluation, or artifact-writing test was run. A first exploratory run exposed four test-setup problems; those were corrected only in isolated test fixtures, and the final separated groups above passed. The source worktree was never used for pytest.

### Remaining blockers and status

- There is no authenticated API/UI workflow to register the required definition metadata. Existing strategy target selection remains blocked, as required; no strategy was activated.
- Owner decisions remain open on status vocabulary/semantics, who owns strategy-version values, whether symbol/timeframe scope can be reassigned, whether the same-file audit chain is sufficient, and how to perform the built-in strategy’s legacy migration.
- The schema-3 single-file replacement does not establish process-crash, OS-crash, or power-loss durability. No durability claim is made.
- Historical strategy pins and frozen artifacts were not changed by this follow-up. The known historical composite digest discrepancy remains unresolved.

**Updated Phase 1 registry verdict: PARTIAL.** Registry metadata/version and application audit behavior are implemented and focused isolated tests pass. Operator registration UX, unresolved owner contracts, runtime activation, and durable recovery remain open. Phase 2 and shared-portfolio work remain unstarted and unauthorized.

### Preservation and closeout evidence

The pre-edit snapshot for this implementation follow-up is `C:\Users\Admin\Projects\quantengine-phase1-registry-implementation-preservation-20261125-160000`. Its inventory contains 197 status paths with branch/HEAD recorded. Final comparison found no missing paths and no unexplained hash differences. The only expected post-snapshot differences were the registry/PAPER lifecycle source and test updates, the two additive report/proposal updates, and `BUILD_MANIFEST.sha256` regenerated through the canonical generator.

The checkout remained on `codex/production-hardening-next` at `501014b59ce2d325846eb751ea2d407a42f5a49f`. Final Git status is **0 staged, 98 modified tracked paths, 99 untracked files, 0 deleted, 0 renamed**; the total remains 197 status paths. The saved `data/runtime/risk_policy_overrides.json` has SHA-256 `A2B9F5C69F8E3ED4C915D2F52FCEF6B4F2A992E75E663C49297A7AC0F35AAB44` and has no Git diff. The registry follow-up did not save a target or activate a strategy.

`python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` completed with 2,782 entries; `python scripts/generate_manifest.py --verify --strict` returned `MANIFEST_PASS (0 problems)`. `git diff --check` exited 0. Local Markdown link validation for the two updated documents found 0 missing links. The historical pin text remains `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6`; the known recomputed digest discrepancy is not resolved by this work. The frozen Phase 33 artifact remains at SHA-256 `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`.

No commit or push occurred. No test ran in the source checkout. No full suite, frozen OOS evaluation, or durability test was run.

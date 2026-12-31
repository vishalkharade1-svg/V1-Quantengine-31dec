# QuantEngine Milestone 1 Failure Triage and Replay Decision

**Date:** 2026-11-23 (Asia/Calcutta)  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch / starting HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO; NO EDGE ESTABLISHED  
**External preservation snapshot:** `C:\Users\Admin\Projects\quantengine-milestone1-preservation-20261123-142130`

## Executive findings

The original 68 failure node IDs were read directly from the Milestone 0 test log and are enumerated below. The failures group into five root-cause classes. Forty-three Phase 206/207 cases stop at the deliberately fail-closed POSIX no-follow capability guard on this Windows environment; several symlink test fixtures also cannot create links without a Windows privilege. Fifteen identity assertions compare the current source against older recorded identities. Seven Git-backed tests fail only while inheriting the malformed Codex-provided Git config environment; all seven pass when those process-only overrides are removed. Two realtime-gate tests had incomplete `__new__` fixtures and pass after setting the omitted optional constructor default. One Phase 33 builder test demonstrates real drift between its frozen JSON artifact and current quality-audit output; the artifact remains untouched.

No production application source was changed. The only code-adjacent edit is two test-fixture initializations; assertions and security requirements remain unchanged. No Windows filesystem fallback was added.

## Repository and environment evidence

At Milestone 1 start, branch and HEAD matched the mandated values. Initial status was 0 staged, 74 modified tracked paths and 69 untracked files (143 porcelain entries). Previous snapshot comparison found all 69 untracked files present and hash-identical, including the eight files added in the previous milestone and the original 61 inventory; there were no changes since that snapshot. New full snapshot copied the 69 untracked files and stored the tracked diff, status, hashes, environment, and original test logs outside the repository.

Environment: Windows 10.0.19045 x64, CPython 3.12.10 x64, pytest 9.0.3, PowerShell. The process inherited `GIT_CONFIG_COUNT` plus Git config override variables including empty values; Git rejects this environment in child `git init` commands with `error: missing config value GIT_CONFIG_VALUE_0`. The variables were removed only inside the test subprocess invocation and restored immediately afterward; no persistent Git configuration was changed. `hasattr(os, "O_NOFOLLOW")` and `hasattr(os, "O_DIRECTORY")` are false on this Python build.

## Original canonical-suite result

The preserved command was `python -m pytest tests/ -q`. It completed before the previous milestone's replay addition and before the fixture correction in this milestone: **5,455 passed, 96 skipped, 68 failed, 502 subtests passed, 2 warnings; exit 1; 2,447.41 seconds pytest time (40:51 wall)**. Exact node IDs are listed in the failure register and preserved in the external snapshot. The final canonical command `python -m pytest tests/ -q` was rerun after the two fixture corrections and replay changes, with inherited `GIT_CONFIG_*` overrides removed only for the test process. It completed with **5,499 passed, 67 skipped, 59 failed, 502 subtests passed, 2 warnings; exit 1; 2,568.38 seconds pytest time (43:02 wall)**. Compared with the preserved 68-node baseline, 9 failures resolved (the 4 Git evidence, 3 scanner canaries and 2 gate-fixture failures), no new failing node appeared, and the same 59 remain (43 Windows capture, 15 strategy identity, 1 Phase 33 artifact). The six additional collected cases are the newly added replay tests. The skip count decreased from 96 to 67; that difference is recorded without attributing every skip change to a single cause. No skips were added or changed in this milestone, and these counts are not feature validation.

## Root-cause evidence register

| Key | Affected paths and source | Finding and evidence | Platform / pre-replay | Minimal defensible action | Required regression evidence | Semantic/security risk |
|---|---|---|---|---|---|---|
| WIN-FS | `core/execution/historical_capture_orchestrator.py::_open_capture_plan_directory`; `tests/test_phase206_historical_capture_pipeline.py`; `tests/test_phase207_durable_capture_resume.py` | **Environment/platform limitation, not evidence of unsafe fallback.** The implementation refuses before directory work when no-follow flags are unavailable. Focused current rerun: 43 failed, 41 passed; failures stop at `CapturePersistenceError: platform lacks no-follow directory operations`, except link-creation fixtures that fail first with Windows `WinError 1314`. Path-following behavior is not exercised. No permissive fallback exists. | Windows-specific; all 43 were in the pre-replay suite. | Keep fail-closed behavior. Support Windows only after a separately reviewed native security contract and adversarial implementation evidence. Otherwise explicitly keep capture persistence unsupported on Windows. Do not skip or weaken tests. | Supported-platform tests for component traversal, links/reparse tags, ancestor/child replacement races, ACLs, file type, exclusive creation, publication and race handling; the current POSIX suite on POSIX. | High if security contract is weakened. No security behavior changed. |
| STRATEGY-ID | `core/research/strategy_identity.py`; `tests/strategy_identity_evidence.py`; identity test modules; `reports/PHASE206_RELEASE_GATES.json`; files in the pinned source set | **Historical observation/fixture drift caused by source changes.** Fifteen exact assertions fail: current core `a6267624…` vs recorded `f79aa68f…`; current runtime `e03310ba…` vs recorded `656c376a…`; current normalized legacy-9 `77110000…` vs recorded `ab888553…`. The helper normalizes CRLF to LF and hashes an explicit ordered list; line endings do not explain this mismatch. Earlier source comparison identified strategy-core members changed in the worktree (`decision_engine.py`, `risk_engine.py`, `config/risk_settings.py`) and runtime members (`accounting.py`, `paper_trading_engine.py`). `recertify_strategy_digest.py` still reports BLOCKED. | Cross-platform; all 15 preceded replay. | Preserve every historical pin. Treat current identity as changed/unregistered; any new registration or research rerun requires a separately reviewed migration and valid new evidence. | Tests proving historical bytes reproduce their historical digest and current changed source remains explicitly unregistered until owner-approved migration. | High research-integrity risk if pins are rewritten. No pins or research artifacts changed. |
| GIT-ENV | `tests/test_git_evidence_mode_contract.py`; `tests/test_secret_scan_phase0.py`; `tests/test_secret_scan_phase193b.py`; Git child processes | **Inherited test-environment defect.** The seven failures abort at `git init` before evidence/scanner assertions. With `GIT_CONFIG_*` overrides removed for only the pytest child, the three modules yielded 35 passed, 1 skipped, 18 subtests passed (27.78s). The skip is the archive-mode path because this checkout is a genuine Git repository; the test describes its release-archive counterpart. | Environment-specific; all seven were in the pre-replay suite. | Run repository tests in a clean Git-config environment or separately fix the test runner environment setup. No scanner code change is supported by this evidence. | Re-run all three modules under the normal supported CI environment and an explicitly clean child environment; verify synthetic history and staged canaries are detected without revealing marker values. | Low product risk, high diagnostic risk if treated as scanner assurance. Credential remains compromised until owner verifies provider-side revocation. |
| GATE-FIXTURE | `core/runtime/realtime_engine.py::_reconcile`, `_lifecycle_store_path`; `tests/test_phase207_realtime_orchestrator_gate_config.py`; `tests/test_phase208_canonical_realtime_gate.py` | **Test-fixture omission, not a normal-construction runtime defect.** Both tests allocated the engine with `__new__` and omitted `lifecycle_store_dir`, which the regular constructor initializes to `None`. Before correction: 2 failed with `AttributeError`. After adding that default to the fixtures: gate tests passed 7/7; adjacent PAPER gate/data-quality group passed 26/26. Manifest snapshot guard passed on rerun. | Not platform-specific; both were in the pre-replay suite. | Keep the narrow test setup correction. No application behavior change. | Preserve gate pass-through assertions and run both tests plus adjacent data-quality and PAPER entrypoint groups. | Low; no production behavior change. |
| PHASE33-FIXTURE | `scripts/build_phase33_oos_readiness_snapshot.py`; `core/research/acquisition/quality.py`; `tests/test_phase33_oos_readiness_snapshot.py`; `research/results/phase33_oos_readiness_snapshot.json` | **Confirmed frozen-artifact drift.** The builder was run with `OUT` redirected to an external temporary file. Compared with the checked-in/pinned artifact, it adds `quality.integrity.invalid_volume: 0` and `quality.integrity.irregular_intervals: 0`, and changes `quality.integrity.monotonic` from `true` to `false`. This is a real builder-vs-fixture content mismatch, not merely a temporary write: the test detects it, then its snapshot guard restores the checked-in artifact. Current artifact SHA-256 is `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4` and `git diff` is empty. | Not platform-specific; the failure preceded replay. | Preserve the historical artifact. Review the changed quality semantics and establish a separately authorized versioned artifact migration; do not regenerate or rewrite the fixture in this milestone. | Verify intended quality schema/semantics, then use versioned snapshot migration tests plus deterministic repeated builder output against the approved new artifact. | High research provenance risk if silently overwritten. No artifact changed. |

## Exact original failure node register

Every original node ID appears exactly once. Each row points to the root-cause evidence, minimal action, regression evidence and risk in the table above.

| # | Exact node ID | Category |
|---:|---|---|
| 1 | `tests/test_git_evidence_mode_contract.py::TestGuardBehaviourControls::test_detect_mode_sees_a_real_repository` | GIT-ENV |
| 2 | `tests/test_git_evidence_mode_contract.py::TestGuardBehaviourControls::test_guard_does_not_skip_in_a_real_repository` | GIT-ENV |
| 3 | `tests/test_git_evidence_mode_contract.py::TestGuardBehaviourControls::test_missing_historical_commit_is_blocked_even_in_a_git_checkout` | GIT-ENV |
| 4 | `tests/test_git_evidence_mode_contract.py::TestGuardBehaviourControls::test_present_historical_commit_is_verified_in_a_git_checkout` | GIT-ENV |
| 5 | `tests/test_oos_data_extension_19.py::TestFrozenBaseline::test_historical_pin_and_unregistered_identity_are_separate` | STRATEGY-ID |
| 6 | `tests/test_oos_feasibility_17.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate` | STRATEGY-ID |
| 7 | `tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate` | STRATEGY-ID |
| 8 | `tests/test_oos_validation_18.py::TestStrategyIdentity::test_no_strategy_mutation_after_runs` | STRATEGY-ID |
| 9 | `tests/test_phase206_historical_capture_pipeline.py::test_trusted_callback_and_authenticated_fake_adapter_allow_fixture_exercise` | WIN-FS |
| 10 | `tests/test_phase206_historical_capture_pipeline.py::test_orchestrator_persists_capture_and_preserves_scope` | WIN-FS |
| 11 | `tests/test_phase206_historical_capture_pipeline.py::test_incomplete_capture_is_partial` | WIN-FS |
| 12 | `tests/test_phase206_historical_capture_pipeline.py::test_record_budget_stops_capture` | WIN-FS |
| 13 | `tests/test_phase206_historical_capture_pipeline.py::test_total_record_budget_stops_further_adapter_reads` | WIN-FS |
| 14 | `tests/test_phase206_historical_capture_pipeline.py::test_repeated_captures_reconcile_against_prior_observation` | WIN-FS |
| 15 | `tests/test_phase206_historical_capture_pipeline.py::test_orchestrator_uses_only_adapter_capture_method` | WIN-FS |
| 16 | `tests/test_phase206_historical_capture_pipeline.py::test_atomic_persistence_is_immutable_and_idempotent` | WIN-FS |
| 17 | `tests/test_phase206_historical_capture_pipeline.py::test_endpoint_snapshots_are_isolated_and_wallet_is_not_product_scoped` | WIN-FS |
| 18 | `tests/test_phase206_historical_capture_pipeline.py::test_capture_plan_can_limit_endpoint_scope` | WIN-FS |
| 19 | `tests/test_phase206_historical_capture_pipeline.py::test_phase206_persists_partial_records_after_later_page_failure` | WIN-FS |
| 20 | `tests/test_phase207_durable_capture_resume.py::test_restart_skips_verified_complete_endpoint_window_slots` | WIN-FS |
| 21 | `tests/test_phase207_durable_capture_resume.py::test_restart_retries_partial_slot_without_overwriting_prior_evidence` | WIN-FS |
| 22 | `tests/test_phase207_durable_capture_resume.py::test_resume_fails_closed_when_persisted_capture_is_corrupt` | WIN-FS |
| 23 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_capture_identity_not_derived_from_its_slot` | WIN-FS |
| 24 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_malformed_or_out_of_scope_page_provenance` | WIN-FS |
| 25 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_page_provenance_over_total_page_budget` | WIN-FS |
| 26 | `tests/test_phase207_durable_capture_resume.py::test_resume_can_be_disabled_explicitly` | WIN-FS |
| 27 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_unknown_artifact_schema_instead_of_silently_skipping` | WIN-FS |
| 28 | `tests/test_phase207_durable_capture_resume.py::test_adjacent_windows_are_reconciled_without_treating_absence_as_deletion` | WIN-FS |
| 29 | `tests/test_phase207_durable_capture_resume.py::test_resume_reconstructs_same_window_repeat_reconciliation_reports` | WIN-FS |
| 30 | `tests/test_phase207_durable_capture_resume.py::test_completed_recovered_slots_do_not_consume_capture_run_budget` | WIN-FS |
| 31 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_missing_capture_content_checksum` | WIN-FS |
| 32 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_inconsistent_capture_record_count` | WIN-FS |
| 33 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_changed_collection_policy_under_same_explicit_plan_id` | WIN-FS |
| 34 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_changed_adapter_source_identity_under_same_plan_id` | WIN-FS |
| 35 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_fixture_artifacts_for_authenticated_mode` | WIN-FS |
| 36 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_malformed_page_provenance` | WIN-FS |
| 37 | `tests/test_phase207_durable_capture_resume.py::test_invalid_new_page_provenance_stops_capture_without_becoming_partial` | WIN-FS |
| 38 | `tests/test_phase207_durable_capture_resume.py::test_adapter_source_identity_change_during_capture_fails_closed` | WIN-FS |
| 39 | `tests/test_phase207_durable_capture_resume.py::test_artifact_records_non_secret_adapter_identity_for_audit` | WIN-FS |
| 40 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_plan_directory_symlink_escape` | WIN-FS |
| 41 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_group_or_world_accessible_plan_directory` | WIN-FS |
| 42 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_symlinked_artifact_file` | WIN-FS |
| 43 | `tests/test_phase207_durable_capture_resume.py::test_authenticated_resume_validates_page_provenance_per_endpoint_slot` | WIN-FS |
| 44 | `tests/test_phase207_durable_capture_resume.py::test_compatibility_writer_rejects_symlinked_storage_root` | WIN-FS |
| 45 | `tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root[False]` | WIN-FS |
| 46 | `tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root[True]` | WIN-FS |
| 47 | `tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root_ancestor[False]` | WIN-FS |
| 48 | `tests/test_phase207_durable_capture_resume.py::test_orchestrator_rejects_symlinked_storage_root_ancestor[True]` | WIN-FS |
| 49 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_invalid_capture_timestamp` | WIN-FS |
| 50 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_endpoint_status_that_contradicts_completeness` | WIN-FS |
| 51 | `tests/test_phase207_durable_capture_resume.py::test_resume_rejects_non_boolean_completeness_flags` | WIN-FS |
| 52 | `tests/test_phase207_realtime_orchestrator_gate_config.py::test_gated_orchestrator_passes_gate_config_to_each_new_paper_runtime` | GATE-FIXTURE |
| 53 | `tests/test_phase208_canonical_realtime_gate.py::test_canonical_engine_passes_gate_to_every_new_runtime` | GATE-FIXTURE |
| 54 | `tests/test_phase33_oos_readiness_snapshot.py::TestPhase33Snapshot::test_rerun_preserves_canonical_content` | PHASE33-FIXTURE |
| 55 | `tests/test_readiness_16.py::TestFrozenRecords::test_strategy_hash_pinned` | STRATEGY-ID |
| 56 | `tests/test_release_records_phase167.py::TestReleaseRecords167::test_strategy_identity_reconciliation_invariants` | STRATEGY-ID |
| 57 | `tests/test_release_records_phase168.py::TestReleaseRecords168::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 58 | `tests/test_release_records_phase169.py::TestReleaseRecords169::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 59 | `tests/test_release_records_phase170.py::TestReleaseRecords170::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 60 | `tests/test_release_records_phase171.py::TestReleaseRecords171::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 61 | `tests/test_release_records_phase172.py::TestReleaseRecords172::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 62 | `tests/test_release_records_phase173.py::TestReleaseRecords173::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 63 | `tests/test_release_records_phase174.py::TestReleaseRecords174::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 64 | `tests/test_release_records_phase175.py::TestReleaseRecords175::test_versioned_strategy_identity_invariants` | STRATEGY-ID |
| 65 | `tests/test_secret_scan_phase0.py::TestPhase0SecretScanner::test_hist_scanner_finds_credentials_in_non_env_python_files` | GIT-ENV |
| 66 | `tests/test_secret_scan_phase0.py::TestPhase0SecretScanner::test_hist_scanner_flags_credential_history_canary` | GIT-ENV |
| 67 | `tests/test_secret_scan_phase193b.py::TestStagedScanCoversRemovedWorktreeCopies::test_scan_staged_finds_secret_after_worktree_removal` | GIT-ENV |
| 68 | `tests/test_strategy_identity_separation_phase165.py::TestStrategyIdentitySeparation::test_03_versioned_identities_structure_and_determinism` | STRATEGY-ID |

## Current focused verification

| Command | Result |
|---|---|
| `python -m pytest tests/test_phase206_historical_capture_pipeline.py tests/test_phase207_durable_capture_resume.py -q` | 43 failed, 41 passed, exit 1, 8.80s. All 43 failure paths remain blocked by the Windows no-follow capability guard or unsupported symlink-creation privilege; no insecure fallback is indicated. |
| `python -m pytest tests/test_git_evidence_mode_contract.py tests/test_secret_scan_phase0.py tests/test_secret_scan_phase193b.py -q -rs` with inherited `GIT_CONFIG_*` removed only for the child process | 35 passed, 1 skipped (archive-mode case), 18 subtests passed, exit 0, 27.78s. |
| `python -m pytest tests/test_phase207_realtime_orchestrator_gate_config.py tests/test_phase208_canonical_realtime_gate.py -q` after fixture correction and manifest refresh | 7 passed, exit 0, 3.42s. |
| `python -m pytest tests/test_phase206_all_paper_entrypoint_gates.py tests/test_paper_runtime_boundary_certification.py tests/test_verified_data_quality_gates_phase3.py -q` after fixture correction and manifest refresh | 26 passed, exit 0, 2.96s. |
| Exact 15 historical/versioned strategy identity nodes from the preserved original failure list | 15 failed, exit 1, 5.03s; all are the same current-vs-recorded identity discrepancy. |
| `python -m pytest tests/ -q` with inherited `GIT_CONFIG_*` overrides removed only for the test process | 5,499 passed, 67 skipped, 59 failed, 502 subtests passed, 2 warnings; exit 1; 2,568.38s pytest time / 43:02 wall. The 59 failures are exactly the 43 Windows capture, 15 identity and one Phase 33 artifact nodes; zero new failure nodes. |
| `python -m pytest tests/test_expiry_squeeze_recorder.py tests/test_expiry_squeeze_replay.py -q` | 16 passed, exit 0, 2.76s; replay remains read-only and fixture-only. |
| `python scripts/recertify_strategy_digest.py` | BLOCKED; recorded `c52e648c…`, current normalized legacy digest `77110000…`; no historical pin changed. |

The Phase 33 test failure is reproduced by the preserved full-suite traceback and the isolated external-output comparison. No repository artifact builder was allowed to overwrite the historical artifact.

## Expiry-squeeze session-boundary decision gate

The research rule needs 101 completed 4-minute bars: the 30-bar compression context plus a 20-bar volume window compared with its preceding 100 bars. That is 404 minutes of bar coverage. The cited BSE continuous session is 375 minutes, so one cited session cannot supply the full window. No option below is selected; this remains blocked pending owner/research-spec approval.

| Option | Causal integrity | Data availability and session gap semantics | Timestamp and tests |
|---|---|---|---|
| 1. Require a continuous 404-minute history window | Strongest simple interpretation: every bar belongs to one continuous elapsed-time window. | A single cited 375-minute session is insufficient. Requirement must be met from a longer valid market window; do not backfill synthetic observations. | Define whether “continuous” permits exchange closures; reject if not. Test 101 completed bars, missing bar, partial final bar, and session close. |
| 2. Carry prior-session observations into the current session | Causal only if all carried observations were published before the decision and the rule explicitly permits a session gap. Bar-count continuity is not elapsed-time continuity. | Requires explicit overnight/holiday gap, stale-history, session reset, and data-quality semantics; prior-session volume/regime may not be comparable. | Preserve source/event timestamps and session IDs; test overnight/weekend/holiday gaps, missing final/first bars, and exact 100-bar comparison boundaries. |
| 3. Revise and version the research rule | Can be causal if the revised formula uses only completed observations available at decision time. It changes the strategy definition. | Data availability depends on the newly approved formula. A new strategy version and identity are required; historical pins/results remain untouched. | Owner approval first; add independent formula fixtures, causal mutation tests, and new versioned research protocol. |

**Decision status: UNRESOLVED — OWNER/RESEARCH-SPEC DECISION REQUIRED.** Do not reduce warm-up, mix sessions, or label incomplete bars completed until that decision is recorded. The replay source remains read-only and does not import execution authority.

## Follow-up audit plan — evidence status

These are not certified by the failure triage and remain **UNKNOWN** unless noted.

| Area | Current status | Next evidence required |
|---|---|---|
| Backtesting causality, look-ahead and survivorship bias, chronological OOS separation | UNKNOWN; no full current-source audit in this milestone | Trace feature/label timestamps, universe membership and train/validation/test boundaries; adversarial future-data mutation and frozen chronological evaluation. |
| Market-data freshness, gaps, duplicate events, timestamps and reconnects | PARTIALLY TESTED at gate propagation only; end-to-end integrity UNKNOWN | Trace provider-to-candidate path; inject stale, missing, duplicate, out-of-order and reconnect-gap events; verify provenance and fail-closed behavior. |
| Order lifecycle, partial fills, ambiguous outcomes, reconciliation and restart | Prior audit records H3 partial/open and other unresolved findings; current independent re-audit UNKNOWN | Re-run the relevant implementation audit and adversarial lifecycle/restart matrix; no shared portfolio recovery guarantee. |
| Security, secret history and dependency provenance | Current/history scanner CLI previously passed; Git-canary tests pass only in clean Git environment. Provider-side credential revocation UNKNOWN; dependency provenance UNKNOWN. | Owner independently confirms provider revocation and reviews account activity; verify dependency lock/build provenance and scan coverage. |
| Observability, audit events, diagnostics and reproducibility | UNKNOWN | Trace emitted and persisted events, correlation IDs, redaction, failure diagnostics and deterministic replay metadata. |

## Changed paths and restrictions

Milestone changes: the two realtime gate test fixtures now initialize `lifecycle_store_dir=None`; this restores the normal constructor default for `__new__` fixtures without weakening assertions. The strict manifest was refreshed under repository policy. No production application source, strategy rule, historical identity pin, research artifact, credential, risk limit, order behavior, or portfolio persistence was changed.

At final verification, HEAD remained `501014b59ce2d325846eb751ea2d407a42f5a49f`; final worktree is 0 staged, 76 modified tracked paths, and 70 untracked files (146 porcelain entries). The only milestone changes to tracked files are the two test fixture defaults and manifest refresh; the existing user changes remain in place.

PR5 remains **UNDECIDED**. Shared portfolio implementation remains **NOT AUTHORIZED**. Runtime-policy identity remains **NOT APPROVED**. OS-crash and power-loss durability remain **NOT ESTABLISHED**. No provider was selected or connected. No commit or push occurred.

# Strategy Identity Root-Cause and Reproducibility Audit

**Date:** 2026-11-22  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Starting and ending HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Environment:** Windows, Python 3.12.10, pytest 9.0.3  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Repository preservation and starting inventory

The requested branch and HEAD were verified. Before investigation, the tracked diff was **61 files changed, 1,606 insertions, 477 deletions**; prior milestone work was preserved. A full binary-capable tracked patch and exact start inventory are stored outside the repository:

- `C:\Users\Admin\Projects\quantengine-baseline-logs\strategy-identity-root-cause-start.patch` (213,854 bytes)
- `C:\Users\Admin\Projects\quantengine-baseline-logs\strategy-identity-root-cause-start-inventory.txt`

No reset, clean, checkout, commit, or push was used. The tracked changes present at the start were:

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
tests/test_phase30_oos_evidence.py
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

The untracked paths at start were:

```text
docs/production/BASELINE_ISOLATION_AND_WINDOWS_SECURITY_REVIEW.md
docs/production/EXPORTED_TREE_OMITTED_GENERATED_FILES.txt
docs/production/EXPORTED_TREE_RECONCILIATION.md
docs/production/MARKET_DATA_TOLERANCE_VALIDATION_MILESTONE.md
docs/production/OOS_ACCURATE_PNL_SUMMATION_MILESTONE.md
docs/production/OOS_AND_STRATEGY_IDENTITY_FOLLOWUP.md
docs/production/OOS_EMPTY_AGGREGATE_ECONOMICS_MILESTONE.md
docs/production/OOS_EXECUTOR_INPUT_VALIDATION_MILESTONE.md
docs/production/OOS_FILL_ORDER_CONSISTENCY_MILESTONE.md
docs/production/OOS_FINAL_AGGREGATE_CONSISTENCY_MILESTONE.md
docs/production/OOS_GROSS_PNL_AGGREGATION_MILESTONE.md
docs/production/OOS_NET_ECONOMICS_CLASSIFICATION_MILESTONE.md
docs/production/OOS_NUMERIC_ECONOMICS_TYPE_VALIDATION_MILESTONE.md
docs/production/OOS_NUMERIC_TYPE_ALLOWLIST_MILESTONE.md
docs/production/OOS_REPORTING_BOUNDARY_CONSOLIDATION.md
docs/production/OOS_REPORT_COUNT_VALIDATION_MILESTONE.md
docs/production/OOS_TEMPORAL_BOUNDARY_VALIDATION_MILESTONE.md
docs/production/OPTION_POSITION_EXPOSURE_VALIDATION_MILESTONE.md
docs/production/ORDER_LIFECYCLE_MILESTONE_2.md
docs/production/PHASE30_SHARED_OOS_AGGREGATION_MILESTONE.md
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

During this audit, no application code or tests were modified. This report is the only new file; the manifest was regenerated canonically to include it.

## Identity construction and comparison path

`core/research/strategy_identity.py` does not serialize a runtime configuration object into an identity payload. It fingerprints an explicit ordered list of source files:

1. Read each listed file as bytes.
2. For canonical identities, replace each CRLF pair with LF. No whitespace, comment, numeric literal, Unicode, or EOF normalization is applied.
3. SHA-256 each normalized file independently.
4. Concatenate the lowercase per-file hex digests in the declared list order, with no separators.
5. SHA-256 the UTF-8 encoding of that concatenated hex string.

For `strategy_core`, the ordered files are `entry_model.py`, `trade_setup_builder.py`, `decision_engine.py`, `execution_engine.py`, `risk_engine.py`, and `config/risk_settings.py`. Runtime infrastructure uses the ordered `accounting.py`, `backtester.py`, and `paper_trading_engine.py` files. The legacy nine-file identity uses the established legacy order. The returned JSON metadata (schema, version strings, descriptions, path names, and file hashes) is informational and is not itself the hashed payload. Consequently JSON key order, null/missing JSON values, enum serialization, timezone formatting, and float JSON representations are not inputs to this digest.

Registration/history has three distinct records that must not be conflated:

| Record | Identity | Meaning |
|---|---|---|
| Phase 14 historical pin | `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6` | Frozen historical nine-file pin; retained unchanged. |
| Phase 22 registered baseline | Core `26c2bead8c4599b78c64281a3d2860e194f16603c950840df199c953fcfc9666`; runtime `997a21f21045551ed25e29d2289157d257b16b5f3b99bbf04e95c7f257b96294`; legacy nine `05986916c990dbda8329b7fa8230ced878f951c68ed87e071b6afd3b8475afda` | Registered frozen baseline stored in `reports/PHASE22_STRATEGY_IDENTITY_BASELINE.json`. |
| Phase 206 observation | Core `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`; runtime `656c376a6ea6948aade92c58a1875c1192eaf4206536263d3821f339a9d674d9`; legacy nine `ab888553092d997a46815a4455f5ddc334b8a2fe6f164a885643af003e6e270d` | Observed at commit `5a539083bdcc0560bbe52ffea1793331889da2c5`, explicitly `OBSERVED_UNREGISTERED`, `approved_for_research: false`. This is not a historical registration or replacement pin. |

The Phase 206 release record says `BLOCKED_UNREGISTERED_CURRENT_IDENTITY_DRIFT`. Tests use `tests/strategy_identity_evidence.py` to assert that gate, the `OBSERVED_UNREGISTERED` status, false research approval, and equality to the recorded observation. The current worktree fails that equality check. The identity function itself returns fixed architecture-version labels regardless of hash; callers must use the separate release/registration gate and must not infer registration from those labels alone.

## Exact root cause

The observation commit and expected branch HEAD both reproduce all three Phase 206 observed-unregistered digests exactly. Recalculation used `git show` bytes from the observation commit and `HEAD`, as well as current worktree bytes. The current worktree differs from that reproducible source snapshot in three files:

| Included file | At observation commit / HEAD | Current worktree | Source change |
|---|---|---|---|
| `config/risk_settings.py` | `f4667d31dc5189acde002d2df623d2dc6971f30539928076e9519b66cc238925` | `38b07d39cd9bb2cb66a899cd9cae89786462d9af7baabcf4ff80ee8b178c82b4` | Two `TRADING_MIN_RISK_REWARD` assignments changed from `1.0` to `6.0`; a final LF was added. `MIN_RISK_REWARD` was already `6.0`. |
| `core/setup/decision_engine.py` | `e4d7e93c5cf6c5ffaa77113c050f9aeefaed7f5a4e12d02a23ea78b114ea0017` | `ca204ce4c3975e7e71d6fd35a105fab55e6e7bacaa9140c2ce1bcecf6e03c6d0` | Comment now describes runtime policy as `6:1..1:20` instead of `1:1..1:20`; final LF added. No executable line differs in this worktree diff. |
| `core/backtesting/accounting.py` | `e668a77e8d6985918ca0440cb3a4633d2afa313df6957107433fcc2d07d1e794` | `917e9e82b680f856532db9889cc316a45524c680cfe6759eaaba72130712a76e` | Comment now describes the runtime minimum as 6:1 rather than a 1:1..1:20 default. No executable line differs in this worktree diff. |

All other strategy-core and runtime-infrastructure files match the observation commit byte-for-byte after CRLF-to-LF normalization. The resulting current digests are:

| Identity | Phase 206 observation | Current worktree |
|---|---|---|
| Strategy core | `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e` | `2fab896a09532bdacc36c3c2fc568f441494af2ad4254de36612fec4a888a678` |
| Runtime infrastructure | `656c376a6ea6948aade92c58a1875c1192eaf4206536263d3821f339a9d674d9` | `9bea86c9da66e09a6c84249e81aae08932e0410b0737428535e07e27f3f996cc` |
| Legacy nine-file | `ab888553092d997a46815a4455f5ddc334b8a2fe6f164a885643af003e6e270d` | `63c712f9d4d6a3966a58fb71ed8db3c0e66b6e2d3b75303a1dad65938ba566b3` |

The risk-floor source change belongs to the documented `RISK_POLICY_FLOOR_MILESTONE.md`: that milestone intentionally raised the actual runtime policy floor from 1.0 to 6.0 and aligned the compatibility constants. It is a deliberate risk-policy behavior change at the product execution boundary, not a newly discovered defect in digest serialization. The specific `risk_settings.TRADING_MIN_RISK_REWARD` names have no direct runtime reads in the current source search; the authoritative runtime policy is `core/risk/trading_policy.py`. That authority file is excluded from the current strategy-core, runtime-infrastructure, and legacy-nine file lists. The identity architecture documents runtime policy as separate from frozen-era OOS semantics. This exclusion does not cause the `f79…` to `2fab…` mismatch, but a full runtime-release identity should fingerprint the policy authority separately if runtime-policy reproducibility is required.

This is therefore a real worktree source/configuration change that changes the byte identity; it is documented and intentional as part of the earlier risk-floor milestone. The comment/EOF changes also change byte identity by design. The audit cannot certify the risk-floor change as a newly registered strategy or prove that prior research remains transferable. No recertification evidence was created here.

## Reproducibility, mutation, and registration checks

- Three repeated `get_versioned_identities()` calls in this worktree returned identical core, runtime, and legacy hashes.
- `tests/test_strategy_identity_cross_platform_phase9.py` verifies LF and CRLF fixture trees produce identical canonical digests. It also checks Phase 17/18/19 builders share the same digest function.
- A temporary source-tree probe changed the entry-mode source literal and observed a different digest. A separate nested configuration-source edit in the temporary tree also changed the digest. The repository was not modified by either probe.
- A 300-bar `run_frozen_oos()` replay was executed between identity snapshots. Core and runtime file digests were unchanged before and after.
- These checks establish source-byte repeatability, EOL normalization, source/config sensitivity, and no source-file mutation by the sampled replay. They do not hash or detect in-memory mutation of imported Python objects; runtime object-state identity is outside this file-digest contract.
- The unregistered state is not silently accepted by the Phase 206 evidence gate: the recorded gate is blocked and approval is false. The two OOS identity tests fail at the equality check against the unregistered observation. However, `get_versioned_identities()` alone returns fixed `version` labels and no `registered` boolean; registration must continue to be enforced by explicit release gates. Treat a separate, explicit registration result in the API as a follow-up design improvement, not as permission to relabel these hashes.

No key-order, JSON numeric formatting, enum, timezone, or mutable nested JSON configuration drift is involved because no configuration object is serialized. Nested configuration source text is covered only insofar as it resides in one of the hashed files.

## Test evidence

```text
python --version
Python 3.12.10

python -m pytest --version
pytest 9.0.3

python -m pytest tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate -q
1 failed, exit 1. Observed actual core 2fab896a... differs from Phase 206 observation f79aa68f....

python -m pytest tests/test_oos_validation_18.py::TestStrategyIdentity::test_no_strategy_mutation_after_runs -q
1 failed, exit 1 at the same pre-replay identity assertion. The test's replay section is not reached in this worktree.

python -m pytest tests/test_strategy_identity_separation_phase165.py -q
5 passed, 1 failed, exit 1. Only test_03 fails against the unregistered Phase 206 observation.

python -m pytest tests/test_strategy_identity_cross_platform_phase9.py -q
2 passed, exit 0.

python -m pytest tests/test_digest_recertification_phase8.py -q
5 passed, exit 0.

python -m pytest tests/test_phase64_strategy_recertification.py -q
2 passed, exit 0.
```

Direct read-only probes also returned exit 0: three repeated identities were stable; core/runtime hashes were unchanged by the sampled OOS replay; a temporary strategy-source change altered the digest; and a temporary nested config-source change altered the digest. `python scripts/recertify_strategy_digest.py --json` returned exit 0 with status `BLOCKED`, current legacy digest `63c712f9d4d6a3966a58fb71ed8db3c0e66b6e2d3b75303a1dad65938ba566b3`, and `matches_recorded: false`; this command did not write an artifact.

The full OOS module was not rerun because this audit changed no shared identity or reporting code. The full canonical repository suite was not run. No test failures were suppressed.

## Manifest, changed paths, and evidence preservation

Starting strict manifest state was **2,721 entries**. After this report was added, the canonical manifest writer was used; final strict verification passed with **2,722 entries** and zero problems. `git diff --check` passed.

Only these repository paths changed during this audit:

- `docs/production/STRATEGY_IDENTITY_ROOT_CAUSE_AUDIT.md` — this audit.
- `BUILD_MANIFEST.sha256` — canonical regeneration to include this report.

No historical pins, Phase 206 observation, Phase 22 baseline, historical research artifacts, risk thresholds, credentials, or execution permissions were edited. The external start patch and inventory preserve the pre-audit dirty worktree evidence.

## Root-cause conclusion and recommended remediation

- The digest algorithm is deterministic. The mismatch is not caused by canonical serialization drift, key ordering, numeric JSON formatting, mutable file state, or a stale Phase 206 fixture.
- `f79aa68f…` is a recorded **unregistered observation**, not the Phase 14 historical pin and not the Phase 22 registered identity. The authentic branch HEAD and observation commit reproduce it exactly.
- Current worktree `2fab896a…` is explained by the uncommitted risk-setting compatibility values plus comment/EOF byte changes in the two other listed files. The values align with the separately documented 6:1 runtime policy-floor milestone; that milestone requires its own strategy/research governance before any identity registration or transfer of research findings.
- Keep `c52e…`, the Phase 22 registered baseline, and the Phase 206 `f79…` observation unchanged. Do not update pins from this audit.
- Before using this worktree for research claims, formally decide whether the risk-floor change is in-scope for the frozen alpha identity or belongs in a separate runtime-policy identity; then perform the required fresh OOS recertification and explicit registration review. A digest update alone is insufficient.
- Add an explicit registered/unregistered status to the identity API only in a separate reviewed change, so architecture version labels cannot be mistaken for current registration.

**Remaining risks:** current strategy core/runtime identities are unregistered; Phase 206 strategy identity remains blocked; runtime trading policy is not covered by the existing source digest; in-memory configuration mutation is outside its assurance; Phase 25/other historical artifacts remain unchanged and unrecertified; historical Delta credential exposure remains unresolved pending independent provider-side revocation/rotation evidence; Windows Phase 206/207 capture persistence remains fail-closed. PAPER / RESEARCH ONLY; LIVE NO-GO.

No commit or push was made.

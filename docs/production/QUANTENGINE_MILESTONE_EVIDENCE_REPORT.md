# QuantEngine Milestone Evidence Report

**Date:** 2026-11-23 (Asia/Calcutta)  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Starting / ending HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` / unchanged  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**NO EDGE ESTABLISHED.**

## A. Work completed

Completed the current-state baseline audit and prioritized roadmap; prepared the owner decision gate for remaining PR2/PR3/PR4 parameters and PR5–PR10; added an implementation-blueprint addendum to the existing authoritative shared-portfolio recovery design; extended the existing Phase 208 SENSEX recorder specification with current gaps, time/session constraints and bounded acceptance; implemented a provider-neutral normalized-event protocol and a read-only offline journal replay source; and added causal-replay readiness criteria.

No portfolio persistence, reservation recovery, policy identity, strategy signal, live provider, credential, broker, order, or runtime execution behavior was implemented. PR5 remains undecided. Implementation authorization for shared portfolio recovery remains absent.

## B. Findings

- The authentic checkout is on the expected branch and SHA. `origin/main` resolved to the same SHA at audit time.
- Initial worktree state: 0 staged, 72 modified tracked paths, 61 untracked files, 83 status entries. A complete external snapshot was created before inspection at `C:\Users\Admin\Projects\quantengine-milestone0-preservation-20261123-130414`.
- All 72 initially modified tracked files and 61 initially untracked files remained present and hash-identical after the baseline suite and focused checks. At final comparison, every original path remained present; the only original untracked file intentionally changed by this milestone was `docs/production/PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md` (design-only addendum). The Phase 33 snapshot test invoked its builder, but the resulting artifact Git blob equaled HEAD exactly; no artifact content changed.
- The recorded Phase 206 identity source commit reproduces its historical digests. Current worktree digests differ because `config/risk_settings.py`, `core/risk/risk_engine.py`, `core/setup/decision_engine.py`, `core/backtesting/accounting.py`, and `core/paper_trading/paper_trading_engine.py` changed. Current strategy core is `a6267624…` versus recorded `f79aa68f…`; current runtime infrastructure is `e03310ba…` versus `656c376a…`; current legacy 9-file digest is `77110000…` versus `ab888553…`. Historical pins remain unchanged.
- Current-tree, reachable-history, and staged CLI secret scans returned `SECRET_SCAN_PASS`; however, three full-suite synthetic scanner canary tests failed. Prior reports still describe historical Delta exposure, and external provider revocation/rotation is not evidenced. Continue to treat the credential as compromised; owner confirmation remains required.
- GitHub combined status had no status checks and the commit workflow lookup had no PR-triggered runs. CI status is unknown, not green.
- H3 remains partially implemented/open; M1–M4 and L1 remain unresolved. Shared portfolio recovery, OS-crash durability, and power-loss durability remain unestablished.
- Existing Phase 208 was extended rather than creating duplicate SENSEX recorder specification/implementation documents. The existing recorder was journal-only; this milestone added only normalized event-source and offline replay primitives. No genuine SENSEX sessions/provider exist in the repository.
- The 101 completed 4-minute bars require 404 minutes, exceeding BSE's published 375-minute regular continuous T+1 session. Cross-session carry/reset semantics are unresolved; the requirement was not shortened or silently interpreted.

## C. Test evidence

Environment: Windows x64, CPython 3.12.10, pytest 9.0.3. Installed cryptography is 50.0.1 while `requirements.txt` pins 46.0.4; no clean installation was performed.

| Command | Result | Scope / limitation |
|---|---|---|
| `python -m pytest tests/ -q` | **FAIL**, exit 1; 5,455 passed, 96 skipped, 68 failed, 2 warnings, 502 subtests passed; 2,447.41 seconds pytest time (40:51 wall) | Ran before this milestone's research replay code. Exact 68 node IDs are preserved in the external snapshot. 43 Phase 206/207 failures hit the Windows no-follow guard; 15 identity/pin failures; 4 Git-evidence-mode failures; 3 scanner-canary failures; 2 gate-wiring failures; 1 Phase 33 determinism failure. |
| `python -m pytest tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate -q` | **FAIL**, exit 1; 1 failed in 4.85s | Current `a626…` versus recorded `f79…`; no pin changed. |
| `python -m pytest tests/test_oos_validation_18.py::TestStrategyIdentity::test_no_strategy_mutation_after_runs -q` | **FAIL**, exit 1; 1 failed in 4.93s | Same identity precondition mismatch; the later run-mutation assertion is not reached. |
| `python -m pytest tests/test_expiry_squeeze_recorder.py -q` | PASS, exit 0; 10 passed in 7.41s | Existing journal behavior only; before replay additions. |
| Initial `python -m pytest tests/test_expiry_squeeze_recorder.py tests/test_expiry_squeeze_replay.py -q` | 16 passed but command exit 1 | Snapshot guard correctly rejected stale manifest coverage at test start; this was not counted as a passing command. |
| Same focused recorder/replay command after canonical manifest refresh | PASS, exit 0; 16 passed in 2.48s; snapshot guard pristine, 2,750 files covered | Covers existing journal plus new read-only replay tests; no market data or strategy performance tested. |

The full canonical suite was not rerun after the narrow replay implementation because it takes about 41 minutes and already has 68 known failures. Do not read the earlier full-suite result as final-tree full-suite success.

## D. Decisions and design gates

- PR1 and PR3 retain their recorded owner approval.
- PR2 direction and PR4 lifecycle direction remain approved; risk/accounting parameters and exact outcome evidence remain unresolved.
- PR5–PR10 remain `UNDECIDED`.
- The single portfolio-scoped SQLite authority remains a recommendation, not owner approval.
- Runtime-policy identity remains `NOT APPROVED`.
- Policy-freeze and shared portfolio recovery implementation remain unauthorized.
- Existing portfolio recovery design is the canonical implementation blueprint; section 16 adds design sequence/acceptance details rather than introducing a duplicate blueprint file.
- Existing Phase 208 document remains the canonical SENSEX recorder spec/implementation note; it now includes the bounded implementation evidence rather than duplicating it under another name.

## E. Paths changed in this mandate

- `BUILD_MANIFEST.sha256` — canonical manifest refreshed after documentation and code changes.
- `core/research/expiry_squeeze/__init__.py` — exports the provider-neutral protocol/replay API.
- `core/research/expiry_squeeze/provider.py` — new normalized event source protocol; no live provider.
- `core/research/expiry_squeeze/replay.py` — read-only snapshot, full validation before replay delivery.
- `tests/test_expiry_squeeze_replay.py` — replay ordering, corruption-before-delivery, deterministic replay, no-create behavior, and authority-import boundary.
- `docs/production/PAPER_PORTFOLIO_NEXT_DECISION_GATE.md` — owner decisions still open and required gates.
- `docs/production/PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md` — implementation blueprint addendum; PR5 unchanged.
- `docs/production/QUANTENGINE_CURRENT_STATE_AUDIT.md` — Milestone Zero evidence report.
- `docs/production/QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md` — prioritized remediation and updated SENSEX replay status.
- `docs/production/QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md` — this consolidated evidence report.
- `docs/research/PHASE208_EXPIRY_SQUEEZE_RECORDER.md` — canonical recorder spec/status extended; 101-bar session boundary called out.
- `docs/research/SENSEX_CAUSAL_REPLAY_READINESS.md` — readiness gates and acceptance criteria.

No source files outside `core/research/expiry_squeeze/` and no tests outside the new replay test module were changed in this mandate. No historical pin, OOS artifact, strategy result, credential, or execution-control setting was edited.

## F. Verification and preservation

The initial strict manifest check passed at 2,744 entries. After the research modules/tests and milestone documents, the canonical generator wrote 2,750 entries; the focused replay test then passed with its snapshot guard covering all 2,750 files. After all documents, the canonical generator wrote **2,752 entries**; `python scripts/generate_manifest.py --verify --strict` returned `MANIFEST_PASS (0 problems)`, and `git diff --check` completed with exit code 0 and no output. Local Markdown validation found 0 missing links in the seven changed/new audit and readiness documents. Initial status was 0 staged / 72 modified tracked / 61 untracked files. Final status after all milestone edits and the final manifest refresh is 0 staged / 74 modified tracked / 69 untracked files (143 paths with `--untracked-files=all`). All 61 initially untracked files remain present; one, `docs/production/PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md`, has the documented design-only addendum. Eight new untracked files are attributable to the authorized audit/research work and are listed in section E.

No tests are claimed for the additional documents beyond the explicit commands above. No commit or push occurred.

## G. Remaining blockers and next milestone

1. Account owner independently confirms provider-side Delta credential revocation/rotation and activity review.
2. Triage the 68 canonical failures without skips, weaker assertions, or changed historical pins; resolve scanner canary behavior and Windows security contract separately.
3. Resolve the 101-bar cross-session rule and identify an approved SENSEX data source before provider integration.
4. Build the next bounded research increment only after specifying normalized contract/observation schemas: deterministic 4-minute aggregation and causal feature prerequisites, with no execution authority.
5. Resolve remaining owner portfolio decisions and PR5 before any portfolio persistence implementation request.

**PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**  
**Portfolio recovery implementation: NOT AUTHORIZED. Runtime-policy identity: NOT APPROVED.**  
**OS-crash / power-loss durability: NOT ESTABLISHED.**

## H. Milestone 1 failure triage update

Milestone 1 started at the same branch/HEAD, with 0 staged / 74 modified tracked / 69 untracked paths. The previous final inventory compared cleanly: all 69 untracked hashes matched, including eight prior-milestone additions; the original 61 files remain accounted for. New preservation snapshot: `C:\Users\Admin\Projects\quantengine-milestone1-preservation-20261123-142130`.

The 68 original suite failures are individually enumerated in [the failure register](QUANTENGINE_MILESTONE1_FAILURE_TRIAGE.md). Findings: 43 Windows capture/recovery failures remain fail-closed due absent POSIX no-follow APIs and restricted symlink fixture privileges; 15 identity failures remain historical/current digest drift; 7 Git-backed tests pass when malformed inherited `GIT_CONFIG_*` variables are removed only from the pytest child; two realtime gate fixture omissions were corrected without changing application code; one Phase 33 deterministic-builder assertion reveals an actual stale historical artifact difference, which remains preserved.

Focused evidence: capture modules 43 failed / 41 passed (8.80s); clean Git/scanner modules 35 passed / 1 archive-mode skip / 18 subtests (27.78s); gate tests 7 passed (3.42s); adjacent PAPER gate/data-quality tests 26 passed (2.96s); exact 15 identity cases failed on the recorded digest mismatch (5.03s); recorder/replay 16 passed (2.76s). The final canonical rerun after the fixture correction completed with 5,499 passed, 67 skipped, 59 failed, 502 subtests passed, 2 warnings; exit 1; 2,568.38s pytest time / 43:02 wall. Relative to the preserved 68-node failure set, nine nodes resolved (four Git-evidence, three scanner-canary, two test-fixture), no new failures appeared, and the remaining 59 are the 43 Windows no-follow, 15 historical identity and one Phase 33 artifact cases. Milestone 1 changed paths: `tests/test_phase207_realtime_orchestrator_gate_config.py` and `tests/test_phase208_canonical_realtime_gate.py` (normal-constructor optional default added to `__new__` fixtures, assertions unchanged); `BUILD_MANIFEST.sha256`; documentation updates to `docs/production/QUANTENGINE_CURRENT_STATE_AUDIT.md`, `docs/production/QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md`, `docs/production/QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md`, and `docs/research/SENSEX_CAUSAL_REPLAY_READINESS.md`; and new `docs/production/QUANTENGINE_MILESTONE1_FAILURE_TRIAGE.md`. No application source changed.

Final verification: manifest generator wrote 2,753 entries; strict verification returned `MANIFEST_PASS (0 problems)`; `git diff --check` exited 0 with no output. The Phase 33 artifact SHA-256 was identical before and after the full suite (`D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`), and its git diff is empty.

## I. Milestone 2 research-integrity audit

Milestone 2 began on the same repository, branch, and HEAD. The initial inventory was 0 staged, 76 modified tracked, and 70 untracked files. All 76 tracked-change hashes and all 70 untracked files matched the Milestone 1 external preservation snapshot. A new external snapshot was created at `C:\Users\Admin\Projects\quantengine-milestone2-preservation-20261123-191221` before edits. The snapshot now also contains copies of the previous canonical log, exact 68 failure-node list, and exact 15 identity-node list. The previous node list was checked against the full preserved log: 68 unique node IDs, 68 `FAILED` log entries, and all IDs present in that log.

### Findings

- Added `docs/production/BACKTESTING_CAUSALITY_AND_OOS_AUDIT.md` and `MARKET_DATA_INTEGRITY_AUDIT.md` with source call paths, confirmed controls, model-dependent assumptions, and unverified provenance/session limitations.
- Added `PHASE33_ARTIFACT_COMPATIBILITY_ANALYSIS.md`. It preserves the prior Milestone 1 external-output comparison and clearly states it was not freshly reproduced; no artifact builder was run.
- Updated the existing SENSEX readiness decision record, Windows platform decision, current-state audit, and remediation roadmap. The 404-minute versus 375-minute session gate remains unresolved; Windows capture remains fail-closed.
- Fixed one confirmed bounded research utility defect: `WalkForwardTester` now rejects a non-positive step that could leave its fold loop non-advancing. The only behavior correction is this validation guard; overlapping positive steps and strategy/execution semantics are unchanged.
- `tests/test_walk_forward.py` adds a zero/negative-step regression test. Historical strategy pins, OOS outputs, Phase 33 artifact, costs, thresholds, portfolio behavior, credentials, and execution controls remain untouched.

### Verification

Environment: Windows 10.0.19045 x64; CPython 3.12.10 x64; pytest 9.0.3. No clean dependency environment was created. Commands/results:

| Command | Result | Notes |
|---|---|---|
| `python -m unittest tests.test_walk_forward -v` | PASS, exit 0; 6 tests; 0.043s | Includes zero and negative step subtests. |
| `python -m pytest tests/test_walk_forward.py tests/test_walk_forward_9r.py tests/test_phase11f_walk_forward.py tests/test_quant_math_11b.py tests/test_feature_causality_9r.py tests/test_research_ml_9g.py -q` | PASS, exit 0; 142 passed, 2 subtests; 5.70s final run | Snapshot guard: 2,756 covered files, pristine start, no restores/additions. The same group also passed once before documentation completion (142/2 subtests, 6.33s). |
| `python -m pytest tests/test_backtester.py tests/test_backtester_hardening.py tests/test_backtester_breakout.py tests/test_backtester_economics_wiring_66.py tests/test_trade_simulator.py tests/test_accounting_9q.py -q` | PASS, exit 0; 59 passed; 5.56s | Snapshot guard pristine; no restores/additions. |
| `python -m pytest tests/test_market_data_12.py tests/test_phase203_market_data_validation.py tests/test_phase204_paper_data_quality_gate.py tests/test_candle_builder_concurrency_9q.py tests/test_candle_finality_phase1.py tests/test_candle_continuity_phase1.py tests/test_candle_session_gate_phase1.py tests/test_phase61_unified_continuity.py tests/test_phase60_continuity_lock.py tests/test_phase58_continuity.py tests/test_phase208_canonical_realtime_gate.py tests/test_verified_transport_replay_phase24.py -q` | PASS, exit 0; 99 passed; 41.45s | Snapshot guard pristine; no restores/additions. |
| `python -m pytest tests/test_oos_execution_input_validation_phase1.py tests/test_oos_temporal_validation_phase1.py tests/test_oos_validation_18.py -q` | FAIL, exit 1; 62 passed, 2 failed, 34 subtests; 4.92s | Exactly the two existing Phase 18 identity nodes failed: current core `a6267624…` vs historical `f79aa68f…`. No pins changed; snapshot guard pristine. |
| `python -m pytest tests/test_expiry_squeeze_recorder.py tests/test_expiry_squeeze_replay.py -q` | PASS, exit 0; 16 passed; 2.65s | Fixture/software mechanics only; no genuine market data. |
| `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` | PASS, exit 0; 2,756 entries | Canonical manifest process. |
| `python scripts/generate_manifest.py --verify --strict` | PASS: `MANIFEST_PASS (0 problems)` | Run after documentation and code/test changes. |
| `git diff --check` | PASS, exit 0, no output | No whitespace errors. |

An initial pytest attempt before refreshing the manifest reported its collected walk-forward tests passing but exited 1 because the repository snapshot guard correctly detected the two changed files were not yet covered. It is not counted as a passing pytest run. The post-manifest rerun above passed. The canonical full suite was **not run** in Milestone 2; the previous 5,499 passed / 67 skipped / 59 failed result predates this milestone. The previous exact 68 failure node list and log are preserved in the new external snapshot, and the historical remaining 59 classification remains 43 Windows capture, 15 strategy identity, and 1 Phase 33 artifact discrepancy.

### Changed paths and preservation

Tracked paths changed by this milestone: `BUILD_MANIFEST.sha256`, `core/validation/walk_forward.py`, and `tests/test_walk_forward.py`. Existing untracked documentation updated by this milestone: `docs/production/QUANTENGINE_CURRENT_STATE_AUDIT.md`, `QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md`, `WINDOWS_PLATFORM_CONTRACT_DECISION.md`, `QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md`, and `docs/research/SENSEX_CAUSAL_REPLAY_READINESS.md`. New documents: `BACKTESTING_CAUSALITY_AND_OOS_AUDIT.md`, `MARKET_DATA_INTEGRITY_AUDIT.md`, and `PHASE33_ARTIFACT_COMPATIBILITY_ANALYSIS.md`.

All 70 prior untracked files remain present; five prior untracked documents have intentional additive updates and three new documents were added. No prior untracked file is missing. The 76 originally modified tracked files were retained; this milestone adds two tracked code/test diffs and updates the already-modified manifest. The only hash difference among the 76 initially modified tracked files is the intentional canonical manifest refresh; all 75 other initial tracked-change hashes match. Final status is 0 staged, 78 modified tracked, and 73 untracked files (151 porcelain paths).

**No commit or push occurred.** PR5 remains UNDECIDED; shared portfolio implementation remains NOT AUTHORIZED; runtime-policy identity remains NOT APPROVED; OS-crash/power-loss durability remains NOT ESTABLISHED. **PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**

## J. Milestone 3 — execution simulation integrity and OOS provenance

Milestone 3 preserves the Milestone 2 baseline and its exact historical 59-failure classification. The new execution audit documents that `Backtester.run` fills eligible orders before calling `TradeSimulator.update` on the same candle. Thus a new Trade can be managed against the fill candle's full high/low. Existing stop-first resolution for both-level touches is deterministic and marks ambiguity, but does not recover intrabar ordering. A focused characterization module covers previously under-explicit cases without changing execution policy.

The OOS review separates syntactic/chronological validation from continuity, session correctness, traceable provenance, authenticity, and freeze-before-evaluation. Phase 17/19 artifacts record hashes and acquisition statements but explicitly lack row-level venue identity; the cached source files were not independently authenticated. Walk-forward index chronology is a control, while overlapping canonical test folds, caller-specified ML purge/embargo, and incomplete experiment-history evidence prevent an independence claim. Accordingly **OOS INDEPENDENCE NOT ESTABLISHED; NO EDGE ESTABLISHED**.

Milestone 3 adds an intrabar semantics audit, walk-forward independence audit, OOS provenance/independence audit, provider-neutral data-completeness proposal, and an owner decision request for the unchanged 101-bar/404-minute expiry-squeeze rule versus the cited 375-minute session. The historical failure register, Phase 33 artifact, strategy pins, and prior OOS artifacts remain preserved.

### Findings

- **CONFIRMED DESIGN LIMITATION:** registered fills are followed by `TradeSimulator.update` on the same candle. The full range can close a just-opened Trade. Stop-first resolves dual touches but does not establish event order. New tests characterize existing behavior only.
- **CONFIRMED error-handling defect under injected failure; natural trigger UNVERIFIED, not fixed:** `backtesting/backtester.py::Backtester._resize_for_actual_entry` mutates breakout quantity before `PositionManager.audit`; a broad `except Exception: pass` swallows audit failure and permits downstream processing with stale cost fields. Reproduction injected `RuntimeError("audit unavailable")`: observed `quantity_after=5.0`, `commission_after=4.0`, `slippage_after=2.0`, and one audit call, despite a cost calculator that would reprice the resized notional. The precise runtime consumer of `PositionManager.audit` failure was not reproduced. No production source was modified because a fail-closed refusal changes the fill decision; separate approval is required.
- **OOS provenance:** syntactic and chronological checks are present; cadence, session, and authenticity checks are not in the OOS row validator. Phase 17/19 artifacts report data hashes and acquisition metadata while also stating row-level venue identity absent. Those historical source bytes were not independently verified.
- **Walk-forward independence:** individual canonical train/test slices are adjacent and chronological by supplied list index; overlap is allowed when `step < test_size`, and aggregate sums then repeat overlapping fold outcomes. ML splitters accept caller purge/embargo values (zero default); their relation to every label horizon is not established. Complete experiment-history / final-test non-reuse remains unverified.
- **Expiry-squeeze:** the rule remains 101 completed 4-minute bars / 404 minutes. Against the cited 375-minute session, the owner decision is still required; no option was selected.
- **Prior failure set:** the Milestone 1 register remains intact: 43 Windows capture/recovery, 15 historical strategy identity, 1 Phase 33 artifact. None was rerun as part of this milestone; no new claim about those historical groups is made.

### Verification

Environment: Windows 10.0.19045 x64; CPython 3.12.10 x64; pytest 9.0.3. `BUILD_MANIFEST.sha256` had 2,756 entries before this milestone's additions. Canonical manifest write completed with 2,762 entries.

| Command | Result | Pytest duration |
|---|---|---:|
| `python -m pytest tests/test_intrabar_execution_semantics_m3.py -q` (final run after adding separate entry-bar stop/target and missing-range cases) | PASS — 9 passed | 1.98s |
| `python -m pytest tests/test_backtester.py tests/test_backtester_hardening.py tests/test_backtester_breakout.py tests/test_backtester_economics_wiring_66.py tests/test_trade_simulator.py tests/test_accounting_9q.py -q` | PASS — 59 passed | 4.41s |
| `python -m pytest tests/test_oos_execution_input_validation_phase1.py tests/test_oos_temporal_validation_phase1.py tests/test_oos_validation_18.py -q` | FAIL — 62 passed, 2 failed, 34 subtests passed. Failures: `TestStrategyIdentity.test_historical_pin_and_unregistered_identity_are_separate`; `TestStrategyIdentity.test_no_strategy_mutation_after_runs`. Current `strategy_core` is `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e`; historical expected value is `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. Pins unchanged. | 4.75s |
| `python -m pytest tests/test_market_data_12.py tests/test_phase203_market_data_validation.py tests/test_phase204_paper_data_quality_gate.py tests/test_candle_builder_concurrency_9q.py tests/test_candle_finality_phase1.py tests/test_candle_continuity_phase1.py tests/test_candle_session_gate_phase1.py tests/test_phase61_unified_continuity.py tests/test_phase60_continuity_lock.py tests/test_phase58_continuity.py tests/test_phase208_canonical_realtime_gate.py tests/test_verified_transport_replay_phase24.py -q` | PASS — 99 passed | 39.39s |
| `python -m pytest tests/test_walk_forward.py tests/test_walk_forward_9r.py tests/test_phase11f_walk_forward.py tests/test_quant_math_11b.py tests/test_feature_causality_9r.py tests/test_research_ml_9g.py -q` | PASS — 142 passed, 2 subtests passed | 5.69s |
| `python -m pytest tests/test_expiry_squeeze_recorder.py tests/test_expiry_squeeze_replay.py -q` | PASS — 16 passed | 2.53s |

All pytest commands above had a pristine snapshot guard at test start, with no added files and no restores. The earlier groups recorded 2,761 covered files; the final focused characterization rerun recorded 2,762 covered files after the final manifest refresh. The canonical full suite was not run. The Phase 33 builder was not run; the prior artifact difference remains historical evidence only.

### Changes and preservation

Milestone 3 added `tests/test_intrabar_execution_semantics_m3.py` and the new documents `INTRABAR_EXECUTION_SEMANTICS_AUDIT.md`, `WALK_FORWARD_INDEPENDENCE_AUDIT.md`, `OOS_DATASET_PROVENANCE_AND_INDEPENDENCE_AUDIT.md`, `MARKET_DATA_COMPLETENESS_CONTRACT_PROPOSAL.md`, and `EXPIRY_SQUEEZE_SESSION_BOUNDARY_OWNER_DECISION.md`. It additively updated this evidence report, the remediation roadmap, `WINDOWS_PLATFORM_CONTRACT_DECISION.md`, `PHASE33_ARTIFACT_COMPATIBILITY_ANALYSIS.md`, and SENSEX readiness. `BUILD_MANIFEST.sha256` was refreshed through its canonical generator. No application source, historical research artifact, strategy pin, or historical failure register was modified.

### Milestone 3 closeout

- External preservation snapshot: `C:\Users\Admin\Projects\quantengine-milestone3-preservation-20261123-194039`.
- Repository remained on `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`.
- Initial inventory: 0 staged, 78 modified tracked paths, 73 untracked files. Final inventory: 0 staged, 78 modified tracked paths, 79 untracked files. The six additional untracked paths are five new audit/proposal documents and one new characterization test.
- Preservation comparison: all 73 original untracked paths remain present. Five expected hash changes are additive edits to `PHASE33_ARTIFACT_COMPATIBILITY_ANALYSIS.md`, this evidence report, the remediation roadmap, the Windows platform decision, and SENSEX readiness. All 78 initially modified tracked paths remain present; only `BUILD_MANIFEST.sha256` changed hash during this milestone due to the canonical manifest refresh. The other 77 tracked worktree diffs are hash-identical to the initial snapshot.
- `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256`: exit 0, wrote 2,762 entries.
- `python scripts/generate_manifest.py --verify --strict`: exit 0, `MANIFEST_PASS (0 problems)`.
- `git diff --check`: exit 0, no output.
- Markdown relative-link check: 23 local links checked, no missing targets.
- Canonical full suite not run. Phase 33 builder not run. Historical strategy identity pins and OOS artifacts were not regenerated. No commit or push occurred.

**PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**  
**OOS INDEPENDENCE NOT ESTABLISHED.**  
**PR5 UNDECIDED — SHARED PORTFOLIO IMPLEMENTATION NOT AUTHORIZED.**  
**RUNTIME-POLICY IDENTITY NOT APPROVED.**  
**OS-CRASH / POWER-LOSS DURABILITY NOT ESTABLISHED.**

## Milestone 4 — cost integrity, fold overlap and OOS evidence gates

**Scope:** characterization tests and documentation only. No production source, cost defaults, risk thresholds, fold API, strategy identity, OOS artifact, shared portfolio, or execution behavior changed. No commit or push occurred.

### Findings

- `Backtester._resize_for_actual_entry` mutates quantity and related fields before audit/cost work, then swallows any exception. A duck-typed calculator raising before return is reproduced; the subsequent synthetic path can still fill with old cost fields. A real `PositionManager.audit` is pure and emits no audit record, so audit-sink failure was represented only by a raising test double. A natural exception from the built-in `CostSpec` on valid ordinary inputs was not demonstrated.
- A dust quantity after resize is refused by the simulator without creating a Trade, but the order was observed still `PENDING` with `valid=False`. The triggered next-open branch only recognizes its exact next bar and skips later bars, so this case is not retried there but also lacks an immediate terminal registry outcome.
- The same helper's successful path is also inconsistent at a second audit boundary: its initial allocation audit sees the order's setup `entry`, while `TradeSimulator.open_trade` later caps quantity using the actual entry. The passed costs are not recalculated after that second cap. Synthetic test: entry 100 → actual 115, risk 120, allocation cap 500, 1% cost; final quantity is approximately 500/115 while commission remains 5.52 instead of approximately 5.00 on final notional. Synthetic diagnostic only.
- Canonical `WalkForwardTester.run` accepts overlapping test blocks (`step < test_size`) and sums fold metrics. Synthetic test: 4 folds, 12 test exposures, 9 unique indexes, 3 repeated indexes, summed metric 96 versus unique-index sum 72. No performance inference is intended.
- `core/research/ml/split.py` defaults purge/embargo to zero and does not receive per-row label-end information. The Phase 11F/11G recorded 150/25 values cover stated feature and pending-order geometry, but structural exits have no demonstrated finite maximum holding period. Complete label/outcome boundary independence remains unverified.
- Read-only checks found local Phase 17 and Phase 19 cache canonical row digests equal the values in the artifacts. The existing quality checker found zero malformed/duplicate/out-of-order/missing-volume/invalid-OHLC/non-finite observations and zero one-minute gaps. This verifies those local rows against recorded digests and the stated cadence rule only; it does not authenticate source or establish complete experiment independence. Phase 17 is feasibility-only and did not run the fresh data through the strategy; its two-fill baseline is separate. Phase 18 and 19 document zero fresh/extended fills and completed trades. All remain `OOS_BLOCKED`.

### Verification evidence

Environment: Windows 10 build 19045 x64; CPython 3.12.10 x64; pytest 9.0.3. The repository snapshot guard checked 2,764 manifest entries during focused tests and reported `tree_pristine_at_session_start=true`, no test-added files, and no restores.

| Command | Result | Duration |
|---|---|---:|
| `python -m pytest tests/test_cost_resize_failure_m4.py tests/test_walkforward_overlap_m4.py -q` | PASS; 18 tests, 3 subtests; exit 0 | 4.26s |
| `python -m pytest tests/test_backtester.py tests/test_backtester_hardening.py tests/test_backtester_breakout.py tests/test_backtester_economics_wiring_66.py tests/test_trade_simulator.py tests/test_accounting_9q.py -q` | PASS; 59 tests; exit 0 | 6.22s |
| `python -m pytest tests/test_walk_forward.py tests/test_walk_forward_9r.py tests/test_phase11f_walk_forward.py tests/test_quant_math_11b.py tests/test_feature_causality_9r.py tests/test_research_ml_9g.py -q` | PASS; 142 tests, 2 subtests; exit 0 | 7.57s |
| `python -m pytest tests/test_oos_execution_input_validation_phase1.py tests/test_oos_temporal_validation_phase1.py tests/test_oos_validation_18.py -q` | FAIL; 62 passed, 2 failed, 34 subtests; exit 1. Exact nodes: `TestStrategyIdentity.test_historical_pin_and_unregistered_identity_are_separate`; `TestStrategyIdentity.test_no_strategy_mutation_after_runs`. Observed digest `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e`; recorded expected `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. Historical pins unchanged. | 6.60s |

An earlier first attempt of the new characterization module failed because its initial fixture used an unintended stop distance, the isolated method harness omitted the next-open helper, and a helper function was inadvertently named as a pytest test. Those test-only defects were corrected. One subsequent run passed the tests but exited 1 because the repository snapshot guard found the edited untracked tests did not yet match `BUILD_MANIFEST.sha256`; after canonical manifest refresh, the focused command above exited 0 with a pristine guard. No production behavior was changed.

The full canonical suite was **not run** in Milestone 4. The historical 5,499 passed / 67 skipped / 59 failed result is not a Milestone 4 result. Windows failures, identity failures, and the Phase 33 artifact discrepancy remain in their prior failure register; this milestone did not rerun them. Artifact builders were not run.

Phase 33 was handled separately: the three read-only tests passed (3 passed, 1.90s). The fourth `test_rerun_preserves_canonical_content` launches a builder whose output path is the frozen artifact; it was not run to avoid rewriting that artifact. Its checked-in SHA-256 remained `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`. The previous external-output compatibility finding remains inherited, not freshly reproduced.

### Preserved OOS identities

The checked-in artifact file SHA-256 values are: Phase 17 `2de23e5db8711895bb3050d08b2b88d6b052da2aa685c8a9d0516f70e688bb19`; Phase 18 `95cef0271ae746f26abe4a2661e270e573bdaeab746ba1483ae64d23cf63fdd2`; Phase 19 `95537d42d1459f51559c7a02fea27e68fe69e59a9ec0a2d0933238c572ad2be3`. Their exact details and local-cache hashes are in [the M4 OOS evidence contract](OOS_EVIDENCE_CONTRACT_AND_ARTIFACT_ASSESSMENT_M4.md). No historical artifacts were rewritten.

### M4 files and status

New test-only files: `tests/test_cost_resize_failure_m4.py`, `tests/test_walkforward_overlap_m4.py`. New reports: [cost failure analysis](COST_RESIZE_AND_AUDIT_FAILURE_ANALYSIS_M4.md), [cost policy choices](COST_FAILURE_POLICY_DECISION_M4.md), [walk-forward overlap](WALK_FORWARD_OVERLAP_AND_AGGREGATION_AUDIT_M4.md), [purge/embargo horizon](PURGE_EMBARGO_LABEL_HORIZON_AUDIT_M4.md), and [OOS evidence contract](OOS_EVIDENCE_CONTRACT_AND_ARTIFACT_ASSESSMENT_M4.md). This report, the current-state audit, remediation roadmap and [Phase 33 compatibility analysis](PHASE33_ARTIFACT_COMPATIBILITY_ANALYSIS.md) received additive M4 sections.

**COST REMEDIATION: OWNER DECISION REQUIRED; NOT IMPLEMENTED.**  
**OVERLAPPING WALK-FORWARD AGGREGATION: CONFIRMED DESIGN LIMITATION; POLICY NOT SELECTED.**  
**OOS INDEPENDENCE NOT ESTABLISHED. NO EDGE ESTABLISHED.**  
**PAPER / RESEARCH ONLY — LIVE NO-GO. PR5 UNDECIDED. RUNTIME-POLICY IDENTITY NOT APPROVED. OS-CRASH / POWER-LOSS DURABILITY NOT ESTABLISHED.**

### M4 preservation and repository state

Repository remained at `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`, branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`. Initial saved state: 0 staged, 78 modified tracked paths, 79 untracked files. Final state after the M4 reports/tests: 0 staged, 78 modified tracked paths, 86 untracked files. The original 79 untracked files are all present; four existing untracked audit documents have intentional additive updates. Seven paths are new since the M4 baseline: the two M4 characterization tests and five M4 audit/decision documents. No initial modified tracked path disappeared; only `BUILD_MANIFEST.sha256` has a changed content hash compared with the initial M4 snapshot.

External snapshots: initial M4 preservation record `C:\Users\Admin\Projects\quantengine-milestone4-preservation-20261123-201500`; supplemental full state after M4 reports/tests `C:\Users\Admin\Projects\quantengine-milestone4-followup-preservation-20261123-202624`. The initial snapshot contains status, staged/unstaged patches, path/hash inventories and copied initial untracked files. The supplemental snapshot contains the complete 86-file untracked inventory and copies, all current tracked hashes, patches and environment details. No commit or push occurred.

See [intrabar semantics](INTRABAR_EXECUTION_SEMANTICS_AUDIT.md), [walk-forward independence](WALK_FORWARD_INDEPENDENCE_AUDIT.md), [OOS provenance](OOS_DATASET_PROVENANCE_AND_INDEPENDENCE_AUDIT.md), [data completeness proposal](MARKET_DATA_COMPLETENESS_CONTRACT_PROPOSAL.md), and [expiry-squeeze decision request](EXPIRY_SQUEEZE_SESSION_BOUNDARY_OWNER_DECISION.md).

## Milestone 5 — owner decision readiness

Fresh focused characterization on the unchanged source: `python -m pytest tests/test_cost_resize_failure_m4.py -q` passed 14 tests and 3 subtests (4.34s wall), and `python -m pytest tests/test_walk_forward.py tests/test_walkforward_overlap_m4.py -q` passed 10 tests and 2 subtests (4.42s wall). Both snapshot guards reported 2,769 covered files, no test-added files/restores, and a pristine start. Source review confirms the actual-entry cap can reduce Trade quantity after costs were computed, and `current_trade` is assigned before simulator persistence; ambiguous post-mutation failure must not be classified as proven no-fill. Walk-forward accepts overlap and sums fold exposures; per-fold state reset is caller-defined. Decision alternatives, impact, purge/embargo evidence gaps, OOS evidence boundaries and Phase 33 migration controls are in [Milestone 5 owner decision readiness](MILESTONE5_OWNER_DECISION_READINESS.md).

Milestone 5 changed documentation only: the new decision-readiness report and additive supplements to this evidence report, the current-state audit and remediation roadmap. No source, test, cost default, fold arithmetic, historical pin, artifact, or research result changed. The canonical full suite, OOS identity tests and Phase 33 builder/tests were not run. No commit or push occurred. OOS independence and edge remain unestablished.

## Milestone 6 — cost, folds, and outcome boundaries

Milestone 6 focused results on the final changed tree: cost/backtester/accounting group 95 passed and 13 subtests (5.70s); walk-forward group 81 passed and 2 subtests (3.53s); outcome/ML/OOS group 140 passed (8.32s). `tests/test_oos_validation_18.py` produced 41 passed, 2 failed, 34 subtests (3.40s): the historical identity node IDs still observe `strategy_core` digest `a6267624…` versus pinned `f79aa68f…`. The separately rerun frozen strategy-hash test also fails with that mismatch. No pins were changed. The full canonical suite and Phase 33 artifact builder/tests were not run. See [Milestone 6 remediation](MILESTONE6_COST_AND_RESEARCH_INTEGRITY_REMEDIATION.md) for implementation boundaries and final verification.

## Milestone 7 — adversarial integration audit

Fresh focused results: cost/backtester/accounting 95 passed/13 subtests; walk-forward 81 passed/2 subtests; outcome/ML/OOS 140 passed; PAPER/order/simulator/accounting 64 passed. `tests/test_oos_validation_18.py` remains 41 passed/2 historical identity failures/34 subtests, and the frozen strategy hash test remains failed with observed `a6267624…` versus expected `f79aa68f…`. Three read-only Phase 33 checks passed; artifact SHA remained `D5CB5F8B…69E1C4`. Adversarial probes found false independent-fold certification with shared runner state, empty-split and malformed-completion certification issues, incomplete OOS interval propagation, and an inconsistent partial fill-link state. Full suite was not run because it contains canonical artifact-writing tests prohibited by this audit. Exact evidence and findings are in [Milestone 7 audit](MILESTONE7_M6_ADVERSARIAL_INTEGRATION_AUDIT.md). No source/test changes, pin rewrites, artifact writes, commit, or push occurred.

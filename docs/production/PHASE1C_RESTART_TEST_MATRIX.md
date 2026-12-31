# Phase 1C — Restart and Ownership Test Matrix

All commands below ran only in the disposable validation copy `C:\Users\Admin\Projects\quantengine-phase1b-validation-20261125-211000`. The authentic checkout was not used to execute pytest. The copy's session guard reported a pristine tree, zero restoration actions, and no test-created files.

The persisted-state no-store and instrument-mismatch pre-fix reproductions below are inherited Phase 1C baseline evidence from the preceding verification run. The duplicate-closed-ledger red/green reproduction and final 47-test combined run are fresh evidence for this matrix follow-up.

## Focused evidence

| Scenario | Test | Expected behavior | Observed result | Status |
|---|---|---|---|---|
| Persisted PAPER trade restores from SQLite | `test_fill_is_captured_and_restored_from_sqlite` | Same Trade ID and completed-bar count restore | Covered in combined lifecycle/store run | PASS |
| Strategy A trade, restart with B | `test_phase1c_strategy_a_trade_survives_b_restart_and_b_cannot_manage` | Preserve A identity and historical definition/policy capture; halt B before candle management | Trade snapshot remained byte-equivalent as a decoded mapping; B received the lifecycle operator-resolution error; current A versions did not replace old references | PASS |
| Strategy A definition and policy upgrade | Same test | Existing Trade stays on definition v1.0.0/policy v2 while manager reload has newer values | Old Trade/capture preserved; manager exposed new definition/policy for later activity | PASS |
| Repeated restore | Same test | No second logical Trade or closed-ledger entry | Calling `restore` again while open retained the same Trade; after close, another restore retained one entry in each registry | PASS after duplicate-append correction |
| Owning A resumes and closes | Same test | Existing owner continues through established target path | Closed Trade retained A identity and original version/capture references | PASS |
| Same symbol, different instrument ID | `test_phase1c_restore_rejects_same_symbol_different_instrument_identity` | Reject conflict and preserve database record | Inherited Phase 1C pre-fix test failed with “DID NOT RAISE”; after the scope check it raised `LifecycleConflict`, and stored Trade ID remained present | PASS after fix |
| Simulator JSON state without lifecycle store | `test_persisted_simulator_state_requires_lifecycle_authority` | Refuse state lacking linked policy provenance | Pre-fix test failed because constructor accepted it; after guard it is rejected | PASS after fix |
| Preloaded Trade without lifecycle store | `test_preloaded_trade_requires_lifecycle_authority` | Refuse unlinked preloaded state | Constructor now rejects it | PASS after fix |
| Normal refusal and SQLite lifecycle linkage | Existing refusal tests in H3/store modules | Terminalize known no-fill consistently | Combined suite passed | PASS |
| Existing lifecycle store validations | `tests/test_paper_policy_lifecycle_store.py` | Reject missing/mismatched lifecycle, policy and trade references | Included in combined suite | PASS |
| Process exits before SQLite commit | `test_process_crash_before_commit_rolls_back_uncommitted_record` | Uncommitted row is absent after reopen | Included in combined suite; child process calls `os._exit(73)` before commit | PASS for this store-level scenario |
| Process exits after candle start is committed | `test_process_crash_after_candle_start_requires_operator_resolution` | Reopen blocks recovery and retry | Included in combined suite; child process calls `os._exit(74)` after start write | PASS for this store-level scenario |

## Commands and results

| Command (working directory: disposable copy) | Exit | Result | Safety observations |
|---|---:|---|---|
| `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` | 0 | Wrote isolated-copy manifest with 2,793 entries | Copy only; manifest regenerated so the test guard could verify synchronized files. |
| `python scripts/generate_manifest.py --verify --strict` | 0 | `MANIFEST_PASS (0 problems)` | Copy only. |
| `python -m pytest tests/test_paper_runtime_h3_lifecycle.py::test_persisted_simulator_state_requires_lifecycle_authority -q --tb=short` | 1 | No tests ran; node was missing the unittest class qualifier | Command typo; no test body executed. |
| `python -m pytest tests/test_paper_runtime_h3_lifecycle.py::TestPaperRuntimeH3Lifecycle::test_persisted_simulator_state_requires_lifecycle_authority -q --tb=short` | 1 | Inherited pre-fix reproduction: assertion failed because `ValueError` was not raised | Baseline `paper_runtime.py` copied from the Phase 1C preservation snapshot; prior guard reported pristine tree and zero restores. The post-fix test is included in the fresh combined run below. |
| `python -m pytest tests/test_paper_runtime_h3_lifecycle.py::test_phase1c_strategy_a_trade_survives_b_restart_and_b_cannot_manage -q --tb=short` | 1 | Pre-fix repeated-closed-ledger reproduction: expected 1 engine registry entry, observed 2 | Guard reported one test, pristine tree, zero restores. |
| Same duplicate-ledger node | 0 | 1 passed in 2.88s | Post-fix; no duplicate engine/simulator registry entry. |
| `python -m pytest tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py -q --tb=short` | 0 | 47 passed, 6 subtests passed in 37.06s | Final post-fix run; guard: 2,793 covered files, no additions/restores/problems, pristine tree. |

The combined run includes the two new direct guards and the Strategy A/B and instrument-scope tests. No full canonical suite was run. No live route, broker, credential, frozen OOS evaluation or Phase 33 builder was invoked.

## Not tested

- Process termination between TradeSimulator mutation and SQLite persistence, power loss, filesystem fault injection, or OS-crash recovery. The two narrow store-level process-exit tests above do not cover that handoff.
- Cross-process concurrent restore or duplicate writers.
- A database whose strategy definition archive has been deleted while Trade and capture rows remain consistent.
- Low-level arbitrary calls to `TradeSimulator.update` or `request_exit` that bypass the supported PAPER runtime.
- Every repository test suite or every production application startup configuration.

These are not implied to pass by the focused results.

## Required conflict matrix coverage

The following requirements were not individually exercised by the Phase 1C focused suite. They are listed so untested behavior is not mistaken for a verified property.

| Scenario | Required behavior | Phase 1C evidence/status |
|---|---|---|
| Current pipeline A, persisted Trade A | Restore with A ownership | Tested by `test_phase1c_strategy_a_trade_survives_b_restart_and_b_cannot_manage` on SQLite path. |
| Current pipeline B, persisted Trade A | Restore A and block B management | Tested by same scenario; B candle crosses stop and target but is blocked before management. |
| Definition/policy upgraded after open | Historical Trade retains prior references | Tested in same scenario; current manager has newer versions while old Trade/capture stays unchanged. |
| Missing strategy ID, definition version, or policy capture | Fail closed without substitution; preserve record | Store validation paths were inspected; each separate corruption case was not run in Phase 1C. **NOT VERIFIED by a new Phase 1C test.** |
| Invalid strategy ID or partially populated identity | Reject/quarantine without ownership inference | Existing store validation inspected; Phase 1C did not inject every malformed variant. **PARTIALLY VERIFIED.** |
| Contradictory strategy references | Reject safely | Strategy-to-capture and version equality checks are present in `PaperLifecycleStore.load_state`; all contradiction combinations were not separately tested. **PARTIALLY VERIFIED.** |
| Duplicate trade ID or duplicate restore | Detect duplicate; no second logical Trade | Open and closed repeated restore are now tested; database duplicate-row corruption and cross-store ID collisions were not. **PARTIALLY VERIFIED.** |
| Registry definition changes or strategy disabled/unavailable | Preserve historical owner; block unauthorized new activity | Version update is tested. Disable/unavailable behavior and missing version archive were not simulated. **NOT VERIFIED.** |
| Strategy B manually changes stop, target, closes, adopts or replaces capture | Reject cross-owner operation | B's runtime candle is blocked before management. There are no manual mutation endpoints found in inspected API routes. Direct low-level simulator calls do not carry actor identity. Each hypothetical direct operation was not individually tested. **PARTIALLY VERIFIED.** |
| Same symbol with different instrument ID | Reject and preserve record | Reproduced before fix and passes after fix in `test_phase1c_restore_rejects_same_symbol_different_instrument_identity`. |
| Scope mismatch, missing canonical identity, or conflicting in-memory Trade | Fail closed without reassignment | Source checks exist; only the same-symbol/different-instrument case was newly reproduced. **PARTIALLY VERIFIED.** |
| Repeated restart | Preserve same ownership and identity | One store restore under B followed by a separate restore under A, repeated open restore, and repeated closed-ledger restore passed; multi-cycle process restart was not looped. **PARTIALLY VERIFIED.** |
| Process kill before commit / after durable candle start | Roll back uncommitted row / require operator resolution | `test_process_crash_before_commit_rolls_back_uncommitted_record` and `test_process_crash_after_candle_start_requires_operator_resolution` ran in combined suite. **TESTED AND PASSING for these two narrow store cases.** |
| Process interruption during simulator-to-store handoff, OS crash, power loss | No false durability claim | Not tested; reserved for separately authorized Phase 1D. **NOT VERIFIED.** |

The addendum's final invariant was truncated after “Invariant I — Missing”; no unseen requirement is inferred here.

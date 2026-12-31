# Phase 1C — Final Report

**Verdict: PARTIAL PASS — Some criteria satisfied; remaining gaps documented.**

The focused normal restart scenario is verified for a configured SQLite lifecycle store. A Strategy A Trade restored while Strategy B is configured remains Strategy A's Trade and is blocked from B's management path. Three concrete lifecycle issues have now been reproduced and corrected: instrument-scope mismatch during restore, persisted/preloaded simulator Trade state without linked lifecycle provenance, and duplicate closed-ledger entries after repeated restore.

This does not establish universal restart durability, OS-crash or power-loss recovery, or complete repository-wide management isolation.

## Critical scenario

| Acceptance item | Result | Evidence boundary |
|---|---|---|
| Strategy A opened the Trade | PASS | Isolated H3 lifecycle test opens through `PaperRuntime`, registry, broker engine and simulator. |
| Application restarted with Strategy B configured | PASS | New runtime and pipeline instance use Strategy B with the same SQLite lifecycle store. |
| Restored Trade retained Strategy A identity | PASS | Trade snapshot equality and strategy/version/capture assertions. |
| Strategy B was prevented from managing Strategy A Trade | PASS | Lifecycle halt occurs at restore; B's candle is rejected before pipeline and simulator management. |
| Historical definition and policy versions remained intact | PASS for exercised version-upgrade case | Trade retains original definition version, policy version and capture after current definition/policy update and policy-manager reload. |
| Repeated closed-ledger restore avoids duplicates | PASS after correction | Pre-fix reproduction produced engine registry count 2; corrected code preserves one entry in both engine and simulator registries. |
| Same-symbol wrong-instrument restore | PASS after fix | Mismatched canonical instrument identity raises `LifecycleConflict`; persisted evidence remains. |
| Persisted/preloaded state without lifecycle provenance | PASS after fix | `PaperRuntime` constructor refuses state path or current Trade without lifecycle store. |

## Repository and preservation

- Authentic repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`
- Branch: `codex/production-hardening-next`
- HEAD: `501014b59ce2d325846eb751ea2d407a42f5a49f` (unchanged)
- Phase 1C pre-edit snapshot: `C:\Users\Admin\Projects\quantengine-phase1c-preservation-20261126-005838`
- Durable-identity matrix task snapshot: `C:\Users\Admin\Projects\quantengine-phase1c-matrix-preservation-20261126-014123`
- Prior Phase 1B snapshot: `C:\Users\Admin\Projects\quantengine-phase1b-preservation-20261125-203000`
- Disposable validation copy: `C:\Users\Admin\Projects\quantengine-phase1b-validation-20261125-211000`

At the original Phase 1C preservation snapshot, the checkout had 0 staged paths, 98 modified tracked paths and 110 untracked files. At the matrix-task snapshot, it had 0 staged, 98 modified tracked and 115 untracked files. Current branch and HEAD remain unchanged; the matrix task's final counts and full hash comparison are recorded in its closeout. The Phase 1C documents were already part of the pre-existing untracked worktree before the matrix task. No unrelated path was changed.

The copied saved policy configuration and identity-sensitive files were not edited by Phase 1C. No commit or push occurred.

For the durable-identity matrix follow-up, the architecture, restart test matrix, failure/gap report and this final report were amended; `PHASE1C_TRADE_OWNERSHIP_RULES.md` was left unchanged because the new evidence did not require a correction there.

## Implementation changes

1. `core/runtime/paper_lifecycle_coordinator.py`
   - Validates persisted Trade canonical instrument identity against runtime exchange, instrument ID, symbol and timeframe on restore.
   - Rechecks open Trade and candle scope before management; rejects order scope mismatch before route/fill.
   - Makes repeated restore idempotent for an already-loaded closed-trade ledger.
   - Keeps stored Trade history intact on conflict.
2. `core/runtime/paper_runtime.py`
   - Refuses persisted simulator JSON state or a preloaded Trade when no linked lifecycle store is supplied.
3. `tests/test_paper_runtime_h3_lifecycle.py`
   - Adds Strategy A/B version/capture restart and ownership test, wrong-instrument restore test, no-lifecycle-store guards, and repeated-closed-ledger assertion.
4. Five Phase 1C documents under `docs/production/`.
5. `BUILD_MANIFEST.sha256` refreshed only with the canonical generator because files were added.

No strategy RR, initial risk, target, trailing-stop, opposite-signal, historical policy or live execution behavior was changed. No portfolio/shared capital implementation was performed.

## Test evidence

All pytest commands ran in the disposable validation copy; none ran in the authentic dirty checkout.

- Pre-fix reproduction: `python -m pytest tests/test_paper_runtime_h3_lifecycle.py::TestPaperRuntimeH3Lifecycle::test_persisted_simulator_state_requires_lifecycle_authority -q --tb=short` — **1 failed as expected** (`ValueError not raised`) against the Phase 1C snapshot's pre-fix `paper_runtime.py`.
- Pre-fix duplicate-ledger reproduction: `python -m pytest tests/test_paper_runtime_h3_lifecycle.py::test_phase1c_strategy_a_trade_survives_b_restart_and_b_cannot_manage -q --tb=short` — **1 failed**; re-restoring the closed Trade raised engine registry count from 1 to 2.
- Post-fix duplicate-ledger test: same command — **1 passed in 2.88s, exit 0**.
- Post-fix lifecycle/store group: `python -m pytest tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py -q --tb=short` — **47 passed, 6 subtests passed, 37.06s, exit 0**. This includes the two store-level `os._exit` process tests. Guard: 2,793 covered files; no additions, restores or start problems; pristine tree.
- The same command's initially attempted node without its unittest class qualifier collected no tests (exit 1); this command error is disclosed in `PHASE1C_RESTART_TEST_MATRIX.md`.
- Isolated copy strict manifest verification: **2,793 entries, 0 problems** before the post-fix run.

The full canonical suite was not run. API ownership, OS-crash/power-loss durability, interruption between simulator mutation and lifecycle persistence, concurrent process recovery, and every possible low-level in-process simulator caller were not tested. Two narrow store-level process termination scenarios did run and pass: before commit and after committed candle-start state.

## Remaining risks and phase boundary

- `RealTimeEngine.lifecycle_store_dir` remains optional. A runtime without lifecycle storage does not provide restart restoration; persisted or preloaded Trade state without that authority now fails closed at `PaperRuntime` construction.
- Policy capture integrity is relational/application-validated, not cryptographic. No signature, content hash, or hash-chained event ledger exists.
- Exact historical strategy definitions are referenced by version but not independently required from the active registry on restore. The persisted policy capture and Trade values remain unchanged; unavailability of historical definition code was not simulated.
- Low-level `TradeSimulator.update` and `request_exit` have no actor identity argument. Supported PAPER runtime management checks ownership first, but arbitrary code bypassing that route is outside the verified boundary.
- Conflict preservation is implemented by refusal without deletion; there is no separate quarantine subsystem or operator resolution interface.
- OS-crash/power-loss durability, interrupted simulator-to-SQLite handoff recovery, and external portfolio reservation recovery remain Phase 1D concerns.
- Historical strategy identity/digest discrepancy and frozen research limitations remain unresolved and were not altered.

## Safety classification

**PAPER / RESEARCH ONLY — LIVE NO-GO.**<br>
**NO EDGE ESTABLISHED.**<br>
**OS-CRASH / POWER-LOSS DURABILITY NOT ESTABLISHED.**<br>
**No strategy was activated, no target was saved, no broker route was exercised, and no commit or push occurred.**

## Recommendation

Close Phase 1C as a **partial pass** for the tested SQLite lifecycle path, with the three reproduced lifecycle gaps corrected. Before claiming restart integrity beyond this path, require a separate Phase 1D authorization for interrupted-write reconciliation, durable halt state and recovery behavior. Do not proceed to Phase 2 or live-readiness work under this evidence.

# Order Lifecycle and Restart Safety — Milestone 2

**Date:** 2026-11-20  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Starting and ending HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f` (working-tree changes are uncommitted)  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Scope and decision

Milestone 2 review traced broker startup, live order routing, acknowledgement classification, position sync, reconciliation snapshots, and existing crash/recovery tests. It confirmed a high-severity restart gap and added a narrow fail-closed guard. It did not add a full order-state machine or claim complete live restart recovery.

The broker snapshot stores an open position/order summary, but `BrokerEngine` starts with `_live_trade`, `_last_intent`, and `_open_order_id` empty. Before this change, `Reconciler.startup_check()` could compare a persisted active snapshot with exchange positions and return a matching verdict. `run_candle()` then called `_route()` before `_sync_live()`. With no restored in-memory `current_trade`, a fresh pipeline intent could be routed before the engine observed existing exposure.

## Change made

`core/live/reconciler.py` now treats a snapshot with `in_position=true` or a non-empty `open_order_id` as `STARTUP_RECOVERY_REQUIRED` and raises the reconciliation halt before routing. It does not claim to restore an incomplete snapshot. The generic `resolve(note)` method cannot clear this special halt, because the broker has no supported state-rehydration path; an operator note alone is not proof that the missing order/position state has been restored.

Live order confirmation now waits for the position feed to provide actual quantity and average entry. A `filled` label from placement or fetch no longer completes the local trade mirror by itself. The broker compares observed side and absolute position size with the routed intent, then copies the observed size and entry into its live trade mirror. Only an exact side/quantity match may transition the registered order to FILLED. A smaller position is recorded as PARTIAL, its actual open size and entry are retained, and new routing halts; an invalid, wrong-side, or oversized position is UNKNOWN and halts. `OrderRegistry` represents PARTIAL as a non-terminal live state and permits only PENDING or PARTIAL to progress to FILLED. The paper/backtest simulator remains all-or-nothing.

`tests/test_execution_ack_12.py` adds a restart regression that writes a non-flat snapshot, sends one candle containing an otherwise valid order intent, and verifies the executor receives zero order calls. It also verifies generic note-based resolution is refused and later candles still produce zero order calls. Fill tests cover venue average entry differing from requested entry, partial visible exposure, wrong-side exposure, and fetched `filled` labels without position economics.

Existing recovery tests that had treated an active broker snapshot as resumable now expect `STARTUP_RECOVERY_REQUIRED`; the crash-drill fixture now distinguishes a flat snapshot from a live working-order snapshot. These expectations preserve, and make explicit, the fail-closed contract. No security assertion was removed or weakened.

This intentionally narrows behavior: a restarted live broker with a persisted position or working order now remains halted until a separately designed recovery procedure exists. It is not a complete order or position recovery solution.

## Verification

Focused command:

```text
python -m pytest tests/test_execution_ack_12.py tests/test_broker_engine.py tests/test_execution_lifecycle.py tests/test_order_lifecycle_phase26.py tests/test_phase198_durable_recovery.py tests/test_reconciler_snapshot_durability_phase7.py tests/test_phase192_reconciliation_adversarial.py tests/test_phase191_crash_recovery.py -q
```

Order lifecycle/recovery regression command result after canonical manifest regeneration: **123 passed, 14 subtests passed**, exit 0, 84.63s. The session snapshot guard reported 2,692 covered files, no start problems, and a pristine start tree.

The canonical full suite was also run on Windows with `python -m pytest tests/ -q`; preserved output is `C:\Users\Admin\Projects\quantengine-baseline-logs\milestone2-full-suite.txt`. That completed run reported **5,333 passed, 47 failed, 67 skipped, 462 subtests passed, and 2 warnings** in 37m43. It had no snapshot-guard start problems. The failures were 43 Phase206/207 Windows fail-closed capture failures plus four existing startup-recovery tests whose old expectation was that active snapshots resume (`test_snapshot_match_arms`, `test_snapshot_open_but_exchange_flat_halts`, `test_drill_matrix`, and `test_restart_match_resumes_without_halt`). The four expectations were updated to the explicit active-state recovery halt; the 43 Windows platform failures remain unresolved. The full suite has not been rerun after those test expectation updates.

After updating the recovery expectations, the directly affected group (`test_stage4_paper_certification.py::TestCrashDrills::test_drill_matrix`, `test_hardening_stage123.py`, and `test_verified_corrections_phase4.py`) completed with **60 passed**, exit 0, 82.41s; snapshot guard clean. A broader lifecycle/recovery selection completed with **247 collected, 246 passed and 1 failure** solely because the crash-drill test referenced the helper's `journal_open` local in the caller; that test fixture was corrected to return an explicit boolean, then the affected 60-test group passed. The 247-test aggregate was not rerun after the fixture correction.

`python scripts/generate_manifest.py --verify --strict` passed with `MANIFEST_PASS (0 problems)` after the changed source, tests, and this report were included by the canonical writer.

An earlier focused run before manifest refresh reported all tests passing but exited nonzero because the snapshot guard detected the intended source/test edits against the old manifest. The manifest was regenerated through the canonical script and the full focused set above then completed successfully.

## Remaining Phase B work

This guard closes the immediate duplicate-route window at startup, while leaving these requirements open:

- Rehydrate, or explicitly reconcile and safely release, working orders, partial fills, open positions, trailing state, and accounting after restart.
- Establish a complete deterministic transition matrix for late fills after cancel, duplicate/out-of-order fill events, timeouts after submission, and exchange/local conflicts in the production broker path.
- Reconcile accumulated fill quantity separately from current net position quantity when the venue reports intervening reductions, multiple fills, or concurrent position changes. The current check is deliberately limited to a single netted position matching one routed intent.
- Define cancellation and terminal transitions for partially filled orders, preserving cumulative fill evidence while remaining quantity is cancelled or expires.
- Define how an operator may recover from `STARTUP_RECOVERY_REQUIRED` without discarding evidence or enabling new routing from incomplete local state.

These remain P1. No assertion or existing security behavior was weakened. No live/testnet credentials or network order path was used. The added test uses a local temporary fixture and a fake executor.

## Change inventory

- `core/live/reconciler.py` — block automatic routing and generic note-based resolution when a persisted live position/order lacks in-memory rehydration.
- `core/live/broker_engine.py` — defer fill completion until observed side, quantity, and average entry are checked; retain observed partial exposure and fail closed on mismatch.
- `core/execution/order_registry.py` — represent live partial orders as non-terminal and permit verified completion from PARTIAL.
- `tests/test_execution_ack_12.py` — cover restart duplicate routing, actual fill economics, partial/wrong-side exposure, and fetch labels without position evidence.
- `tests/test_hardening_stage123.py`, `tests/test_stage4_paper_certification.py`, `tests/test_verified_corrections_phase4.py` — expect active broker snapshots to remain halted until recovery exists; keep flat snapshot reconciliation and paper replay checks distinct.
- `docs/production/ORDER_LIFECYCLE_MILESTONE_2.md` — record evidence and remaining requirements.
- `BUILD_MANIFEST.sha256` — regenerated through `scripts/generate_manifest.py`.

No commit or push was made. Application behavior changed only by fail-closing the unsupported active-state restart path. PAPER mode behavior and the POSIX capture implementation were not changed. Windows capture remains fail-closed.

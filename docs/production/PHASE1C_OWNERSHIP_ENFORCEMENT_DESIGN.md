# Phase 1C — Ownership Enforcement Design

**Status: DESIGN ONLY — no simulator contract or management behavior changed.**

## Current boundary

In the supported PAPER lifecycle path, `PaperRuntimeLifecycle.restore` loads authoritative store state, validates instrument identity, and compares the restored Trade's `strategy_id` with the currently configured pipeline identity. A mismatch leaves the stored Trade under its original identity and sets an in-memory halt. `before_pipeline` repeats instrument and strategy checks before pipeline processing and simulator candle management. `before_route` requires the registry-owned order and matching policy capture identity/version; `route_authorized` permits only that registered pending order. `after_route` verifies the filled order is linked to the current Trade, and `PaperLifecycleStore.load_state` cross-checks persisted Trade/policy identity.

The protection is path-specific. `TradeSimulator.update(candle)` and `TradeSimulator.request_exit(timestamp, exit_price, reason)` have no requesting strategy argument. They operate on `current_trade`; `_close_trade` mutates and records the current Trade. Direct calls to these lower-level methods cannot distinguish a Strategy A caller from Strategy B. This does not show that supported coordinator paths allow B to manage A; it shows that a lower-level boundary alone cannot enforce requester ownership.

## Operation matrix

| Operation | Entry point | Requesting strategy identity | Ownership validation | Can bypass coordinator? | Test evidence | Status |
|---|---|---|---|---|---|---|
| Restore open Trade | `PaperRuntimeLifecycle.restore` | Current pipeline ID compared with stored Trade ID | Stored owner is validated; mismatch halts without reassignment | Direct `TradeSimulator.restore_trade_state(raw)` is callable without coordinator; `PaperRuntime` rejects preloaded/persisted state when lifecycle store is absent | `test_phase1c_strategy_a_trade_survives_b_restart_and_b_cannot_manage`; `test_restart_with_changed_pipeline_identity_preserves_owner_and_blocks`; no-store tests in `tests/test_paper_runtime_h3_lifecycle.py` | PARTIAL |
| Candle/position update | `BrokerEngine.run_candle` → PAPER lifecycle hooks → `TradeSimulator.update` | Pipeline context identity | Coordinator checks owner and instrument before pipeline; lower simulator update accepts candle only | Yes, direct simulator use | Strategy A/B restart test blocks B before management; direct requester mismatch is not representable at simulator API | PARTIAL |
| Stop update | `TradeSimulator._apply_trailing` via `update` | None at simulator method boundary | Supported PAPER protection occurs before `update`; trailing logic itself only sees Trade/candle | Yes | Lifecycle management block is tested; a direct cross-strategy stop-change test is not present | PARTIAL |
| Target update | No separate public target setter found; target is read by `update` | None in simulator | Supported coordinator blocks mismatched pipeline before update. Direct dataclass mutation can alter target | Yes, in-process object reference | No direct A/B target mutation test found | UNVERIFIED |
| Explicit exit request | `TradeSimulator.request_exit` and caller in `BrokerEngine` opposite-signal path | No requester argument in simulator API; broker path has pipeline/call context | Supported BrokerEngine path performs its existing pipeline decisions; coordinator blocks mismatched current owner before candle work | Yes, direct simulator call | `test_opposite_signal_does_not_exit_canonical_paper_trade`; no direct unauthorized requester test | PARTIAL |
| Close at stop/target | `TradeSimulator.update` → `_close_trade` | None at simulator boundary | Supported PAPER coordinator precondition; no identity argument at close choke point | Yes | A/B test closes under A after restore; no direct simulator B-close test | PARTIAL |
| Trade status/quantity mutation | `Trade` mutable dataclass; simulator writes status on close; no general ownership API | None in the object itself | Validation is at runtime coordinator/store boundaries, not per field assignment | Yes, direct object access | No general mutation guard test | UNVERIFIED |
| Persist lifecycle state | `PaperLifecycleStore.finish_order` / `finish_candle` | Store receives snapshots and linked IDs, not caller identity | SQL constraints and ledger checks validate record relationships; no caller identity/capability argument | Store API is directly callable by code with the object | Store consistency/failure tests in `tests/test_paper_policy_lifecycle_store.py` | PARTIAL |
| Route order | `PaperRuntimeLifecycle.before_route` / `BrokerEngine._route` | Registered order and captured policy | Requires registered object, policy strategy/version match and lifecycle authorization | The supported runtime injects coordinator; standalone BrokerEngine/simulator configurations are separate | Lifecycle refusal and fill tests; no live route exercised | PARTIAL |

“Can bypass coordinator” describes callable lower-level APIs, not authorization to use them in production. No live-route behavior is assessed by this design.

## Minimal safe design boundary

The narrowest candidate is a controlled PAPER management facade that accepts a requester strategy identity and a Trade identity, verifies the persisted owner and instrument, then calls private/internal simulator mutation operations. The supported coordinator would be the only holder of that capability. This can preserve existing simulation algorithms while making the ownership check inseparable from PAPER operations.

Alternative: require requester identity on public simulator mutation methods (`update`, `request_exit`, and any future stop/target/close operation). This is more explicit but affects backtesting, test fixtures, standalone simulator clients and other callers. If the simulator remains a cross-mode abstraction, PAPER-specific ownership should not accidentally become a new universal strategy policy.

Neither option protects a `Trade` object that arbitrary code can mutate directly if the object is exposed. A controlled facade therefore needs an API/caller inventory and a rule about whether mutable Trade references may escape.

## Failure behavior and migration

- Missing, malformed or conflicting stored owner: reject restore/management, preserve records, provide a diagnostic; never substitute the current pipeline ID.
- Requester identity absent: fail closed at the selected PAPER management boundary.
- Stale runtime or conflicting active owner: require a durable lease/fencing decision; the present in-memory halt is not a cross-process lock.
- Compatibility: update all callers/tests deliberately. Do not silently add a default requester ID or infer it from symbol/display name.
- Persistence: a facade does not make state changes and SQLite commits atomic; see the lifecycle failure-mode design.

## Proposed tests (not run)

Exercise A versus B for stop, target, exit, close, adoption/restore and policy-capture replacement through every public supported entry point. Invoke lower-level APIs with no identity to ensure the chosen boundary cannot be bypassed. Exercise two simultaneously alive runtimes against one store to test fencing. Test that rejected operations leave both Trade and stored evidence unchanged. Include backtest callers in compatibility regression tests.

No method signatures or runtime behavior were changed. No owner decision is requested on trade policy; implementation requires separate authorization after the management boundary and legacy caller inventory are reviewed.

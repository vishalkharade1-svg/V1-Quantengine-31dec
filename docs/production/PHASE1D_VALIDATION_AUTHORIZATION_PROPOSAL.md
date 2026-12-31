# Phase 1D — Lifecycle Validation Authorization Proposal

**Proposal only. Failure-injection tests were not run and no Phase 1D implementation is authorized by this document.**

## Current sequence and evidence boundary

The observed supported PAPER flow is:

1. `PaperRuntimeLifecycle.before_pipeline` captures policy/cost/gate context and `PaperLifecycleStore.begin_candle` commits an `IN_PROGRESS` candle.
2. `before_route` validates registered order and capture identity; `begin_order` commits an `IN_PROGRESS` decision/order.
3. Simulator and in-memory registry mutate/link the Trade.
4. `after_route` calls `finish_order`, a separate SQLite transaction linking position, decision, order and Trade snapshot.
5. `after_candle` calls `finish_candle`, another transaction persisting account/open/closed snapshots and marking the candle complete.
6. On error, the coordinator attempts `UNRESOLVED`; failure of that write leaves only in-process halt evidence.
7. On restart, integrity and ledger checks reject `IN_PROGRESS`/`UNRESOLVED` records and require resolution rather than automatic retry.

SQLite uses local `BEGIN IMMEDIATE` transactions and `synchronous=FULL`, but the simulator/store handoff is not one transaction. Existing process-exit tests cover a store transaction before commit and an interrupted candle-start scenario. They do not test simulator mutation to lifecycle commit or establish OS-crash/power-loss durability. See [the failure-mode design](PHASE1C_LIFECYCLE_FAILURE_MODE_DESIGN.md).

## Bounded validation phases

Run only in a disposable copy with isolated databases and artifact paths. First record exact source HEAD, copy identity, Python/SQLite versions and baseline hashes. Preserve each database image and child-process exit status outside the source checkout.

| Phase | Injection boundary and cases | Required observations |
|---|---|---|
| A — ordinary exceptions | Throw before `begin_candle`; after candle commit; before/after `begin_order`; during simulator open/update/close; inside `finish_order`; inside `finish_candle`; during error-handler unresolved write | Last durable rows and in-memory state; whether exception is known pre-mutation or ambiguous; no false REJECTED/no-fill claim; no retry for uncertainty. |
| B — process termination | Terminate child before each transition, after each commit, after simulator mutation but before `finish_order`, after order commit but before candle commit, and during close | Reopen in a new process; classify as fully consistent, incomplete and blocked, inconsistent and blocked, or unavailable. Verify no duplicate Trade, close, P&L, or automatic route. |
| C — SQLite failures | `SQLITE_BUSY`/locked, constraint error, injected write failure, commit exception, simulated disk-full/short-write and I/O error | Determine whether transaction rolled back, committed, or outcome is ambiguous; verify restart rejects unresolved state and preserves database evidence. Never infer no-fill from an exception alone. |
| D — record mismatch/corruption | Truncated/malformed Trade JSON, missing position/order link, stale simulator state without lifecycle row, lifecycle row without simulator state, contradictory policy capture, close replay/duplicate accounting | Exact validation error and preserved rows; no silent repair, deletion, reassignment or duplicate ledger entry; operator resolution requirement. |
| E — stronger crash claims | OS crash and power-loss behavior under a separately controlled storage environment | Storage/device/OS/filesystem, cache/barrier configuration, fault method, recovery logs and repeated trials must be recorded. Process termination is insufficient evidence. No claim until a dedicated, controlled test plan is approved. |

## Acceptance gates for a separately authorized test run

- Every injected boundary has an explicit last-known durable state and expected recovery classification.
- Ambiguous fill/close remains blocked; no automatic retry, capital release, or duplicate accounting occurs.
- Successful complete commit restores exactly once with consistent order, Trade, account and lifecycle links.
- Database images and outputs are isolated from source, frozen artifacts and saved runtime configuration.
- Tests prove injection was reached; a prior validation refusal does not count as exercising the intended failure point.
- Report exception tests, child-process termination tests and any OS/power tests separately.

## Decisions required before test authorization

1. Who is the authoritative resolver for ambiguous fill/close outcomes? Current in-memory halt does not survive restart by itself; persisted unresolved rows do, when their write succeeds.
2. What persisted state is authoritative when simulator memory/JSON and lifecycle SQLite disagree?
3. Are multiple runtimes allowed to write the same lifecycle store? If so, define fencing/exclusive ownership before concurrency tests.
4. Is the goal process-crash consistency only, or a separately evidenced OS/power-loss durability claim?

The proposed work does not create a central portfolio ledger, change SQLite journal/synchronous settings, add recovery automation, or enable broker reconciliation. Those are separate design/authorization questions.

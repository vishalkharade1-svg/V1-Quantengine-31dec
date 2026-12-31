# Phase 1C — Lifecycle Failure-Mode Design

**Status: DESIGN ONLY — no transaction boundary, SQLite setting, recovery policy, or portfolio architecture changed.**

## Current write sequence

1. `PaperRuntimeLifecycle.before_pipeline` captures strategy policy/cost context and calls `PaperLifecycleStore.begin_candle`. The store transaction inserts context and an `IN_PROGRESS` candle and commits.
2. `before_route` validates the registry-owned order/capture and calls `begin_order`. A separate SQLite transaction inserts `IN_PROGRESS` decision/order rows and commits.
3. The BrokerEngine route invokes the simulator. `TradeSimulator.open_trade` assigns `current_trade`; optional simulator JSON persistence exists, but `PaperRuntime` rejects using that `state_path` together with the lifecycle store. The in-memory registry fill/link mutation occurs in the route path.
4. `after_route` calls `finish_order`. Its SQLite transaction writes the position snapshot and FILLED terminal state, or a refusal state. This is separate from simulator memory mutation.
5. `after_candle` calls `finish_candle` in another transaction to update current open/closed Trade snapshots, account snapshot, total bars and COMPLETED candle status.
6. On errors, coordinator attempts to persist UNRESOLVED status; if the store call itself fails, it catches that failure, sets an in-memory halt and preserves the original exception.
7. On restart, `load_state` runs SQLite integrity/foreign-key checks and validates ledger relationships. `IN_PROGRESS` or `UNRESOLVED` candles/orders raise `LifecycleRecoveryRequired`; the coordinator does not auto-retry them.

Each store method is transactionally grouped locally (`BEGIN IMMEDIATE`; commit/rollback), but simulator state, in-memory registries, `finish_order`, and `finish_candle` are not one atomic transaction. SQLite is configured with DELETE journal mode and `synchronous=FULL`. The source explicitly limits this configuration's claim to committed process-crash recovery; it does not prove power-loss durability.

## Failure-mode table

| Failure point | Last known durable state | Possible memory state | Current restart behavior | Risk / disposition |
|---|---|---|---|---|
| Before lifecycle `begin_candle` commit | Prior completed candle only, or no lifecycle state | Pipeline may have begun work depending on exception point | If no incomplete row exists, old completed state may load; runtime handler halts in process | No durable evidence of new work. Whether any order side effect can precede this call must be verified at each entry path. |
| After candle commit, before decision | Candle `IN_PROGRESS` | No order, or partially executed pipeline | `load_state` blocks with recovery required | Safe automatic retry is withheld; operator resolution needed. |
| After `begin_order` commit, before simulator | Candle and decision/order `IN_PROGRESS` | Order may be registered in memory | Restart blocks; no automatic retry | Intent/attempt may be incomplete; no fill is proven. Requires reconciliation rather than assuming no fill. |
| Simulator Trade mutation before `finish_order` | Durable `IN_PROGRESS` attempt; no durable position yet | Trade may exist in memory; simulator JSON path is disallowed with lifecycle store in `PaperRuntime` | Restart sees incomplete candle/order and blocks | Handoff is split. If process ends, durable ledger lacks fill record; current restart barrier blocks rather than proving no fill. No end-to-end fault-injection evidence covers this exact point. |
| During `finish_order` transaction | Before commit, durable order remains `IN_PROGRESS`; after commit, position and FILLED links commit together | Simulator may already hold Trade | SQLite transaction should roll back on body exception; commit error/connection failure outcomes require injection | If transaction outcome is ambiguous, restart sees either incomplete state or complete committed state; exact storage failure behavior is untested. Must not retry automatically. |
| After `finish_order` commit, before `finish_candle` | Position and fill links committed; candle remains `IN_PROGRESS`; paper_state is stale | Simulator may hold Trade and registry says filled | Restart blocks because candle is incomplete | No completed recovery is certified, though fill evidence is stored. Operator reconciliation required. |
| During `finish_candle` transaction | Prior durable fill/position plus in-progress candle, or full terminal candle after commit | Current account/trade state has already advanced | Restart blocks if transaction not committed; loads completed state if committed and consistent | This local transaction groups state snapshots; cross-subsystem atomicity is not provided. |
| After full candle commit, before caller confirmation | Completed candle, Trade/account snapshots consistent | Runtime may have completed or may throw after commit | Restore validates and loads committed state | Repeat invocation is constrained by bar/lifecycle checks, but exactly-once external side effects are not established. |
| Close mutation before lifecycle close commit | Durable position still OPEN; last committed Trade snapshot may show OPEN | Simulator may have closed Trade, cleared current Trade and added to completed registry | Incomplete candle blocks if candle was begun; without a matching completed lifecycle record, no recovery inference is made | Close outcome is ambiguous across memory/store boundary. No automatic close retry should be inferred safe. |
| Duplicate close after restart | Depends on whether prior close commit completed | Registry/current Trade reconstruction may differ | Store ledger validation detects some conflicts; no general idempotency key for a repeated close command is established | Must test same close intent replay and operator reconciliation. |
| SQLite busy/locked, disk full, I/O error | Last successful transaction is durable; failing transaction may be rolled back or commit outcome may need inspection | In-memory state may already have changed | Recovery blocks on persisted `IN_PROGRESS`/`UNRESOLVED` if written; if DB unavailable, startup may fail | Current code fails closed in process where exception propagates; exact busy/disk/full outcomes are not tested. Do not call them proven no-fill/no-close. |
| Corrupt/incomplete record | Potentially partially readable DB | Runtime may be empty | `integrity_check`, foreign-key and lifecycle cross-record validation reject detected conflicts | Some coherent malicious edits are not cryptographically detectable. Record preservation/quarantine behavior for all corruption modes is untested. |
| Stale simulator state without lifecycle authority | Standalone JSON may contain Trade | Runtime can preload simulator state | `PaperRuntime` constructor rejects state path or preloaded Trade if lifecycle path is absent; rejects simultaneous JSON/lifecycle authority | This tested guard covers that runtime constructor, not every standalone simulator consumer. |
| Lifecycle position without simulator open snapshot, or vice versa | Store cross-checks position and paper_state snapshots | Memory may be empty or conflicting | `load_state` raises `LifecycleConflict` | Fail closed; record is not automatically repaired. |

## Validation matrix (proposed, not run)

Use a disposable copy and inject a failpoint at each listed boundary. After termination/reopen, preserve the database image and classify the state as complete, incomplete-but-blocked, inconsistent, or unavailable. Test `SQLITE_BUSY`, constraint failure, write/commit failure, simulated disk-full, truncated/corrupt JSON, process termination before/during/after transactions, close replay, and store/simulator disagreement. Verify no route or automatic retry occurs for ambiguous states. Separately, a credible power-loss test requires controlled storage/hardware semantics; process kill is not a substitute.

## Out of scope

No transaction-boundary changes, WAL/synchronous changes, portfolio ledger, capital reservation recovery, broker reconciliation, or Phase 1D implementation is proposed here. A future implementation decision must first specify who resolves ambiguous filled/closed outcomes and what durable evidence is authoritative.

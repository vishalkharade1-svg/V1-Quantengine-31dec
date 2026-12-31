# PAPER Policy Lifecycle — Adversarial Integration, Recovery and Regression Audit

**Audit type:** Adversarial audit followed by the narrowly authorized H1/H2 remediation  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Runtime-policy identity:** NOT APPROVED  
**Policy-freeze implementation:** Existing scoped implementation audited; no expansion authorized by this audit  
**Owner semantics:** The D1–D10 choices are recorded as owner-approved in the implementation record. This audit reports implementation conformance, not a new product approval.

## 1. Repository and preservation baseline

| Item | Audit start | Audit end |
|---|---|---|
| Repository | `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT` | Same |
| Branch | `codex/production-hardening-next` | Same |
| HEAD | `501014b59ce2d325846eb751ea2d407a42f5a49f` | Same; no commit made |
| Staged paths | 0 | 0 |
| Modified tracked paths | 68 | 68, including the pre-existing manifest modification and its canonical refresh |
| Untracked paths | 52 | 53, including this audit document |

The initial status, complete staged and unstaged patches, untracked path list and SHA-256 inventory were preserved outside the repository at:

`C:\Users\Admin\Projects\quantengine-baseline-logs\paper-policy-adversarial-20261122-164350-374b7d8b`

The prior implementation preservation record is at:

`C:\Users\Admin\Projects\quantengine-baseline-logs\paper-policy-implementation-20261122-154229-287`

At audit start all 61 tracked paths from the prior record were still modified, all prior untracked paths were present, and the three documented owner/readiness/recovery documents had expected content-hash changes. No pre-existing work was reset, cleaned, stashed, or overwritten. Test snapshot guards reported no unexpected start problems and no test-added files. This audit changed no application source, tests, historical pins, OOS artifacts, credentials, or execution controls.

## 2. Scope, environment and current verdict

The code under `PaperTradingEngine` and `PaperLifecycleStore` was reviewed directly, including failure and recovery paths. Tests were run on Windows with CPython 3.12. The canonical full repository suite was **not run**: the relevant regression run already reproduced historical strategy-identity failures, while the full suite includes broad artifact and repository-integrity surfaces outside this audit's necessary scope. No historical artifact builder was run.

**Original audit verdict:** FAIL for the claimed D1/D7 integration contract.  
**Current remediation verdict:** CONDITIONAL PASS for the two reproduced H1/H2 cases and the added acceptance matrix. The entire lifecycle remains conditional and is not established as fully authoritative: H3 and M1–M4/L1 remain open, and the full canonical suite was not run. “Conditional pass” here means only that the specified H1/H2 regressions passed the listed tests; it does not mean production readiness or live safety.

## 3. Files and architecture inspected

Inspected implementation and test surfaces:

- `core/paper_trading/paper_lifecycle_store.py`: schema, SQLite configuration, transaction wrapper, candle/order/position transitions, recovery validation, archival.
- `core/paper_trading/paper_trading_engine.py`: construction, optional store authority, candle lifecycle, context capture, signal fallback, fill/rejection/halt handling, reset and persistence.
- `core/pipeline/pipeline_context.py`: per-cycle context reset and policy/cost capture fields.
- `core/risk/trading_policy.py`: immutable policy model/capture, manager locking, update/persist rollback and symbol key normalization.
- `core/risk/risk_engine.py`, `core/setup/decision_engine.py`: captured-policy consumption and OrderIntent capture-reference minting.
- `core/backtesting/accounting.py`, `core/backtesting/trade.py`, `core/backtesting/trade_simulator.py`, `core/risk/costs.py`, `core/risk/order_intent.py`: R:R, economics, fill, Trade construction/restoration, trailing state and policy/cost handling.
- `core/runtime/gated_paper_entrypoints.py`, `core/runtime/paper_runtime.py`, `core/runtime/realtime_engine.py`, `core/runtime/verified_runtime.py`, `core/live/broker_engine.py`, `core/paper_trading/queue_aware_paper_engine.py`: alternate PAPER runtime routes and lifecycle adoption boundary.
- `tests/test_paper_policy_lifecycle_store.py` and the focused PAPER, policy, accounting, backtest, OOS and identity suites listed under verification.
- `docs/production/PAPER_POLICY_LIFECYCLE_IMPLEMENTATION.md` and the owner decision/readiness/recovery documents already present in the worktree.

### Call-path map and adoption boundary

```text
PaperTradingEngine.run_candle
  -> _run_candle (engine RLock; reject if previously halted)
  -> PipelineContext.reset_cycle
  -> TradingPolicyManager.capture(symbol) [manager RLock, immutable dataclasses]
  -> paper_cost_profile() [frozen CostSpec snapshot]
  -> optional SQLite begin_candle (separate context records + IN_PROGRESS candle)
  -> pipeline.on_candle
       -> DecisionEngine and RiskEngine read context.policy_capture
       -> RiskEngine emits OrderIntent with policy_capture_id
  -> _execute_signal (context.order else execution_signal fallback)
       -> optional begin_order
       -> same-candle check / kill switch / geometry / gross R:R
       -> paper CostSpec compute / optional fill-price slippage
       -> TradeSimulator.open_trade(policy=captured policy)
       -> mark order filled or normal refusal / unresolved
  -> TradeSimulator.update / closed trade accounting / mark-to-market
  -> optional finish_candle (position/account snapshot + COMPLETED marker)
  -> exceptions set halt and attempt to persist UNRESOLVED
```

`PaperTradingEngine._run_lock` serializes calls made through one engine instance. `TradingPolicyManager.capture` and update methods serialize policy access using the manager lock. The captured `TradingPolicy` and `CapturedTradingPolicy` are frozen dataclasses; `CostSpec` is also frozen. This supports one stable capture in this route when its consumers use the supplied `PipelineContext` values.

The new lifecycle is **not** wired into every project PAPER route. `RealtimeEngine` constructs `PaperRuntime`, which constructs `BrokerEngine` with a `PaperExecutionAdapter`; `VerifiedPaperRuntime` has a separate in-memory sink. Neither path is a `PaperTradingEngine` instance and the inspected runtime constructor path does not pass `lifecycle_store_path`. The implementation therefore proves behavior for the opted-in `PaperTradingEngine` route only. It does not prove D1–D10 coverage for the canonical realtime, verified-feed, queue-aware, or broker dry-run routes. The existing implementation document itself identifies the legacy store as optional.

## 4. Findings ranked by severity

### Remediated High — H1: normal refusal could leave the registered OrderIntent pending and retryable

- **Location:** `core/paper_trading/paper_trading_engine.py`, `_execute_signal` trailing promotion (around lines 597–609), refusal branches (around 618–627 and 659–660), `_reject_paper_order` (around 674–686); `core/execution/order_registry.py`, `OrderRegistry` state transition APIs.
- **Scenario:** If the captured policy promotes a fixed-target order to trailing, `_execute_signal` uses `copy(order)`. A later normal RR/simulator refusal marks the copied order `REJECTED`. The order stored in the `OrderRegistry` remains the original object and stays `PENDING`. SQLite can record `REJECTED` while the in-memory registry still exposes a pending intent. `_execute_signal` also has no initial terminal-status guard.
- **Evidence:** An isolated live-path probe configured a policy whose minimum R:R rejected the order after the trailing promotion. Output: `REGISTERED_STATUS_AFTER_NORMAL_RR_REJECTION PENDING`, `TRADE_OPENED False`, `DB_STATUS REJECTED`. This was reproduced with an isolated engine/database; no repository files were modified by the probe.
- **Impact:** The D1 promise that every normal refusal is terminal is not true across all in-memory and persisted representations. A subsequent or alternate consumer can observe/reuse the pending intent. Repeated direct `_execute_signal` probing was not considered conclusive because environment policy state affected promotion in the probe; the object split itself and the DB/in-memory mismatch were directly reproduced.
- **Recommendation:** Before expanding deployment, ensure refusal terminalization operates on the registry-owned intent and that fill entry points reject any non-eligible order status. Add coverage for every refusal after policy promotion, with and without SQLite, and assert registry, setup, DB decision/order, and Trade state agree.
- **Remediation status:** Implemented in this milestone; see §16. Regression tests cover all normal refusal branches with SQLite enabled/disabled, the trailing-promotion R:R/simulator cases, repeat invocation, slippage adapter, and a forced registry transition failure.

### Remediated High — H2: recovery did not validate every terminal order/decision pair

- **Location:** `core/paper_trading/paper_lifecycle_store.py`, `load_state` (around lines 394–496), especially the loop over `positions` rather than all decisions/orders; `orders` and `decisions` schema (around lines 137–153).
- **Scenario:** A completed candle has a normally rejected decision/order and no position. Change only `orders.status` to `FILLED` and set a phantom `trade_id`. The database remains structurally valid and has no foreign-key violation. `load_state` checks unresolved/in-progress rows and cross-record agreement for positions, but no position exists, so it returns the paper state without noticing the decision/order disagreement.
- **Evidence:** Isolated temporary SQLite probe reproduced: `CONTRADICTORY_ORDER_STATE_LOAD True` after changing the rejected order row to `FILLED`.
- **Impact:** D7 requires conflicting persisted records to be preserved and automatic continuation blocked. A disagreement outside a position lifecycle can pass startup validation. This probe demonstrates a recovery-validation omission, not that ordinary store methods generate the corruption by themselves.
- **Recommendation:** Validate all decisions against their order, candle, and terminal semantics, including rejected rows and filled rows with missing or orphan position evidence, before returning state. Add tampering/recovery tests for each contradiction class.
- **Remediation status:** Implemented in this milestone; see §16. Whole-ledger checks now run before `load_state()` returns, with isolated normal-state and database-tampering tests.

### High — H3: policy lifecycle implementation is not integrated across PAPER entrypoints

- **Location:** `core/runtime/realtime_engine.py` runtime construction (`PaperRuntime`); `core/runtime/paper_runtime.py` constructor and `process_closed_candle`; `core/runtime/gated_paper_entrypoints.py`; lifecycle integration only at `core/paper_trading/paper_trading_engine.py`.
- **Scenario:** A PAPER deployment using `RealtimeEngine -> PaperRuntime -> BrokerEngine` does not enter `PaperTradingEngine._run_candle`, does not create the four lifecycle context records, and does not use the optional `PaperLifecycleStore` through the inspected constructor path.
- **Evidence:** The call paths were inspected; `rg` found no production construction of `PaperTradingEngine` with a lifecycle path. The gated wrapper accepts forwarded kwargs, but it does not make the separate `PaperRuntime` route use the store.
- **Impact:** The implementation's semantics and restart guarantees cannot be generalized to all real PAPER routes. Existing BrokerEngine/TradeSimulator and verified runtime routes need independent comparison and an explicit integration/adoption contract.
- **Recommendation:** Treat D1–D10 as route-scoped until each active entrypoint is mapped, either integrated with an approved shared lifecycle or explicitly excluded with documented behavior and tests.
- **Follow-up:** `PAPER_RUNTIME_H3_INTEGRATION_DESIGN.md` maps the realtime route and proposes a PAPER-only adapter boundary and acceptance suite. H3 remains **OPEN**; no code or tests were changed in that follow-up.

### Medium — M1: duplicate candle keys are accepted; replay idempotency is not established

- **Location:** `core/paper_trading/paper_lifecycle_store.py`, `candles.bar_key` schema and `begin_candle` (around lines 127–135 and 214–249); `PaperTradingEngine._run_candle` (around lines 339–385).
- **Scenario:** Complete a candle, then call `begin_candle` again with the same `bar_key`. There is no unique constraint or completed-key lookup; only active `IN_PROGRESS`/`UNRESOLVED` rows block creation.
- **Evidence:** Temporary DB probe reproduced `DUPLICATE_BAR_ACCEPTED True`.
- **Impact:** The persistence ledger accepts duplicate delivery as a new candle. Whether that produces a second economic trade depends on upstream setup identity and pipeline state; duplicate bar acceptance itself is confirmed, economic duplication is not claimed as reproduced.
- **Recommendation:** Define and test duplicate-delivery semantics, including the key’s symbol/timeframe dimensions. Do not claim replay idempotency until persistence and pipeline behavior agree.

### Medium — M2: missing OrderIntent capture reference is stamped with the current capture

- **Location:** `core/paper_trading/paper_trading_engine.py`, `_execute_signal` around lines 538–547.
- **Scenario:** The method rejects a non-empty mismatched capture reference, but an empty/missing reference is accepted and overwritten with the current candle capture. This can apply to the documented raw `execution_signal` fallback or to an OrderIntent that lost its reference.
- **Evidence:** Direct code path: `existing_capture_id` defaults to empty; mismatch check is conditional on truthiness; then `order.policy_capture_id = capture_id` is unconditional after checking capture exists.
- **Impact:** The implementation cannot distinguish a valid current-candle legacy signal from an accepted intent whose required provenance was lost. That is weaker than D2’s rule that missing context cannot automatically continue. Store-backed filled Trades later require matching context, but the missing reference has already been assigned rather than independently proven.
- **Recommendation:** Specify allowed provenance for fallback signals and require explicit current-candle creation evidence; fail closed for accepted orders with absent capture linkage.

### Medium — M3: trailing Trade validation accepts missing original stop and simulator then uses zero as initial risk

- **Location:** `core/backtesting/trade.py`, `Trade.initial_stop_loss` default and `validate_executable` around lines 63 and 204–258; `core/backtesting/trade_simulator.py`, `update` around line 448.
- **Scenario:** A trailing Trade with `initial_stop_loss=0` passes `validate_executable` because validation substitutes the active stop using `self.initial_stop_loss or self.stop_loss`. The simulator’s `getattr(trade, "initial_stop_loss", trade.stop_loss)` does not substitute because the field exists and is zero, so initial risk is computed from entry to zero, not entry to the original stop. MFE/MAE and R-based trailing behavior can therefore be wrong after restoration of a missing/defaulted initial stop.
- **Evidence:** Isolated probe constructed the described bullish trailing Trade. `validate_executable()` accepted it (`TRAILING_MISSING_INITIAL_STOP_ACCEPTED True`); the simulator expression yielded `TRAILING_SIMULATOR_INITIAL_RISK 100` for entry 100 and active/original stop 95 (expected initial risk 5).
- **Impact:** This is a concrete restored-state integrity and trailing-management inconsistency. It is especially relevant to legacy/malformed snapshots; new `open_trade` supplies the original stop, but the current validator accepts missing/default data.
- **Recommendation:** Treat missing original trailing-stop provenance as invalid for recovery or explicitly migrate from evidence-backed state; validation and consumers must use the same rule. Do not rewrite historical Trade artifacts to hide the issue.

### Medium — M4: partial/corrupt and schema-compatibility recovery coverage is narrower than the claimed integrity boundary

- **Location:** `paper_lifecycle_store.py`, `_initialize`, `transaction`, `_integrity_check`, `load_state`.
- **Evidence:** The schema has version 1 and rejects other `user_version` values, but returns immediately for version 1 without validating required columns/indexes. Transactions roll back exceptions raised inside the body; commit occurs outside the `try`, and commit failure receives no explicit rollback/connection quarantine. `lifecycle_events.record_id` has no FK and events are not validated during load. The existing tests inject an exception mid-transaction and perform a process exit before commit, but do not test commit failure, truncated/corrupt DB, altered schema with version 1, event orphans, duplicate terminal records, OS crash, power loss, or a fill mutation interrupted before its store commit.
- **Impact:** The evidence supports atomicity for tested single-transaction failures and a limited process-crash case only. It does not establish the wider recovery matrix.
- **Recommendation:** Add fault-injection tests against isolated databases for each claimed process-level boundary; validate schema shape and event/reference consistency. Quarantine the store connection after transaction/commit errors. Continue to disclaim OS/power-loss durability absent platform evidence.

### Low — L1: context records are linked but not schema-versioned or fully validated on recovery

- **Location:** `paper_lifecycle_store.py`, `context_records` schema and `load_state` context checks.
- **Evidence:** Payloads are strict JSON and selected secret-like key names are rejected. Recovery validates kinds and checks TradingPolicy payload only for persisted positions. It does not require schema versions for all context kinds or validate all fields/parent links for completed rejected decisions or candles.
- **Impact:** D10’s separation is implemented as record kinds and references, but does not itself establish complete, versioned, semantically validated context. The key-name filter is not a general secret detector.
- **Recommendation:** Keep the four context categories explicitly distinct; approve and version their schemas separately before asserting context completeness.

## 5. Policy and cost context consistency

### Verified for the opted-in `PaperTradingEngine` route

- `TradingPolicyManager.capture` reads the normalized symbol and effective immutable `TradingPolicy` under an `RLock`. Policy setters validate before publication, hold the same lock, persist, and restore prior in-memory state on persistence failure. This means a setter cannot interleave halfway through a manager capture, and a later successful update does not mutate the already captured frozen policy.
- `PaperTradingEngine._run_candle` captures policy and constructs `CostSpec` before driving the pipeline. `DecisionEngine` and `RiskEngine` first read `context.policy_capture`; the paper gross R:R and `TradeSimulator.open_trade(..., policy=policy)` use the captured policy. The paper fill computes charges from `context.paper_cost_capture`.
- `PaperTradingEngine` serializes its own `run_candle` calls using `_run_lock`; this is not a lock shared across distinct engine instances that share a pipeline/context.
- `CostSpec` is frozen and validates finite nonnegative numeric fields. The capture prevents later mutation of that particular object.

### Limits and unproven cases

- `PipelineContext` is mutable and stores captures as mutable context attributes. The immutable child objects are safe from in-place mutation, but separate engines sharing one context can replace it; no cross-engine ownership guard was found.
- There is no independent synchronized PAPER cost-profile manager. `paper_cost_profile` reads several settings sequentially. Ordinary configuration is static during runtime, but concurrent in-process mutation of those globals is not serialized or tested. The cost profile label is read separately when constructing persisted decision context, so concurrent config mutation could produce label/value provenance mismatch; this is an inference about dynamic mutation, not a reproduced production path.
- `begin_candle` commits context/candle evidence before the pipeline and order writes. Order transitions and final candle/account/position state are committed in later transactions. The design therefore relies on `IN_PROGRESS`/`UNRESOLVED` recovery refusal at crash boundaries; it is not one atomic transaction spanning the entire candle, fill mutation, account update and final state.
- A capture-missing order is overwritten with the current capture as described in M2. The store verifies Trade-to-context capture only for persisted positions, not every intent before a fill attempt.
- The fallback to `context.execution_signal` can bypass the RiskEngine OrderIntent producer. That path still reaches the PAPER gates but cannot prove the same source provenance as the canonical registered OrderIntent path.
- No deterministic barrier test of concurrent policy/cost replacement during a candle was present in the inspected tests. Policy immutability and write-failure restoration have focused unit coverage; cost concurrency and shared-context races remain untested.

## 6. Intent/fill lifecycle and refusal behavior

The engine creates a persistent order attempt before attempting fill when a lifecycle store is enabled. A stale `created_bar` mismatch, kill switch, invalid geometry, gross R:R refusal, and simulator refusal call `_reject_paper_order`. Missing/mismatched policy reference or missing cost capture calls `_mark_paper_unresolved`. Exceptions in `_run_candle` mark active decision/candle unresolved and set the process-local halt.

These are useful fail-closed mechanisms, but H1 shows normal refusal is not consistently terminal in the registry after trailing promotion. The store rejects duplicate `order_id` writes, but with SQLite disabled there is no persisted duplicate-attempt barrier. The store’s single active candle check prevents another started candle while an unresolved/in-progress candle exists, but duplicate completed bar keys are accepted (M1). `OrderRegistry` describes terminal refusal behavior, yet the integration must update the registry-owned object, not a temporary copy.

### Exception and mutation boundary

The simulator opens a Trade before `_mark_order_filled` and before `PaperLifecycleStore.finish_order(FILLED, trade=...)`. If the store write fails after `open_trade` mutates simulator state, the engine catches the exception and tries to mark the decision/candle unresolved. In-memory simulator state may already contain the Trade while the durable DB still reflects an in-progress decision/candle. Restart refuses the incomplete records, which prevents automatic continuation, but no operator reconciliation tool was found. The exact failure is expected to halt rather than retry; the persisted/in-memory disagreement still requires external resolution.

`_mark_order_filled` returns without raising when the registry cannot mark the order filled. The caller does not check that return value before writing the filled Trade to SQLite. This requires additional review against `OrderRegistry.mark_filled` and its status transition rules; it creates a potential split between registry and durable store if the registry rejects the transition. No focused adversarial test for this case was run, so it is recorded as an unverified integration risk, not a confirmed defect.

## 7. SQLite transactions and durability

Configured settings in `PaperLifecycleStore.__init__` are `foreign_keys=ON`, `journal_mode=DELETE`, `synchronous=FULL`, `sqlite3.connect(timeout=10.0, isolation_level=None, check_same_thread=False)`, and `BEGIN IMMEDIATE` under an in-process `RLock`. `BEGIN IMMEDIATE` serializes SQLite writers across connections; the Python lock serializes use through one store object. Foreign key enforcement is per connection and is explicitly enabled. A ten-second connection timeout supplies busy waiting; no explicit custom busy handler is configured. The module does not configure an isolation pragma beyond SQLite's transaction behavior.

Atomicity is per store method transaction, not per complete candle lifecycle:

1. `begin_candle`: four context/link records and IN_PROGRESS candle are committed together.
2. `begin_order`: decision and order rows are committed together.
3. `finish_order`: decision/order terminal status and optional position are committed together.
4. `finish_candle`: position snapshot/close, account state and candle completion are committed together.

The gap between these commits is intentionally represented as incomplete state and startup blocks it. This is not equivalent to atomic commit of policy, cost, gate, decision, order, fill, Trade, account and candle as one transaction. A process crash after the simulated economic mutation but before `finish_order`/`finish_candle` is not directly tested at that exact boundary.

Existing store tests cover an injected Python exception after an initial insert inside one transaction, a child process exiting before commit, and a crash after committed candle start causing restart refusal. The tests do not establish OS-crash or power-loss durability. `synchronous=FULL` is a SQLite configuration choice, not evidence that a directory entry or storage device survives power failure. Cross-file consistency is avoided only for the opted-in engine because SQLite is intended as sole authority; external state sources and alternate runtime routes remain outside this guarantee.

## 8. Recovery adversarial matrix

| Condition | Observed implementation result | Audit assessment |
|---|---|---|
| Open Trade missing policy ref / policy record missing | Position recovery joins linked records, checks context kinds, capture ID and symbol, then rejects | Fail-closed for tested position path; direct tests cover inconsistent open Trade references, but not every malformed context shape |
| In-progress/unresolved candle or decision | `LifecycleRecoveryRequired`; new candle also blocked by active unresolved/in-progress candle | Verified in store tests |
| Decision/order disagree, no position | Store can return state; reproduced by rejected decision + tampered FILLED order | **Fails D7** (H2) |
| Filled decision/order without a position | No general all-decision reconciliation loop; no position loop to inspect | Not proven to reject; requires targeted test |
| Trade without filled intent / filled intent without Trade | Position rows are cross-checked if present; absence/orphan cases are incompletely checked | Partially covered; broader invariant not established |
| Timestamp/candle/order bar mismatch | `bar_key` is stored, but order decision has no independently checked bar timestamp and recovery does not compare intent timestamps | Not checked |
| Duplicate active positions | `finish_order` blocks second open position; recovery rejects open state unless exactly one open row agrees | Partially protected |
| Duplicate completed bar | Accepted as a new candle | Reproduced; replay idempotency absent |
| Missing cost context | Runtime marks unresolved before fill; completed-record recovery does not require cost context on rejected decisions | Runtime path fail-closed if the attribute is absent; persisted record completeness not general |
| Unknown context payload/schema version | No context schema version field; unsupported fields/shape often only checked where parsed | Not comprehensively rejected |
| Corrupt/truncated DB | SQLite integrity check and FK check run; constructor/schema operational errors propagate rather than silently fall back | Basic fail-closed tendency; corruption matrix not tested |
| Legacy JSON open Trade without linked provenance | Constructor refuses it when no lifecycle store is configured; with lifecycle store, JSON state path combination is rejected | Verified by constructor guards; exact startup matrix not exhaustively tested |
| SQLite enabled but unavailable | Store constructor raises; no JSON fallback is invoked | Verified by call path, not fault-injection test |
| SQLite valid with stale secondary JSON present | Constructor forbids configured second source; an unconfigured stale file is not read by store-backed engine | No automatic override found |
| SQLite enabled but simulator supplied with preloaded in-memory Trade and DB has no Trade | `load_state()` returning `None` does not clear or reject caller-provided `simulator.current_trade` | **Unverified conflict risk:** source inspection shows stale in-memory Trade can survive; no isolated reproduction run |
| Corrupt schema with `user_version=1` | `_initialize` trusts version and returns; later operations may fail with SQLite errors | Not normalized/validated at initialization |
| Lifecycle event orphan | Event table has no FK from `record_id`; loader does not inspect events | Not validated |

No automatic reconciliation strategy or operator repair interface was found. The current safe operational stance for unresolved/corrupt state is pause and manual operator resolution outside this codebase.

## 9. Trade management and trailing stop

New `Trade` construction copies stop, target, trailing configuration and policy capture reference from the order/captured policy; recovery uses `TradeSimulator.restore_trade_state`, which builds the dataclass and calls `validate_executable`. Store recovery compares the position Trade snapshot with the authoritative `paper_state` Trade and validates policy capture linkage. This provides useful copied terms and reference stability on ordinary new-open/reopen paths.

However, M3 confirms the validator/simulator mismatch when `initial_stop_loss` is missing or zero. Other trailing-history consistency properties (for example whether `trailing_activated`, `trailing_updates`, `trailing_history`, and current stop describe one plausible sequence) are not comprehensively validated by the inspected code. No adversarial mutation test was run for shared nested `trailing_history` across snapshots; `Trade` is mutable by design and carries a mutable list. The SQLite JSON round-trip produces detached data, but in-memory access remains mutable.

No policy update rewrites an open Trade through the inspected `PaperTradingEngine` path. Opposite-signal auto-exit remains inactive in this route; no emergency overlay was found. These observations do not establish those semantics in alternate PAPER runtimes.

## 10. Backtesting, accounting and OOS regression results

The implementation changes touch shared `accounting.py`, `trade.py`, `trade_simulator.py` and `costs.py`, so regression results are reported separately from lifecycle tests.

- **Focused PAPER/lifecycle/policy group:** 158 passed, 0 failed, 34 subtests passed. Exact command is in §12.
- **Backtesting/accounting/OOS/identity regression group:** 135 passed, 3 failed, 34 subtests passed. The three failures are the two known historical identity assertions in `test_oos_validation_18.py` and one identity-separation assertion in `test_strategy_identity_separation_phase165.py`. No failures in the other 135 selected cases.
- **OOS module alone:** 41 passed, 2 failed, 34 subtests passed. Failures are both identity pin comparisons; no OOS count/economics behavior failure occurred in this module run.
- **Full canonical suite:** Not run.
- **Historical research artifact builders:** Not run.

The identity failures are not attributed to the policy-lifecycle changes based on this audit. The observed `strategy_core` SHA-256 is `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e`; fixtures expect `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. This audit did not alter either value or historical evidence. The failures remain unresolved and must not be described as fixed.

The selected regression results support continued compatibility for the tested accounting, backtest, Trade, and OOS cases, subject to the three identity failures and the incomplete full-suite run. No profitability, validated-edge, or live-safety conclusion follows.

## 11. D1–D10 conformance

| Decision | Evidence and result | Status / missing acceptance evidence |
|---|---|---|
| D1 — same-candle fill; terminal normal refusal | Creation-bar check; H1 remediation makes trailing promotion operate on registry-owned intent, checks `NEW`/`PENDING`, terminalizes refusal, and blocks repeat attempts; duplicate bar keys remain accepted (M1) | **H1 tests pass; D1 overall partial** because M1 replay idempotency remains open |
| D2 — captured context through fill attempt; updates affect future decisions | Frozen policy capture and captured cost object flow through the PaperTradingEngine pipeline; missing order capture can be silently stamped current (M2) | **Partial / discrepancy**. Require proof for legacy fallback and reject missing accepted-intent provenance |
| D3 — open Trade retains captured management terms | Trade fields are copied; policy ref checked for stored positions; malformed initial trailing stop accepted (M3) | **Partial**. Needs malformed recovery and trailing-sequence tests |
| D4 — no general emergency overlay | No overlay path found in inspected PaperTradingEngine; no alternate-route claim | **Verified only in scoped route;** integration-wide behavior not tested |
| D5 — opposite-signal exit inactive | `auto_exit_on_opposite_signal` does not activate exit in inspected engine; config field is not used there | **Verified only in scoped route;** alternate route behavior not audited exhaustively |
| D6 — conditional recovery only with authoritative consistent Trade state | SQLite path now validates every terminal decision/order and filled Trade/position link, in addition to the previous open-state checks; the stale supplied in-memory simulator Trade concern remains unreproduced and unmodified | **H2 validation tests pass; partial** pending broader recovery matrix and H3 |
| D7 — preserve conflicts and block continuation | Contradictory non-position order/decision state, orphan/missing Trade links, context mismatch, and valid rejected/open/closed state are now covered by H2 tests | **H2 tests pass for listed cases; broader corruption/schema cases remain open** |
| D8 — process-crash/mid-write handling; no OS/power-loss claim | A few transaction/process crash tests pass; OS/power loss is explicitly not claimed; exact post-economic-fill crash point untested | **Partial**. Current evidence is narrower than full process lifecycle matrix |
| D9 — owner-controlled retention/archive | Archival requires a reference and due date; active open positions block archive | **Partial / unverified retention semantics**. No owner retention interval is established; test all active/unresolved references and archived record recovery |
| D10 — separate linked context records; no complete provenance claim | Four record kinds and opaque linkage exist; optional research context is not automatically supplied; schema versions and complete field validation absent | **Partial**. Record separation exists; semantic completeness and reproducibility are not proven |

## 12. Test commands and results

Environment: Windows host; exact Windows release was not separately recorded; CPython **3.12**; pytest version was not separately recorded. Tests ran from repository root. No tests or source were changed.

### Focused PAPER/lifecycle/policy

```text
python -m pytest tests/test_paper_policy_lifecycle_store.py tests/test_paper_trading.py tests/test_paper_economics_unified_13.py tests/test_trading_policy.py tests/test_phase206_all_paper_entrypoint_gates.py tests/test_trade_boundary_hardening.py tests/test_level4_rr_exit_policy.py tests/test_versioned_economics_phase6.py tests/test_policy_symbol_threading_phase132.py tests/test_paper_runtime_boundary_certification.py tests/test_hardening_stage123.py tests/test_backtest_runtime_boundary_certification.py -q
```

Exit code **0**, duration **14.82 s**, **158 passed**, **0 failed**, **34 subtests passed**. Snapshot guard: 2,735 covered files; no test-added files; start problems empty; seven restorations of `data/runtime/risk_policy_overrides.json` as the test suite's guard reports.

### Backtesting/accounting/OOS/identity regression

```text
python -m pytest tests/test_accounting_9q.py tests/test_backtester_hardening.py tests/test_backtester_economics_wiring_66.py tests/test_backtester_breakout.py tests/test_backtester.py tests/test_trade_simulator.py tests/test_oos_validation_18.py tests/test_oos_temporal_validation_phase1.py tests/test_oos_execution_input_validation_phase1.py tests/test_oos_row_provenance_20.py tests/test_strategy_identity_separation_phase165.py tests/test_strategy_identity_cross_platform_phase9.py -q
```

Exit code **1**, duration **12.60 s**, **135 passed**, **3 failed**, **34 subtests passed**. Exact failed node IDs:

- `tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate`
- `tests/test_oos_validation_18.py::TestStrategyIdentity::test_no_strategy_mutation_after_runs`
- `tests/test_strategy_identity_separation_phase165.py::TestStrategyIdentitySeparation::test_03_versioned_identities_structure_and_determinism`

All three compare observed strategy-core digest `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e` against expected `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. Historical pins were not changed.

### OOS module alone

```text
python -m pytest tests/test_oos_validation_18.py -q
```

Exit code **1**, duration **4.16 s**, **41 passed**, **2 failed**, **34 subtests passed**. The exact two failed node IDs are the first two above; both failed on the same observed/expected strategy-core digest mismatch.

### Isolated temporary-database probes

Temporary files were created outside the repository. No repository tests were added.

- Normal RR refusal after captured trailing promotion: reproduced registry `PENDING` vs SQLite `REJECTED`; no Trade opened.
- Repeated `begin_candle` with an already completed `bar_key`: accepted; duplicate-key guard absent.
- Tampered order status inconsistent with a rejected decision and no position: `load_state()` returned state instead of rejecting.
- Trailing Trade with default/zero `initial_stop_loss`: validator accepted; simulator computed initial risk from 100 to 0 rather than from 100 to stop 95.

Temporary audit probe files were stored under the OS temp directory, not the repository. One failed probe left two uniquely named temporary directories after a Windows handle-close error; a cleanup command was attempted but the execution environment rejected it. They are outside the repository and do not affect the worktree or evidence snapshot. Later probes used separate uniquely named temporary files/directories; no cleanup was attempted against user files.

### Manifest and diff checks

Before creating this audit document:

```text
python scripts/generate_manifest.py --verify --strict
MANIFEST_PASS (0 problems)
```

The repository snapshot guard reported **2,735 covered files**. After adding this document, the canonical manifest write and strict verification were run; see final report for exact output. `git diff --check` was run after documentation/manifest updates and passed.

## 13. Prioritized remediation proposal (not implemented)

1. Fix and test registry-owned terminalization after order copies; enforce eligible status at every fill entrypoint. Reconcile in-memory registry, decision, order, position, and Trade on every ordinary result.
2. Expand `load_state` into whole-ledger validation before any state is returned. Reject every decision/order status mismatch, orphan fill, absent Trade, invalid context parent, unsupported payload/schema, event inconsistency, and duplicate active/replay identity.
3. Define duplicate candle identity (at minimum symbol/timeframe/bar timestamp) and reject or return the previously recorded outcome; make pipeline and store replay semantics agree.
4. Make missing accepted-intent context fail closed; explicitly distinguish a newly created same-candle fallback signal from a previously accepted intent with missing provenance.
5. Align Trade validation and simulator initial-risk semantics. Reject or evidence-migrate absent initial stop on trailing Trade recovery; validate trailing state coherence.
6. Establish the actual supported PAPER entrypoints and integrate or explicitly exclude each. Verify store authority and restart behavior for each route, including BrokerEngine dry-run, VerifiedPaperRuntime and queue-aware modes.
7. Add deterministic concurrency and fault-injection coverage for policy/cost replacement, shared contexts, duplicate processing, each persistence boundary, commit failure, malformed schema/DB, stale secondary state, and recovery after the simulated fill mutation. Keep OS/power-loss durability claims out until independently qualified.
8. Revisit the three strategy-identity failures in their own provenance audit. Do not edit historical pins or artifacts to obtain green tests.

## 14. Remaining questions and unsupported guarantees

- Which PAPER entrypoint(s) are in operational use, and is `PaperTradingEngine` the intended canonical route?
- Should repeated candle delivery be rejected, deduplicated to the old result, or explicitly treated as a new decision? The current code does not define this at the store boundary.
- What reconciliation workflow can an operator use after unresolved DB/in-memory divergence? No tool was found in the inspected paths.
- Is there an owner-approved retention interval? No duration was inferred.
- Does supported deployment restrict the SQLite database to a qualified local filesystem? No OS/power-loss or network/removable filesystem guarantee is established.
- Full transaction atomicity across a whole candle is not provided; only method-level SQLite transactions exist.
- Concurrent mutation of process-global PAPER cost settings and two engines sharing one PipelineContext are not covered by deterministic tests.
- Historical OOS and strategy identity records retain their historical meaning; this audit does not reconstruct or reinterpret them under current runtime policy.

## 15. Final release classification

The audited functionality remains **PAPER / RESEARCH ONLY; LIVE NO-GO**. The two reproduced H1/H2 cases were remediated and their scoped regressions pass, but incomplete route adoption (H3), duplicate-bar semantics (M1), other recovery/capture gaps (M2–M4/L1), and the unrun full suite mean this is not end-to-end fail-closed recovery. Runtime-policy identity remains **NOT APPROVED**. No live trading, credentials, execution permission, risk limits, historical strategy pins, or research outcomes were modified. No commit or push was made.

## 16. H1/H2 remediation record

### H1 — registry-owned refusal and fill eligibility

- **Previous failure:** Trailing promotion copied a registered OrderIntent. A later normal refusal set only the copy to `REJECTED`; the registry retained `PENDING` while SQLite held `REJECTED`.
- **Root cause and change:** `PaperTradingEngine._execute_signal` now resolves a stable `order_id` to the registry-owned object and accepts only `NEW`/`PENDING` statuses. Trailing promotion mutates that canonical object, not a copy. `OrderRegistry.mark_rejected` requires the exact registered pending object; `mark_unresolved` preserves in-memory ambiguity if rejection transition fails. `_reject_paper_order` persists `REJECTED` only after successful registry transition. Fill marking resolves transformed/slippage adapters back to the registered intent, and a failed registry fill transition halts before SQLite can claim `FILLED`. Direct `_execute_signal` calls also reject a halted engine.
- **Regression evidence:** `test_all_normal_refusals_terminalize_registered_intent` runs expiry, kill switch, invalid geometry, R:R refusal after trailing promotion, and simulator refusal after trailing promotion through the slippage adapter, each with SQLite disabled and enabled. It checks refusal state, no Trade, and repeat invocation. `test_failed_registry_rejection_transition_halts_as_unresolved` injects a failed registry transition in both persistence modes.
- **Before/after:** Before, reproduced in-memory registry `PENDING` versus persisted `REJECTED`. After, the targeted cases report registry `REJECTED`, decision/order `REJECTED` when SQLite is enabled, no position/Trade, and a second direct attempt adds no decision and does not fill. Injected transition failure yields in-memory `UNRESOLVED`; with SQLite it yields decision/order/candle `UNRESOLVED` and halts.
- **Limitation:** This covers `PaperTradingEngine` only. Alternate PAPER routes remain H3. The tests do not establish whole-process recovery or close the separate duplicate completed bar issue M1.

### H2 — whole-ledger validation before recovery

- **Previous failure:** `load_state()` validated order/decision consistency only while iterating position rows. A rejected decision with a tampered `FILLED` order and no position passed recovery.
- **Root cause and change:** A new validation pass runs before `load_state()` returns. It checks every candle’s context kinds and parent links; every decision’s unique matching order and completed candle; matching terminal states; rejected rows having no Trade/position evidence; filled rows having matching order/Trade/position identity and context; every order linking to its corresponding decision; and every position having a filled decision. Malformed JSON, unsupported statuses, missing/wrong-kind context, and conflicting rows raise `LifecycleConflict`. No records are repaired or rewritten.
- **Regression evidence:** Added tests cover: rejected plus tampered filled order; filled decision/order without position; missing Trade identity; position without order; rejected phantom Trade reference; missing candle; missing and wrong-kind contexts; rejected plus position conflict; valid rejected lifecycle; valid filled/open lifecycle; valid filled/closed lifecycle.
- **Before/after:** Before, the audit tampering probe returned state for the rejected/filled mismatch. After, the H2 test expects and receives `LifecycleConflict`. Valid rejected/open/closed records still recover in their expected state.
- **Limitation:** This is not proof against all database corruption, same-version schema alteration, commit failures, event-log inconsistencies, OS crash or power loss. M4/L1 remain open; no operator reconciliation tool was added.

### Remediation verification (Windows, CPython 3.12)

Each command was run from the repository root with the manifest regenerated first so the pytest snapshot guard began clean.

| Scope | Command | Result | Duration | Exit |
|---|---|---:|---:|---:|
| H1 refusal matrix and transition-failure case | `python -m pytest tests/test_paper_policy_lifecycle_store.py::test_all_normal_refusals_terminalize_registered_intent tests/test_paper_policy_lifecycle_store.py::test_failed_registry_rejection_transition_halts_as_unresolved -q` | 12 passed; guard pristine; no additions/restores | 5.32 s | 0 |
| H2 database tampering and valid recovery matrix | `python -m pytest tests/test_paper_policy_lifecycle_store.py -k test_h2_ -q` | 12 passed, 24 deselected; guard pristine | 10.99 s | 0 |
| Existing PAPER/lifecycle/policy integration group | `python -m pytest tests/test_paper_policy_lifecycle_store.py tests/test_paper_trading.py tests/test_paper_economics_unified_13.py tests/test_trading_policy.py tests/test_phase206_all_paper_entrypoint_gates.py tests/test_trade_boundary_hardening.py tests/test_level4_rr_exit_policy.py tests/test_versioned_economics_phase6.py tests/test_policy_symbol_threading_phase132.py tests/test_paper_runtime_boundary_certification.py tests/test_hardening_stage123.py tests/test_backtest_runtime_boundary_certification.py -q` | 182 passed; guard pristine; 7 watched-file restorations | 29.46 s | 0 |
| OrderRegistry/execution regressions | `python -m pytest tests/test_execution_9q.py tests/test_execution_lifecycle.py tests/test_edge_forensics_14.py -q` | 72 passed; 9 subtests passed; guard pristine | 6.96 s | 0 |
| Accounting/Trade/backtest regression | `python -m pytest tests/test_accounting_9q.py tests/test_backtester_hardening.py tests/test_backtester_economics_wiring_66.py tests/test_backtester_breakout.py tests/test_backtester.py tests/test_trade_simulator.py tests/test_trade_boundary_hardening.py tests/test_level4_rr_exit_policy.py tests/test_versioned_economics_phase6.py -q` | 95 passed; guard pristine | 5.55 s | 0 |
| OOS and historical identity status | `python -m pytest tests/test_oos_validation_18.py -q` | 41 passed, 2 failed, 34 subtests passed; failures are the historical identity checks below | 4.01 s | 1 |
| Third previously observed identity mismatch | `python -m pytest tests/test_strategy_identity_separation_phase165.py::TestStrategyIdentitySeparation::test_03_versioned_identities_structure_and_determinism -q` | 1 failed; observed `a6267624…`, expected `f79aa68f…` | 1.77 s | 1 |

The unchanged historical failure node IDs are:

- `tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate`
- `tests/test_oos_validation_18.py::TestStrategyIdentity::test_no_strategy_mutation_after_runs`
- `tests/test_strategy_identity_separation_phase165.py::TestStrategyIdentitySeparation::test_03_versioned_identities_structure_and_determinism`

The current strategy-core digest remains `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e`; expected remains `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. No pin or historical artifact was changed. The full canonical suite was not run.

### Worktree and manifest record

The remediation began on `codex/production-hardening-next` at `501014b59ce2d325846eb751ea2d407a42f5a49f`; no commit or push was made. The pre-edit snapshot is `C:\Users\Admin\Projects\quantengine-h1h2-remediation-20261122-172009-30afed16`. At start: 0 staged, 68 modified tracked paths, 53 untracked paths. At finish: 0 staged, 68 modified tracked paths, 53 untracked paths. All 52 paths from the preceding adversarial snapshot were present at start with matching hashes. Of the 53 untracked files present at this milestone's start, 49 retained identical hashes; four were intentionally edited for the scoped implementation and documentation: `core/paper_trading/paper_lifecycle_store.py`, `docs/production/PAPER_POLICY_LIFECYCLE_ADVERSARIAL_AUDIT.md`, `docs/production/PAPER_POLICY_LIFECYCLE_IMPLEMENTATION.md`, and `tests/test_paper_policy_lifecycle_store.py`. The remaining 49 untracked files were present and hash-identical. No unrelated tracked diff was removed or overwritten.

At completion, `python scripts/generate_manifest.py --verify --strict` reported `MANIFEST_PASS (0 problems)` with 2,736 manifest entries; `git diff --check` exited 0 with no output. No tests were run after the final documentation/manifest-only update. No commit or push was made.

## 17. Realtime PAPER H3 follow-up (2026-11-22)

The preceding H3 finding described the then-unintegrated realtime `PaperRuntime → BrokerEngine(dry_run=True)` path. A later bounded implementation is recorded in `PAPER_RUNTIME_H3_IMPLEMENTATION.md`. It adds a coordinator only when an explicit lifecycle store is configured and the BrokerEngine is in dry-run mode; the production `main.py` PAPER branch now supplies `data/runtime/paper-lifecycle`. The design document remains a record of the pre-implementation analysis.

### Evidence and status

- The coordinated route captures policy and paper costs before pipeline execution, uses those captures in route/fill checks, binds the route to the registry-owned order, starts and terminalizes same-candle attempts, blocks direct route calls outside an active attempt, and suppresses opposite-signal-only exits in canonical coordinated PAPER.
- Basic isolated SQLite restart restores account, bars, open Trade, and closed Trade history after store validation. If an open Trade and external portfolio-release callback are present, startup deliberately raises `LifecycleConflict`; reservation state is not in the database. This is fail-closed, but it means normal production realtime wiring cannot currently resume an open Trade automatically.
- H3 remains **OPEN / PARTIAL**. The no-store direct caller path does not gain these semantics; duplicate completed candle keys (M1), atomic multi-setting cost capture, shared portfolio reservation persistence/recovery, and crash-boundary/failure-injection coverage remain unresolved. The authority alternatives, cross-instrument invariants, startup barrier and adversarial reservation matrix are specified in `PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md`; this design does not change the current fail-closed open-Trade startup behavior.
- Scope did not include `VerifiedPaperRuntime`, queue research execution, general policy identity, OS-crash/power-loss durability, or LIVE behavior.

### Follow-up verification (Windows, CPython 3.12)

| Scope | Command | Result | Exit |
|---|---|---:|---:|
| H3 focused integration | `python -m pytest tests/test_paper_runtime_h3_lifecycle.py -q` | 6 passed, 6 refusal-branch subtests; 8.87 s | 0 |
| Broker and live-boundary regression | `python -m pytest tests/test_broker_engine.py tests/test_live_boundary_14.py tests/test_live_block_11.py -q` | 71 passed; 6.91 s | 0 |
| Paper main wiring | `python -m pytest tests/test_paper_main_runtime.py -q` | 8 passed; 4.16 s | 0 |
| Realtime chain recovery-focused tests | `python -m pytest tests/test_realtime_chain_11c.py::TestRealtimePaperChain11C::test_full_chain_market_data_to_reconciliation tests/test_realtime_chain_11c.py::TestRestartRecovery11C::test_no_persistent_trading_state tests/test_realtime_chain_11c.py::TestRestartRecovery11C::test_clean_restart_rebuilds_state -q` | 3 passed; 20.37 s | 0 |
| Lifecycle store including existing H1/H2 cases | `python -m pytest tests/test_paper_policy_lifecycle_store.py -q` | 36 passed; 24.33 s | 0 |
| Paper runtime/accounting regression | `python -m pytest tests/test_paper_runtime_boundary_certification.py tests/test_paper_trading.py tests/test_paper_economics_unified_13.py -q` | 35 passed; 5.71 s | 0 |

The pytest snapshot guard reported a pristine start and zero restores for these completed commands. The full canonical suite was not run. An earlier combined realtime suite included long soak cases, was interrupted without a completed summary, and is not counted. A prior first attempt at the broker/live command had one test setup failure due to a missing `build_paper_engine` parameter; after correcting the signature, the full listed command passed.

The implementation does not resolve the historical strategy-identity failures recorded above. D1–D10 approval status is unchanged; runtime-policy identity remains **NOT APPROVED**. The route remains **PAPER / RESEARCH ONLY; LIVE NO-GO**.

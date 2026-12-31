# Policy Freeze Architecture Decision

**Decision date:** 2026-11-22  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Expected and actual HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Runtime-policy identity:** **NOT APPROVED**  
**Implementation:** **NOT AUTHORIZED BY THIS MILESTONE**  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Executive decision

**Architecture direction: use both scopes, for different lifetimes.** A bounded research execution needs one immutable run context from entry through result persistence. A long-lived PAPER process needs an immutable policy context bound to the order/decision lifecycle; updates should apply only to newly created contexts, while existing order and position behavior follows an explicitly approved policy. These are complementary consistency controls. Neither safely subsumes the other.

**Implementation readiness: NOT READY.** Current code has no run-level policy freeze, no per-order policy generation/context, no complete policy provenance in reports, and no PAPER order-state recovery binding. The current TradingPolicy snapshot is also not a safe identity source because loader behavior can discard input before snapshotting. Product semantics for an update while an order is pending or a position is open are not established. No code, schema, tests, execution behavior, or historical records are changed here.

A provisional layered architecture is supported as the target direction, but the precise policy for open orders/positions, update atomicity, and restart recovery remains unresolved. No runtime-policy digest should be emitted as complete until these decisions and input-validation blockers are resolved.

## Evidence reviewed

The assessment reviewed:

- `docs/production/RUNTIME_POLICY_RUN_FREEZE_DESIGN.md`
- `docs/production/RUNTIME_POLICY_IDENTITY_DESIGN_REVIEW.md`
- `docs/production/RUNTIME_POLICY_LIFECYCLE_AND_HISTORICAL_SEMANTICS_AUDIT.md`
- Policy lifecycle: `core/risk/trading_policy.py` (`TradingPolicy`, `TradingPolicyManager._load`, `snapshot`, setters, `policy_override`)
- Bounded research path: `core/research/oos_validation/execution.py:run_frozen_oos`, `core/setup/decision_engine.py:DecisionEngine.analyze`, `core/risk/risk_engine.py:RiskEngine.analyze`, `backtesting/backtester.py:Backtester.run`
- PAPER path: `core/runtime/paper_runtime.py`, `core/paper_trading/paper_trading_engine.py`, `core/execution/order_registry.py`, `core/backtesting/trade_simulator.py`, `core/backtesting/trade.py`, `core/backtesting/trade_registry.py`
- Live-only contrast: `core/live/broker_engine.py`, `core/live/reconciler.py`, `core/execution/order_executor.py`, `core/execution/live_safety_gate.py`
- Persisted evidence: `core/research/journal/order_record.py`, `core/research/journal/trade_record.py`, `core/research/journal/research_journal.py`, and historical Phase 17–26/release artifacts

No test suite or artifact builder was run. This is a source and documentation review.

## Actual consistency and lifecycle paths

### A. Bounded research run

`run_frozen_oos()` validates the supplied rows, constructs a new `PipelineContext`, `InstitutionalPipeline`, `TradeSimulator`, and `Backtester`, sets `QUANTENGINE_FROZEN_OOS` around `backtester.run(candles)`, then restores the previous environment value in `finally`. The backtest is bounded by the supplied candle list. The frozen branch in RiskEngine, DecisionEngine, and Backtester uses `FROZEN_ERA_MIN_RR` rather than looking up current TradingPolicy for those RR decisions.

This does **not** create a complete immutable research configuration. Position sizing reads `config.risk_settings.RISK_PER_TRADE`; constructors read starting balance; entry mode, entry delay/expiry, simulator assumptions, costs, and funding are separate inputs. The research executor returns funnel data, and report/artifact builders persist selected strategy/data/economic metadata. There is no common policy/run context passed through all consumers or referenced by all outputs.

A future bounded context could be constructed before pipeline execution and passed through the run. If its construction, source validation, or supported-input check fails, the run must stop before processing bars and before writing an output that appears reproducible. It must not silently fall back to current manager defaults. Frozen OOS should mark product TradingPolicy as not applicable and bind its frozen executor, threshold, source revision/tree, data, and economics instead.

### B. Long-lived PAPER run and order path

The canonical PAPER candle path is:

```mermaid
sequenceDiagram
    participant Feed as PaperRuntime feed
    participant Engine as PaperTradingEngine.run_candle
    participant Pipe as InstitutionalPipeline
    participant Risk as RiskEngine / DecisionEngine
    participant Policy as TradingPolicyManager
    participant Registry as OrderRegistry
    participant Sim as TradeSimulator
    participant Account as Paper Account / state file
    Feed->>Engine: validated candle
    Engine->>Pipe: on_candle
    Pipe->>Risk: candidate and risk analysis
    Risk->>Policy: trading_policy(symbol)
    Risk->>Registry: create(OrderIntent)
    Engine->>Policy: fresh lookup during _execute_signal
    Engine->>Policy: risk_reward_allowed performs another fresh lookup
    Engine->>Sim: open_trade(order)
    Sim-->>Engine: Trade or None (all-or-nothing)
    Engine->>Registry: mark_filled(order, trade)
    Engine->>Sim: update each candle / close trade
    Engine->>Account: book closed trade and persist paper state
```

Relevant implementation facts:

- `RiskEngine.analyze()` reads `trading_policy(symbol)`, later calls `risk_reward_allowed()` (which performs a new lookup), copies trailing values onto `OrderIntent`, then registers it with `OrderRegistry.create()` (`core/risk/risk_engine.py:469-511, 638-642`). `DecisionEngine.analyze()` also has separate policy lookup and RR gate operations (`core/setup/decision_engine.py:199-219`).
- `PaperTradingEngine.run_candle()` runs the pipeline, then `_execute_signal()`, updates the simulator, books closed trades, marks equity, and persists (`core/paper_trading/paper_trading_engine.py:281-363`).
- `_execute_signal()` may read policy again to promote a fixed-target order to trailing, then calls `risk_reward_allowed()` which looks up again (`:366-448`). A replacement between these operations can make creation and fill checks disagree. If fill proceeds, `TradeSimulator.open_trade()` copies the order’s trailing fields into the `Trade`; later `TradeSimulator.update()` uses trade fields, not a fresh TradingPolicy lookup, for trailing mechanics.
- The paper simulator opens a whole trade or returns no trade; the inspected `TradeSimulator.open_trade()` path has no partial-fill accounting. `PaperExecutionAdapter.execute()` records an in-memory would-be intent, while the canonical `PaperTradingEngine` fill path directly calls `TradeSimulator.open_trade()`. The paper adapter’s exchange `fetch`, `cancel`, `balance`, and `positions` operations raise `PaperOnlyError`.
- `OrderRegistry` can represent PENDING, FILLED, CANCELLED, REJECTED, EXPIRED, INVALIDATED, and live transit states including PARTIAL. Its `advance()` expiry path is called by `Backtester.run`; no `OrderRegistry.advance()` call was found in `PaperTradingEngine`/`core/runtime/paper_runtime.py`. Do not assume backtest expiry behavior applies to the PAPER runtime.
- `PaperTradingEngine._persist_state()` stores schema, bar count, account state, and serialized open Trade. It does not store `OrderRegistry` or policy generation/context. `TradeSimulator.export_trade_state()` serializes the open Trade; this can preserve copied trailing parameters, but not the source policy version/digest. Pending order/context recovery is therefore not established by this state file.
- `ResearchJournal` records order and trade facts. `OrderRecord` and `TradeRecord` have no policy context/generation field. The PAPER `report()` aggregates account and closed-trade registry facts; it does not bind a policy identity.

For the canonical PAPER path, current behavior after a policy change depends on lifecycle stage: a later lookup before fill can observe the new policy; after opening, copied trailing parameters remain on the Trade and drive simulator updates. There is no evidence that every policy field is frozen consistently from candidate creation through fill. Whether a changed policy should affect an already-open PAPER position is a product decision, not something the current code establishes.

### Live broker/reconciliation path is separate

The live path is reviewed only to avoid misapplying its behavior to PAPER; this decision does not authorize it.

`BrokerEngine._route()` performs geometry/RR checks and policy reads; it calls a separate RR gate that can look up policy again. `DeltaOrderExecutor.execute()` has a separate execution safety gate and additional economic checks. Acknowledgements are classified into working, filled, partial, rejected/cancelled/expired, or unknown states. PARTIAL/UNKNOWN halts routing. Full completion requires position/fill evidence. `OrderRegistry.mark_partial()` keeps a partial order nonterminal; partial exposure is not treated as a complete fill. The live reconciliation snapshot records order/position/ack facts but no policy version.

`Reconciler.startup_check()` skips exchange reconciliation for dry-run/PAPER. For live startup, a persisted open position or order requires explicit recovery; automatic full broker-state rehydration is unsupported. It does not restore the order intent, policy, or registry linkage. These live-only partial-fill and recovery controls cannot be treated as PAPER lifecycle guarantees.

## Independent scope assessment

### 1. One immutable context per bounded research run

**Strengths:** finite run boundary; one immutable source of configuration can cover the entire backtest/OOS execution; straightforward parent reference in final run output; construction failure can abort before research results are produced. Frozen OOS has an explicit `run_frozen_oos()` boundary and environment restoration.

**Gaps:** existing runtime code reads settings and manager state globally; context propagation touches RiskEngine, DecisionEngine, accounting/cost gates, simulator entry, and report builders. Current outputs do not share a context reference. Frozen OOS does not use product TradingPolicy for its explicit RR branches, so applying a product-policy snapshot there would misstate historical semantics. Other global settings still affect execution and need their own captured protocol context. There is no atomic capture of all these sources today.

**Assessment:** suitable and necessary for bounded research, but not present today. It will not solve policy changes in a long-running PAPER process.

### 2. One versioned context per PAPER decision/order lifecycle

**Strengths:** permits operator changes to apply to future orders without making different checks for one order observe different policy; can bind trailing/risk fields and decision evidence to the version used. It matches the canonical PAPER engine’s order-to-trade chain better than a permanent process freeze.

**Gaps:** current `OrderIntent`, `OrderRecord`, `TradeRecord`, persisted paper Trade, and report contain no policy generation/reference. `OrderRegistry` is in-memory and not included in the PAPER engine state file. An order version must survive pending state, fill, close, and restart. Current PAPER has all-or-nothing fills and lacks exchange cancel/fetch; any future retry/partial-fill design needs its own lifecycle contract. Existing current behavior does not determine whether an update should change an already-open position. A process-local counter alone cannot recover a version after restart.

**Assessment:** necessary for long-lived PAPER if changes may be accepted while the process runs. Not implementable safely until pending/open order update semantics, storage, and recovery are decided.

### 3. Layer both scopes

A run/session envelope provides the broader configuration and code/data/economics context. Within a long-lived PAPER session, each accepted order references the exact immutable policy context used for its policy-sensitive decision path; the run/session record records the ordered set of generations used. A bounded research run normally has one immutable context and does not admit an unrecorded mid-run policy transition.

**Assessment:** strongest architecture direction. The scopes are complementary: a per-order identity alone omits run-wide dataset, software, economics, and settings; a run-level context alone cannot tell which policy version governed each order if settings can change during the process. The layered design has greater storage, propagation, and recovery complexity and needs explicit product semantics.

## Adversarial failure-scenario matrix

| Scenario | Current behavior/evidence | Potential inconsistency | Required invariant | Safe failure and evidence |
| --- | --- | --- | --- | --- |
| Policy replacement between related checks | RiskEngine, paper fill, broker route, and cost paths can read policy then call a gate that looks up again. | One decision/order combines old trailing values with new RR bounds, or later fill is evaluated under a new policy. | One operation uses one immutable policy context/version end-to-end. | Reject/abort the affected operation on missing or mismatched context; barrier-controlled race tests prove a single version was used. |
| Concurrent policy updates | Setters lock replacement, but API read/merge/set is split; direct partial setters construct from defaults. | Lost partial update or a stale merged policy replaces a newer update. | Updates serialize against the latest generation or explicitly conflict. | Preserve prior active state on conflict; concurrent two-field update tests inspect final state and version history. |
| Configuration reload during a run | No general reload/freeze protocol found; manager loads at module initialization and can be mutated by setters. | Re-reading current manager changes later decisions; external file edits may not reload manager but can diverge durable bytes. | A run/order has a defined source snapshot and cannot switch silently. | Abort or create next generation; test external edits versus in-memory state and setter changes during a run. |
| Context creation failure | No context builder exists. Manager load errors raise; absent file uses defaults; unsupported raw entries can be skipped/ignored. | Caller may treat defaulted/partial state as a valid identity. | Unsupported/ambiguous source yields no context and no reproducibility claim. | Abort before run/order decision; inject parse/validation/source failures and verify no output or fill is emitted. |
| Unsupported/malformed policy | `_load()` wraps errors; empty normalized keys are skipped and unknown top-level fields ignored. Numeric strings/bools have coercion gaps. | Hash after load can omit malformed material input. | Strict source validation precedes normalization and hashing. | No identity and no context-bound order; adversarial invalid-input corpus confirms fail-closed behavior. |
| Process restart | PAPER state restores account and open Trade, not OrderRegistry/policy version. Live Reconciler halts on persisted active position/order and does not auto-rehydrate. | Recovered trade lacks source policy identity; current defaults may be mistaken for entry-time policy. | Restore exact versioned context or mark provenance unavailable and block affected lifecycle continuation per approved rule. | Never relabel with current policy; restart drills cover open, pending, and closed states. |
| Interrupted order lifecycle | Paper persists open trade but not order lifecycle registry; journal may record factual order events without policy context. | Restart cannot prove which policy governed pending/filled transition. | Durable lifecycle record links setup → order → trade → policy context/generation. | Mark lifecycle context incomplete; test crash/restart at every transition. |
| Partial fill followed by update | Canonical PAPER simulator has no partial-fill path. Live broker marks observed partial and halts; do not transfer this to PAPER. | Any future partial-fill extension could mix generations across remaining quantity and position. | All fill portions and residual order share a defined version or explicit versioned amendments. | Halt/mark unknown if context mismatch; test partial → update → resume only for an approved PAPER simulator contract. |
| Retry after update | PAPER path has no exchange fetch/retry; live watch fetches the same open order and handles status separately. | Recreated/retried intent may pick current manager values although original order used older values. | Retry preserves original order context; amendment explicitly creates a new versioned action. | Refuse retry when original context missing; tests compare original/retry context references. |
| Stale policy reference | Getter returns the current immutable dataclass object. Existing holder remains old after manager replacement; next lookup sees new. | A stale object can be combined with a fresh lookup or used beyond intended scope. | API requires an explicit context and expected generation; no silent manager fallback. | Fail on stale/missing context; tests retain old references through replacement and assert defined behavior. |
| Mixed versions in one report | Existing `OrderRecord`/`TradeRecord` and PAPER report do not record policy versions. | Aggregated result appears to reflect one configuration despite mixed decisions. | Report lists exactly the context(s) used and their applicability; absent evidence is incomplete. | Suppress complete-context identity; serialization tests reject missing or conflicting references. |
| Missing persisted context | PAPER state and broker snapshot have no policy identity field. | Restart may restore a trade without evidence for its policy source. | Missing reference remains `UNKNOWN/UNAVAILABLE`, never current-default substitution. | Preserve historical trade facts but mark identity unavailable; migration tests leave old records unchanged. |
| Recorded/consumed mismatch | No policy generation exists in `OrderIntent`, journal records, or paper state. | A future recorded value could differ from the context actually used by checks. | Every policy-sensitive decision records/verifies the context supplied to its consumer. | Refuse state transition and produce a non-secret mismatch event; fault-injection tests alter references. |

## Required invariants versus optional choices

### Required invariants

- A policy-sensitive decision cannot combine values from different policy versions.
- A bounded research run cannot observe manager replacement after its immutable context is frozen.
- Every PAPER order lifecycle can identify the context used for each relevant policy decision, or explicitly state that provenance is unavailable.
- Missing/unsupported context never silently falls back to current defaults in a context-required path.
- Persistence/recovery cannot relabel an old order/trade using the latest policy.
- Reports cannot claim more provenance than their stored context and event links support.
- Historical OOS is explicitly distinct from newly captured runtime policy; frozen records are not retroactively assigned current state.
- Context records contain no credentials, bearer tokens, or secret material.
- Unknown context versions and mismatched order/run references fail closed for identity claims.

### Optional choices requiring product/governance decision

- Whether policy updates are queued until a PAPER restart or become active for new orders immediately.
- Whether an open position keeps entry-time trailing/auto-exit parameters or adopts selected exit-policy changes.
- Whether a pending order is cancelled, preserved under original context, or explicitly amended when policy changes.
- Whether context version is a monotonic number, content digest, or both. A number alone is insufficient for restart reconstruction.
- Whether one report represents a single-policy run or a sequence of policy contexts.

## Architecture comparison

| Criterion | Bounded-run snapshot | Per-order PAPER context | Layered |
| --- | --- | --- | --- |
| Correctness | Strong for one bounded execution if all consumers receive same snapshot. | Strong for one order if all lifecycle steps retain its context. | Strongest across full run and order lifetimes. |
| Complexity | Medium: inject context across bounded execution and persist run reference. | High: propagate through order, trade, state, reports, and recovery. | Highest: both interfaces plus references and migration. |
| Compatibility | Can be additive to research executor; frozen path must keep historical semantics. | Changes OrderIntent/records/state persistence contract; legacy records lack context. | Requires both migrations and explicit mixed-version run behavior. |
| Concurrency | Replacement cannot affect frozen run after capture. | New versions can serve new orders; updates must be atomic. | Isolates research and PAPER scopes while retaining run-level history. |
| Persistence/recovery | Persist one run context reference with final report; bounded in-memory lifecycle. | Persist full context/version through pending/open/recovery. | Persist run envelope and each used order context/generation. |
| Failure containment | Fail whole bounded run before execution if context unavailable. | Fail affected decision/order; preserve existing lifecycle context. | Fail bounded run globally or affected PAPER order; accurately mark incomplete parent context. |
| Testability | Barrier tests and output-reference checks. | Lifecycle state-machine, race, restart, and update tests. | Cross-scope reference and full recovery tests. |

**Can one scope subsume the other? No.** A bounded run snapshot cannot explain a long-lived PAPER process that intentionally accepts policy changes unless it records all per-order generations. An order context cannot represent the full code/data/economics/configuration that makes a research run reproducible. Layering is justified by these distinct scopes, not by convenience.

## Persistence, recovery, and compatibility requirements

- A process-local generation must be backed by a durable, versioned context record or another reproducible reference. If that reference is missing after restart, do not infer from the currently loaded JSON.
- Persist context references atomically with the associated order/trade state, or provide recoverable event ordering so a crash cannot leave an order transition without its policy reference.
- Preserve legacy `OrderRecord`, `TradeRecord`, paper-state, broker-snapshot, OOS, and release artifacts. Old records remain `LEGACY_CONTEXT_INCOMPLETE`; do not backfill them with current policy.
- If a PAPER process restarts with a pending order or open position whose context cannot be recovered, preserve observed facts and apply a separately approved fail-closed recovery rule. Current live recovery halting behavior is not proof of a PAPER recovery contract.
- Policy updates that affect pending/open lifecycles need explicit amendment/cancellation semantics and event linkage. A retry must retain original context unless represented as an explicit new action.
- Any future research run context must also bind strategy identity, source tree/code revision, dataset/instrument identity, cost/slippage/funding assumptions, execution/fill model, research parameters, and software/schema versions. A policy context alone is insufficient.
- Secret material is excluded. Safe execution-gate attestation and readiness status remain separate from policy identity.

## Ordered implementation prerequisites and test strategy

1. Approve policy-change semantics for bounded research, pending PAPER orders, open PAPER positions, and restart.
2. Resolve strict policy source parsing and type/key normalization so unsupported raw values cannot disappear before context construction.
3. Choose transaction behavior for concurrent API updates and persistence failures; test no lost updates and no memory/disk divergence.
4. Define immutable run context and immutable per-order context APIs, including exact run/order ownership and stale-version handling.
5. Map every consumer and ensure context is passed end-to-end; prohibit fallback to manager globals in context-required paths.
6. Define durable context/reference storage and crash-safe ordering across order create, simulated fill, close, report, and restart. For future partial fills, specify version behavior before adding that path.
7. Add adversarial concurrency, mutation, partial-fill (only if supported), retry, restart, and missing-context tests. Assert no writes/orders or complete identity on unsupported state.
8. Verify output records reference the actual consumed context and that historical artifacts remain byte-for-byte unchanged. Run focused tests first, then the canonical suite when interpretable.
9. Only after independent review approve the separate policy identity schema. This task provides no implementation authorization and does not approve identity registration.

## Verification and status

Documentation-only milestone. No application code, tests, schemas, risk/strategy settings, credentials, execution controls, historical pins, or artifacts changed. No tests, OOS calculations, or artifact builders were run.

At start: branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`; 0 staged paths, 61 unstaged tracked paths, 43 untracked files. Starting tracked diff: 61 files changed, 1,611 insertions, 477 deletions. Preservation records:

- Status: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-freeze-decision-20261122-080326-560-status.txt`
- Staged patch: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-freeze-decision-20261122-080326-560-staged.patch`
- Unstaged tracked patch: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-freeze-decision-20261122-080326-560-unstaged.patch`
- Untracked-file inventory: `C:\Users\Admin\Projects\quantengine-baseline-logs\policy-freeze-decision-20261122-080326-560-untracked.txt`

Final status and strict manifest results are reported after canonical manifest verification. No commit or push was made.

**Runtime-policy identity: NOT APPROVED. Implementation: NOT AUTHORIZED BY THIS MILESTONE. PAPER / RESEARCH ONLY; LIVE NO-GO.**

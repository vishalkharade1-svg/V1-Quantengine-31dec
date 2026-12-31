# H3 — Realtime PAPER Lifecycle Integration Design

**Status:** Design and implementation-readiness audit; no runtime code changed  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Related finding:** H3 in `PAPER_POLICY_LIFECYCLE_ADVERSARIAL_AUDIT.md`  
**Owner semantics:** D1–D10 remain as recorded; this document does not change approvals or authorize a new behavior.

## Purpose and decision

The existing lifecycle store is integrated into `PaperTradingEngine`, but the realtime `RealTimeEngine → PaperRuntime → BrokerEngine(dry_run=True)` route is the documented canonical feed-driven PAPER route and does not use that lifecycle. The paths are not behaviorally equivalent today. A store path added to `PaperRuntime` alone would not make them equivalent because `BrokerEngine` currently reads policy independently, does not terminalize all dry-run refusals, and has a separate exit path.

**Decision:** H3 needs a dedicated PAPER-runtime integration layer around the dry-run BrokerEngine lifecycle. Do not wire callbacks into shared live-order behavior or present the alternate path as covered until all acceptance cases below pass. This milestone is documentation-only because the integration boundary and restored-history behavior must be made explicit before implementing it.

## Verified route map

```text
RealTimeEngine._on_closed_candle
  -> per-instrument PaperRuntime.process_closed_candle
  -> BrokerEngine.run_candle (dry_run=True, PaperExecutionAdapter)
       -> PipelineContext.reset_cycle
       -> pipeline.on_candle
            -> DecisionEngine / RiskEngine
       -> BrokerEngine._route
            -> global TradingPolicyManager lookup
            -> geometry, gross R:R, post-cost gates
            -> TradeSimulator.open_trade (dry-run fill)
            -> OrderRegistry.mark_filled on successful fill
            -> early returns on refusal paths
       -> _manage_paper / TradeSimulator.update
       -> _book_closed / Account update
  -> optional ResearchJournal observer (non-transactional, exceptions swallowed)
```

`PaperTradingEngine` is a separate route. It explicitly captures policy and paper costs before its pipeline, terminalizes refusals, and can use `PaperLifecycleStore`. `RealTimeEngine` does not instantiate it; it constructs `PaperRuntime`, which constructs `BrokerEngine`.

`VerifiedPaperRuntime` is a separate transport sink that records a verified candle as a synthetic zero-quantity fill. The inspected path does not run a strategy, RiskEngine, OrderRegistry, TradeSimulator, or open-position lifecycle. It is not a PAPER order lifecycle to which D1–D10 can be applied as currently implemented.

`QueueAwarePaperExecutionEngine` is constructed by research/experiment scripts. No production runtime constructor was found for it in the inspected call sites. Treat it as a distinct research execution experiment unless a deployment entrypoint is demonstrated.

## Current behavior that prevents an H3 claim

| Surface | Verified current behavior | D1–D10 impact |
|---|---|---|
| Policy capture | `BrokerEngine.run_candle` resets the context and runs the pipeline without first setting `policy_capture`. `_route` and `_should_exit_trade` call the global `trading_policy` accessor. | A candle can use manager state directly; the frozen per-candle context used by DecisionEngine/RiskEngine in the other route is absent. |
| Costs | Dry-run `_route` reads `paper_cost_profile()` itself and falls back to intent costs if an exception occurs. | No shared captured cost object; failure fallback differs from the audited fail-closed PaperTradingEngine behavior. |
| Fill/refusal | Dry-run `open_trade` is synchronous in `_route`; successful fills call `OrderRegistry.mark_filled`. Geometry, policy gates, portfolio gate and simulator refusal return without a common PAPER terminal-refusal transition. | A refused registered order can remain PENDING and lack durable outcome evidence. |
| Same-candle | The pipeline produces and routes the intent in the same `run_candle` call. No multi-candle PAPER fill loop was found in this path. | This is compatible with D1 timing, but refusal terminalization and crash evidence are incomplete. |
| Open Trade | `TradeSimulator` manages the Trade. BrokerEngine also has a dry-run `_should_exit_trade` path that reads the current policy and can request exit on an opposite signal. | Captured management terms are mostly on Trade, but D5’s approved inactive behavior is contradicted in this route and runtime policy can change that exit. |
| Persistence | `PaperRuntime` passes no `lifecycle_store_path`; no BrokerEngine lifecycle ledger is opened. Its per-runtime simulator/account/TradeRegistry are in memory. | No durable linked decision, context, position, or restart-recovery record for this route. |
| Reporting | `ResearchJournal` runs after the engine call and catches its own exceptions. | Journal is an observer, not transactionally consistent lifecycle storage. |

The `_should_exit_trade` path checks explicit exit metadata before the opposite-signal policy. Any implementation must preserve any separately supported explicit exit signal behavior while keeping `auto_exit_on_opposite_signal` inactive for canonical PAPER, as selected in D5. It must not change LIVE routing or safety behavior.

## Bounded integration target

### In scope

The first H3 target is the actionable realtime path: `RealTimeEngine → PaperRuntime → BrokerEngine(dry_run=True)`. Preserve its existing strategy pipeline, data gate, portfolio gate, paper adapter, simulator and account behavior except where the approved D1–D10 contract requires consistent capture, refusal, persistence, and recovery semantics.

### Explicitly outside this target

- `dry_run=False` BrokerEngine behavior, live authorization, executor calls, reconciliation and broker state.
- `VerifiedPaperRuntime`’s synthetic zero-quantity sink; it has no strategy or Trade lifecycle to persist.
- Queue-aware research experiments unless a production PAPER call site is later demonstrated.
- Strategy thresholds, sizing, cost defaults, historical pins, OOS results, credentials and execution authority.

## Proposed architecture boundary

Use a PAPER-only lifecycle coordinator owned by `PaperRuntime`, and connect it through an explicit dry-run hook/subclass boundary. Do not make the generic BrokerEngine invoke persistence code unconditionally. Any shared BrokerEngine changes must be inert when `dry_run=False` and when no PAPER lifecycle coordinator is supplied; preferably keep orchestration in a PAPER-specific adapter/subclass so the live route is unchanged.

The coordinator must own the following per-candle sequence:

1. After `PipelineContext.reset_cycle()` and before `pipeline.on_candle`, capture immutable TradingPolicy and paper CostSpec once; install both on that candle’s context.
2. Persist separate TradingPolicy, execution-gate, and PAPER decision-context records plus an IN_PROGRESS candle before the strategy pipeline can produce an order.
3. After pipeline evaluation and before `_route`, resolve the registered order identity and persist its same-candle decision/order attempt. Missing IDs or mismatched context must block routing and mark the lifecycle unresolved.
4. Route gates and dry-run Trade construction must consume the captured policy and cost object. No second global policy or cost-profile read may affect that candle’s decision.
5. Every normal route refusal must terminalize the registry-owned intent and persist the same REJECTED result. If the registry transition fails, persist unresolved evidence and stop. No retries.
6. After dry-run fill/position management, atomically persist the terminal order outcome, open/closed Trade snapshot, account snapshot, and completed candle using the existing store transaction boundaries. A thrown or ambiguous route outcome leaves the candle/order unresolved.
7. On construction, `PaperRuntime` must either restore state from the configured lifecycle store after validation or refuse to continue if supplied in-memory simulator/account state conflicts with that store. It must not silently combine JSON and SQLite authorities.

This hook plan is a recommendation, not evidence that all current route branches have been instrumented. In particular, refusal reason coverage must include portfolio-gate decline, kill switch, malformed plan, gross/post-cost gate, invalid Trade, and simulator refusal.

## Multi-symbol persistence and recovery questions to settle in implementation design

`RealTimeEngine` creates one `PaperRuntime` per instrument identity. A configured store path must therefore be deterministic and collision-safe per canonical `(exchange, instrument_id, timeframe)` identity, rather than based on subscription order or display symbol alone. The implementation must reject two runtimes resolving to the same path unless they intentionally share one serialized multi-instrument store, which the current schema does not establish.

Additional recovery concerns require explicit handling:

- `TradeSimulator.current_trade`, `BrokerEngine.registry` of closed trades, `OrderRegistry`, account totals, and lifecycle-store rows are separate current objects. Recovery must specify which of these are restored and how their identities are cross-checked.
- The current lifecycle store persists account and current Trade but does not provide a BrokerEngine closed-ledger hydration API. Reopening a runtime can therefore recover an open position while its in-memory analytics ledger omits previously closed trades. Do not describe post-restart reports as complete unless the closed ledger is restored from validated records.
- `OrderRegistry` is process-local. A new registry may mint the same deterministic order ID after restart. The persistent store’s unique order ID currently rejects a duplicate insert, which is fail-closed but may pause a runtime. Any dedupe/recovery behavior must preserve D1 and must not replay an old fill.
- The research journal is post-run and best-effort. It cannot be used as the transaction authority for D8.
- Without a configured store, the route may offer same-process capture/terminal semantics but must make no durable recovery claim. The product wiring must decide whether realtime PAPER is permitted in that mode or must require durable storage.

## Required acceptance tests before claiming H3 resolved

1. `RealTimeEngine` constructs a per-instrument PaperRuntime with the intended, unique lifecycle store path; two symbols/timeframes cannot collide.
2. A deterministic policy update between capture and pipeline gates does not change one candle’s risk/R:R/fill decision; the next candle sees the new policy.
3. A deterministic cost-setting/capture test proves the fill and persisted context use the same CostSpec and profile label.
4. Each refusal branch leaves the registry-owned order, decision and SQLite order row in matching terminal state; repeat route invocation cannot retry it.
5. Captured fixed-target promotion, slippage adapter, simulator refusal and post-cost refusal all preserve canonical intent identity and terminal state.
6. A successful same-candle fill links setup → order → Trade → position → context; same-candle stop/target close is persisted as CLOSED consistently.
7. A later candle cannot fill an old refused or unresolved intent.
8. D5: an opposite signal alone does not close an open PAPER position when the policy flag is true; explicit supported exit actions retain their approved semantics. No live order submission is invoked by these tests.
9. Policy update while a position is open does not replace its copied stop/target/trailing terms; management uses the persisted Trade state.
10. Process interruption before pipeline, after order-attempt persistence, after simulated fill mutation, before transaction commit, and after commit produces only validated recovery or an operator-required unresolved result.
11. Restart tests cover an open Trade with valid provenance, missing/corrupt context, conflicting in-memory simulator state, duplicate order ID, and per-instrument path collision.
12. Every failure preserves records without automatic merge, rewrite, or current-policy substitution.
13. Existing live BrokerEngine routing/safety tests remain unchanged and pass; test instrumentation proves the PAPER coordinator is never invoked for `dry_run=False`.
14. Existing `PaperTradingEngine` H1/H2 suites and full canonical tests on supported platforms remain green, except for the independently known historical strategy-identity mismatches which must remain separately reported.

No OS-crash or power-loss claim follows from these process interruption tests. The current SQLite limitations and M4/L1 remain applicable.

## Recommended implementation order

1. Freeze this route boundary and decide whether realtime PAPER requires an explicit store directory or may run with in-memory-only semantics.
2. Implement a PAPER-only lifecycle coordinator and safe BrokerEngine hook/subclass boundary; do not change shared LIVE behavior.
3. Route the same immutable policy/cost capture through DecisionEngine, RiskEngine, BrokerEngine gates, TradeSimulator and persisted contexts.
4. Terminalize all dry-run refusal paths through the registry-owned OrderIntent; fail unresolved on transition/persistence disagreement.
5. Add per-instrument store naming, account/open Trade restore, closed-ledger reporting semantics, and stale-state conflict rejection.
6. Add deterministic integration, refusal, recovery and live-isolation tests from the acceptance list.
7. Update H3 status only after the accepted entrypoints and tests are complete. Keep VerifiedPaperRuntime and research-only adapters explicitly scoped unless their responsibilities change.

## Status

- H3: **OPEN**; design boundary and acceptance criteria are documented, implementation not performed here.
- H1/H2: retain the remediation status and evidence in the adversarial audit.
- D1–D10 owner decisions: unchanged.
- Runtime-policy identity: **NOT APPROVED**.
- No application code or tests were changed in this design milestone. No commit or push.

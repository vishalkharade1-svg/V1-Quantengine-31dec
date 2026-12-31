# QuantEngine Master Development Baseline — 2026-11-25

**Phase:** 0 — repository forensics and baseline
**Assessment:** source inventory and documentation only; no runtime implementation
**Safety classification:** PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED

## 1. Scope and evidence limits

This report starts the master development mandate at Phase 0. It records the checked-out repository, pre-existing worktree, architecture entry points, available focused test files, and known risks already present in source or prior reports. It is not a complete design review, a test result, a runtime verification, a profitability assessment, or authorization for later phases.

Evidence labels used here:

- **Static inventory:** file, class, function, caller, or test name exists in the current checkout.
- **Prior report:** an earlier document says a behavior was observed; this phase did not rerun it.
- **Unknown:** this inventory does not prove runtime behavior, data authenticity, restart durability, or completeness.
- **Safe to extend:** a recommendation for a future bounded change, conditional on its stated prerequisites and tests.

All source files and tests were left unchanged. No tests, runtime, data collector, application, broker route, or external provider were run.

## 2. Repository and preservation baseline

| Item | Observed |
|---|---|
| Desktop working directory | `C:\Users\Admin\Downloads\ORIGINAL-QUANTENGINE-30OCT-main` (exported tree; not used as the working Git repository) |
| Authentic repository root | `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT` |
| Branch | `codex/production-hardening-next` |
| HEAD | `501014b59ce2d325846eb751ea2d407a42f5a49f` |
| Python | CPython 3.12.10 |
| OS | Windows 10.0.19045.0 |
| Staged paths | 0 |
| Modified tracked paths | 98 |
| Untracked files (`git ls-files --others --exclude-standard`) | 96 |
| Deleted / renamed paths | 0 / 0 |
| Status entries with `--untracked-files=all` | 194 |
| Local branch versus `origin/main` | same commit; ahead 0 / behind 0 |
| Existing `BUILD_MANIFEST.sha256` | already modified before Phase 0; preserved untouched |

The prior report counts in the mandate are historical. The live status above is the Phase 0 starting point. The complete pre-existing changed-path inventory and SHA-256 hashes for the 98 modified tracked files and 96 untracked files are recorded in the external snapshot inventory. The copy contains the full repository tree, including `.git`, ignored files, data, caches, and runtime-state paths; it is outside the source repository.

**External preservation snapshot:** `C:\Users\Admin\Projects\quantengine-master-phase0-preservation-20261125-131732`
**Inventory:** `C:\Users\Admin\Projects\quantengine-master-phase0-preservation-20261125-131732\PHASE0_BASELINE_INVENTORY.json`
The copied file set was checked against the source tree and the changed/untracked path hashes matched at capture. The snapshot is a preservation copy, not a separate working checkout.

The checkout already contains extensive prior implementation and test changes. None are attributed to Phase 0. Do not use the manifest, status, or aggregate test counts as a substitute for reviewing their diffs and provenance in a later phase.

## 3. Architecture map — 30 subsystems

This map identifies source boundaries and candidate tests. A test filename is evidence of a test surface only; no test was run here. “Known gap” entries are either directly visible scope boundaries or explicitly attributed to prior documents, not fresh runtime findings.

| # | Subsystem | Current source entry points and primary records | Call path / dependencies | Test surface | Known gap, confidence, safe extension |
|---:|---|---|---|---|---|
| 1 | Market-data ingestion | `data/delta/public_event_stream.py`, `market_events.py`, `rest_candle_transport.py`, `product_normalizer.py`; `data/historical_loader.py` | Provider frame → normalization/provenance → event or candle consumer | `test_market_data_12.py`, `test_delta_market_events_phase1.py`, acquisition/provenance tests | Source modules are present. Provider authenticity and completeness are not established by file presence. **Confidence:** high for boundaries, unknown for live behavior. Extend only with source evidence and immutable provenance. |
| 2 | Exchange connectivity | `core/live/broker_engine.py`, `core/exchanges/delta/`, `data/delta/product_client.py`, `product_discovery.py` | Broker/exchange adapters and policy/execution gates | `test_broker_engine.py`, `test_live_boundary_14.py`, product/transport tests | Code can contain both data and execution integration. No route/provider was exercised. **Confidence:** static only. Preserve live isolation; no provider or broker work in Phase 0. |
| 3 | WebSocket streaming | `data/websocket_client.py`, `data/realtime/stream_worker.py`, `subscription_manager.py`, `stream_health.py`; Delta stream adapters | Transport → stream worker/subscription state → event/candle routing | `test_verified_public_candle_transport.py`, `test_delta_live_capture_phase79.py`, reconnect/transport tests | Reconnect and queue behavior require targeted runtime evidence. **Confidence:** module map only. Extend after data-quality and transport contracts are explicit. |
| 4 | Candle construction and quality | `data/candle_builder.py::CandleBuilder`; `data/delta/closed_candle_router.py`, `candle_finality.py`, `candle_continuity.py`, `candle_session_gate.py` | Events → candidate candle → finality/continuity/session gates → downstream consumers | `test_candle_builder_concurrency_9q.py`, `test_candle_finality_phase1.py`, `test_candle_continuity_phase1.py`, `test_closed_candle_router_phase1.py` | Gates exist; their integration coverage varies by entrypoint. **Prior report:** PAPER entrypoint gate wiring has been an ongoing audit concern. Extend only through entrypoint-by-entrypoint evidence. |
| 5 | Indicators | `core/indicators/indicator_engine.py::IndicatorEngine`, `atr.py`, `ema.py`, `rsi.py`, `sma.py`, `adx.py` | Candle/history windows → indicator values consumed by setup and analysis modules | `test_indicator_engine.py`, `test_indicator_contract.py` | Per-feature availability and warm-up semantics need caller-level review before new causal features. **Confidence:** source inventory. |
| 6 | Market structure | `core/market_structure/engine.py::MarketStructureEngine`, `swing_engine.py`, `bos_engine.py`, `choch_engine.py`, `causal_audit.py` | Candles/indicators → structure state/events → setup logic | `test_market_structure_contract.py`, `test_market_structure_causality_phase3.py` | Causality and session behavior must be assessed per feature. **Confidence:** source/test surfaces present; no new verification. |
| 7 | Strategy discovery | `core/scanning/symbol_pipeline.py::SymbolPipeline`; `core/research/discovery/discovery_runner.py`, `strategy_discovery.py` | Pipeline/research observations → candidate discovery and evaluation | `test_researcher_9m.py`, discovery and OOS tests | Discovery/research paths are distinct from execution authority. Experiment-selection independence is not established by this inventory. |
| 8 | Setup construction | `core/setup/trade_setup_builder.py::TradeSetupBuilder`, `setup_candidate.py`, `trade_setup.py`, `economic_setup_registry.py` | Strategy/pipeline context → candidate/setup → decision engine | `test_trade_setup_builder.py`, economic setup tests | Stable strategy identity propagation and exact policy binding have prior audit history; treat as a Phase 1 verification item. |
| 9 | Decision engine | `core/setup/decision_engine.py::DecisionEngine` | Setup candidate → deterministic validation/risk request | decision, policy, breakout and identity tests | Active-policy changes already exist as uncommitted work. Do not infer correctness from current source alone; verify identity and policy capture before extending. |
| 10 | Risk engine | `core/risk/risk_engine.py::RiskEngine`, `conservative_gates.py`, `market_data_gate.py`, `contract_gate.py` | Decision request → geometry/economics/risk checks → intent or refusal | `test_portfolio_risk_wiring.py`, `test_conservative_risk_gates_phase7.py`, `test_trading_policy.py` | Numeric portfolio limits are not all owner-resolved. **Safe extension:** only after units, basis, and authority are documented; do not invent limits. |
| 11 | Position sizing | `core/risk/position_sizer.py`, `position_size.py`, `allocator.py`, `capital.py` | Approved risk and instrument constraints → quantity/allocation | sizing, risk, option exposure tests | Multiple sizing/allocation modules exist; one-authority and unit reconciliation require call-graph review. No numeric policy change in Phase 0. |
| 12 | Active and frozen R:R policy | `core/risk/trading_policy.py::TradingPolicyManager`; `core/backtesting/accounting.py::risk_reward_allowed`, `selected_target_price`; `core/research/strategy_identity.py` | Active strategy policy through decision/PAPER/backtest; separate frozen historical branch | `test_trading_policy.py`, `test_strategy_rr_policy_m10.py`, frozen identity/OOS tests | Owner contract is strategy-specific 0.5:1–0.5:20; frozen OOS 1:6 remains separate. Existing implementation is dirty and requires independent propagation audit before extension. |
| 13 | Order execution | `core/execution/order_executor.py`, `execution_engine.py`, `order_ack.py`, `live_safety_gate.py` | Order intent → safety/risk checks → execution interface | `test_order_executor.py`, `test_execution_ack_12.py`, live boundary tests | Preserve LiveSafetyGate and mode separation. No execution or live route run in this phase. |
| 14 | Order registry | `core/execution/order_registry.py::OrderRegistry`, `order_intent.py` | Intent registration → explicit lifecycle transitions → Trade linkage | `test_order_lifecycle_phase26.py`, PAPER lifecycle and M8 tests | Lifecycle semantics and restart integration need adversarial testing. Existing M9 report contains prior findings; these are not freshly reproduced here. |
| 15 | Trade lifecycle | `core/backtesting/trade.py::Trade`, `trade_registry.py`, `paper_lifecycle_coordinator.py` | Accepted fill → Trade construction/linkage → close/outcome | accounting, order lifecycle, PAPER lifecycle tests | Backtest, PAPER, and live records have separate lifecycle components. Do not presume atomicity across them. |
| 16 | PAPER engine | `core/paper_trading/paper_trading_engine.py::PaperTradingEngine`, `core/runtime/paper_main.py`, `paper_runtime.py`, `gated_paper_entrypoints.py` | Market event/candle → data gate → pipeline decision → PAPER lifecycle coordinator | `test_paper_main_runtime.py`, `test_paper_entrypoint_9pg.py`, `test_paper_runtime_h3_lifecycle.py` | H3 and policy/lifecycle history is extensive. All launch/entry points require separate gate coverage; runtime was not started. |
| 17 | Backtesting | `backtesting/backtester.py::Backtester`, `core/backtesting/trade_simulator.py::TradeSimulator`, `backtesting/portfolio_backtester.py` | History/signals → pending order → simulated fill/management → trade/accounting | `test_backtester.py`, `test_backtester_breakout.py`, `test_backtester_economics_wiring_66.py` | Prior M3/M4/M6/M7 reports identify intrabar, cost, overlap, and outcome-boundary work. These remain prior-report evidence until rerun. |
| 18 | Replay | `data/delta/event_replay.py`, `journal_candle_replay.py`, `data/realtime/verified_replay.py`, `core/replay/pipeline_runner.py` | Captured/journal events → deterministic consumer path | `test_event_replay_phase1.py`, `test_journal_candle_replay_phase8.py`, `test_verified_transport_replay_phase24.py` | Reproducibility depends on event ordering, source timestamps, and fixture provenance. No replay executed. |
| 19 | Accounting and metrics | `core/backtesting/accounting.py`; `core/analytics/performance.py`; `core/backtesting/trade_simulator.py` | Fill/close values → gross/net P&L, account and performance summaries | `test_accounting_9q.py`, `test_account.py`, `test_paper_economics_unified_13.py` | Economics changes are pre-existing. Cross-path equivalence and exactly-once semantics are not certified by Phase 0. |
| 20 | Costs | `core/risk/costs.py`, `core/execution/economics.py`, backtest cost interfaces | Candidate notional/price → commission, slippage and post-cost checks | `test_cost_resize_failure_m4.py`, `test_post_cost_rr_13.py`, cost protocol tests | Prior M4/M6 reports described resize/cost integrity risks. Keep configured production assumptions unchanged; no cost behavior tested here. |
| 21 | Portfolio state and risk | `core/risk/portfolio.py::PortfolioRiskManager`, `portfolio_state.py::PortfolioState`, `account_state.py` | Position/risk observations → portfolio eligibility state | portfolio risk and capital tests | Do not assume local `Account` projections are a shared authority. PR5 persistence topology remains a separate owner gate in existing records. |
| 22 | Capital allocation and reservations | `core/risk/allocator.py`, `capital.py`, `core/execution/order_registry.py`; PAPER coordinator/store | Candidate allocation and lifecycle holds; some local/account-level state | `test_portfolio_capital_8b.py`, portfolio wiring, PAPER lifecycle tests | A single shared durable reservation authority is not implemented as an approved topology. Do not implement portfolio recovery or infer atomically shared capital. |
| 23 | Reconciliation | `core/live/reconciler.py`, `core/reconciliation/`, `core/execution/position_fill_reconciliation.py` | Local order/trade evidence ↔ execution/reconciliation records | reconciliation adversarial and execution economics tests | Evidence scope and persistence vary by path. No broker/provider evidence was obtained. |
| 24 | Persistence | `core/paper_trading/paper_lifecycle_store.py::PaperLifecycleStore`, `core/execution/order_registry.py`, `core/research/acquisition/`, history/event stores | SQLite/JSON/event stores persist distinct records | `test_paper_policy_lifecycle_store.py`, history/database, journal persistence tests | Multiple persistence authorities exist for different subsystems; cross-store transaction atomicity is not established. |
| 25 | Restart recovery | `core/runtime/paper_lifecycle_coordinator.py::restore`, lifecycle store validation, execution recovery modules | Persisted lifecycle read/validation before route activation (path-specific) | `test_phase191_crash_recovery.py`, `test_phase198_durable_recovery.py`, PAPER lifecycle tests | **Prior M9 report:** backtester registry re-entry/durable Order–Trade linkage limitations were reported. OS-crash/power-loss durability remains NOT ESTABLISHED. |
| 26 | Security and authorization | `core/execution/live_safety_gate.py::LiveSafetyGate`, testnet safety/authorization gates, evidence/security scripts | Mode and authorization gates before execution; repository scanning/evidence controls | `test_live_boundary_14.py`, `test_live_block_11.py`, security tests | Historical Delta credential exposure remains unresolved per prior project records. No credentials inspected or printed. Live remains NO-GO. |
| 27 | Monitoring and health | `core/monitoring/service.py`, `api_server.py`, `mobile_push_gateway.py` | Runtime state and diagnostics → API/service views | monitoring service/API tests | A displayed state is not proof of backend enforcement. No app/server run. |
| 28 | Dashboard | `core/monitoring/dashboard.html`, API endpoints in `api_server.py` | Browser UI → authenticated/validated policy/status endpoints | `test_api_server_9pf.py`, dashboard/API tests | Frontend and backend agreement must be verified per action; no browser or server run. |
| 29 | Research and OOS | `core/research/oos/`, `oos_validation/`, `acquisition/`, `researcher/`, `expiry_squeeze/` | Dataset/provenance → split/validation → report; separate recorder/replay | OOS, feasibility, provenance, quality, expiry-squeeze tests | **Prior reports:** OOS independence/source authenticity not established; SENSEX 101 completed 4-minute bars / 404 minutes versus cited 375-minute session remains unresolved. No data/provider used here. |
| 30 | ML infrastructure | `core/research/ml/split.py`, `analyzer.py`, `models.py`, `statistics.py`; `core/research/conditional_ml/` | Research observations/features → split, fit/evaluation and reporting | `test_research_ml_9g.py`, ML split/encoding tests | ML remains research-only and must not authorize orders. Dataset sufficiency, provenance, and independent validation remain separate evidence gates. |

## 4. Existing reports and protected evidence

The checkout contains a substantial pre-existing report set under `docs/production/`, including Milestones 1–9, current-state audit, remediation roadmap, strategy identity/R:R reports, PAPER lifecycle reports, OOS provenance/temporal reports, cost/walk-forward audits, platform/security reviews, and the Phase 33 compatibility analysis. Those paths are part of the pre-existing untracked `docs/production/` tree. This Phase 0 document is new; none of those reports were overwritten.

The working tree also contains modified scripts that build or recertify historical artifacts, modified strategy and OOS source, a modified manifest, and runtime/test data. They are protected baseline material. No Phase 0 command ran an artifact builder or changed historical evidence. Historical pin/artifact hashes were not recomputed in this inventory.

## 5. Initial risk and sequencing register

| Priority | Area | Baseline disposition | Gate before extension |
|---|---|---|---|
| Critical | Repository preservation | 98 modified tracked paths and 96 untracked status paths existed before this report. | Every later phase must diff against the external snapshot and baseline inventory; do not restore or overwrite. |
| Critical | Execution authority | Live broker, testnet, PAPER, and research code coexist. | Preserve LiveSafetyGate, mode boundaries, order identity and fail-closed behavior; no live route in this program. |
| Critical | Strategy identity and policy | Stable strategy-key and per-strategy active R:R changes exist in dirty source. | Phase 1 must trace identity from registry/context through order, Trade, persistence, and recovery. Missing identity remains blocked; do not infer targets. |
| High | PAPER lifecycle/recovery | Order registry, lifecycle coordinator and SQLite store coexist with simulator/account state. | Establish ownership, policy-capture linkage, refusal/unresolved semantics, restart and idempotency before adding strategy or portfolio scope. |
| High | Shared portfolio | Risk and portfolio abstractions exist; no approved PR5 implementation authorization is inferred here. | Keep PR5 unresolved and shared portfolio persistence/reservation implementation unauthorized until separately approved. |
| High | Market-data integrity | Delta event normalization, candle finality/continuity/session gates and PAPER data-quality gates exist. | Verify the gate on every real entrypoint; never fabricate or silently repair observations. |
| High | Research/OOS | Many split, acquisition, OOS, identity and artifact modules exist. | Preserve frozen evidence; require independent provenance, causality, interval boundaries, and freeze-before-evaluation evidence. |
| High | Cost and execution simulation | Backtester, simulator, accounting and configured costs exist and are modified in this baseline. | Reconcile quantity, final notional, costs, fills and accounting under current policy before trusting result metrics. |
| High | Expiry-squeeze research | Recorder, provider-neutral protocol and replay modules exist. | No provider selected; preserve 101-bar/404-minute requirement and unresolved session-boundary choice. |
| Medium | Monitoring/UI | API and dashboard exist. | Treat controls as presentation until backend authority and persistence are independently verified. |
| Medium | ML | Split/model/reporting modules exist. | Keep disabled for trading authority; no model training until dataset evidence gates pass. |

## 6. Phase 0 actions and verification

- Inspected repository identity, branch, HEAD, status counts, recent commit position, top-level structure, relevant source/test paths, existing production reports, Python and OS versions.
- Created the external full-tree preservation copy and a SHA-256 inventory of the pre-existing modified and untracked status paths.
- Confirmed the changed/untracked path hashes matched the copied snapshot at capture.
- Did not run pytest, application code, providers, brokers, artifact builders, identity recertification, manifest generation, or database migrations.
- Did not modify application code, tests, configuration, saved policy data, historical pins, frozen artifacts, or the manifest.
- No test result is claimed by this report.

## 7. Phase 0 outcome and next phase

**Phase 0: complete as a bounded static inventory; runtime correctness remains unverified.** The repository identity matches the expected branch and HEAD. The worktree is already extensively modified; its current 98/96 inventory is the protected baseline for subsequent work.

**Recommended next phase: Phase 1 — core identity, policy, and state consistency.** Start with a read-only trace of `PipelineRegistry` / `SymbolPipeline` → `PipelineContext.strategy_id` → setup/decision/risk → `OrderIntent` → PAPER policy capture and registry → `Trade` → SQLite persistence/recovery. Verify identity consistency after restart, missing/invalid IDs, strategy-specific policy provenance, and whether `recheck_rr` has supported callers. Do not migrate portfolio persistence or activate a strategy as part of this next gate.

**No implementation, test execution, provider access, broker activity, strategy activation, target save, commit, or push occurred in Phase 0.**


## 8. Proposed next implementation slice — Phase 1

The next slice should begin with a read-only call-path review and then implement only verified identity/policy capture gaps. It must not alter shared-portfolio topology, risk numbers, the saved legacy policy, historical identity evidence, or execution mode boundaries.

**Files/interfaces to review first:**

- `core/runtime/pipeline_registry.py::PipelineRegistry` and `core/scanning/symbol_pipeline.py::SymbolPipeline` for the identity source.
- `core/pipeline/pipeline_context.py::PipelineContext.strategy_id` for context ownership.
- `core/setup/trade_setup_builder.py::TradeSetupBuilder` and `core/setup/decision_engine.py::DecisionEngine` for identity propagation from setup to decision.
- `core/risk/risk_engine.py::RiskEngine`, `core/risk/order_intent.py::OrderIntent`, and `core/risk/trading_policy.py::TradingPolicyManager` for policy lookup and captured policy version.
- `core/paper_trading/paper_trading_engine.py::PaperTradingEngine._execute_signal`, `core/runtime/paper_lifecycle_coordinator.py::PaperRuntimeLifecycle`, and `core/paper_trading/paper_lifecycle_store.py::PaperLifecycleStore` for registration, persistence, and restore.
- `core/backtesting/trade.py::Trade`, `core/backtesting/trade_simulator.py::TradeSimulator`, and `core/execution/order_registry.py::OrderRegistry` for durable identity and linkage boundaries.

The interface contract to verify is one stable `strategy_id` carried without substitution from pipeline context through setup, risk request, OrderIntent, policy capture, Trade, and persisted recovery record. Policy capture should preserve the selected policy identifier/version and remain immutable for the lifetime of the trade. Restore must use persisted trade ownership and must not adopt the currently configured pipeline identity. Missing, malformed, duplicate, or contradictory identity/policy evidence must block management or recovery pending explicit reconciliation.

**Focused regression surface:**

- `tests/test_strategy_rr_policy_m10.py`
- `tests/test_strategy_identity_cross_platform_phase9.py`
- `tests/test_paper_runtime_h3_lifecycle.py`
- `tests/test_paper_policy_lifecycle_store.py`
- `tests/test_verified_strategy_dispatch_phase5.py`
- `tests/test_phase206_all_paper_entrypoint_gates.py`

These are candidate test files, not verified safe-to-run commands. Before execution, inspect `tests/conftest.py`, session hooks, artifact writes, and runtime-data fixtures; run only in a disposable copy that cannot write back to this checkout.

**Main risks:** accidental reassignment of an open Trade after configuration changes; silently inferring a target from legacy bounds; schema migration that rewrites old records; mismatched registry/Trade/policy state; and a test hook restoring files. Keep the existing strategy blocked if its selected target is absent. Do not claim durable recovery until its persistence boundaries and failure tests prove it.

**Acceptance criteria:** stable identity survives normal persistence/restart; restore rejects missing, malformed, contradictory, or wrong-version policy evidence without reassignment or retry; policy capture is immutable and auditable; active policy stays strategy-specific; frozen OOS policy/pins are unchanged; existing saved policy is untouched; all relevant failure-injection tests reach their intended boundary; and all validation runs in an isolated checkout with the original worktree hashes unchanged.

Phase 1 should stop before any shared portfolio implementation. The existing Milestone 9 report records prior integrity failures; independently recheck them rather than treating the report as current runtime proof.

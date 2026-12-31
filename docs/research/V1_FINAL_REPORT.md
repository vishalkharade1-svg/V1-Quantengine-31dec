# QUANTENGINE — DASHBOARD, STRATEGY EDGE & PAPER TRADING V1 REPORT

Date: 2026-12-30. Mode throughout: **PAPER / RESEARCH ONLY — LIVE EXECUTION
DISABLED — NO EDGE ESTABLISHED.**

### 1. Overall verdict

PARTIALLY COMPLETE — dashboard intelligence, persisted-evidence strategy
intelligence, safety verification and genuine-data paper replay were executed
and measured; no repeatable edge was found and none is claimed. The bounded
direct-engine replay exposed a fail-closed halt (see §7–§8), which is
reported rather than worked around with fabricated fills.

### 2. Initial repository and runtime baseline

See `V1_FORENSIC_BASELINE.md`. Branch `codex/production-hardening-next`,
HEAD `501014b`, dirty tree 408 at baseline. Owner instance running
(2 processes, dashboard HTTP 200); `ACCUM-E2E-2` RUNNING and left undisturbed.
51 discovery workflows (40 FAILED / 7 COMPLETED_NO_QUALIFIED / 4 DETECTED);
six owner lifecycle stores accumulating genuine candles with zero
decisions/orders/positions (gates disarmed by default).

### 3. Dashboard improvements

- New **Signal Monitor** workspace (15th): current signals and preserved
  rejections from the authenticated `/signals` snapshot only, with explicit
  "a signal is not an order" framing and honest NO CURRENT SNAPSHOT /
  NONE IN SNAPSHOT states.
- **Overview** gained a persisted-journal Live accumulation line
  (per-symbol unique candles, last candle, session count/status) fed by
  `/research/coverage`; unavailable states are printed when the journal is
  unavailable.
- **Strategy Lab** family-outcomes table extended with expectancy/trade and
  modelled costs alongside trades/net/profit-factor/HTF/qualification.
- Existing truthful-state machinery retained (BACKEND UNAVAILABLE, DATA
  STALE, INSUFFICIENT HISTORY, RESEARCH ELIGIBILITY NOT ESTABLISHED,
  feed verdicts, freshness). No fabricated/hardcoded market or portfolio
  values were added; the only `Math.random` uses in the dashboard mint SVG
  element IDs, never data.
- Browser verification (authenticated, saved credentials via private prompt):
  Overview accumulation line rendered; Signal Monitor rendered with honest
  empty states; zero console errors.

### 4. Strategy research findings

No new broad discovery campaign was run. Findings are from persisted
evidence (`evidence_v2*.json`, Groups 1–5), decomposed in
`EDGE_DIAGNOSIS_V1.md` / `edge_diagnosis_v1.json`:

- 167 persisted trade records: net −17.714605 after modelled costs,
  expectancy −0.106075/trade, win rate 18.6%, mean hold 412.5 bars.
- By exit: INITIAL_STOP 136 trades (−50.860960) vs TAKE_PROFIT 30
  (+33.143771) vs TRAILING_STOP 1. Break-even TP hit rate ≈25.3% at the
  observed payoff vs realised ≈18.0% — entry precision is the problem.
- By direction: BULLISH 95 (+6.055908, expectancy +0.063746) vs BEARISH 72
  (−23.770513, −0.330146) — overlapping/confounded, hypothesis only.
- That hypothesis was then tested under preregistration
  (`ENTRY_PRECISION_PREREGISTRATION.md`, `entry_precision_v1.json`,
  `entry_precision_assessment_v1.json`) on a verified untouched BTCUSDT 1m
  window (19,935 bars, Aug–Sep 2026, NEW_UNTOUCHED + ADMITTED): long-only
  primary 15 trades, net −0.295772, expectancy −0.019718, PF 0.614949;
  control 23 trades, net −1.026070; stressed long-only net −1.617853.
  Bearish subset remained worse (−0.082566 vs bullish −0.020212), but
  bullish expectancy stayed negative — **hypothesis rejected; NOT QUALIFIED**
  (sample <30, performance and stress gates fail on measured results).
- Prior preregistered results stand: HTF scoring and momentum veto inert
  (confidence saturation 91–100%); trend-override failed promotion
  (Group-4 pooled Δnet −0.598817, 1/4 positive; Group-5 heterogeneous);
  lifecycle/structure components decisive; breaker/mitigation non-decisive.
- Qualification policy v2 unchanged; zero-qualified results preserved
  across all 51 workflows. Walk-forward/OOS evidence and untouched-data
  governance (consumed windows incl. HTF) unchanged.

### 5. Strategy edge assessment

**No established edge.** Not preliminary-signal, not regime-specific, and
not repeatable out-of-sample. The bullish aggregate is weak, overlapping
and regime-confounded; it does not meet any qualification gate. Insufficient
evidence for any positive claim.

### 6. Paper-trading architecture

Canonical components reused, nothing new built alongside them:

- `PaperTradingEngine` (`core/paper_trading/paper_trading_engine.py`) drives
  the real `InstitutionalPipeline` explicitly per candle so RiskEngine
  always sizes before any fill; fills go through the shared
  `TradeSimulator.open_trade` (same SL/TP math as backtest).
- Production runtime assembly is PaperRuntime + `PaperRuntimeLifecycle`
  coordinator + BrokerEngine(dry_run) + paper entry/evaluation gates
  (both disarmed at restart by design).
- Persistence: authoritative fenced lifecycle store v5
  (`paper_lifecycle_store.py`) — candles, decisions, orders, positions,
  `paper_account_ledger`, resolutions; one setup → one order → one trade
  via OrderRegistry; kill-switch, geometry, RR-floor and same-candle
  eligibility gates run before fills; rejected/unresolved outcomes are
  terminalized or halt fail-closed for operator resolution.
- Fill realism in the V1 replay: explicit `fill_slippage_bps=5.0`
  (worse-price fills, recorded in every decision context) on top of the
  canonical paper cost profile captured per candle.

### 7. Genuine-data paper E2E

Two measured runs over genuine Delta public 1m candles
(`data/history/BTCUSDT_1m_delta_recent14d.json`, 2026-12-15T11:30Z window),
canonical `PaperTradingEngine` + real `InstitutionalPipeline` (RiskEngine
included), isolated temp lifecycle store, `fill_slippage_bps=5.0`,
simulated fills only (evidence: `paper_replay_e2e_v1.json`):

1. **Pre-fix run (halted, fail-closed):** halted at candle 743
   (ts 1797378780) with `ORDER_STATUS_NOT_FILL_ELIGIBLE`. Diagnosis
   (pipeline-only reproduction, same window): first DecisionEngine-accepted
   `SetupCandidate` (`BTCUSDT-1m-BEARISH-OB-721-...`, lifecycle ACCEPTED, no
   order_id/status) rejected by RiskEngine with
   `CONFIGURED_PAPER_RR_FLOOR`. The unregistered candidate was misclassified
   as an unresolved lifecycle. Fixed in both paper assemblies (§9); restart
   of the halted store correctly demanded operator resolution
   (`LifecycleRecoveryRequired`) rather than resuming.
2. **Post-fix run (clean, zero-trade):** 1500/1500 candles fed in 700.0s,
   no halt, `diag_unresolved=[]`. Stage observations: DecisionEngine
   accepted 14 candidates (280 rejected: Insufficient Risk Width 135,
   Weak Market 119, Trend Filter 106, Entry Too Far 5); RiskEngine rejected
   all 14 with `CONFIGURED_PAPER_RR_FLOOR`; **0 orders, 0 fills, 0 trades**
   — every candidate failed the configured RR floor in this window, so no
   simulated exposure was opened. Lifecycle store: 1500 candles COMPLETED,
   0 decisions/orders/positions, 1 ledger entry (INITIAL_CAPITAL).
   Restart check: fresh engine on the same store restored
   `processed_bars=1500`, balance 2000, 0 trades, no open trade.

The owner instance itself remains a genuine zero-trade session (gates
disarmed; §2). No fills were fabricated to make the E2E "succeed":
tuning the RR policy until something filled would have been gate-weakening.

### 8. Accounting verification

Independently recomputed from the persisted replay evidence + lifecycle DB:

- Ledger: 1 entry (INITIAL_CAPITAL 2000.0); running-balance recomputation
  from amounts matches every `balance_after` (0 mismatches); final
  recomputed balance 2000.0.
- Account identity: starting_balance 2000 + Σ trade PnL (0 trades) =
  reported balance/equity/free_margin 2000; realized_pnl 0.0. Match.
- Restart-restored account equals pre-close account (balance 2000,
  processed_bars 1500) — no double-counting on recovery (the halted
  pre-fix store likewise refused silent resume).
- Evidence-batch accounting (research): net −17.714605 over 167 trades is
  after modelled costs in those runs; expectancy/PF recomputed from
  persisted per-trade PnL in `edge_diagnosis_v1.json`.

### 9. Risk and safety verification

- `tests/test_paper_safety_v1.py`: LIVE_MODE/ALLOW_LIVE/LIVE_EXECUTE all
  false by default; EXECUTION_MODE paper; the entire `core/paper_trading`
  package contains no `place_order`/`submit_order`/`create_order`/`/v2/orders`
  token; RiskEngine/DecisionEngine/ExecutionEngine/TradeSetupBuilder all
  present in the canonical pipeline; PaperTradingEngine constructor takes
  no exchange credentials.
- Workstation API exposes no order-submission POST route (read-only market/
  strategy/paper-account/lifecycle reads; lifecycle *resolution* is the
  only paper-lifecycle POST and it resolves halts, it cannot create orders).
- Dashboard states plainly: "PAPER order submission: NOT EXPOSED",
  "Live execution: NO-GO".
- The first replay halt (§7) demonstrated fail-closed behaviour: an
  ineligible order status halted the lifecycle for operator resolution
  instead of filling. Diagnosis (pipeline-only reproduction) showed the
  exact cause at candle 743: a `SetupCandidate` (lifecycle ACCEPTED, no
  order_id/status) rejected by RiskEngine with
  `CONFIGURED_PAPER_RR_FLOOR`. That is a normal refusal, not ambiguity:
  `PaperTradingEngine._execute_signal` and
  `PaperRuntimeLifecycle.before_route` now treat an unregistered
  post-pipeline candidate as a no-route refusal (never fillable), while
  a missing registered-order reference still fails closed. Covered by
  `tests/test_paper_unregistered_signal_v1.py` (3 tests).

### 10. AI Operator

Typed allowlist only (`core/ai_operator/tool_registry.py`, modes enforced
server-side by `safety_policy.py`):

- OBSERVE: inspect_system_health, inspect_market_data_health,
  check_candle_integrity, inspect_dataset_provenance,
  inspect_expiry_squeeze_recorder, inspect_nse_provider_status,
  inspect_accumulation_status, list_available_strategies,
  inspect_risk_rejections, inspect_research_journal, get_job_status,
  compare_experiments, generate_diagnostic_report,
  list_research_instruments, inspect_instrument_research_status,
  discover_instrument_timeframes, inspect_indicator_catalog,
  inspect_scanner_catalog, get_discovery_job_status,
  get_candidate_summary, get_qualified_strategies,
  compare_qualified_strategies, get_instrument_research_report.
- CONTROLLED_AUTONOMY: run_research_backtest, reproduce_experiment,
  cancel_research_job, start_instrument_autonomous_research,
  reproduce_qualified_strategy, revalidate_strategy.
- Denied by construction: shell/code execution, credential access, live
  order submission, paper order creation, threshold/policy mutation
  outside typed configuration tools. Injection/mixed-objective requests
  are refused (covered by `tests/test_ai_operator.py`).

### 11. Testing

- `pytest tests/test_autonomous_discovery.py tests/test_ai_operator.py
  tests/test_strategy_lab.py tests/test_accumulation_sessions.py
  tests/test_paper_safety_v1.py tests/test_paper_unregistered_signal_v1.py
  tests/test_paper_policy_lifecycle_store.py
  tests/test_paper_quote_fill_model.py tests/test_paper_position_monitor.py
  tests/test_paper_strategy_evaluation_gate.py
  tests/test_paper_runtime_h3_lifecycle.py
  tests/test_direction_variant_v1.py -q -p no:cacheprovider`
  → **198 passed, 6 subtests passed** (exit 1 only from the known
  dirty-tree snapshot-guard marker, not a test failure).
- Dashboard smokes `tests/dashboard_*_smoke.js` → **29/29 passed**
  (account-permissions updated 14→15 workspaces; command-center stubbed
  the new async accumulation fetch).
- Fix-focused run first: `test_paper_unregistered_signal_v1.py` +
  `test_paper_policy_lifecycle_store.py` → 41 passed.
- `py_compile` clean on changed Python; `node --check` clean on extracted
  dashboard script; `git diff --check` clean on tracked changes.
- Authenticated browser verification of Signal Monitor + Overview
  accumulation line: rendered truthfully, zero console errors.
- Genuine replay: pre-fix halt reproduced + diagnosed pipeline-only;
  post-fix 1500-candle run clean (§7).

### 12. Acceptance matrix (Q01–Q24)

| # | Criterion | Verdict |
|---|---|---|
| Q01 | Forensic baseline measured before changes; dirty tree/processes preserved | PASS (`V1_FORENSIC_BASELINE.md`) |
| Q02 | `ACCUM-E2E-2` confirmed running and never stopped/restarted | PASS |
| Q03 | Dashboard distinguishes UNAVAILABLE/STALE/INSUFFICIENT/eligibility states | PASS |
| Q04 | No hardcoded/fabricated dashboard values | PASS (grep audit; random used only for SVG ids) |
| Q05 | Authenticated browser verification of new/changed screens | PASS |
| Q06 | Strategy intelligence surfaces persisted evidence incl. expectancy & costs | PASS |
| Q07 | Qualification policy v2 not weakened | PASS (no policy files changed) |
| Q08 | Effective-experiment dedup retained; duplicates never independent evidence | PASS (unchanged mechanism) |
| Q09 | HTF snapshots causal/as-of; override remains dormant default-off | PASS (unchanged) |
| Q10 | Zero-qualified preserved without threshold changes | PASS |
| Q11 | Edge diagnosis computed from persisted evidence only | PASS (`EDGE_DIAGNOSIS_V1.md`) |
| Q12 | Paper engine reuses canonical pipeline/TradeSimulator/RiskEngine | PASS |
| Q13 | Simulated fills only; no exchange-submission path in paper package | PASS (`test_paper_safety_v1.py`) |
| Q14 | Conservative fill assumptions recorded per order/candle | PASS (5bps slippage + cost profile in decision context) |
| Q15 | Stale/invalid data fails closed | PASS (runtime freshness gates; replay halt) |
| Q16 | Duplicate signal/order/fill protection | PASS (OrderRegistry one-setup-one-order-one-trade) |
| Q17 | Persistent restart recovery without duplication | PASS — clean restart restored 1500 bars/2000 balance exactly; unresolved-candle restart correctly demands operator resolution instead of resuming |
| Q18 | Deterministic accounting independently checked | PASS (§8: ledger recomputation 0 mismatches; account identity holds) |
| Q19 | Paper dashboard wired to persisted engine state only | PASS |
| Q20 | AI Operator tools permitted/denied within existing permissions | PASS |
| Q21 | Genuine-data bounded paper E2E executed and measured | PASS — 1500 genuine candles, full canonical flow measured; zero fills because all 14 candidates failed the RR floor (zero-trade session, honestly reported) |
| Q22 | Limited preregistered edge experiments only where justified | PASS — one frozen experiment executed on verified untouched data; hypothesis rejected, NOT QUALIFIED, window registered consumed |
| Q23 | Live execution remains disabled by default and unreachable from paper | PASS |
| Q24 | Regression + smokes executed with exact counts reported | PASS (§11) |

### 13. Remaining weaknesses

- Replay throughput is slow (~1 candle/sec through the full pipeline +
  lifecycle persistence), so bounded windows are the practical unit for
  genuine-data paper E2E; a full 20k-bar replay is hours of compute.
- The unregistered-candidate halt found by genuine replay is fixed in
  both paper assemblies (see §9); long armed-evaluation sessions on the
  owner instance should still be watched on first enablement.
- Owner instance has never produced a paper order (gates disarmed);
  live-market execution quality therefore remains unmeasured.
- MAE/MFE were not persisted in evidence batches, limiting entry-precision
  decomposition to exit/direction/hold analysis.
- Venue volume degeneracy (Delta 1m ~88–100% zero-volume by symbol)
  remains a data-quality ceiling for volume-based signals.
- SENSEX live/historical data BLOCKED_BY_PROVIDER_ACCESS; NSE data use
  BLOCKED_BY_TERMS pending owner authorization.
- Dashboard freshness shows RESTART REQUIRED after frontend edits until
  the owner instance is restarted (deliberately not done mid-session).

### 14. Repository and runtime final state

- Branch `codex/production-hardening-next` @ `501014b`, dirty tree 412
  entries (preserved; no commits/pushes/history operations). V1 increment:
  dashboard Signal Monitor + Overview accumulation line + expectancy/cost
  columns; `test_paper_safety_v1.py`, `test_paper_unregistered_signal_v1.py`;
  unregistered-candidate fix in `paper_trading_engine.py` +
  `paper_lifecycle_coordinator.py`; docs `V1_FORENSIC_BASELINE.md`,
  `EDGE_DIAGNOSIS_V1.md`/`edge_diagnosis_v1.json`,
  `paper_replay_e2e_v1.json`, this report.
- Owner instance: running at final check (2 app processes, dashboard
  HTTP 200, 2026-12-30). It was **not** stopped or restarted by this work
  (no launcher invoked). `ACCUM-E2E-2` record RUNNING /
  COLLECTED_UNASSESSED and actively accruing: untouched BTCUSDT window
  strictly after the consumed span measured 1,689 bars (0.00% missing,
  87.5% zero-volume) at 2026-12-30T15:38Z — 3,311 bars short of the
  preregistered 5,000-bar admission minimum (≈55h continuous).
- Temp replay stores/scripts under `%TEMP%\opencode` removed.

### 15. Next recommended increment

Preregister one narrow entry-precision experiment on untouched data
(e.g. long-only variant of the mandatory-core pipeline, costs>0, full
qualification v2 gates frozen in advance) — the only hypothesis the
persisted evidence actually motivates. Do not arm paper entry on the
owner instance until that experiment resolves.

*Continuation (2026-12-30, user full authority): preregistration frozen in
`ENTRY_PRECISION_PREREGISTRATION.md`; canonical direction-filter mechanism
implemented + tested (`test_direction_variant_v1.py`). A longer untouched
pre-consumption BTC window (19,935 bars) was located via the governance
classifier, admitted, and used instead of waiting on ACCUM accumulation;
the experiment executed and the hypothesis was **rejected (NOT QUALIFIED)**
— see §4 and the Results section of the preregistration. The window is now
registered consumed; the ACCUM journal window after 1798543740 remains
untouched for a future replication only under a new preregistration.
Decisions recorded in `V1_CONTINUATION_DECISIONS.md`. Next step: no further
direction-filter variants on consumed data; any new edge hypothesis needs
its own untouched window (ACCUM replication) and fresh preregistration.
Do not arm paper entry on the owner instance.

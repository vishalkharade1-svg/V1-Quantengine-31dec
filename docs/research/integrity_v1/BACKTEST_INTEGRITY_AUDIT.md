# Backtest Integrity Audit V1

Baseline: `codex/production-hardening-next` @ `501014b`, dirty tree preserved
(417), owner instance undisturbed except one relaunched verification start
under explicit user authority (see KNOWN_LIMITATIONS). No credentials inspected.

## Canonical paths audited

- Backtest: `ResearchBacktestService.submit/_canonical_run` → `Backtester.run`
  (pipeline publish → pending pass → simulator update → expiry advance).
- Paper: `PaperTradingEngine._run_candle/_execute_signal` (explicit pipeline
  drive, RiskEngine before fill) and production `PaperRuntime` + coordinator.
- Simulator: `core/backtesting/trade_simulator.py` (`open_trade`, `update`).
- HTF: `ResearchBacktestService._htf_feature_snapshots/_install_htf_gate`
  (bisect on HTF close times; decision time = primary stamp + step).
- Data: `CandleBuilder.load_history`, service dataset parse (strict order,
  duplicate rejection), `untouched.classify_window`.
- Labels: expiry-squeeze `generate_future_path_labels(as_of=...)` — horizons
  emitted only after `as_of` passes horizon end.

## Findings

### F-INT-01 — Unregistered candidate halted paper lifecycle (CONFIRMED, FIXED pre-audit)
- Severity: High (fail-closed but brittle). Component: PaperTradingEngine +
  PaperRuntimeLifecycle.
- Evidence: genuine replay halt at candle 743; pipeline-only reproduction
  identified SetupCandidate rejected by `CONFIGURED_PAPER_RR_FLOOR`.
- Fix: unregistered post-pipeline candidates are normal no-route refusals in
  both assemblies; missing registered references still fail closed.
- Tests: `test_paper_unregistered_signal_v1.py` (3), replay rerun clean.

### F-INT-02 — Zero-cost defaults reachable in research submissions (CONFIRMED, mitigated)
- Severity: Medium. Component: `execution_assumptions()`/`from_settings()`
  (config explicitly 0.0), `research_execution_assumptions(overrides=None)`.
- A submit without overrides runs LEGACY_ORDER_COSTS (net=gross). Mitigations
  verified: PerformanceAnalytics labels it "gross theoretical (zero modeled
  costs — not executable, not OOS)"; qualification costs gate fails at
  total_modeled_costs==0 (test BT-06). Preregistered batches always passed
  explicit overrides (base 0.0005/2bps, stressed 0.001/5bps).
- Change: none (changing defaults would break reproduction of historical
  zero-cost-labelled jobs). Remaining: API/UI should require explicit costs
  for new research runs — recommended next increment candidate.

### F-INT-03 — Legacy same-candle fill path (CONFIRMED, documented limitation)
- Severity: Low. Backtester legacy branch (orders without order_id) fills on
  the authoring candle after mandatory gates; registry-managed canonical path
  enforces ENTRY_DELAY_BARS eligibility (no same-candle look-ahead). Legacy
  path is for scripted harnesses; canonical service jobs use registered orders.

### Verified sound (no defect)
- CandleBuilder: identical duplicates collapse, conflicting duplicates raise,
  deterministic sort (BT-03). Service dataset parse rejects duplicates and
  mixed ordering.
- Indicators EMA/RSI/ATR/ADX/Bollinger as used by HTF snapshots are
  past-only recurrences (BT-01 prefix-invariance on synthetic series:
  mutating bars ≥40 leaves snapshots 0–39 byte-identical except the
  dataset fingerprint field).
- HTF gate: duplicate/non-monotonic/misaligned HTF stamps fail closed
  (snapshots=None → evaluation disabled) (BT-02); selection via
  `bisect_right(close_times, decision_close)-1`.
- TradeSimulator.update: stale/duplicate timestamps skipped
  (`_timestamp_is_newer`), invalid ranges skipped without advancing
  `bars_held` (PF-04).
- Walk-forward: sequential folds with fresh-state isolation checks
  (`core/validation/walk_forward.py`, existing tests).
- Determinism: simulator sequence replay identical excluding generated
  trade_id (RP-01); canonical jobs carry config/output fingerprints (RP-02,
  existing `test_strategy_lab` reproduction test).

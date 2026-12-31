# Preregistration — Entry-Precision (Long-Only) Experiment V1

Recorded 2026-12-30 under continuation authority. **Frozen before any
outcome data from the target window is inspected.** Amendments after this
record require a new preregistration on a new untouched window.

Safety state: PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED —
NO EDGE ESTABLISHED.

## Hypothesis

From `EDGE_DIAGNOSIS_V1.md` (persisted evidence only): the mandatory-core
pipeline's negative expectancy is driven by entry precision (136/167
trades stopped out before target), and bearish trades account for most
losses (BEARISH expectancy −0.330146 vs BULLISH +0.063746 in overlapping,
confounded samples). Hypothesis: restricting the identical pipeline to
bullish setups improves cost-adjusted entry precision enough to matter.

This is a hypothesis, not a conclusion. The diagnosis samples overlap and
are regime-confounded; this experiment exists to test the claim cleanly.

## Frozen experiment

- **Variant:** `base_full_long` — pipeline_variant with keep_engines =
  all 19 known engines (Trend, Swing, Structure, BOS, CHoCH,
  MarketStructure, LiquidityPool, LiquidityTarget, DisplacementScanner,
  FVGScanner, OrderBlockScanner, OrderBlockLifecycle, Breaker,
  Mitigation, Regime, TradeSetupBuilder, DecisionEngine, ExecutionEngine,
  RiskEngine) and `direction=BULLISH_ONLY` (mechanism:
  `ResearchBacktestService._apply_pipeline_variant`; filtered candidates
  recorded as `DIRECTION_FILTER` rejections). No HTF gate/scoring/veto/
  override (all proven inert or unpromoted).
- **Control:** the identical variant without `direction` on the same
  window is run only as the paired control for the directional
  decomposition. The control cannot qualify the hypothesis by itself.
- **Dataset (primary, sole):** BTCUSDT 1m, Class A journal window built
  from the canonical raw-rest journal with bar timestamps **strictly
  after 1798543740** (2026-12-29T11:29:00Z, end of all consumed G5
  windows). First window satisfying ALL admission thresholds
  (`core/research/untouched.py`): ≥5000 unique bars, missing ≤10%,
  zero-volume ≤95%. Measured at preregistration: 1,684 bars, 0.0%
  missing, 87.4% zero-volume → **BLOCKED_BY_INSUFFICIENT_UNTOUCHED_HISTORY**
  until accumulation proceeds (ACCUM-E2E-2, still RUNNING). No symbol
  substitution: ETHUSDT (96.9% zero-volume at preregistration) and all
  other symbols are out of scope for the primary claim.
- **Costs:** canonical research execution assumptions (costs > 0) for the
  base run; stress twin at 2× modelled costs. Production cost defaults
  (explicit 0.0 in config) are not used for qualification.
- **Single primary run** (+ its control and stress twin). No variant
  shopping, no window shopping, no threshold changes after seeing results.

## Qualification (verbatim policy v2 — unchanged)

Integrity, timing A/B, ≥30 trades, costs > 0, positive net/expectancy/PF,
stress + perturbed twins, multiple-testing guard, walk-forward ≥2 folds,
EXACT_MATCH reproduction. Failing any gate = not qualified. Zero trades
or zero qualified is a valid, publishable outcome.

## Reporting (regardless of outcome)

Per-direction decomposition, TP-hit rate vs 25.3% break-even reference,
exit-reason decomposition, costs paid, walk-forward folds, and the full
gate-by-gate table — persisted, including negative results. The consumed
window is registered in the coverage inventory after the run.

## Addendum (2026-12-30, recorded before any outcome run)

A longer untouched span was found in pre-consumption public history and
verified with the governance classifier before any strategy outcome was
inspected on it:

- **Primary window (supersedes the ACCUM journal window above):**
  BTCUSDT 1m, [1787391900, 1788601500) — fetched via canonical
  `DeltaHistory.candle_rows` (unauthenticated public endpoint), dataset
  sha256 `4663526903ccac1cadd0b3aab790a96fe3acbfc4040fd33332c7b7b8d5d0563f`.
  Classifier: `NEW_UNTOUCHED`, zero overlaps with all 15 consumed windows.
  Admission: **ADMITTED** — 19,935 unique bars, 0 duplicates, 0 invalid,
  missing 1.12% (≤10%), zero-volume 86.47% (≤95%).
- The ACCUM-E2E-2 journal window after 1798543740 remains untouched and
  is preserved as a future replication window; it is not used here.
- **Costs frozen:** base `commission_rate=0.0005, slippage_bps=2.0`;
  stressed twin `commission_rate=0.001, slippage_bps=5.0` (canonical
  research scenarios used by prior preregistered batches).
- Runs: primary long-only, paired no-direction control, stressed long-only
  twin — all on the full fetched span (indicators warm up from bar 0).
  After execution the window is registered as consumed.
- All other frozen terms above are unchanged.

## Results (executed 2026-12-30)

Evidence: `entry_precision_v1.json`; assessment: `entry_precision_assessment_v1.json`.
Canonical service jobs on the full 19,935-bar window (why: primary job was
interrupted by a driver-process crash before execution and was submitted
once more in identical frozen form; no outcomes were inspected before that):

| Run | Trades | Net | Expectancy | PF | Costs |
|---|---|---|---|---|---|
| Primary long-only (base) | 15 | −0.295772 | −0.019718 | 0.614949 | 1.081703 |
| Control both-directions (base) | 23 | −1.026070 | −0.044612 | 0.516203 | 1.443940 |
| Stressed long-only | 15 | −1.617853 | −0.107857 | 0.111330 | 2.403784 |

Decomposition: primary trades are 14/15 shared with the control's bullish
subset (control bullish expectancy −0.020212; bearish subset −0.082566,
9 trades, net −0.743095). The directional asymmetry replicated
qualitatively, but bullish expectancy remained negative and entry
precision poor (primary exits: INITIAL_STOP 7, TAKE_PROFIT 2,
TRAILING_STOP 6 of 15).

Qualification v2 (canonical `qualification_engine.evaluate`):
PASS integrity, timing (CLASS_B), costs modelled, multiple-testing;
FAIL sample size (15 < 30), performance after costs, cost-stress twin,
period robustness (perturbed twin not run), walk-forward (not run),
reproducibility (not run). **Verdict: NOT QUALIFIED. Hypothesis rejected
as an edge.** No follow-up variant of this experiment is authorized on
this window (now registered consumed in `core/research/untouched.py`);
the ACCUM journal window remains untouched for a future, separately
preregistered replication only if a new hypothesis emerges.

## Blinding disclosure

Only journal health metadata (unique-bar counts, missing %, zero-volume %)
was measured at preregistration. No setup, signal, or outcome inspection
of the target window has occurred.

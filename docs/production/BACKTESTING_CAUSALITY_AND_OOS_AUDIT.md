# Backtesting Causality and OOS Audit — Milestone 2

**Date:** 2026-11-23 (Asia/Calcutta)  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch / HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Research conclusion:** **NO VALID OUT-OF-SAMPLE EDGE ESTABLISHED.**

## Scope and evidence boundary

This is a source and test audit on the existing, heavily modified worktree. The prior Milestone 1 full-suite result is historical evidence, not a run of this final tree. Targeted commands and their exact final results are recorded in the Milestone 2 evidence report. No strategy formula, risk threshold, cost default, historical pin, research artifact, or execution behavior was changed. One bounded guard was added to prevent a non-advancing walk-forward fold step.

Confidence labels: **HIGH** means directly established by source and/or focused test; **MEDIUM** means source behavior is clear but data/provider semantics are not independently established; **UNKNOWN** means required evidence is absent.

## Research path

```text
historical rows supplied by caller
  -> Phase 18 row/timestamp/OHLCV validation
  -> Candle conversion (Unix-second integer time)
  -> Backtester.run(candles), one candle per loop
  -> pipeline receives candle and computes current-state signals
  -> order eligibility / invalidation / touch or next-open simulation
  -> TradeSimulator manages open Trade from candle OHLC range
  -> close accounting and performance aggregation
  -> OOS period status and final research-only gate
```

Key paths: `core/research/oos_validation/execution.py::_validate_oos_rows`, `_to_candles`, `run_frozen_oos`; `core/research/oos_validation/periods.py::validate_freshness`, `split_bars`; `backtesting/backtester.py::Backtester.run`, `_process_pending_orders`; `core/backtesting/trade_simulator.py::TradeSimulator.update`; `core/backtesting/accounting.py`; `core/research/oos_validation/report.py::classify_period`, `aggregate_results`, `decide_final`.

## Findings

| Topic | Verified behavior | Classification / confidence | Research consequence |
|---|---|---|---|
| OOS input ordering | Phase 18 executor rejects empty input, non-mapping rows, bool/non-integer/non-positive timestamps, duplicate or descending timestamps, non-finite OHLCV, non-positive prices, negative volume, and impossible OHLC geometry before execution. | Confirmed control; HIGH | It does not prove source authenticity, regular interval cadence, timezone/session correctness, or completeness. |
| OOS split | `split_bars` slices supplied ascending rows by index into chronological non-overlapping periods; it does not shuffle or transform them. Freshness is a separate strict timestamp-after-discovery check. | Confirmed control; HIGH | Missing intervals can still exist inside a period unless independently quality-checked. |
| Walk-forward split | `WalkForwardTester` trains on the preceding slice and tests on the immediate following slice with a fresh runner call. A positive `step < test_size` deliberately overlaps OOS windows; aggregate totals sum overlapping outcomes. | Confirmed design limitation; HIGH | Fold-level results can be chronological, but aggregate trade/P&L totals double-count overlapping observations if represented as independent evidence. Overlap must be disclosed or excluded for independence claims. |
| Fold-step termination | Before this milestone, zero/negative `step` was accepted and `run()` advanced with `i += self.step` inside a loop whose bound remains true. This could hang indefinitely. A positive-step constructor guard and zero/negative regression cases were added. | Confirmed defect, narrowly fixed; HIGH | The correction rejects non-advancing research fold configuration; it does not change valid fold semantics. |
| Separate ML splitter | `core/research/ml/split.py::walk_forward` creates forward chronological folds and supports purge/embargo. Its inputs are opportunity snapshots and its tests do not establish correctness of raw market-bar sourcing. | Control exists; MEDIUM | Must be assessed separately from canonical Backtester and its folds. |
| Signal timing | Backtester publishes the current candle to the pipeline, then processes orders. Registry-managed orders skip their creation candle and become eligible according to stored bar indices. | Confirmed behavior; HIGH | This avoids filling a newly created registered order from the same bar that generated it. Legacy scripted routes are separately present and require route-specific review. |
| Limit and breakout fill | A resting order can be filled on a later candle when its range touches the price; breakout-next-open paths use a later bar open. Structural stop breach is checked before entry touch. | Confirmed simulation assumption; HIGH | High/low touch is not evidence of queue position, liquidity, or actual fill. Candle-only data cannot prove a fill at the touched limit. |
| Entry-candle exit ambiguity | After `_process_pending_orders` fills an order, `Backtester.run` calls `TradeSimulator.update(candle)` on that same candle. The simulator evaluates full high/low against the new Trade. If target is touched without stop, the full target can be booked even though the candle does not reveal whether the touch preceded entry. If both are touched, simulator uses stop-first. | Confirmed design limitation; HIGH | Same-bar favorable exit ordering is not observable from OHLC bars. A different policy changes execution assumptions and requires owner approval plus a versioned evaluation; no fix applied. |
| Existing open-trade ambiguity | For an already-open Trade, both stop and target touched in one candle resolves stop-first and marks the Trade ambiguous. Conservative stop fill may use the adverse candle open when it gaps through the stop. | Confirmed control; HIGH | This does not resolve intrabar ordering on the entry candle or prove executable liquidity. |
| OOS independence | Phase 18 reports strict freshness relative to a discovery boundary and chronological periods. The checked-in historical result reports 11,461 bars, 0 fills, and a blocked result. Phase 19 evidence likewise reports 0 completed trades. Strategy identity differences and incomplete source-level provenance remain. | Valid OOS edge not established; HIGH for recorded facts, UNKNOWN for market-data authenticity | No performance or edge claim is supported. Existing artifacts remain unchanged. |
| Selection bias | Walk-forward candidate choice is based on the training slice, but the repository contains many historical experiments and overlapping fold capability. A complete experiment registry and untouched final test set across all variants was not demonstrated in this audit. | Unverified / UNKNOWN | Do not treat any aggregate or selected historical result as independent confirmation without a preregistered experiment ledger and unseen sessions. |
| Costs and fills | The frozen executor uses the existing simulator and configured accounting. The code path alone does not establish market impact, queue position, realistic liquidity, or complete exchange fees. Existing zero-cost configurations remain possible. | Design limitation; HIGH | Cost-free or touch-fill outputs are theoretical diagnostics, not profitability evidence. No assumptions changed. |

## Indicator timing and leakage boundary

The OOS executor validates the entire supplied slice before `Backtester.run`, but `Backtester.run` publishes candles sequentially. `InstitutionalPipeline.on_candle` appends only the current event candle to `PipelineContext.candles`, and `IndicatorEngine.update(bars)` receives that accumulated prefix. In the inspected canonical pipeline, the registered indicators are EMA(20/50/200), ATR(14), ADX, and RSI; no full future row slice is passed to their per-candle update call. EMA seeds from the first-period close SMA and then recurses; ATR uses current/prior highs, lows, and previous close with Wilder smoothing. These structures are causal with respect to the current prefix, subject to their caller providing chronological candles. **Confidence: HIGH for the traced call path and inspected EMA/ATR algorithms.**

A comprehensive inventory of every indicator's initialization, variance convention, resampling, and feature implementation was not completed in this bounded milestone. Bollinger/VWAP are not registered in this canonical indicator pipeline; other strategy and research routes were not exhaustively traced. ADX/RSI edge cases, all structural features, reset behavior across folds, and all caller timestamp order remain **UNKNOWN** and are required before a complete global no-look-ahead claim.

No evidence in the audited OOS executor shows future option-chain inputs or future labels entering a decision. That is not proof that every other research caller excludes them. Future labels must remain isolated from candidate generation and feature computation.

## Required next evidence

1. Establish a versioned market-data manifest with source file hash, venue/instrument identity, source and receipt timestamps, timezone, interval, missing-bar policy, correction history, and session calendar.
2. Add a pre-registered, non-overlapping chronological development/validation/final-test protocol across genuinely unseen sessions and all tested variants.
3. Trace each indicator's exact input window and warm-up against the same event-time snapshot.
4. Decide and version intrabar entry-candle exit semantics; until then, mark OHLC same-bar outcomes as model-dependent.
5. Validate spread, costs, liquidity, and missed-fill assumptions against genuine source evidence.

No code or research artifact outside the bounded walk-forward step guard/test was changed. No strategy edge is established.

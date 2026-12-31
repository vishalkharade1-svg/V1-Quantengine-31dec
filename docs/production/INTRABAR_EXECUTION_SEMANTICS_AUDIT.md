# Intrabar Execution Semantics Audit — Milestone 3

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Conclusion:** Candle-only stop/target ordering is partly model-defined; no new policy was selected.  
**Evidence basis:** Current source and focused characterization tests. See the Milestone 3 evidence report for commands and run results.

## Call path and timing

`Backtester.run` iterates the supplied candles in order. For each candle it updates market context, publishes `CandleEvent` (which lets the pipeline create orders), calls `_execute_signal(candle)`, then calls `TradeSimulator.update(candle)`, books any newly closed Trade, and only then expires eligible orders. In the registered-order path, `_process_pending_orders` skips orders before `eligible_from_bar`; a resting entry is filled when `low <= entry <= high`. A `NEXT_BAR_OPEN` order is triggered from a completed candle and is filled at the next candle's open. A registered order therefore cannot use its creation candle for the fill, but the fill candle is passed immediately to trade management.

The registered resting-touch fill uses the order's entry price. This assumes that a candle range touch produces an executable fill; it does not model queue priority, available size, or missed fills. The next-open path uses the next candle open and rechecks directional geometry and active risk/reward policy. The legacy scripted signal route is a separate path and may open directly; it must not be treated as equivalent to the registry lifecycle without route-specific evidence.

At `TradeSimulator.update`, finite OHLC geometry is checked, MFE/MAE are updated, then the current stop and target are checked against the full candle range. The stop branch runs first. If both levels are touched the Trade is closed at the stop fill, `ambiguous=True`, and the exit reason records `AMBIGUOUS_SL_TP`. A stop gap in conservative mode fills at the adverse candle open when that open is through the stop. A target gap still exits at the exact target, not at the more favorable open. If neither level is touched, trailing logic uses the completed close after exit checks; a newly moved trailing stop is first checked on a later candle.

## Worked OHLC examples

Illustrative long Trade: entry 110, stop 100, target 170. All times below are candle timestamps; OHLC does not identify the order of intrabar events.

| Case | Candle | Current behavior | What OHLC cannot establish |
|---|---|---|---|
| Stop only | 09:16 O=108 H=112 L=99 C=105 | Exit at 100, unless the open is already through the stop | Whether the stop had sufficient executable liquidity |
| Target only | 09:16 O=111 H=171 L=105 C=165 | Exit at 170 | Whether the high was reached before an assumed entry on that same bar |
| Both levels | 09:16 O=110 H=175 L=95 C=120 | Stop-first at 100; marked ambiguous | Whether target or stop occurred first |
| Neither | 09:16 O=110 H=120 L=105 C=115 | Remains open; trailing may update from close | Any unobserved path between OHLC points |
| Gap through stop | 09:16 O=95 H=99 L=90 C=96 | Conservative mode exits at open 95 | Spread, depth, and achievable price at the open |
| Gap through target | 09:16 O=175 H=180 L=172 C=178 | Target exit at 170 | Whether a limit would fill at target or obtain price improvement |
| Entry candle touches stop | A registered order created at 09:15 fills at 09:16; 09:16 O=110 H=142 L=99 C=120 | Backtester opens at 110, then same loop sends this candle to simulator; stop-first closes at 100 and marks ambiguity because target is also touched | Whether the low/high occurred before or after entry |
| Entry candle touches target | A registered order fills at 09:16; that candle H=175, L=105, C=165 | New Trade may close at 170 in the same loop | Whether target was reached before the fill |
| Trailing update | 09:16 C=140 moves stop from 100 to 130; L=105 | Trade remains open because exit checks preceded the move; 09:17 L=125 then exits at 130 | Whether the favorable excursion/close ordering within 09:16 could support a different stop path |

Costs are stored on the Trade at open and applied in net P&L at close by the accounting helpers. The backtester may use explicit configured commission/slippage and resize next-open orders based on actual entry. However, OHLC inputs set bid and ask to close with zero spread in `Backtester.run`; this is not a spread or liquidity model. A zero-cost configuration is possible and does not establish realistic economics.

### Reproduced cost-path exception defect

`backtesting/backtester.py::Backtester._resize_for_actual_entry` first changes `order.quantity` using actual entry risk, then calls `PositionManager.audit` inside a broad exception handler that silently passes. If the audit raises, execution continues after the resize with fields such as commission/slippage and corrected position value still carrying earlier values. A read-only injected-failure reproduction began with quantity 1, commission 4, slippage 2 and a cost calculator that would price the new notional; after injected `RuntimeError("audit unavailable")`, the observed quantity was 5 while commission/slippage remained 4/2. The exception path is **CONFIRMED under injection**; natural trigger conditions are **UNVERIFIED**.

This is a research accounting-integrity defect because the changed quantity can be paired with stale costs in the resulting Trade. A minimal correction would need to prevent fill after audit/repricing failure and preserve diagnostic evidence. That changes the fill refusal boundary, so this audit does not implement it; obtain separate owner approval and add a focused regression test before remediation.

## Modeling policy comparison — OWNER DECISION REQUIRED

| Approach | Causal correctness | Data requirement | Bias / reproducibility | Compatibility and tests |
|---|---|---|---|---|
| Existing: stop-first when both hit; exact target price; conservative adverse-open stop gap | Deterministic rule, but not recovered event order. Entry-candle full-range use can score an exit that may precede entry. | OHLC | Stop-first is adverse when both levels hit; target-only entry-bar exits can be favorable without temporal proof. Reproducible from same bars/config. | Preserves existing outputs. Test both directions, entry bar, gaps, trailing, costs and ambiguity marker. |
| Conservative resolution | Could choose an explicitly adverse outcome, but “conservative” must be defined for every entry/exit/gap case; no single universal worst-case exists for all accounting and strategy paths. | OHLC | Usually downward-biased if the chosen rule is uniformly adverse; must be preregistered and versioned. | Changes results and identity/evaluation semantics; owner approval and migration/new-result labeling required. |
| Ambiguous/unscored | Does not invent ordering; causally honest for unresolved OHLC paths. Needs clear handling in metrics and capital accounting. | OHLC plus ambiguity classification | Avoids forced favorable/adverse classification but reduces scored sample; reproducible if ambiguity criteria are fixed. | Requires explicit result/metric contract and tests that ambiguous trades cannot leak into ordinary win-rate/expectancy denominators. Owner decision required. |
| Higher-resolution replay | Can resolve order only if finer event data is authentic, timestamp-aligned, complete, and itself sufficiently granular. | Genuine lower-timeframe bars may still be ambiguous; trades/quotes or exchange events with provenance are stronger | Less OHLC ordering ambiguity; source and sampling biases remain. Reproducibility requires immutable source snapshot and versioned aggregation. | New data contract and validation required; never synthesize fine bars from OHLC. Test event ordering, gaps, coverage and fallback refusal. |

No approach is selected by this audit. A future choice that alters fill or exit semantics must receive explicit owner approval and be evaluated under a separately versioned research contract. Historical results and strategy identity pins remain untouched.

## Current controls and limitations

- **CONFIRMED:** registered orders exclude the creation bar; next-open entries use a later bar's open; structural invalidation precedes a same-bar resting touch; both stop and target resolve stop-first with an ambiguity flag; conservative stop gaps use the adverse open; trailing updates are close-based and take effect on following checks.
- **CONFIRMED DESIGN LIMITATION:** candle touch is treated as fill without queue/liquidity proof; a newly filled Trade is managed against the fill candle's full range; target gaps use target price; zero spread is injected from candle close in the canonical backtest context.
- **UNVERIFIED:** impact of all legacy/direct-open routes, all fee schedules, market depth, queue position, realistic spread, and complete financing costs across every research caller.

## Characterization coverage

`tests/test_trade_simulator.py::TestExitSignAdversarial` already covers stop-only, target-only, and both-levels-touched stop-first behavior for long/short Trades. The Milestone 3 focused module adds characterization for neither, stop gap, target gap, entry-candle exit, trailing activation/check ordering, and invalid OHLC range. These tests document existing behavior; they do not endorse it as a realistic fill model.

**No execution behavior, cost assumption, risk threshold, historical result, or strategy identity was changed.**

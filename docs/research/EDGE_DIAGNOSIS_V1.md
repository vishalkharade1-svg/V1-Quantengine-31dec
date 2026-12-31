# Strategy Edge Diagnosis V1 (from persisted evidence only)

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
Computed 2026-12-30 from `evidence_v2.json`, `evidence_v2_group3.json`,
`evidence_v2_group4.json`, `evidence_v2_group5.json`
(machine-readable: `edge_diagnosis_v1.json`). No new backtests were run.
Trades overlap across paired arms/windows — pooled counts are a
decomposition aid, **not** an independent sample.

## Aggregate (167 persisted trade records across all batches)

- Net (after modelled costs in those runs): **−17.714605**
- Expectancy/trade: **−0.106075**; win rate **18.6%**; mean hold 412.5 bars.
- Average win +1.069237 vs average loss −0.373978 (payoff ratio ≈ 2.86).

## Decomposition by exit reason (the dominant structure)

| Exit | n | Net | Expectancy | Mean hold |
|---|---|---|---|---|
| INITIAL_STOP | 136 | −50.860960 | −0.373978 | 398.1 bars |
| TAKE_PROFIT | 30 | +33.143771 | +1.104792 | 483.8 bars |
| TRAILING_STOP | 1 | +0.002584 | +0.002584 | 64.0 bars |

By construction every INITIAL_STOP exit is a loss and every
TAKE_PROFIT exit a win in this evidence. Break-even take-profit hit
rate at the observed payoff ≈ 25.3%; realised = 30/167 ≈ 18.0%.
**The negative expectancy is therefore primarily an entry-precision
problem (too few setups reach target before stop), not a payoff-ratio
or cost problem** — costs are already included in these PnL figures,
and stressed-cost deltas in Groups 4–5 did not change the ordering.

## Decomposition by direction (confounded, stated plainly)

| Direction | n | Net | Expectancy | Win rate | Mean hold |
|---|---|---|---|---|---|
| BULLISH | 95 | +6.055908 | +0.063746 | 21.1% | 471.7 |
| BEARISH | 72 | −23.770513 | −0.330146 | 15.3% | 338.8 |

Bullish trades are mildly positive in aggregate across these
overlapping samples; bearish trades drive the losses. Samples overlap
(paired arms share most trades) and regimes are TREND-heavy, so this
is **not** evidence of a directional edge — it is a hypothesis for a
future preregistered test (e.g. long-only variant), not a conclusion.

## What was NOT measured here

MAE/MFE per trade were not persisted in these evidence files;
holding/exit decomposition above is the available substitute.
Live paper-trading fills: zero orders exist in the PAPER lifecycle
stores to date (evaluation disarmed), so no live execution-quality
evidence exists yet.

## Conclusion

**No established edge.** The defensible next research question is
entry precision (why 136/167 setups stop out first), not costs,
not HTF gating (inert), and not more families. Any long-only or
entry-filter hypothesis requires its own preregistration on
untouched data.

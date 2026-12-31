# Cost Resize and Audit Failure Analysis — Milestone 4

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Conclusion:** Confirmed partial-state defect under injected calculator/audit failure; a separate successful-path cost mismatch is also reproduced with synthetic values. No source fix was applied.

## Scope and source path

The only source caller found for `Backtester._resize_for_actual_entry` is `Backtester._process_pending_orders` in `backtesting/backtester.py`. The affected branch handles `EXECUTION_NEXT_BAR_OPEN` after an eligible breakout trigger. It checks actual-entry R:R, calls the resize helper, and only then assigns `order.entry = entry_price`. The order then receives `terminal_bar` and `filled_bar`; if the simulator creates a Trade, the registry is marked filled. If `TradeSimulator.open_trade` returns `None`, this branch continues without an explicit refusal transition. An exception from open-trade processing escapes before the registry fill transition.

`Backtester.__init__` accepts an optional `cost_spec`. A configured `CostSpec` or any object with callable `.compute(position_value)` can be used. The interface does not require the concrete `CostSpec` type.

## Current ordered behavior

1. The pending order has setup-time quantity, price, costs and frozen `risk_amount`.
2. `_process_pending_orders` obtains the next candle open as the actual entry and applies the existing actual-R:R gate.
3. `_resize_for_actual_entry` calculates `risk_amount / abs(actual_entry - stop)` and mutates quantity, risk percentage, expected loss and position value immediately.
4. `PositionManager.audit(order)` runs after mutation, but sees the order's old `entry` because the caller updates it only after the helper returns.
5. If audit reports zero/dust, the helper sets quantity/position value to zero and marks the order invalid, then returns. The caller does not explicitly check that invalid flag before continuing to later fill gates.
6. If audit succeeds, costs are calculated from `corrected.quantity * actual_entry` and assigned to the order.
7. One broad `except Exception: pass` covers the audit and cost calculation. On an exception, already-mutated values remain; cost fields may remain from order creation.
8. The caller updates entry and stamps fill-bar fields. It then attempts simulator opening. Successful opening books the order's final quantity and the costs passed to `TradeSimulator.open_trade`; close accounting subtracts those cost fields from gross P&L.

`PositionManager.audit` is documented and implemented as a pure refinement; it does not persist an audit event. The actual resize method itself emits no durable resize event. A test double that emits and then raises characterizes an injected external audit failure, not a behavior of the present pure manager.

## Reproduced injected failure

`tests/test_cost_resize_failure_m4.py` supplies a calculator raising `RuntimeError`. The helper swallows it after quantity mutation. An isolated `OrderRegistry`/`Backtester._process_pending_orders` harness then fills the order with its prior cost fields. The synthetic test exits the Trade and checks that the resized quantity and those costs drive booked P&L. This proves the failure mode for an accepted custom calculator that raises; it does not prove that the built-in valid `CostSpec` naturally raises for ordinary valid values.

An invalid calculator tuple is assigned without validation. Non-finite numbers are later refused by the simulator's post-cost gate; a nonnumeric string can raise during float conversion. Negative finite costs are assigned and then refused by the current post-cost R:R validation. These are characterization results, not proposed policy.

The synthetic dust/refusal case observed `TradeSimulator.open_trade` create no Trade while the registry-owned order remained `PENDING` with `valid=False`. On later candles, the `breakout_triggered` branch only processes the exact `trigger_bar + 1`; another bar is skipped. Thus this path has no second fill attempt, but the refusal is not immediately recorded as a terminal registry outcome and the intent can remain pending until ordinary expiry. The test does not classify this as an approved terminal/refusal contract.

## Successful-path mismatch reproduced

The same test module exercises a synthetic long order with setup entry 100, stop 90, actual next-open 115, risk amount 120, per-trade allocation cap 500, and a 1% commission calculator:

| Stage | Quantity | Entry used for quantity cap | Cost basis | Commission |
|---|---:|---:|---:|---:|
| Resize quantity | 4.8 | Setup entry 100 | 4.8 × actual entry 115 = 552 | 5.52 |
| `open_trade` second audit | 4.347826… | Actual entry 115 | Final notional approximately 500 | Still 5.52 |
| Cost recomputed on final notional (diagnostic only) | 4.347826… | Actual entry 115 | Approximately 500 | Approximately 5.00 |

The second quantity cap is applied inside `TradeSimulator.open_trade`; the passed commission is not recomputed afterward. The controlled discrepancy is approximately 0.52 in synthetic quote units. It is an overcharge in this fixture; other fee formulas/rounding or cost fields can change direction and size. It demonstrates that successful initial cost calculation does not guarantee cost alignment with final Trade quantity.

## Natural-trigger assessment

| Claim | Status | Evidence boundary |
|---|---|---|
| Injected calculator exception leaves resized state and old costs | **CONFIRMED / REPRODUCED** | Focused characterization test; no production fix. |
| Injected `PositionManager.audit` exception is swallowed after mutation | **CONFIRMED / REPRODUCED** | Raising test double only; real `audit` is pure and has no event sink. |
| Built-in `CostSpec` naturally raises for valid finite positive values generated by a valid order | **UNVERIFIED; trigger not found** | Constructor rejects invalid configured values. `compute` may raise on conversion/negative notional; it can also produce non-finite arithmetic without raising. Current path guards positive actual entry and derives quantity from numeric risk/stop fields, but all upstream malformed-state paths were not exhausted. |
| Custom `.compute` implementation can raise or return malformed values | **CONFIRMED interface possibility** | Backtester accepts a duck-typed calculator; explicit raising/invalid test doubles reproduce it. Natural deployment of such an extension is not established. |
| Second notional-cap audit can make a valid `CostSpec` cost stale | **CONFIRMED / REPRODUCED synthetically** | Controlled test uses the actual `PositionManager` and `TradeSimulator` cap; not a claim about frequency in historical runs. |
| Audit persistence failure naturally occurs | **NOT APPLICABLE to present helper** | The present `PositionManager.audit` does not persist. A hypothetical audit sink failure is injected only. |

## Downstream effect

`TradeSimulator.open_trade` stores the final Trade quantity and the supplied commission/slippage. `core/backtesting/accounting.py::net_pnl` subtracts commission, slippage and applicable funding from gross P&L. `core/analytics/performance.py` aggregates Trade P&L into returns, wins/losses, expectancy and drawdown; Backtester books closed-trade net results to its Account. Thus stale costs can alter net P&L, win/loss classification, expectancy, drawdown, account equity and cost reports. Quantity/cap mutation independently affects notional/capital utilization. The direct cost discrepancy does not itself prove risk amount is wrong; `open_trade` recomputes risk amount when its final quantity differs from pre-audit quantity.

No historical result or artifact was regenerated. Synthetic amounts above are diagnostics, not market evidence.

## Tests and changed scope

`tests/test_cost_resize_failure_m4.py` covers successful calculation, calculator exception before return, partial-work exception, invalid/non-finite/negative return values, an audit double that emits then raises, repeat resizing, unchanged/increased/decreased quantity, simulator refusal for dust, fill after an injected calculator failure, Trade accounting, and the second successful-path audit/cost mismatch. `tests/test_walkforward_overlap_m4.py` covers synthetic overlap separately.

No application source was changed. Remediation choices are recorded separately in [Cost Failure Policy Decision](COST_FAILURE_POLICY_DECISION_M4.md); no option is selected by this audit.

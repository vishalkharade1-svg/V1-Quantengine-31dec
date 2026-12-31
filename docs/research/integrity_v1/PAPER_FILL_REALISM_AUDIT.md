# Paper Fill Realism Audit V1

Canonical simulator: `TradeSimulator` (shared by Backtester, PaperTradingEngine,
BrokerEngine dry-run). No competing simulator exists.

## Documented fill model (as implemented)

- Entry: registered order fills at intent entry when the pending pass touches
  it (backtest) or same-candle in paper engine after RiskEngine + geometry +
  RR-floor + kill-switch + same-candle eligibility gates. Optional explicit
  adverse slippage (`fill_slippage_bps`) in paper engine; production runtime
  additionally consults quote-book evidence (`DeltaPublicPaperBook` via
  PaperRuntimeLifecycle) — direct engine/backtester do **not** consult volume.
- Exits: stop checked before target within a bar (conservative SL-first);
  ambiguous bars flagged (`ambiguous=True`, reason suffix `_AMBIGUOUS_SL_TP`).
- Gaps: CONSERVATIVE mode fills stops gapped through at the bar **open**
  (worse than stop); targets gapped through fill at target (not open) —
  never favorable-impossible (PF-03, BT-04).
- Quantity: PositionManager rounding/caps applied at open; fills are
  all-or-nothing at the managed quantity. **Partial fills are not modeled**:
  a second open while positioned is refused wholesale (PF-02). Residual
  quantity after rounding is simply not traded (documented limitation).
- Costs: post-cost RR refusal before any mutation when nonzero costs erode
  RR below policy (PF-01); non-finite costs fail closed; zero costs leave
  gross gating to upstream engines (documented layering).
- Duplicates: OrderRegistry one-setup-one-order-one-trade; simulator update
  skips stale timestamps; lifecycle store begin_order/finish_order ledger.
- Rejected/expired orders create no position and no P&L (registry terminal
  states; simulator open returns None without mutation on refusals).

## Findings

### F-PF-01 — Volume-blind fills (CONFIRMED limitation, not changed)
- Severity: Medium for realism claims. Fills assume intent-price liquidity
  even on zero-volume bars (venue 1m is 85–100% zero-volume by symbol).
  This is the documented canonical model shared with backtests (parity by
  design); production runtime's quote-evidence path is stricter. No fill
  realism claim beyond "intent-price touch model" is supported.
  Changing this would break backtest/paper parity and historical
  reproducibility; recommend a dedicated quote-evidence parity increment.

### F-PF-02 — No partial-fill representation (CONFIRMED limitation)
- All-or-nothing is conservative (never overstates filled quantity) but
  cannot represent partial execution. Acceptable per mandate ("rejected
  conservatively") and documented here; no code change.

## Test evidence
`tests/test_backtest_integrity_v1.py`: PF-01 (post-cost refusal, no position),
PF-02 (all-or-nothing), PF-03 (gap-through-stop at open), PF-04 (duplicate
update skipped), BT-04 (ambiguous SL/TP), BT-05 (costs once). Existing:
`test_simulator_post_cost_gate_13`, `test_paper_quote_fill_model`,
`test_paper_policy_lifecycle_store` (restart/duplicate/ledger).

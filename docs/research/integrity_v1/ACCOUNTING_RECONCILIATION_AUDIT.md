# Accounting & Reconciliation Audit V1

Lifecycle audited: candidate → risk decision → paper order → fill → position
→ exit → ledger → balance/equity → persisted state (lifecycle store v5).

## Independent recomputation (genuine persisted records)

Owner instance stores (read-only, 2026-12-31): all 6 lifecycle DBs —
ledger entries = 1 (INITIAL_CAPITAL only), recomputed running balance
matches every `balance_after` (0 mismatches), final 2000.0 each;
`paper_state.account_json` balance 2000.0, realized 0.0; decisions/orders/
positions = 0 (gates disarmed; zero-trade truthfully reflected, no phantom
fills). Candles were actively growing (updated 03:11Z) — no disturbance.

Research evidence recomputation: `entry_precision_v1.json` trades'
Σ(pnl) == metrics.net_profit for all three runs (primary −0.295772,
control −1.026070, stressed −1.617853); costs sum matches
`total_modeled_costs` semantics (commission+slippage per trade via
CostSpec round-trip totals, subtracted once at close in
`accounting.net_pnl`).

## Invariant checks

- AC-01/02 (unit): registry Σ net_pnl(gross, commission, slippage) ==
  Σ trade.pnl; canonical booking (book_profit/book_loss) makes
  PerformanceAnalytics final_balance == starting + net. PASS.
- Fees reconcile: commission/slippage stored per Trade at open from the
  single CostSpec authority, applied exactly once at close (BT-05).
- Restart: lifecycle store resume restores account/open trade/bars
  (existing `test_paper_policy_lifecycle_store` incl. reopen + close-after-
  trade replays); unresolved candle on restart fails closed
  (`LifecycleRecoveryRequired`) — verified in genuine replay pre-fix run.
- Idempotency: duplicate simulator updates skipped by timestamp monotonicity
  (PF-04); registry consume-once (mark_filled transitions exactly once);
  lifecycle begin_order duplicate protection (existing tests).
- Incomplete state: invalid persisted account/trade JSON raises ValueError
  fail-closed in PaperTradingEngine construction (existing tests).

## Findings

### F-AC-01 — Dashboard paper-account endpoint latency (CONFIRMED, pre-existing)
`/paper/account` exceeded the dashboard client's 20s timeout on the
relaunched instance (coverage/performance endpoints responded). Not
introduced by this audit's changes (endpoint untouched); balances verified
independently from DB instead. Recommend profiling snapshot assembly.

### F-AC-02 — Accumulation index health undercounts deliveries (CONFIRMED observation)
Running instance `accumulation_status` reported ~13–14 unique candles per
symbol while the canonical deliveries journal holds ~3,700 BTC deliveries
(full-file scan). The index-based health path undercounts vs journal truth;
admission measurement (this task) streams full journals independently and
is unaffected. Recommend index-repair investigation (the status payload
itself carries `index_repair` fields). No accounting impact (paper ledgers
are per-symbol lifecycle stores, verified above).

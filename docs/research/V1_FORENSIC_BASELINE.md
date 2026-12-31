# QuantEngine V1 — Forensic Baseline (measured 2026-12-30)

**Mode:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
Owner instance was **not** stopped or restarted for this baseline.

## Repository / runtime

- Branch `codex/production-hardening-next`, HEAD `501014b`, dirty tree 408 entries
  (preserved; no commits/pushes/reset/clean/stash performed).
- Running application: 2 `run_local_paper` python processes (PIDs 1252, 8380,
  started 2026-12-30 08:06:27 local); dashboard HTTP 200 at
  `http://127.0.0.1:8788/dashboard`.

## Autonomous discovery state

- 51 workflows: 40 FAILED, 7 COMPLETED_NO_QUALIFIED_STRATEGIES, 4 DETECTED.

## Accumulation sessions

- `ACCUM-E2E-1`: COMPLETED_WITH_GAPS / COLLECTION_VERIFIED
  (INITIALIZING→RUNNING→INTERRUPTED→RECOVERING→RUNNING→COMPLETED_WITH_GAPS).
- `ACCUM-E2E-2`: **RUNNING** / COLLECTED_UNASSESSED — still accruing untouched
  bars; left undisturbed.

## PAPER lifecycle stores (owner instance, read-only counts)

| Store (prefix) | candles | decisions | orders | positions | ledger | resolutions |
|---|---|---|---|---|---|---|
| 1cdc1258c5fb | 4665 | 0 | 0 | 0 | 1 | 0 |
| 5a373f6b08a7 | 5172 | 0 | 0 | 0 | 1 | 0 |
| 7f4c10a8f77b | 3324 | 0 | 0 | 0 | 1 | 0 |
| cf04d325b627 | 5206 | 0 | 0 | 0 | 1 | 0 |
| ea5d5ea97128 | 4845 | 0 | 0 | 0 | 1 | 0 |
| f17395bb4ebe | 5046 | 0 | 0 | 0 | 1 | 1 |

Interpretation: genuine canonical candles are being persisted continuously,
but evaluation/entry gates are disarmed by default, so **zero paper orders
exist on the owner instance**. That is a truthful zero-trade state, not a
missing feature to fabricate around.

## Architecture inventory (implemented → verified level)

| Area | Canonical component | Level |
|---|---|---|
| Dashboard (15 workspaces incl. new Signal Monitor) | `core/monitoring/dashboard.html` + workstation API | Implemented + browser-verified this increment |
| Market data ingestion | REST polling → canonical journals; WS pump env-only opt-in | Implemented + live-verified in prior increments |
| Market Terminal | `data/market_terminal.py` + dashboard terminal | Implemented + verified |
| Strategy Lab / backtest | `core/monitoring/research_backtest_service.py`, Backtester | Implemented + EXACT_MATCH reproductions historically |
| Autonomous discovery | scheduler + grammar v4 + qualification v2 | Implemented; 0 qualified across 51 workflows |
| HTF gate / trend override | direction-aware gate v2; override dormant default-off | Implemented; promotion criteria failed (Groups 4–5) |
| ResearchJournal / decision ledger | `core/research/journal/` | Implemented + persisted in evidence batches |
| PerformanceAnalytics | `core/analytics/performance.py` | Implemented |
| Coverage inventory | `core/research/coverage_inventory.py` → `research_coverage_v3.json` | Implemented + persisted |
| RiskEngine | `core/risk/risk_engine.py`, in canonical pipeline | Implemented; mandatory in pipeline order |
| TradeSimulator | `core/backtesting/trade_simulator.py` | Implemented; shared by backtest/paper |
| Paper engine | `core/paper_trading/paper_trading_engine.py` + lifecycle store v5 | Implemented; owner instance zero orders (gates disarmed) |
| Production paper runtime | PaperRuntime + lifecycle coordinator + gates | Implemented; evaluation/entry disarmed at restart by design |
| AI Operator | `core/ai_operator/` typed allowlisted tools | Implemented + tests pass |
| SENSEX recorder | `core/research/expiry_squeeze/` framework | Implemented; live feed BLOCKED_BY_PROVIDER_ACCESS |
| NSE MCP probe | stdlib client + governance | Implemented probe-only; TERMS_REVIEW_REQUIRED |

## Baseline conclusion

The platform's research/paper skeleton is real and persisted; the gaps are
(1) dashboard decision-orientation, addressed by the Signal Monitor,
accumulation line and expectancy/cost columns; (2) no established edge,
documented in `EDGE_DIAGNOSIS_V1.md`; (3) no order-producing paper session
yet, because gates are disarmed by default on the owner instance.

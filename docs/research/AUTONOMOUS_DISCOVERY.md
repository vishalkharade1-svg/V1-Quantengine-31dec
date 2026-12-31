# Autonomous Strategy Discovery

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
Discovery invents, backtests, validates, reproduces and (only on full
qualification) saves research candidates. It never promotes a strategy
to trading, never edits qualification thresholds, and never fabricates
data or winners.

## Components (`core/research/autonomous_discovery/`)

| Module | Role |
|---|---|
| `indicator_catalog.py` | Verified inventory: SMA/EMA/RSI/MACD/Bollinger/ATR/ADX/VWAP AVAILABLE (import-checked); stochastic/CCI/ROC/OBV/MFI/Keltner/supertrend/historical-volatility recorded NOT_IMPLEMENTED. 15 pipeline scanners verified AVAILABLE |
| `strategy_grammar.py` | Declarative `CandidateSpec` (family, indicators, scanners, cost scenario, window, desired policy denominator) with deterministic generation (base + cost-stressed twin per family), fingerprinting and schema validation against the catalogs |
| `timeframe_discovery.py` | Per-symbol assessment of all 11 provider-supported intervals from real datasets: rows, warm-up, gaps (recorded; block qualification, not discovery), misalignment (blocking), timing class |
| `qualification_engine.py` | Versioned policy `autonomous-qualification/2`: integrity, timing class A/B, ≥30 trades sample, modelled costs > 0, positive net/expectancy/PF after costs, cost-stress twin positive, second-half period-perturbed twin positive, multiple-testing guard (searches >20 candidates require PF ≥ 1.2), completed walk-forward (≥2 folds), EXACT_MATCH reproduction. All gates mandatory; policy is frozen and never edited by the engine |
| `strategy_library.py` | Append-only hash-chained Approved Library. Admission requires `qualified=true`; duplicates rejected; retire/stale/invalidate events appended, history never rewritten |
| `research_scheduler.py` | Persistent per-instrument state machine (DETECTED→…→COMPLETED/COMPLETED_NO_QUALIFIED_STRATEGIES/WAITING_FOR_DATA/BLOCKED/FAILED/CANCELLED), deterministic idempotency key (symbol+provider+metadata+policy denominator+engine+dataset/timeframe fingerprints), bounded sequential execution, cancellation, restart marking (interrupted → FAILED, never blindly resumed), notifications |

Execution reuses the canonical Backtester via `ResearchBacktestService`
(captured policy, eligibility-delayed fills, journal ledger,
fingerprints). Candidates vary only dimensions those services
genuinely honour (window, cost scenario, desired denominator checked
against the captured policy, timeframe, instrument); family labels are
hypotheses over the builtin pipeline, recorded honestly in each spec
(`executable_basis`).

## Automatic new-instrument research

- `UniverseManager.refresh_discovery()` invokes an optional
  `discovery_listener` with the discoverable instrument cut — the
  canonical catalog-refresh path (exchange discovery, metadata sync,
  manual additions that flow through the same manager).
- The workstation factory wires the scheduler as that listener and
  runs initial reconciliation on a daemon thread: existing instruments
  are enqueued only when their idempotency key has no active/completed
  workflow, then pending work runs within budgets.
- Duplicate events return the existing workflow (`duplicate: true`);
  new dataset/timeframe/policy fingerprints mint a new key, enabling
  incremental research without restarting everything.
- Insufficient data ends in WAITING_FOR_DATA with a plain-English
  notification — never reported as strategy failure.

## API

- `GET /research/discovery/status|instruments|instruments/{symbol}|catalog|strategies`
- `POST /research/discovery/start {symbol, confirm}` (202, worker thread)
- `POST /research/discovery/cancel {workflow_id, confirm}`
- `POST /research/discovery/reconcile {confirm}`

All require existing workstation auth (`research.read` / local-admin
`research.run`, PAPER_ADMIN audited on mutations).

## AI Operator tools

`list_research_instruments`, `inspect_instrument_research_status`,
`discover_instrument_timeframes`, `inspect_indicator_catalog`,
`inspect_scanner_catalog` (OBSERVE); `start_instrument_autonomous_research`,
`reproduce_qualified_strategy`, `revalidate_strategy` (CONTROLLED);
`get_discovery_job_status`, `get_candidate_summary`,
`get_qualified_strategies`, `compare_qualified_strategies`,
`get_instrument_research_report` (OBSERVE). Planner intents include
“Research BTCUSDT”, “Find successful strategies for SOLUSDT”,
“Check whether ETHUSDT has enough data…”, “Research every newly
added instrument”.

## Dashboard

Research workspace → **Autonomous Strategy Discovery**: instrument
selector (from local dataset catalog), Start/Cancel/Reconcile,
monitor table (instrument, state, trigger, qualified count),
Approved Library table (or `NO STRATEGIES PASSED VALIDATION`), and
notification lines. All values come from persisted scheduler/library
state.

## Verification evidence

- `tests/test_autonomous_discovery.py` — **44 passed**: honest catalogs,
  deterministic deduped generation, unavailable-component rejection,
  MTF candidate generation/screening, HTF feature-snapshot causality
  and fail-closed cases, timeframe warm-up/gap handling, qualification
  gates incl. adversarial cases (no-OOS, tiny-sample high-win-rate,
  large-search weak-PF, frozen policy), qualified-only library + hash
  chain, idempotent enqueue/re-keying (incl. terminal-state fresh
  starts), effective-experiment dedup, cancellation, WAITING_FOR_DATA,
  full stubbed run qualifying 3 candidates, honest zero-qualified run,
  learning summary, restart marking, discovery-listener idempotency,
  API routes, planner intents incl. injection refusal.
- Regression batch (discovery + AI operator + strategy lab + diagnostic
  service + research API + walk-forward + technical series +
  market terminal): **205 passed, 10 subtests passed** after the V3
  pass (coverage inventory + endpoint, HTF scoring/veto/override
  (dormant, regression-guarded),
  grammar v4 MTF inclusion, safety-pattern hardening, dashboard race
  fix).
- Dashboard smokes **29/29**; full dashboard JS `node --check` clean.
- Genuine variant/HTF E2E (temp scripts, grammar v3): on the full
  phase17 BTCUSDT window (11,461 bars) every family executes —
  full_pipeline 6 trades/−0.249104, trend 10/−0.851282, breakout
  6/−0.249104, order_block 5/−0.251689, liquidity 10/−0.851282,
  mean_reversion 5/−0.251689, multi_timeframe (trend set + HTF v2)
  10/−0.859795 (genuinely different fills from ungated trend),
  full+HTF5m 6/−0.249104 with ledger records differing by the one
  blocked setup. Six distinct outcome signatures of 8; base-family
  trades cluster into three outcomes on this window (documented in
  AUTONOMOUS_RESEARCH_EXPANSION.md). Grammar v2 keep-lists had
  starved four families by dropping Displacement/FVG scanners;
  grammar v3 retains the full mandatory builder-input chain in the
  always-retained core. With the direction-aware HTF gate v2
  (derived 5m), the filter ran at 11,312 decision stages and
  blocked 1 genuine accepted counter-trend setup (ledger-auditable
  as "HTF Counter-Trend"); all 6 executed trades were HTF-aligned,
  so trades/net matched ungated. (The legacy v1 uptrend-only switch
  had changed fills to −0.454587 by blocking aligned bearish
  evaluations wholesale.) The Class A journal
  dataset is volume-degenerate (2,547/2,563 zero-volume bars —
  venue REST behaviour, flagged as `DEGENERATE_ZERO_VOLUME` in
  builder evidence) and yields no setups; it is not used for
  variant distinctness claims.
- Fresh live BTCUSDT discovery (workflow
  `cd7c151b-16bf-42f9-a4f1-d0225617e3b0`, dataset `42d62f3f…`
  CLASS_B, 30,247 rows): 6 generated (full_pipeline/trend/breakout ×
  base/stressed), 9 unique executions including twins, 0 deduped,
  63m47s, all nets negative, finished
  `COMPLETED_NO_QUALIFIED_STRATEGIES`. Base metrics bit-identical
  to an interrupted prior attempt (cross-process determinism).
  order_block/liquidity/mean_reversion not explored at the default
  budget of 6; multi_timeframe not generated (no eligible local 5m
  row for scheduler screening). A prior attempt killed by a launcher
  timeout is preserved as FAILED/interrupted_by_restart after
  authenticated audited candle recovery (see expansion doc runbook).
- V2 fresh live BTCUSDT discovery (workflow
  `6091ff97-4432-4cfa-9b91-3d17a54df0c3`, 73m24s): derived 5m dataset
  catalogued (CLASS_C, sha256 `8683e659…`), grammar v4 generated
  multi_timeframe within budget; explored full_pipeline,
  multi_timeframe, trend, breakout. MTF executed on the catalogued
  5m dataset (44 trades, −4.528124 vs ungated trend 46, −4.530435 —
  gate economically inert here). Finished
  `COMPLETED_NO_QUALIFIED_STRATEGIES`; gate failures ×10 (×7 sample).
  A sleep-interrupted predecessor is preserved
  FAILED/interrupted_by_restart. Preregistered HTF-scoring/ablation/
  factorial batch: see `HTF_SCORING_PREREGISTRATION.md` and
  `evidence_v2.json` (scoring changed no decisions on the tested
  window; clusters persist with ablation fingerprints).
- HTF feature snapshots (grammar/service `htf-feature-snapshot/1`):
  genuine derived-5m run persisted causal snapshots on 751/754
  ledger records with 0 causality violations; schema is part of HTF
  descriptors/fingerprints. Reproduction of a genuine job verified
  `EXACT_MATCH` (identical output fingerprints).
- Execution deduplication: candidates differing only by family label
  over identical dataset+window+costs+policy+effective variant share
  one backtest (recorded as `duplicate_of`; cache keys on the
  effective keep-set, not the variant name). With pipeline variants
  the stubbed full run executes 12 genuinely distinct jobs for
  3 families × (base+stressed+perturbed+walk-forward).

## Known limitations

- Families share the canonical signal→risk→fill machinery and differ
  in pipeline composition (kept scanner/engine stages) plus HTF
  gating; they are not separate codebases. Multi-timeframe execution
  is a direction-aware per-signal HTF filter (gate v2): bullish
  setups require an eligible HTF EMA(10)>EMA(30) uptrend, bearish
  setups require an HTF downtrend, counter-trend accepted setups are
  rejected as "HTF Counter-Trend" (auditable in the decision ledger
  via candidate zone diagnostics), and warm-up fails closed.
  Per-signal HTF feature snapshots (`htf-feature-snapshot/1`) are
  recorded on each candidate for audit, but HTF indicator values do
  not feed setup scoring beyond the trend filter.
- Qualification policy defaults are documented governance minima, not
  profitability thresholds; expect zero admissions on most windows.
- Authenticated HTTP E2E (isolated workstation server, real login flow
  via private credential prompt): unauthenticated 401 → login 200 →
  AI status 200 (26 tools) → AI task 202 → COMPLETED → discovery
  catalog/status 200 → discovery start 202 REGISTERED. Browser
  click-through verified on the live instance: unauthenticated panel
  session (workspace switching, signed-out gate, zero console
  errors) and an authenticated headless-Chrome CDP session (real
  login via the private secret channel, Strategy Lab + Research Lab
  clicks, discovery monitor showing unique vs deduped execution
  counts, zero console errors; screenshots inspected).
- Scheduler runs sequentially under a global lock (bounded by design).

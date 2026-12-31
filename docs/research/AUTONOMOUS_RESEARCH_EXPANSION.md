# Autonomous Research Expansion

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
This phase expands the executable strategy space (pipeline-composition
variants), adds genuine point-in-time multi-timeframe execution, four
new verified indicators, and execution-level deduplication — without
a second backtester, without weakening qualification gates, and
without restarting or disturbing the then-running BTCUSDT workflow.

## Phase 0 — active run and baseline (preserved)

- The BTCUSDT workflow that was running finished on its own:
  `COMPLETED_NO_QUALIFIED_STRATEGIES` (6 generated, 3 unique base
  executions deduped, 0 qualified, 0 library entries). Evidence
  preserved in scheduler state; no restart/cancel performed.
- Baseline: `codex/production-hardening-next` @ `501014b`, 371 dirty
  entries, no index lock. Running instance left untouched until the
  snapshot-timeout fix restart (separate change, verified).
- Security/governance re-checks (values never printed):
  - Credential-named paths in Git history: 14 (incident runbooks,
    phase179–183 status reports, scanner script, tests,
    `.env.example`); no `.env` tracked now. **Historical credential
    exposure remains an open user-owned blocker** (provider-side
    revocation per runbook; not pursued here, no history rewrite).
  - Strategy hash pin: historical Phase-14 pin `c52e648c…` vs current
    core digest `81617b7b…` — mismatch persists (documented drift;
    registry labels are not derived from hashes).
  - Production cost defaults remain explicit zero (config
    `COMMISSION_*`/`SLIPPAGE_BPS` = 0.0, paper env-overridable);
    research qualification separately requires modelled costs > 0.
  - No OOS/edge certification exists or is claimed anywhere here.

## Genuinely distinct executable families (pipeline variants)

`InstitutionalPipeline` composition is data: families select which
scanner/engine stages are kept. The always-retained core is the
decision chain (TradeSetupBuilder → DecisionEngine →
ExecutionEngine → RiskEngine) **plus the full mandatory builder-input
chain** — TrendEngine, SwingEngine, RegimeEngine,
LiquidityPoolEngine, LiquidityTargetEngine, DisplacementScanner,
FVGScanner, OrderBlockScanner. This chain is mandatory for a subtle
reason verified in code: TradeSetupBuilder returns zero candidates
unless trend/regime/order_blocks/liquidity_target are present, and
OrderBlockScanner only mints blocks from strong displacements matched
to active FVGs — so without Displacement/FVG scanners the block
registry is present but forever empty. (An earlier family design
dropped those stages and starved on any data; genuine E2E caught it.)
Families differ in the seven optional stages, which feed
RegimeEngine sub-scores (structure chain → structure/liquidity
points; breaker/mitigation → their sub-scores) and block lifecycle
filtering:

| Family | Optional stages kept (beyond core) | Required indicators |
|---|---|---|
| full_pipeline (control) | Structure, BOS, CHoCH, MarketStructure, OrderBlockLifecycle, Breaker, Mitigation (all 7) | ema, rsi, atr |
| trend | Structure, BOS, CHoCH, MarketStructure | ema, adx, atr |
| breakout | BOS, CHoCH, MarketStructure, OrderBlockLifecycle | ema, atr, vwap |
| order_block | OrderBlockLifecycle, Mitigation, Breaker | ema, atr |
| liquidity | Mitigation, Breaker | ema, vwap, atr |
| mean_reversion | OrderBlockLifecycle | bollinger, rsi, atr |
| multi_timeframe | trend optional set + HTF gate (below) | ema, adx, atr |

(Earlier grammar v2 export included DisplacementScanner and
FVGScanner as optional family stages; grammar v3 moves them — with
the rest of the mandatory chain — into the always-retained core.
Candidate and config fingerprints include the grammar version, so
v2/v3 executions never dedup against each other.)

Variants are validated server-side (`_normalize_pipeline_variant`:
unknown engines rejected), stored on the job, included in the
config fingerprint, and recorded in result artifacts
(`pipeline_variant`, `htf_timeframe`).

## Multi-timeframe execution (point-in-time)

- HTF bars come from a genuine HTF dataset (symbol/timeframe checked
  at submit) or are **derived** from the primary dataset by explicit
  complete-bucket aggregation (`_derive_htf_bars`: only full,
  aligned, contiguous buckets; incomplete buckets dropped, never
  fabricated).
- `_install_htf_gate` (gate_version `direction_aware_v2`) patches
  `pipeline.on_candle` **before** bus subscription (so the bus drives
  the gated handler): at each primary candle close it takes the
  latest HTF candle with `close_time ≤ decision_time` and its
  EMA(10) vs EMA(30) trend. Warm-up/missing HTF data fails closed
  (evaluation disabled). When the trend is known, evaluation runs
  and the gate filters **per signal**: DecisionEngine-accepted
  bullish setups are kept only in an HTF uptrend, bearish only in an
  HTF downtrend; counter-trend (or unknown-direction) setups are
  moved to the rejected list as "HTF Counter-Trend" and the reason is
  appended to the candidate's zone diagnostics so it is auditable in
  the decision ledger. Adversarial tests prove a future HTF bar
  cannot change a past decision and that warm-up blocks everything.
  The gate version is part of every normalized HTF descriptor, so
  config/execution fingerprints and result artifacts
  (`htf_gate_version`) distinguish v2 from the legacy uptrend-only
  switch. It is a direction filter, not per-signal HTF features:
  no HTF indicator values feed setup scoring.
- Walk-forward folds apply the identical gate per fold pipeline.
- Genuine evidence on the full phase17 BTCUSDT window (11,461 bars,
  full pipeline + derived 5m HTF): the filter ran at 11,312 decision
  stages and blocked exactly 1 accepted counter-trend setup
  (ledger-auditable); all 6 executed trades were HTF-aligned, so
  trades/net matched the ungated run (6 trades, −0.249104). The
  legacy v1 switch changed fills (−0.454587) only by also blocking
  aligned bearish evaluations wholesale.

## New verified indicators (technical-series/1, additive)

OBV (signed cumulative volume; missing volume → unavailable
thereafter), ROC (`roc` period), Donchian channels, Stochastic %K
(zero range → null). Reference-value, flat-series, zero-volume and
missing-volume tests in `tests/test_technical_series.py`; registry
definitions/warm-up added in `data/market_terminal.py`. Catalog
states are now explicit: `AVAILABLE_VERIFIED` (8 originals + 4 new),
`NOT_IMPLEMENTED` (CCI, MFI, Keltner, standalone supertrend,
historical volatility).

## Deduplication and multiple testing

Two levels, both recorded: candidate fingerprints (spec identity)
and execution fingerprints (dataset+window+variant+HTF+costs+
walk-forward+strategy). Reused executions carry `duplicate_of` and
do not create new jobs, independent evidence, or library duplicates.
Qualification policy v2 adds a period-perturbed twin gate and a
multiple-testing guard (>20 generated candidates requires
profit factor ≥ 1.2). The learning summary aggregates gate failures
across history for prioritisation only — it never alters gates.

## Governance preserved

Qualification policy v2 (frozen dataclass, versioned): integrity,
timing A/B, ≥30 trades/≥200 bars, modelled costs > 0, positive
net/expectancy/PF, cost-stress twin, period-perturbed twin,
multiple-testing guard, walk-forward ≥2 folds, EXACT_MATCH
reproduction. Holdout reservations and preregistration unchanged.
Zero qualified remains a valid, honestly reported outcome.

## Scheduler / lifecycle

Unchanged state machine and idempotency, extended with
`explored_families` / `not_explored_families` budget accounting and
`learned_patterns` in every finished report. Dashboard monitor now
also shows unique vs deduped execution counts per latest workflow.

## Post-expansion verification pass

A dedicated verification pass (fresh live-instance run + audits)
added the following on top of the expansion above:

- **Per-signal HTF feature snapshots** (`htf-feature-snapshot/1`):
  every candidate built under an HTF gate carries an immutable
  snapshot computed causally from HTF bars with
  `close_time <= decision_time` only — EMA(10)/EMA(30), trend flag,
  RSI(14), ATR(14), ADX(14), Bollinger middle/position, HTF candle
  direction, range position, HTF volume, open/close times, source
  (dataset vs derived), dataset fingerprint, and per-feature
  availability. Snapshots are stamped on the candidate before
  DecisionEngine evaluation, persisted by ResearchJournal at
  `record.setup.htf_snapshot` (absent entirely on legacy/non-HTF
  records), and the schema participates in HTF descriptors,
  fingerprints, and result artifacts (`htf_feature_snapshot`).
  Invalid HTF series (duplicate/non-monotonic/misaligned
  timestamps, calculation failure) fail closed with evaluation
  disabled. Genuine evidence (phase17, derived 5m, 3,000 bars):
  751/754 ledger records carry snapshots, 0 causality violations.
  Adversarial unit tests cover future append/modify/remove,
  duplicates, misalignment, warm-up, zero volume, and fingerprint
  identity. Snapshots are context for audit/analysis; they do not
  feed setup scoring (the trend gate filter remains the only HTF
  decision input).
- **Fresh BTCUSDT discovery on the live instance**
  (workflow `cd7c151b-16bf-42f9-a4f1-d0225617e3b0`, started from the
  dashboard): dataset `42d62f3f…` (CLASS_B_HISTORICAL_FINALIZED,
  30,247 rows, 185 estimated missing candles recorded as blocking
  qualification), 6 generated (full_pipeline/trend/breakout ×
  base/stressed), 9 unique executions (base + stressed + perturbed
  twins, 0 deduped), all completed in 63m47s with negative nets
  (full −1.700/−3.180/−0.621, trend −4.530/−7.496/−2.828, breakout
  −2.315/−3.684/−1.370 across base/stressed/perturbed) and
  PF < 1 throughout. Result:
  `COMPLETED_NO_QUALIFIED_STRATEGIES`; gate failures (learned
  summary): integrity ×6, performance ×6, cost-stress ×6,
  period-robustness ×6, walk-forward ×6, reproducibility ×6,
  sample-size ×5. order_block/liquidity/mean_reversion were not
  explored (candidate budget 6); multi_timeframe was not generated
  because no eligible local 5m dataset row exists for the
  scheduler's screening (service-level derivation remains
  available and is exercised in-process). Base-run metrics were
  bit-identical to the interrupted prior attempt (27/46/26 trades),
  evidencing cross-process determinism. Note: the selected dataset
  file is the `oos_topup`-named cache; the scheduler treats it as
  a CLASS_B discovery dataset and integrity gates blocked any
  qualification from it — owner may wish to explicitly reserve it.
- **Interruption incident and recovery:** the first fresh-run
  attempt was killed by a 3600s launcher-shell timeout mid-candle,
  leaving one IN_PROGRESS lifecycle candle that correctly blocked
  restart. Recovery used the lifecycle store's own audited,
  authenticated no-effect resolution (resolver role; store verified
  zero decisions/orders/positions/ledger effects for the candle;
  append-only resolution record), after which the store loaded
  cleanly. The interrupted workflow and its job are preserved as
  FAILED/interrupted_by_restart and INTERRUPTED. Operational
  lesson: launch via a long-lived terminal or scheduled task, never
  a foreground shell call with a 1-hour cap, for runs expected to
  exceed it.
- **Dedup effective-experiment key:** scheduler execution cache now
  keys on the effective keep-set (variant label excluded), so
  identical experiments under different family names execute once;
  any material input change (keep-set, HTF dataset, costs, window)
  executes distinctly. Covered by unit tests.
- **Dashboard race fix:** when the first snapshot response lands
  after the operator already switched workspace, the workspace now
  renders instead of sticking on the sign-in placeholder (existing
  snapshot + mid-flight switch still does not rerender). Monitor
  also shows explored families, HTF-gated candidate count, run
  duration from persisted timestamps, and top gate failures.
- **Export signing hardening:** signatures now include a signing
  timestamp (covered by the HMAC) and verification supports a
  keyring by key ID for rotation (unknown IDs rejected; historical
  checksum-only exports unchanged).
- **Scheduler:** requesting cancellation of a running workflow is
  unit-tested (cooperative CANCELLED terminal state); restart
  marking of non-terminal workflows as FAILED/
  interrupted_by_restart verified live (see incident above).
- **AI Operator:** injection-style objectives (override/live-order/
  delete/credential asks) are refused by the planner with
  `blocked_reasons` and zero steps (unit-tested); OBSERVE stays
  read-only and CONTROLLED_AUTONOMY gating is server-enforced
  (prior-phase tests).

## Strategy Intelligence V2 pass (economic diversity)

- **Genuine 5m coverage:** derived BTCUSDT 5m dataset catalogued
  from the genuine 1m `oos_topup` source (complete aligned buckets
  only, 6,044 bars, 11 incomplete buckets dropped) as
  `BTCUSDT_5m_derived_from_oos_topup.json` (sha256 `8683e659…`) with
  a CLASS_C provenance sidecar naming the source fingerprint.
  Scheduler assessment: 5m ELIGIBLE (42 estimated missing candles
  recorded). This is explicitly **derived**, not source-provided 5m.
- **Live MTF generation:** grammar v4 guarantees the multi_timeframe
  candidate inclusion within the default budget of 6 (first family
  pair, then MTF, then remaining families). Fresh live run
  `6091ff97-4432-4cfa-9b91-3d17a54df0c3` (73m24s): explored
  full_pipeline, multi_timeframe, trend, breakout; MTF executed
  against the catalogued derived 5m dataset (44 trades, −4.528124
  vs ungated trend 46 trades, −4.530435 — the gate removed 2 trades
  and changed net by +0.0023, i.e. economically inert here).
  `COMPLETED_NO_QUALIFIED_STRATEGIES`, 10 candidate results.
  (An earlier attempt was interrupted by machine sleep and is
  preserved FAILED/interrupted_by_restart; the awake-keeper used
  afterwards failed on a type conversion and is not credited.)
- **HTF feature scoring (implemented, measured null on tested
  window):** governed, traceable confidence contributions by group
  (trend/momentum/volatility/range/volume) from the causal snapshot,
  weights carried in the HTF descriptor/fingerprints
  (`htf-feature-snapshot/2` adds causal ATR-percentile and relative
  volume). Preregistered batch
  (`HTF_SCORING_PREREGISTRATION.md`, evidence in
  `docs/research/evidence_v2.json`): gate-only, trend-only,
  trend+momentum, and all-groups produced **identical** trades/net
  (2 trades, −0.618271) on the 3,000-bar phase17 window —
  contributions recorded on 1,835 candidates changed no acceptance
  decision. No incremental value demonstrated; hypotheses H1–H3
  nulls stand. Walk-forward (trend+HTF, 3 folds): 0 OOS trades in
  every test fold.
- **Clusters and ablation (3,000-bar window, identical conditions):**
  trend=liquidity=HTF variants=minus-lifecycle (identical trade
  sets); order_block=mean_reversion=minus-BOS/CHOCH (identical);
  full≈breakout (share 1/2 trades; minus-Breaker/Mitigation from
  full reproduces breakout exactly). Lifecycle removal collapses
  full→trend outcomes (candidate population 756→1,839 records);
  BOS/CHoCH removal collapses full→order_block cluster (structure
  flags are decisive via regime score); Breaker/Mitigation removal
  is non-decisive for trades. All executed trades sat in causal
  TREND regime (ADX≥25); RANGE regime NOT_TESTED on this window.
  The three-cluster structure therefore persists and is explained
  by shared builder/decision/exit machinery plus decisive vs
  non-decisive optional sub-scores — not by labels.
- **Exit factorial:** trailing-on vs fixed changed nothing on this
  window (both trades exited at initial stop before trailing
  activation in every cell).
- **AI Operator hardening:** mixed benign+malicious objectives now
  refuse wholesale (credential-exposure verbs, LiveSafetyGate,
  qualification-policy, holdout-tuning, evidence-deletion, and
  escalation patterns added; scheduler cancellation unit-tested).
- **Dashboard:** family-outcomes table + aggregate-convergence line
  computed from persisted candidate results (first base row per
  family); verified in authenticated browser (renders, freshness
  CURRENT, 0 console errors). Automated browser verification only —
  human manual click-through remains outstanding.

- **Genuine source-provided 5m catalogue:** Delta public history
  5m fetched for BTCUSDT (32,961 bars, sha256 `b3821342…`,
  CLASS_B sidecar, 21,922 zero-volume bars = venue trait) as
  `BTCUSDT_5m_delta_history.json`; assessment picks it ahead of the
  derived file. Group-2 preregistered batch on the full phase17
  window with this genuine HTF dataset (trend keep-set):
  gate-only, all-groups scoring, and momentum veto arms all
  produced identical trades/net (6, −1.282028). Mechanism found:
  candidate confidence spans 91–100 (gate never binds), so additive
  scoring is structurally inert; the momentum veto never fired on
  accepted candidates (HTF RSI never contradicts direction after
  EMA-trend gating). Evidence: `evidence_v2_group2.json`.

- **Group-3 trend-override (preregistered amendment 2):** rescuing
  sole-"Trend Filter" rejections when causal HTF trend aligns is
  the first HTF mechanism to bind on this data (ledger +17 records)
  and changed one executed trade (net −1.282028 → −1.035577, still
  PF 0.0, all losers). Behaviour change demonstrated; improvement
  not established beyond a single-trade substitution.
  Evidence: `evidence_v2_group3.json`.

- **Group-4 replication (preregistered, `HTF_TREND_OVERRIDE_REPLICATION_PREREGISTRATION.md`):**
  paired OFF/ON across BTC-WA/B and ETH-WA/B (genuine 1m+5m, tail
  windows after Group-3) plus BTC stressed twins — 12/12 completed.
  Base deltas: BTC-WA +0.232057, BTC-WB −0.001836, ETH-WA −0.829038,
  ETH-WB 0.0; pooled −0.598817 (1/4 positive); stressed BTC deltas
  negative. H1 not supported; promotion criteria not met; override
  stays default-off. Dashboard Research Lab now shows the paired
  panel from persisted evidence (endpoint
  `/research/override-replication`), browser-verified rendering.
  **Status: DORMANT.** The override stays default-off experimental;
  no scheduler/AI/dashboard path can enable it (regression-guarded).
  Reactivation requires a new preregistration on untouched data and
  explicit owner approval.
- **Group-5 untouched-window replication (Amendment 1):** recent
  genuine BTC/ETH 1m+5m fetched and catalogued (`*_delta_recent14d`,
  CLASS_B). Paired results: BTC-WA Δnet +3.343312 base / +2.934405
  stressed (ON net positive in both), BTC-WB Δnet −0.455224 base /
  +0.065022 stressed, ETH units 0 trades (volume-degenerate).
  Pooled trades 25/25 (<30), 1/4 units positive → promotion
  criteria not met; effect heterogeneous and driven by BTC-WA.
  Evidence: `evidence_v2_group5.json`. Dormancy unchanged.

## Verification evidence

- `tests/test_autonomous_discovery.py` — **44 passed** (catalogs,
  grammar incl. MTF and mandatory-builder-input coverage, HTF
  derive/point-in-time/direction-aware/feature-snapshot adversarial
  tests, variant engine subsets incl. empty-keep executability,
  effective-experiment dedup, terminal-enqueue re-keying,
  cancellation, qualification adversarial gates, library chain,
  scheduler idempotency/recovery, learning summary, API, planner
  injection refusal).
- `tests/test_strategy_lab.py` — **25 passed** (incl. optional
  HMAC-SHA256 export signing with timestamp, keyring rotation,
  malformed-signature rejection, historical compatibility).
- `tests/test_technical_series.py` + `test_market_terminal.py` +
  discovery — **44 passed** in the indicator batch.
- Regression batch (discovery + AI + lab + service + research API +
  walk-forward + indicators + terminal): **205 passed, 10 subtests
  passed** after the V3 changes incl. coverage inventory + endpoint.
- Expanded regression incl. expiry-squeeze suites + recorder V1
  tests: **255 passed, 10 subtests passed**; dashboard smokes 29/29.
- NSE MCP V1: official endpoints probed genuinely (CM 18 tools,
  Bhavcopy 25 tools, protocol 2025-03-26; **no SENSEX, no options
  tools**); community repo evaluated read-only (MIT, documented
  BSE daily tools, no BSE options, not executed). Data-use state
  CAPABILITY_PROBE_ONLY (SEBI educational/research disclaimer; no
  owner authorization record) — no payloads persisted. Expanded
  regression incl. MCP probe tests: **262 passed**; smokes 29/29.
  See `NSE_MCP_CAPABILITY_V1.md`.
- **Cloud V1 (implementation-ready, nothing deployed):** Vercel
  static build (`deploy/vercel/`, placeholder→same-origin rewrites),
  worker Docker/Fly packaging with single-writer lease
  (`core/research/worker_lease.py`), non-destructive migration tool
  rehearsed against real stores (4/4 files verified). Expanded
  regression incl. lease/migration/accumulation suites:
  **272 passed** (incl. Python entrypoint supervisor test);
  smokes 29/29. Docker unavailable locally —
  image build/staging are owner-account-gated. See
  `CLOUD_ARCHITECTURE_V1.md`.
  SENSEX recorder V1: session manager/universe/synchronizer/
  capabilities implemented and UNIT_TESTED (mocked fixtures);
  genuine live SENSEX recording BLOCKED (no entitled provider;
  BSE download URL now serves a PDF spec). UI start/stop verified
  via authenticated browser (journal markers RECORDING→COMPLETED).
- **V3 coverage inventory:** `RESEARCH_COVERAGE_V3.md` +
  `research_coverage_v3.json` generated from persisted catalogue
  (11 datasets, BTC/ETH 1m+5m; other catalogue symbols NOT_TESTED),
  causal regime distributions, window/overlap ledger, scanner
  invocation evidence, indicator probes, scheduler timings.
  Dashboard `/research/coverage` endpoint + Research Lab panel
  render the same persisted inventory (browser-verified).
- Dashboard smokes (node): **29/29 passed** (two smokes updated to
  the corrected first-load render contract).
- Genuine E2E (temp scripts, full phase17 BTCUSDT window, 11,461
  bars, grammar v3): every family now executes and produces real
  candidate populations — full_pipeline 6 trades/−0.249104 (6,314
  ledger records), trend 10/−0.851282 (18,788), breakout
  6/−0.249104 (6,314), order_block 5/−0.251689 (6,312), liquidity
  10/−0.851282 (18,786), mean_reversion 5/−0.251689 (6,312),
  multi_timeframe (trend set + derived-5m HTF v2) 10/−0.859795
  (18,788 — genuinely different fills from ungated trend),
  full+HTF5m 6/−0.249104 (6,312, the 1 blocked counter-trend setup
  auditable in the ledger). Six distinct outcome signatures of 8
  configurations; by trades/net the six base families cluster into
  three outcomes on this window (full=breakout, trend=liquidity,
  order_block=mean_reversion) because the Structure-event feed and
  breaker/mitigation sub-scores do not cross decision thresholds
  here — recorded honestly, not claimed distinct where they
  coincide. The earlier grammar-v2 keep-lists (which dropped
  Displacement/FVG scanners) starved trend/order_block/liquidity/
  mean_reversion to zero ledger records; grammar v3's mandatory
  core fixed that by construction. Class A journal-window runs
  remain honest-zero (integrity/sample gates).
- Browser click-through on the live instance: unauthenticated
  panel session + authenticated headless-Chrome CDP session (login
  via the private secret channel; Strategy Lab/Research Lab clicks;
  discovery dedup line rendered; zero console errors; screenshots
  inspected). Dashboard JS `node --check` clean.
- Live instance restarted on the expansion code (process start
  after final source edits; dashboard freshness CURRENT).

## Known limitations

- Families share the canonical signal→risk→fill machinery; they
  differ in setup-generation composition, not in exit/risk logic.
  All families are executable by construction (mandatory
  builder-input core), but on the phase17 window their executed
  trades cluster into three economic outcomes (see Verification):
  optional stages whose regime sub-scores never cross the
  DecisionEngine threshold on this data (Structure-event feed,
  breaker/mitigation counts) cannot differentiate families there.
  Candidate populations still differ materially (6.3k vs 18.8k
  ledger records) because lifecycle/structure stages change which
  blocks are active.
- HTF gate v2 is a per-signal direction filter. Per-signal HTF
  feature snapshots are recorded for audit, but HTF indicator values
  still do not feed setup scoring or acceptance beyond the trend
  filter.
- Scheduler candidate budget is 6 by default: a fresh run explores
  three families (base+stressed) plus twins; remaining families are
  recorded as not explored. Multi-timeframe candidates require an
  eligible higher-timeframe dataset row in scheduler screening
  (service-level complete-bucket derivation is not used by the
  scheduler's screening step), so MTF is exercised in-process until
  a genuine HTF dataset is catalogued.
- A discovery run takes ~1 hour on current hardware (nine
  journal-heavy backtests). Launch the application from a
  long-lived terminal or scheduled task; a foreground shell with a
  timeout will kill it mid-candle and require the authenticated
  restart-recovery resolution described above.
- HTF derivation requires the primary step to divide the HTF step.
- Scanner availability is import-checked + pipeline-consumed; no
  per-scanner signal-quality certification is claimed.
- Strategy Lab exports are checksum-sealed (package_sha256) and can
  carry an optional HMAC-SHA256 signature (`sign_export_package` /
  `verify_export_signature`, key via `QE_EXPORT_SIGNING_KEY` env or
  explicit argument; the service signs automatically when that env is
  configured, otherwise exports stay checksum-only). HMAC is
  symmetric — integrity for key holders, not third-party asymmetric
  verification — and no signing key is configured by default.

## Security status (credentials)

- Current tree: no `.env` tracked (`.env.example` only);
  `.gitignore` covers `.env`, `*.key`, `*.secret`. The repository's
  own scanner (`scripts/security/scan_secrets.py`, also run in CI via
  `.github/workflows/secret-scan.yml` incl. `--check-history`)
  passes on tree and history by its rules; it reports path/line/rule
  only, never values.
- History contains credential-named paths (incident runbook,
  phase179–183 status reports, scanner/tests). Whether real secret
  values were ever committed under any name is **unknown** from
  metadata alone and was not investigated by reading values.
- **Owner action (still open):** provider-side rotation/revocation
  of any Delta credentials referenced by the incident runbook;
  confirm rotation in the venue console; keep the CI secret scan
  required on branches; prefer secret-manager injection over env
  files; never commit `.env` (already gitignored). No history
  rewrite was performed.

## Strategy-hash status

- The Phase-14 pin `c52e648c…` was minted over an uncommitted
  Windows (CRLF) working tree and matches no reachable commit; five
  historical tests pin it as a change detector and remain red by
  contract. Do not re-pin silently.
- The current deterministic specification
  (`core/research/strategy_identity.py`, LF-normalized per-file
  SHA-256 joined over the ordered core/runtime file sets) recomputes
  stably across processes at the time of writing: core digest
  `81617b7b…` (6 files). Any source change to those files changes
  the digest by design. This pass touched none of the six core
  files, and the digest is unchanged.

## Cost configuration

- Production/paper defaults in `config/risk_settings.py` remain
  explicit `0.0` (documented in-file as not acceptable for
  qualification); paper costs are env-overridable
  (`QE_PAPER_COMMISSION_*`, `QE_PAPER_SLIPPAGE_BPS`).
- Research execution always carries explicit modelled costs
  (grammar base/stressed scenarios), and qualification gate
  `costs_modelled` fails closed unless `total_modeled_costs > 0` —
  a zero-cost result can never qualify. No universal cost model is
  invented; exchange/instrument specifics stay in configuration.

## Operational runbook

1. **Start:** from a long-lived PowerShell window run
   `.\start_quantengine.ps1` (or a scheduled task invoking it).
   Do not use a foreground shell call with a short timeout for
   long runs. Verify dashboard 200 at
   `http://127.0.0.1:8788/dashboard`.
2. **Health:** sign in (local administrator). Confirm header chips
   show PAPER ONLY / LIVE NO-GO, runtime freshness CURRENT (if it
   says RESTART REQUIRED, stop/start via the scripts), and no
   console errors (browser devtools).
3. **Start BTCUSDT discovery:** Research Lab → instrument BTCUSDT →
   "Start autonomous research". A new workflow ID is created even
   if a prior run completed (terminal states never block a fresh
   explicit start; active duplicates still collapse). Expect
   ~1 hour; progress derives from persisted transitions, candidate
   results appear at finish.
4. **Monitor:** the monitor line shows workflow states, latest-run
   candidate/unique/deduped counts, families explored, HTF-gated
   count, and duration; top gate failures are listed under notes.
   Persisted state:
   `%LOCALAPPDATA%\QuantEngine\research\autonomous-discovery\scheduler-state.json`.
5. **Inspect rejections:** candidate results + per-candidate gate
   failures in the report/`learned_patterns`; per-setup evidence in
   each job's decision ledger (Research Lab job archive).
6. **Reproduce:** Strategy Lab reproduce action on a completed job;
   require `EXACT_MATCH` output fingerprints before trusting a rerun.
7. **Stop safely:** `.\stop_quantengine.ps1` in another window
   (graceful). Never kill the process tree mid-candle.
8. **Recover an interrupted run:** on restart, non-terminal
   workflows are marked FAILED/interrupted_by_restart and running
   jobs INTERRUPTED (evidence preserved). If startup blocks on an
   unresolved candle, resolve it only through the authenticated
   dashboard Audit resolution (or the store's audited no-effect API
   with resolver authentication) after verifying zero durable
   effects — never by editing the database by hand.
9. **Export/verify artifacts:** Strategy Lab export carries
   `package_sha256`; verify with `verify_export_package`. If
   `QE_EXPORT_SIGNING_KEY` is configured, exports also carry an
   HMAC signature with key ID + timestamp; verify with
   `verify_export_signature` (keyring for rotation).

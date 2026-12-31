# Research Coverage Inventory V3

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
Generated from persisted catalogue data (`research_coverage_v3.json`,
schema `research-coverage-inventory/v1`, builder
`core/research/coverage_inventory.py`). Evidence classes per item:
IMPLEMENTED / UNIT_TESTED / INTEGRATION_TESTED / GENUINE_DATA_VERIFIED /
REPRODUCED / PRODUCTION_INSTANCE_VERIFIED / BROWSER_VERIFIED /
HUMAN_VERIFIED / NOT_TESTED / BLOCKED / INSUFFICIENT_EVIDENCE.

## Instrument × timeframe matrix (from persisted catalogue)

| Instrument | TF | Bars | Timing class | Missing | Misaligned | Research | HTF | Qual-integrity |
|---|---|---|---|---|---|---|---|---|
| BTCUSDT | 1m recent14d | 20,084 | CLASS_B | 75 | 0 | YES | YES | blocked (gaps) |
| BTCUSDT | 1m oos_topup | 30,247 | CLASS_B | 185 | 0 | YES | YES | blocked (gaps) |
| BTCUSDT | 1m phase17 | 11,461 | CLASS_B | 0 | 0 | YES | YES | eligible |
| BTCUSDT | 1m phase19 | 11,899 | CLASS_B | 0 | 0 | YES | YES | eligible |
| BTCUSDT | 5m delta-history | 32,961 | CLASS_B | 90 | 0 | YES | — (top) | blocked (gaps) |
| BTCUSDT | 5m recent14d | 4,032 | CLASS_B | 0 | 0 | YES | — | eligible |
| BTCUSDT | 5m derived | 6,044 | CLASS_C | 42 | 0 | YES | — | blocked (gaps) |
| ETHUSDT | 1m delta-history | 18,777 | CLASS_B | 157 | 0 | YES | YES | blocked (gaps) |
| ETHUSDT | 1m recent14d | 17,395 | CLASS_B | 1,126 | 0 | YES | YES | blocked (gaps) |
| ETHUSDT | 5m delta-history | 3,788 | CLASS_B | 0 | 0 | YES | — | eligible |
| ETHUSDT | 5m recent14d | 3,702 | CLASS_B | 3 | 0 | YES | — | blocked (gaps) |

Other catalogue instruments (DOGEUSDT, PAXGUSDT, SOLUSDT, XRPUSDT):
**CATALOGUED, no genuine datasets — NOT_TESTED** (no bars fabricated).
No 3m/15m/30m/1h+ datasets exist locally — **NOT_TESTED** honest gaps.
Cost model for all rows: RESEARCH_SCENARIOS_ONLY (explicit base/stressed
scenarios; no instrument-specific venue fee schedule exists in code).

## Continuous data reliability (live instance, this pass)

- Journals fresh at inspection: closed-candle deliveries mtime 7s,
  normalized/raw-rest mtimes 6s; latest delivery timestamp ≈ now.
  Evidence class: GENUINE_DATA_VERIFIED (file timestamps/sizes).
- 0 IN_PROGRESS candles across 6 lifecycle stores; restart recovery
  pathway previously exercised end-to-end (audited no-effect
  resolution after a launcher-timeout kill; scheduler marks
  non-terminal workflows FAILED/interrupted_by_restart — 15 such
  preserved failures on record).
- Known limitations: venue REST 1m volume is zero for ~62–98% of
  bars depending on symbol/window (measured; flagged
  `DEGENERATE_ZERO_VOLUME` in Class A builder evidence); recent ETH
  1m has 1,126 missing candles; machine sleep terminates the
  scheduled-task launcher (use long-lived terminal; graceful stop
  script verified exit 0).

## Chronological windows & regime coverage

Windows (all genuine, overlaps documented in JSON): G3 phase17 full;
G4 BTC/ETH WA+WB (tail halves after G3); G5 recent14d WA+WB per
instrument (disjoint from G3/G4). Adjacent halves are temporally
dependent — never presented as independent regimes.

Causal regime distribution (`regime-adx-atrpct-v1`, ADX + trailing
ATR percentile, computed in the inventory generation):
- BTC oos_topup (30,247): TREND 18,314; TREND+HIVOL 6,944; RANGE 1,136;
  TRANSITION 870; UNKNOWN 1,862 (+HIVOL variants).
- BTC recent14d (20,084): TREND 11,789; RANGE 970; UNKNOWN 4,117.
- ETH recent14d (17,395): TREND 7,138; RANGE 205; UNKNOWN 6,611 —
  ETH regime coverage is UNKNOWN/RANGE-poor; **INSUFFICIENT_EVIDENCE**
  for ETH regime-conditional claims.
All executed trades across Groups 3–5 remain small-n per regime cell.

## Strategy-family diversity (from persisted evidence)

Families share the canonical builder/decision/exit machinery and
differ by optional pipeline stages (grammar v4). Measured clusters
(`evidence_v2.json`, 3,000-bar window): trend=liquidity=HTF-variants
identical trade sets; order_block=mean_reversion identical;
full≈breakout (1/2 shared). Live-window clusters differ in
populations (6.3k–18.8k ledger records) while trades converge —
root causes measured: mandatory builder chain, decisive structure
flags (regime score), non-decisive breaker/mitigation sub-scores,
saturated confidence (91–100, gate never binds). Evidence class:
GENUINE_DATA_VERIFIED (multi-window), INSUFFICIENT_EVIDENCE for
per-family economic independence claims.

## Pipeline-stage contribution (controlled ablations, evidence_v2.json)

| Stage removed from full | Candidate records | Trades | Verdict |
|---|---|---|---|
| OrderBlockLifecycle | 756 → 1,839 | collapses to trend cluster | MATERIAL (population) |
| BOS+CHOCH | 756 → 754 | collapses to order_block cluster | MATERIAL (decisive via regime) |
| Breaker+Mitigation | 756 → 756 | identical to breakout | NO MEASURABLE EFFECT here |
| Mandatory chain (any) | → 0 candidates | — | STRUCTURALLY REQUIRED |

No stage is certified economically useful; lifecycle/structure are
proven *consequential*, not *beneficial*.

## Indicator & scanner certification

Indicators (12 `AVAILABLE_VERIFIED`): technical correctness
UNIT_TESTED + probes re-run this pass (reference OK; duplicate
timestamps RAISED; NaN RAISED; missing volume → OBV unavailable
thereafter; deterministic; prefix-invariant). Economic value:
INSUFFICIENT_EVIDENCE for all (no indicator has demonstrated
incremental predictive value in a controlled experiment).
5 NOT_IMPLEMENTED honest (CCI, MFI, Keltner, standalone Supertrend,
historical volatility).

Scanners (15): execution on genuine data re-verified this pass
(first-non-empty bar ≤124 on 600 genuine bars for every stage;
OrderBlockLifecycle consumes blocks when present). Technical
correctness: UNIT_TESTED (existing suites) + GENUINE_DATA_VERIFIED
(invocation). Economic certification: **none** — see ablation table.

## Costs & execution realism

Production/paper defaults remain explicit 0.0 (visible limitation,
owner decision pending). Research always injects explicit modelled
costs; qualification gate `costs_modelled` fails closed at zero.
Execution model: canonical TradeSimulator (same-bar stop/target
semantics documented in code/tests); no spread/partial-fill/latency
modelling beyond slippage bps — unsupported assumptions listed in
`AUTONOMOUS_RESEARCH_EXPANSION.md`. Stress: existing stressed
scenario only (0.001 / 5bps), used in Groups 4–5.

## Governance

Preregistrations persisted before execution (HTF scoring groups 1–3,
Group-4 replication, Group-5 amendment). `oos_topup` =
RESEARCH_ELIGIBLE + CONTAMINATED_FOR_OOS (SEEN_EXTENSION; owner
decision pending — see blocker register). Multiple-testing: every
run on record (incl. failures/interruptions) in scheduler/service
state; no candidate qualified to date. Qualification policy v2 frozen.

## Scheduler measurements (persisted jobs)

43 completed jobs: median 400.5s, min 131.9s, max 790.2s
(created→updated; includes queueing under contention). Bottleneck =
journal-heavy backtest execution itself; sequential scheduler
retained (no evidenced safe optimisation adopted).

## Untouched accumulation & instrument admission (V1 increment)

- Classifier `core/research/untouched.py` (deterministic precedence:
  CONTAMINATED_FOR_OOS > PREVIOUSLY_CONSUMED > OVERLAPPING_EXISTING >
  INSUFFICIENT_HISTORY > NEW_UNTOUCHED) applied per dataset in
  inventory v2: all BTC/ETH datasets classify PREVIOUSLY_CONSUMED
  (or CONTAMINATED_FOR_OOS for the `oos_topup` source); SOLUSDT
  recent14d classifies NEW_UNTOUCHED.
- Candidate **SOLUSDT: REJECTED** admission (fixed thresholds:
  4,223 unique 1m bars < 5,000; 69.36% missing > 10%; 99.55%
  zero-volume > 95%). Second candidate **DOGEUSDT: REJECTED**
  (56.03% missing; 99.36% zero-volume). Zero-admission outcome
  preserved for both; datasets retained as collection evidence only.
  Delta public altcoin history is systematically sparse — no
  additional instrument admitted from this provider. A third route,
  canonical live-journal Class A accumulation, was also measured
  and rejected for both symbols (SOL 79.93% missing/100% zero-vol;
  DOGE 68.3%/100%) — see inventory `admissions` (4 records).
- Inventory schema `research-coverage-inventory/v2` (additive:
  per-row `untouched_classification`, top-level `collections` and
  `admissions`); V3 evidence fields retained unchanged.

## Sustained accumulation session contract (V1 increment)

- Module `core/research/accumulation.py`: versioned session contract
  (`accumulation-session/v1`) with lifecycle
  INITIALIZING→RUNNING→INTERRUPTED→RECOVERING→RUNNING→COMPLETED/
  COMPLETED_WITH_GAPS; COMPLETED requires reconciliation; duplicate
  active sessions rejected; identity survives restarts via persisted
  store (`accumulation-sessions.json` under research backtests state).
- Per-symbol health derived from persisted deliveries (unique,
  duplicates, missing estimate, lag); deterministic reconciliation
  with observation fingerprint; readiness outcomes fail closed
  (INSUFFICIENT_HISTORY / INSUFFICIENT_CONTINUITY / DATA_INTEGRITY_FAILED /
  USAGE_GOVERNANCE_BLOCKED / ELIGIBILITY_REVIEW_REQUIRED) — never QUALIFIED.
- Genuine E2E `ACCUM-E2E-1`: baseline → live accumulation →
  graceful stop → restart recovery (same session resumed) →
  second leg → finalize COMPLETED_WITH_GAPS, usage
  COLLECTION_VERIFIED (not research eligibility). Unique deltas
  +11..+13/symbol, **0 duplicates** across restart. Operational
  note: graceful stop waited for an autostarted ETH backtest to
  finish first (stop completed after workflow quiescence, exit 0).
- Dashboard coverage panel shows live accumulation line (per-symbol
  unique/last/missing + session states) from the same persisted
  journal/store; AI tool `inspect_accumulation_status` is OBSERVE-only.
- Second bounded session `ACCUM-E2E-2` (owner-operated instance):
  in-session continuity perfect over the measured window
  (15–17 new uniques/symbol = expected, 0 missing in-session,
  0 duplicates); session deliberately left RUNNING on the live
  instance with an interim reconciliation snapshot persisted —
  accumulation continues under owner operation.

## Dashboard

Research Lab shows (persisted-evidence-backed): workflow monitor
(counts/families/HTF/duration/gate failures), family outcomes table,
Group-4 paired panel (`/research/override-replication`), and this
coverage inventory (`/research/coverage`, computed from the live
dataset catalogue at request time). Browser-verified rendering in
prior passes; coverage panel verified this pass (see final report).

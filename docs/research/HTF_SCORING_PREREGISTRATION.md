# Preregistration — HTF Scoring, Ablation, and Entry/Exit Factorial Experiments (V2)

**Status:** PREREGISTERED before execution. Any deviation requires a new
dated amendment appended below; hypotheses must not be edited after
results are seen.

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.

## Research questions

1. Do causal per-signal HTF features, introduced as bounded confidence
   contributions, change candidate acceptance or trade quality beyond
   the existing direction gate?
2. Which optional pipeline stages measurably change candidate
   populations or executed trades when removed individually?
3. Do the three historical economic outcome clusters
   (full=breakout, trend=liquidity, order_block=mean_reversion on
   phase17) persist under identical conditions, and what explains them?
4. Does the exit model (fixed target vs policy trailing stop) interact
   with HTF-scored entries?

## Fixed variables (all experiments)

- Dataset: `BTCUSDT_1m_phase17_fresh.json` sha256 prefix `986fdae1…`,
  first 3,000 bars (window start …1500, end start+180000s), 1m primary.
- HTF (where present): derived 5m complete buckets via the service's
  explicit derivation (source `derived`, fingerprint computed from
  bars); snapshot schema `htf-feature-snapshot/2`, gate
  `direction_aware_v2`.
- Costs: base scenario commission_rate 0.0005, slippage_bps 2.0
  (explicit modelled costs; qualification costs gate unaffected).
- Risk policy: captured temp policy, denominator 3 (0.5:3), trailing
  **disabled** except the two factorial trailing-on cells.
- Qualification policy: v2, unchanged, not applied to these diagnostic
  runs (no candidate is promoted by this batch).
- Evaluation: canonical Backtester + ResearchJournal via
  `ResearchBacktestService` in a temporary state root; metrics from
  PerformanceAnalytics; trades from result artifacts.

## Hypotheses (recorded before execution)

- **H1 (trend scoring):** Adding an aligned-trend confidence bonus
  (+5) will not improve net expectancy after costs versus gate-only;
  any trade-count change will come from confidence-gate crossings.
  Null result acceptable and expected to be possible.
- **H2 (momentum):** RSI-aligned momentum bonus (+5) adds no
  expectancy improvement beyond trend bonus on this window.
- **H3 (all groups):** The combined weighted score does not dominate
  the better of baseline/trend-only on expectancy; if trade count
  falls materially, quality (expectancy/PF) must improve to count as
  incremental value — count reduction alone is NOT success.
- **H4 (ablation):** Removing OrderBlockLifecycle changes candidate
  population (ledger records) materially; removing Breaker+Mitigation
  changes few/no trades (regime sub-scores rarely decisive);
  removing BOS/CHoCH (structure flags off) changes regime scores and
  therefore accepted trades.
- **H5 (clusters):** full≈breakout and trend≈liquidity and
  order_block≈mean_reversion trade sets will again be identical or
  near-identical (entry-timestamp Jaccard ≥ 0.9) on this window,
  explained by unchanged builder/decision/exit machinery plus
  non-decisive optional-stage sub-scores.
- **H6 (exit factorial):** Trailing exit changes holding duration and
  exit-reason distribution for both entry variants; interaction
  (scored-entry × trailing) is not assumed beneficial.

## Experiment matrix (15 jobs, fixed budget — no additions after seeing results)

Baselines (no HTF): full_pipeline, trend, breakout, order_block,
liquidity, mean_reversion (grammar v4 keep-sets).
HTF scoring (trend keep-set + derived 5m): gate-only {},
{trend:5}, {trend:5, momentum:5}, all-groups
{trend:5, momentum:5, volatility:3, range:3, volume:3}.
Ablations from full_pipeline: minus_lifecycle,
minus_breaker_mitigation, minus_bos_choch (minus_structure_chain is
identical by construction to the order_block baseline and is read
from it).
Factorial exit cells: gate-only + trailing ON; scored-all + trailing ON.

## Metrics and success criteria

Per config: candidate/ledger counts, trades, net, expectancy, PF,
max drawdown, direction split, exit-reason distribution, mean holding
bars, entry-timestamp sets. Incremental value is claimed only if
expectancy improves after costs without relying on a single metric;
win-rate alone is not evidence. All 15 variants count toward
multiple-testing accounting in the final report; no winner will be
selected onward without a new preregistration.

## Amendments

### Amendment 1 (recorded before execution, after evidence inspection)

**New evidence motivating a design change:** candidate confidence in
genuine ledgers (live MTF job `e97afb37…`, 9,973 scored records)
ranges 91.04–100 (median 100); **zero candidates fall below the
confidence gate**, so additive confidence bonuses cannot change any
acceptance decision on this data (mechanistic explanation of the
Group-1 nulls, beyond the small sample).

**New hypothesis H7:** a causal HTF *momentum veto* (reject accepted
candidates whose HTF RSI contradicts direction: bullish with
RSI(14) < 45, bearish with RSI(14) > 55; missing RSI does not veto)
changes candidate/trade populations versus gate-only. Whether it
improves expectancy/PF after costs is **not** assumed; a pure
trade-count reduction with unchanged/worse quality is a negative
result.

**Experiment group 2 (fixed budget, 3 sequential jobs):**
- Window/dataset: full phase17 BTCUSDT 1m (11,461 bars).
- HTF: genuine source-provided 5m dataset `b3821342…`
  (Delta public history, CLASS_B) via `htf_dataset_sha256`.
- Variant: trend keep-set; costs base (0.0005 / 2.0 bps); trailing off.
- Arms: (A) gate-only `{}`; (B) all-groups scoring weights
  (expect identical to A per saturation diagnosis — falsifiable);
  (C) momentum veto {bullish RSI < 45, bearish RSI > 55}, no weights.
- Metrics identical to Group 1 plus veto counts from ledgers.
  No further variants will be added after seeing results; any
  follow-up needs a new amendment.

**Group-2 results (evidence_v2_group2.json):** all three arms
identical trades/net (6 trades, −1.282028); snapshots on 9,975
records all `source=dataset`. Scoring contributions recorded on
9,975 candidates changed nothing (confidence saturation confirmed
at full window). Momentum veto fired **zero** times on accepted
candidates (descriptor verified in config fingerprints) — HTF RSI
never contradicts direction among gate-aligned accepted candidates
on this window. H7 not supported; no incremental value from HTF
momentum in either additive or veto form here.

### Amendment 2 (recorded before execution)

**Diagnosis:** after EMA-trend gating, accepted candidates are
already LTF-trend-aligned, high-confidence (91–100), and HTF-RSI
aligned; every post-acceptance HTF filter is therefore inert on
this data. The only population an HTF rule can still reach is
candidates DecisionEngine rejected **solely** for the LTF
"Trend Filter" reason.

**Hypothesis H8:** substituting causal HTF trend alignment for LTF
trend alignment (rescue candidates rejected only for Trend Filter
when the eligible HTF trend aligns with candidate direction)
changes candidate/trade populations versus gate-only. Quality
improvement is **not** assumed; rescued trades may be worse.

**Experiment group 3 (fixed budget, 2 sequential jobs):**
- Same window/HTF/costs/variant as Group 2 (full phase17, trend
  keep-set, genuine 5m `b3821342…`, base costs, trailing off).
- Arms: (A) gate-only (override disabled); (B) trend-override
  enabled. No weights, no vetoes in either arm.
- Rescue rule (exact): candidate in DecisionEngine.rejected with
  reasons exactly ["Trend Filter"], snapshot trend known and
  aligned with candidate direction → moved to accepted with
  diagnostic "HTF Trend Override" (quality_score penalty from the
  original rejection retained). All other rejections untouched.
- Success criterion: population/trade differences reported
  factually; expectancy/PF compared after costs; null result
  (zero rescues or identical trades) is a valid outcome.

**Group-3 results (evidence_v2_group3.json):** override DID bind —
ledger records +17 (EXPIRED +10, INVALIDATED +7), rescue diagnostic
present, 5/6 trades shared; one trade substituted (bullish
−0.274422 replaced by bearish −0.027971 at a different timestamp),
net −1.282028 → −1.035577, expectancy −0.2137 → −0.1726, PF still
0.0, all trades losers. Interpretation: HTF trend substitution is
the first HTF mechanism shown to change economic behaviour on this
data, but the effect is a single-trade substitution within noise;
no robustness or edge claim is supported. H8 supported only in its
weak form (behaviour changes), not as an improvement guarantee.

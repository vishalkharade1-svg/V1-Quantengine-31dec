# Preregistration — Group 4: HTF Trend-Override Replication & Regime Robustness

**Status:** PREREGISTERED before any Group-4 outcome is inspected.
Persisted 2026-12-29. Amendments after this point must be appended
with dates; hypotheses must not be edited after results are seen.

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.

## Research question

Does causal HTF trend substitution (`feature_override`:
rescue sole-"Trend Filter" rejections when eligible HTF trend
aligns with candidate direction) produce repeatable economic
improvement over the existing LTF trend filter across independent
chronological windows and instruments, or was Group-3's change a
sample-specific one-for-one substitution?

## Group-3 discovery result (the observation being tested)

Full phase17 window (11,461 bars), trend keep-set, genuine 5m HTF:
OFF net −1.282028 (6 trades) vs ON net −1.035577 (6 trades);
5/6 trades shared; one losing bullish trade (−0.274422) replaced
by one losing bearish trade (−0.027971); PF 0.0 both arms.
Evidence: `evidence_v2_group3.json`. Group-3 is **not** counted as
independent replication evidence for Group 4.

## Hypotheses (fixed)

- **H1 (primary):** HTF trend substitution produces repeatable
  improvement in net economic outcomes vs LTF-only filtering
  across independent samples.
- **H0 (null):** No repeatable economically meaningful improvement;
  Group-3 benefit is sample-specific/noise or offset elsewhere.
- **Secondary:** trade-count change vs substitution; entry-quality
  change; regime dependence; cost-stress survival; drawdown change;
  single-trade dominance.

## Frozen mechanism

Override implementation as of Group 3 (no logic changes in Group 4):
descriptor `feature_override={"allow_trend_override": true}`,
default-off; rescue only sole-"Trend Filter" rejections with known,
aligned causal HTF trend; ledger diagnostic "HTF Trend Override";
fingerprinted. Any defect found stops replication for separate
versioned correction (none known at preregistration).

## Sample selection (rule-based, fixed before runs)

Chronological tail of `BTCUSDT_1m_oos_topup.json`
(sha256 `42d62f3f…`) strictly after the Group-3 window end
(1789289160): 18,786 bars, split by count into two equal halves:

- **BTC-WA:** 1789289160 → 1789856880 (9,393 bars)
- **BTC-WB:** 1789856880 → 1790427420 (9,393 bars)

ETHUSDT genuine Delta history over the identical timestamps
(`ETHUSDT_1m_delta_history.json` sha256 `46148eff…`, first bar ≥1789289160;
`ETHUSDT_5m_delta_history.json` sha256 `7bfd4874…`):

- **ETH-WA / ETH-WB:** same timestamp bounds as BTC-WA/WB
  (bar counts from venue data; gaps recorded).

Windows are adjacent (temporal dependence acknowledged; they are
independent bars but not independent market regimes). No window was
selected or adjusted based on override performance.

HTF: genuine source 5m datasets (`BTCUSDT_5m_delta_history.json`
`b3821342…`; `ETHUSDT_5m_delta_history.json` `7bfd4874…`), CLASS_B.

## Fixed conditions (both arms, every unit)

Trend keep-set (grammar v4), trailing off, denominator 3,
gate `direction_aware_v2`, snapshot `htf-feature-snapshot/2`,
no feature weights, no vetoes. Arm A: override `{}`.
Arm B: override `{"allow_trend_override": true}`.
Only the override flag differs within a pair.

## Cost scenarios (existing approved models only)

- Base: commission_rate 0.0005, slippage_bps 2.0 (all 4 units × 2 arms = 8 jobs).
- Stressed: commission_rate 0.001, slippage_bps 5.0 (BTC units only, 2 units × 2 arms = 4 jobs).
Total fixed budget: 12 sequential jobs. No additions after seeing results.

## Regime classification (causal, fixed)

Classifier `regime-adx-atrpct-v1` over primary bars at each entry:
ADX(14) ≥ 25 → TREND; < 20 → RANGE; else TRANSITION;
suffix +HIVOL when trailing ATR percentile (prior ≥20 bars) ≥ 0.8;
ADX unavailable → UNKNOWN. Classification uses bars ≤ entry only.

## Metrics

Primary: paired net-expectancy difference (ON − OFF) per unit at
base costs, and paired net-PnL difference. Secondary: trade counts,
shared/added/removed/substituted trades (entry_time+direction keys),
PF (reported undefined-as-0.0 per canonical contract when no wins),
max drawdown, holding bars, exit reasons, regime-split expectancy,
rescue counts (ledger diagnostics), cost-stress deltas.

## Statistical treatment (fixed)

Per-unit paired deltas reported factually. Pooled sign consistency
across the 4 base units. No significance claim will be made with
fewer than 30 trades per arm pooled; if pooled trades < 30, the
verdict is **inconclusive due to insufficient power** unless every
unit is unanimously negative (then H1 rejected directionally).
No bootstrap over substituted single trades will be presented as
significance. Overlapping/adjacent windows: dependence noted.

## Promotion criteria (all required; expected not met)

Repeatable positive delta in ≥3/4 base units; pooled substitution
PnL > 0 after stressed costs on BTC units; ≥30 trades per arm
pooled; walk-forward and untouched-OOS evidence; EXACT_MATCH
reproduction. Failing any criterion → override stays default-off
experimental. Thresholds unchanged.

## Stopping / exclusion rules

Failed jobs are preserved and reported (not silently retried into
different configurations; a sequential rerun of the identical
configuration is permitted and flagged, as in prior groups).
No unit may be excluded after execution except for documented
data-integrity failure recorded before unblinding arms.

## Amendments

### Amendment 1 — Group 5 untouched-window replication (recorded before execution)

**Motivation:** Group-4 windows (Sep–Oct 2026 historical files) are
now seen data. A genuinely untouched sample is the most recent
14 days of Delta public history fetched after Group-4 completed
(timestamps ≥1797334200, after every prior experiment's window).

**Hypotheses unchanged** (H1/H0 and promotion criteria above apply
verbatim). Mechanism frozen; no logic changes.

**Units (fixed by count-split of fetched genuine 1m bars):**
- BTC-WA 1797334200→1797939600 (10,042 bars)
- BTC-WB 1797939600→1798543740 (10,042 bars)
- ETH-WA 1797432480→1798001040 (8,697 bars)
- ETH-WB 1798001040→1798543740 (8,698 bars)
Datasets: `BTCUSDT_1m_delta_recent14d.json` `d012fcb8…`,
`ETHUSDT_1m_delta_recent14d.json` `65bcd1bd…`;
HTF: `BTCUSDT_5m_delta_recent14d.json` `e72e0cf1…`,
`ETHUSDT_5m_delta_recent14d.json` `03d871dc…` (all CLASS_B,
Delta public history, fetched 2026-12-29).

**Budget:** identical to Group 4 — 12 sequential jobs
(4 units × OFF/ON base + BTC stressed OFF/ON). Same costs,
keep-set, trailing-off, snapshot schema, regime classifier.
Evidence: `evidence_v2_group5.json`. No additions after results.

**Group-5 results (evidence_v2_group5.json):** BTC-WA base delta
+3.343312 (OFF −1.342834/12 trades → ON +2.000478/13), stressed
delta +2.934405 (survives stress); BTC-WB base delta −0.455224
(OFF −6.089417 → ON −6.544641), stressed +0.065022; ETH-WA/WB:
0 trades in both arms (recent ETH volume-degenerate; 602/76 ledger
records) — no evidence either way. Pooled base Δnet +2.888088,
pooled trades 25/25 (<30), positive units 1/4. **Promotion criteria
not met** (sign consistency and pooled-trade thresholds fail);
effect is heterogeneous and driven by BTC-WA. Override remains
dormant default-off. H1 neither confirmed nor uniformly rejected:
BTC-WA replication is encouraging but BTC-WB contradicts it within
the same instrument/fortnight; overall evidence remains
insufficient for any promotion or profitability claim.

## Results (recorded after execution; hypotheses unchanged)

Evidence: `evidence_v2_group4.json` (12/12 jobs COMPLETED).

| Unit | OFF trades/net | ON trades/net | Δnet | Shared/Added/Removed |
|---|---|---|---|---|
| BTC-WA base | 13 / −0.156779 | 14 / +0.075277 | +0.232057 | 10/4/3 |
| BTC-WB base | 9 / +0.801817 | 9 / +0.799981 | −0.001836 | 8/1/1 |
| ETH-WA base | 10 / +1.633704 | 11 / +0.804666 | −0.829038 | 10/1/0 |
| ETH-WB base | 6 / +0.150823 | 6 / +0.150823 | 0.000000 | 6/0/0 |
| BTC-WA stressed | 13 / −1.249187 | 14 / −1.293801 | −0.044614 | 10/4/3 |
| BTC-WB stressed | 9 / −0.204065 | 9 / −0.206940 | −0.002875 | 8/1/1 |

- Pooled base: OFF 38 trades, ON 40 trades, Δnet −0.598817,
  1/4 units positive. Promotion criteria (preregistered): **not met**.
- Cost stress erases/reverses the only positive unit (BTC-WA).
- Regime split (causal `regime-adx-atrpct-v1`): override-affected
  trades span RANGE/TRANSITION/TREND/UNKNOWN; no regime shows a
  consistent benefit (cell counts 1–7 trades).
- **Verdict: H1 not supported; H0 stands.** The override changes
  behaviour (fires in every unit) but produces no repeatable
  economic improvement; Group-3's delta was sample-specific.
  Override remains default-off experimental. No promotion.

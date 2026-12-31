# SENSEX Expiry Squeeze Data Recorder V1

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
**Status:** PARTIALLY COMPLETE — recorder framework implemented and
unit-tested; genuine live SENSEX recording is **BLOCKED** (no entitled
provider configured; see capability matrix).

## Architecture (existing components reused)

| Component | File | Role |
|---|---|---|
| Append-only hash-chained journal | `core/research/expiry_squeeze/recorder.py` | Raw+normalized observation persistence, candidate records, fail-closed corruption handling |
| Verified replay | `replay.py` | Read-only snapshot-verified journal replay |
| Session manager (new) | `session_manager.py` | Lifecycle states CREATED→RECORDING→DEGRADED/RECOVERING→FINALIZING→COMPLETED/CANCELLED; universe selection; integrity summary |
| Synchronizer (new) | `synchronizer.py` | Causal as-of option/index pairing with skew + stale/missing statuses |
| Capability matrix (new) | `provider_capabilities.py` | Evidence-based provider field classifications |
| Contract master parser | `bse_contract_master.py` | Operator-supplied BSE EQD CSV → SENSEX contracts |
| Session policy | `session_policy.py` | 101 completed 4m bars, cross-session rules (≤7d) |
| Aggregation | `aggregation.py` | Complete-bucket 1m→4m derivation with provenance |
| Features | `features.py` | Config-bound causal feature evaluation (`SENSEX_EXPIRY_SQUEEZE_CAUSAL_FEATURES_V1`) |
| Labels | `labels.py` | Future-path labels (1/3/5/10/15/30m; 2×/3×/6×/10×/20×), maturity-gated, stored separately from features |

## Provider capability matrix (verified 2026-12-29)

| Field | Classification | Limitation |
|---|---|---|
| SENSEX index live quote | UNAVAILABLE | Configured provider (Delta) is crypto-only |
| SENSEX option chain live | UNAVAILABLE | No entitled BSE/NSE feed configured |
| Bid/ask, depth, 1s microstructure | UNAVAILABLE | Requires the missing entitled feed; never fabricated |
| BSE contract master download | UNAVAILABLE | Documented URL returned a PDF spec (probed), not CSV |
| BSE contract master (operator CSV) | AVAILABLE_ON_DEMAND | Existing parser; origin operator-attested |
| Verified journal replay | AVAILABLE_HISTORICAL | Hash-chained offline journals |
| OI / Greeks / IV | NOT_VERIFIED | No source; fields stay unavailable, never zero-filled |

**Genuine live recording: BLOCKED.** No entitled SENSEX provider exists
in this repository's configuration. Mocked-fixture session tests verify
recorder mechanics only and are not genuine-data evidence.

## Universe discovery
`select_option_universe(contracts, spot, strikes_each_side=10,
premium_band=(0.50, 15.00), premiums=None)` — deterministic ATM-centred
selection (nearest strike, tie → lower), CE+PE, per-contract premium
eligibility (ELIGIBLE / OUT_OF_BAND / UNKNOWN recorded, never silently
dropped). No strike is hardcoded; the ₹8.90 anchor is a band example,
not a target (premium lookup is by instrument, band is configurable).

## Session lifecycle & recovery
States persisted as SESSION_MARKER events in the same hash-chained
journal. Restart recovery: non-terminal sessions re-derive as
RECOVERING and resume with an explicit `recovered_from_interruption`
marker; missing intervals are never fabricated. Staleness transitions
to DEGRADED via `mark_stale`. Finalize writes integrity summary
(event counts by type) before COMPLETED.

## Synchronization contract
As-of join (`synchronize_observations`): option event at T pairs with
the latest index event ≤ T; skew and SYNCED/STALE_INDEX/MISSING_INDEX
status recorded; duplicate/non-monotonic index timestamps rejected;
future index data never used.

## Dashboard & AI Operator
Research Lab expiry panel gains recorder controls (start/stop session,
status line) backed by authenticated endpoints
(`POST /research/expiry-squeeze/recorder/start|stop`,
`GET /research/expiry-squeeze/recorder`, research.run required,
audited, confirm-gated). AI Operator gains one OBSERVE tool
(`inspect_expiry_squeeze_recorder`); no start/stop tool, no shell, no
order capability exists.

## Untouched-data accumulation & instrument admission (companion increment)

- Classifier `core/research/untouched.py`: deterministic precedence
  CONTAMINATED_FOR_OOS > PREVIOUSLY_CONSUMED > OVERLAPPING_EXISTING >
  INSUFFICIENT_HISTORY > NEW_UNTOUCHED, based on timestamp overlap,
  shared source fingerprints, and the contaminated `oos_topup` source.
- Candidate SOLUSDT (genuine Delta recent-14d fetch): **REJECTED** —
  4,223 unique 1m bars (<5,000), 69.36% missing, 99.55% zero-volume.
  Datasets retained as collection evidence; not admitted.
- Second candidate DOGEUSDT (same fixed criteria): **REJECTED** —
  56.03% missing, 99.36% zero-volume. Delta public altcoin history is
  systematically sparse/volume-degenerate; no additional instrument
  admitted from this provider. BSE genuine access also probed this
  pass: documented URL returns PDF (not CSV), derivatives page 403 —
  genuine SENSEX contract discovery remains BLOCKED.
- Third route — canonical live-journal Class A accumulation for
  SOL/DOGE: also **REJECTED** (SOL 2,044 bars, 79.93% missing,
  100% zero-volume; DOGE 3,227 bars, 68.3% missing, 100% zero-volume;
  gaps reflect instance downtime). Timing evidence itself is valid
  CLASS_A_POINT_IN_TIME_VERIFIED; quality is not admissible. All
  four admission attempts are persisted in the coverage inventory.
- Coverage inventory v2 (`research_coverage_v3.json`) carries
  per-dataset untouched classifications, collection sessions, and the
  admission record. Everything previously consumed classifies as such;
  only SOL/DOGE (rejected) are NEW_UNTOUCHED.
- Live accumulation session `ACCUM-LIVE-2026-12-29-A` (bounded,
  ~9 min): +8 closed-candle deliveries per symbol (48 total across
  BTC/ETH/DOGE/PAXG/SOL/XRP) measured by journal line-count delta
  through the canonical pipeline; recorded in inventory
  `collections`. Mechanics verified; session far too short to serve
  as an evaluation window (INSUFFICIENT_HISTORY if proposed).

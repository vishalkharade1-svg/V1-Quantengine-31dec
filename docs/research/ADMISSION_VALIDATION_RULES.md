# Admission Validation Rules V1

Deterministic evaluator: `RuntimeAdmissionStore.preview` (pure) +
`assess_readiness` mechanical gates, in order (first failure wins; all
measurements are always recorded):

1. **Usage governance** — session usage must be COLLECTION_VERIFIED or
   UNTOUCHED_RESEARCH_CANDIDATE; HOLDOUT_DATA always blocked.
2. **Holdout** — `holdout_clear` must be true: `classify_window` (canonical
   consumed registry incl. EP1) must return NEW_UNTOUCHED. Consumed/
   overlapping/contaminated windows never re-admit.
3. **Integrity** — invalid OHLCV (non-finite, high<max(o,c), low>min(o,c),
   high<low) = 0 required; duplicate timestamps = 0; out-of-order
   deliveries = 0; misaligned timestamps = 0.
4. **Sample** — unique valid completed bars ≥ 5,000
   (`RUNTIME_ADMISSION_MIN_CLOSED_BARS`, unchanged).
5. **Continuity** — continuity_ratio ≥ 0.90 and missing_pct ≤ 10.0%
   (`RUNTIME_ADMISSION_MAX_MISSING_PCT`). Missing expected bars measured
   on the timeframe step grid (crypto perpetuals trade continuously;
   no market-calendar closures apply to this venue/symbol set).
6. **Volume sanity** — zero_volume_pct ≤ 95.0% (existing threshold).
7. **Provenance** — complete journal provenance, single known venue,
   verified market type required (missing fields listed explicitly).
8. **Freshness** — latest completed candle age within the saved
   market-data profile limit (`freshness_ok`); stale never admitted.
9. **Cost compatibility** — explicit compatible execution-cost profile
   must exist (canonical research scenarios satisfy this; missing → blocked).

Completed-bar definition (canonical, mirrors `build_class_a_dataset`):
delivery with dispatch_allowed=true, callback TRUE, receipt delay
0–600s, single delivery per bucket, joined to the latest normalized
event with receipt ≤ observed_at (VALID normalization, TRADED_PRICE).
Raw polls and dispatch-only records do **not** count as completed bars.

Admission is never inferred from bar-count progress: ACCUMULATING
windows (<5,000 or usage-unverified) persist BLOCKED decisions with full
measurements until every gate passes on verified evidence.

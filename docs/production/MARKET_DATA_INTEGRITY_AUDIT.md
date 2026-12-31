# Market-Data Integrity Audit — Milestone 2

**Date:** 2026-11-23 (Asia/Calcutta)  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch / HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Scope:** Read-only review of existing normalization, candle finality, continuity, freshness, replay, and OOS input contracts. No provider was selected or contacted.

## Evidence map

| Stage | Implementation | Verified behavior | Remaining evidence gap |
|---|---|---|---|
| Tick-to-candle | `data/candle_builder.py::CandleBuilder.update` | Normalizes timestamps to canonical Unix seconds; rejects invalid/non-finite/non-positive prices and negative/non-finite volume; ignores older buckets; only emits the previous bucket after a later bucket arrives. | It has no venue session calendar. Missing buckets are not synthesized, but the basic builder does not itself produce a persistent gap record. The last bucket remains unfinalized until a later bucket arrives. |
| Raw public frame normalization | `data/delta/market_events.py::normalize_*_frame` | Retains venue/instrument/event type, exchange timestamp, receipt timestamp, source channel, optional provider publish timestamp, and unknown sequence as `None`; validates prices and OHLC geometry. Missing candle volume remains `None`; mark-price candles are distinguished. | Documentation references a public channel contract but Global deployment verification is explicitly external. Event provenance is not a cryptographic proof of source authenticity. |
| Candle finality | `data/delta/candle_finality.py::CandleFinalityTracker.ingest` | A later candle-start for the same venue/instrument/resolution closes the prior candle. Same-start updates replace the forming value; backward starts are rejected. Provider publish time alone does not finalize a candle. | Finality is in-memory and per-process; restart persistence behavior was not established. It infers prior candle closure from observing a later start, not an exchange final flag. |
| Continuity | `data/delta/candle_continuity.py::CandleContinuityTracker.ingest` | Detects forward intervals larger than configured timeframe, records missing bucket count, rejects backward timestamps, and never creates candles. Exact restoration ranges can clear gap status through the explicit repair method. | It is timeframe-based, not session-calendar aware; normal exchange closures can look like gaps. Gap state persistence across restart was not established. Consumers must not interpret `CONTINUOUS` as authenticated data or complete session provenance. |
| Event stream | `data/delta/public_event_stream.py::DeltaPublicEventStream.ingest` | Normalizes, deduplicates through state store, tracks candle continuity/finality, appends accepted events to journal, and returns gap status. Rejected frame normalization does not become a market observation. Historical repair records exact missing candles but does not route backfill into live strategy dispatch. | No true source connection was exercised in this audit. Whether every production route consumes and blocks on `DATA_GAP_UNREPAIRED` is not fully established. |
| REST candle transport | `data/delta/rest_candle_transport.py` | Bounded transport and timestamp/candle validation are present; exact code path must remain paired with verified source identity. | Provider responses and historical corrections were not fetched; reconnect and REST reconciliation were not independently exercised here. |
| Quote freshness | `core/exchanges/market_data_validation.py`; `paper_data_quality_gate.py::evaluate_paper_quote/evaluate_paper_candle` | Timezone-aware UTC evaluation, expected-symbol matching, age and future-timestamp checks, OHLCV validation, and closed-candle gate are available. | A valid envelope does not establish source truth, exchange session correctness, sequence completeness, or that all runtime entrypoints apply the gate. |
| OOS input | `core/research/oos_validation/execution.py::_validate_oos_rows` | Requires non-empty strictly ascending unique positive integer timestamps and finite valid OHLCV geometry; rejects boolean timestamps/count-like values and invalid price/volume bounds. | Does not verify expected timeframe spacing, source/receipt timestamp, venue, instrument metadata, timezone/session, correction lineage, stale age, or gaps. `split_bars` completeness is based on rows supplied, not expected clock intervals. |
| SENSEX recorder/replay | `core/research/expiry_squeeze/recorder.py`, `provider.py`, `replay.py`; readiness doc | Provider-neutral source protocol and read-only journal replay validate snapshot before yielding. No provider connection is present. | No genuine SENSEX session exists in evidence; synthetic fixtures prove software mechanics only. |

## Integrity dimensions

- **Timestamp basis:** current Delta normalization uses integer Unix seconds for canonical event time and retains raw provider publish resolution where available. Receipt time is passed by caller and normalized separately. A complete clock synchronization/error bound is not recorded in the inspected contracts.
- **Timezone and session:** timestamps are epoch-based; the general candle builder is UTC-bucket based. Instrument-specific exchange timezone, holidays, auctions, halts, and session boundaries are not universally enforced by generic bar construction. SENSEX aggregation requires an explicit session anchor and owner/research-spec decision.
- **Duplicates and ordering:** state stores reject duplicate/old market observations by key and timestamp; OOS rows require globally increasing unique times. Generic backtest input itself does not establish a source or dedupe contract, so callers can bypass stronger ingestion checks.
- **Missing bars:** the explicit Delta continuity path records gaps and does not synthesize observations. The plain `CandleBuilder` produces no placeholder for an empty interval. OOS input validation does not detect interval gaps; quality/readiness evidence must do so separately.
- **Out-of-order and stale events:** Delta finality rejects older candle starts; state store uses event timestamps; quote gates evaluate freshness. Coverage across all direct consumers and reconnect routes remains incomplete.
- **Reconnect:** `CandleSessionGate` requires two consecutive starts after reconnect and blocks on gaps/backward timestamps. Delta subscription code has fail-closed gap handling and may require historical repair. Real provider behavior was not tested in this milestone.
- **Historical corrections:** explicit historical-candle repair is constrained to outstanding gap starts, validated, deduplicated, journaled, and not sent retroactively through strategy dispatch. The provider’s correction/cancel semantics and corrections outside known gaps remain unverified.
- **Option-chain identity and time:** no real option-chain source, instrument/expiry discovery, bid/ask history, or SENSEX chain timestamp consistency was verified. Those are UNKNOWN; no historical premium or fill was inferred.
- **Provenance:** prior Phase 18 artifact records a dataset hash and manifest-level Delta endpoint claim and reports 0 gaps/duplicates, but its row-level data does not carry venue tags. This audit did not rebuild, re-hash, or independently authenticate that dataset; historical claims are preserved as recorded evidence only.

## Confirmed controls and limitations

**Confirmed controls:** invalid market frames and impossible candle geometry are rejected; a missing volume is represented as unavailable rather than fabricated zero; incomplete Delta candle frames remain forming; explicit continuity tracking does not interpolate; out-of-order event timestamps are rejected in the inspected path; gap repair records supplied observations only; historical backfills do not create retroactive live signals.

**Confirmed design limitations:** basic `CandleBuilder` does not retain gap telemetry; Phase 18 OOS validation does not enforce interval cadence or source/session metadata; session continuity is not generalized across instrument calendars; provenance fields and hashes do not independently authenticate the provider; full coverage across every caller and runtime entrypoint remains incomplete.

**Unknown:** real-feed clock accuracy, real reconnect completeness, exchange correction behavior, historical option-chain integrity, instrument mapping through contract changes, and whether all research datasets have immutable source lineage.

## Recommended acceptance evidence

1. Fixtures with duplicate, descending, future, stale, malformed, and same-second events; assert accepted/rejected counts and preserved provenance.
2. Missing interval at ordinary intraday cadence, overnight/weekend/holiday gaps, halts, and DST/timezone boundaries; assert explicit gap classification without synthetic candles.
3. Reconnect with overlap, replayed candle, missed starts, and backfill; assert no duplicate event, no retroactive signal, and no readiness until continuity is evidenced.
4. Historical corrections that alter a previously recorded bar; require an append-only correction lineage and re-run identity, not silent replacement.
5. OOS dataset validation that checks expected cadence under an approved session calendar and keeps source/receipt timestamps and instrument identity.
6. A route inventory proving every strategy consumer either enforces quality/freshness/finality or is explicitly research-only and blocked from claims.
7. Genuine provider evidence only after separate authorization; no credentials or connection used here.

All genuine-market claims remain **UNVERIFIED**. Missing observations must not be filled with synthetic prices, zero volume, or assumed continuity.

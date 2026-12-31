# Provider-Neutral Market-Data Completeness Contract Proposal

**Status:** PROPOSAL ONLY — NOT IMPLEMENTED  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO

This proposal separates valid individual observations from complete, reproducible research datasets. It does not select a provider, connect a feed, define a production schema, or authorize ingestion changes.

## Required dataset declaration

Before a dataset can support a reproducibility or OOS claim, its manifest should identify source/provider and retrieval method; exchange/market and stable instrument/contract identity; timeframe and bar timestamp convention (open, close, or event time); source event and local receipt timestamps with timezone/clock basis; session calendar and version; collection/freeze time; schema and transformation versions; source and normalized content hashes; adjustment/correction lineage; and train/validation/test assignment and strategy/config/code version. Secrets and account material are excluded.

## Required observation semantics

1. **Identity:** Every row belongs to a declared exchange/market/instrument/contract/timeframe. Display symbols alone are insufficient where aliases or contract changes exist.
2. **Time:** Preserve provider/source event time and ingestion/receipt time separately. Declare timezone, timestamp unit, and whether candle timestamps mark start or close. Reject unsupported, future, or ambiguous time values.
3. **Finality:** Forming and completed observations are distinct. A forming candle cannot be relabeled as completed because a consumer needs it.
4. **Interval:** Validate uniqueness and ordering independently from expected cadence. Apply a versioned session calendar to determine expected intervals, including auctions, halts, holidays, and overnight closures.
5. **Duplicates:** Reject or quarantine duplicates with reason and original evidence. Do not silently keep “latest” unless a versioned correction policy identifies which source event supersedes another.
6. **Gaps:** Enumerate expected-but-missing intervals. Never synthesize prices, volume, option observations, or fills. Consumers must receive explicit gap state or reject the affected window.
7. **Out of order/reconnect:** Preserve raw event order and receipt time; deterministic replay must either apply a documented bounded reorder rule or quarantine/reject late events. Reconnect overlap must be deduplicated observably and missed intervals reconciled before continuity is claimed.
8. **Corrections:** Corrections are append-only lineage events tied to prior content, source, timestamp, and reason. Historical data changes create a new dataset identity and rerun; they do not silently rewrite a frozen evaluation input.
9. **Quarantine:** Record a stable reason code for malformed values, identity mismatch, stale/future timestamps, duplicates, interval gaps, incomplete candles, unknown calendar, unsupported schema, or unverifiable source.
10. **Provenance:** A digest proves content equality against bytes; it does not authenticate the provider or prove the data existed before evaluation. Preserve signed/trusted acquisition evidence separately where available.

## Quality claim ladder

Consumers and reports must state separately whether data is: syntactically valid; ordered/unique; interval-continuous; session-correct; traceably sourced; independently authenticatable; and frozen before evaluation. A pass at one layer does not imply a pass at later layers.

## Existing implementation boundary

The current OOS row validator checks mapping/timestamp/OHLCV shape and order but does not enforce cadence, session calendars, source authenticity, or complete dataset freeze provenance. Delta event/finality/continuity controls exist in specific ingestion paths; this audit did not establish that every backtest/OOS caller uses those controls. The contract must not be considered implemented or enforced by this proposal.

## Acceptance evidence before adoption

- Provider-neutral fixtures covering repeated/out-of-order/future/stale timestamps, missing intervals, session closures, partial bars, reconnect duplicates, corrections, aliases and contract changes.
- Assert no placeholder observation is produced and every rejected/quarantined row retains provenance and reason.
- Verify immutable source bytes and deterministic normalized output across repeated replay.
- Test exchange calendars across holidays, halts and session boundaries.
- Prove that reports distinguish unknown provenance from verified provenance and that OOS gates refuse unsupported quality claims.

**Owner/architecture review required before implementation.**

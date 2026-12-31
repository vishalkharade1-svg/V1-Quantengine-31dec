# SENSEX Causal Replay Readiness

**Assessment date:** 2026-11-23  
**Status:** NOT READY FOR STRATEGY REPLAY OR PERFORMANCE CLAIMS  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Canonical recorder record:** [Phase 208 recorder specification/implementation note](PHASE208_EXPIRY_SQUEEZE_RECORDER.md)

## Existing evidence

`core/research/expiry_squeeze/recorder.py` provides an append-only, hash-chained observation journal and research candidate/rejection events. This milestone adds `NormalizedEventSource` and `JournalReplaySource` for provider-neutral, read-only replay after complete journal snapshot verification. The implementation imports no broker, risk, order or execution path. The focused recorder/replay suite completed **16 passed** with exit code 0 after the strict manifest was refreshed.

There is no configured provider, genuine captured SENSEX option/index session, data license/credential, complete normalized option-chain feed, 4-minute feature dataset, candidate set, or elapsed future-label set in the inspected package. `core/research/expiry_squeeze/bse_contract_master.py` now parses an operator-supplied CSV against the public BSE contract-master field layout and extracts SENSEX index options with token, expiry, strike/right, lot, tick, status, and product IDs. The importer marks every row `UNVERIFIED_IMPORTED_SOURCE`; it neither downloads a master nor verifies user entitlement or file origin. BSE's own data portal describes registration/KYC and data-plan access, so no public feed or entitlement is inferred. No replay of actual SENSEX market sessions was run. The focused tests use deterministic synthetic fixtures only to validate the storage/replay/import mechanics; they are not market evidence.

The importer uses the [BSE public standardization document for the equity-derivatives contract master](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=e29aaba3-ce0b-437b-b2d6-29992a9f11b3&id=20220812-47), including documented contract token, option identity, lot and tick fields. BSE's [market-data portal](https://marketdata.bseindia.com/) describes registration, KYC, data-plan selection, and payment for access. The parser's field-layout match is not proof that any supplied file came from BSE or that its use is licensed.

## Readiness gates

| Gate | Current state | Required evidence before strategy replay |
|---|---|---|
| Source/provider identity | NOT READY | Approved BSE/NSE-capable source; documented product, fields, timestamp semantics, delay, terms/license and stable source identity. No credential or paid access is authorized by this document. |
| Contract universe | PARTIAL | Strict importer for operator-supplied BSE contract-master CSV records exchange + underlying + expiry + strike + right + provider instrument ID, product ID/code, lot, tick, status, source file hash and duplicate rejection. It does not authenticate the file, source entitlement, or feed delivery, and catalog membership events are not yet connected to the recorder. Before use, supply an entitled official master and verify provenance, aliases, and membership-change events. |
| Raw option observations | NOT READY | Source/exchange and receive timestamps, OHLCV/trade count/VWAP, source ID, sequence where available, completeness, and explicit missing-field status. |
| Microstructure | NOT READY | Bid/ask, sizes, spread, depth, trade-side/aggression only when provider-supported. Missing fields remain unavailable. |
| Index context | NOT READY | SENSEX observations on declared intervals and source with causal indicators and data-quality state. Wyckoff fields require independent verification before use. |
| Time/session aggregation | PARTIAL | `aggregate_completed_4m_option_bars` requires source-provided session IDs, open/close anchors, source identity, provenance labels, and complete one-minute OHLCV; it drops partial four-minute buckets and retains source-event hashes. `JournalReplaySource.prepare_causal_101_bar_window` runs aggregation and versioned 101-bar validation after full journal integrity verification. Provider delivery, authenticated source/session evidence, calendar verification, and workstation service integration remain absent. |
| 101-bar volume rule | PARTIAL | The 101-completed-bar formula is unchanged. Versioned policy `SENSEX_4M_CROSS_SESSION_101_COMPLETED_V1` allows explicit source-tagged cross-session bars, caps the selected window at seven calendar days, and rejects within-session gaps or incomplete/future bars. No authenticated feed supplies authoritative session IDs yet, so no genuine feature window can currently pass. |
| Feature formulas | PARTIAL | `SENSEX_EXPIRY_SQUEEZE_CAUSAL_FEATURES_V1` computes 30-bar high-low range / mean close, current volume / preceding-100-bar mean, and EMA20/44 from a policy-validated 101-bar window. Premium, compression, volume, spread and same-timestamp index-direction gates require a complete caller-supplied configuration with a content hash; no default threshold exists. Bollinger squeeze, breakout/burst and broader liquidity formulas remain absent. No thresholds are frozen or validated on held-out genuine data. |
| Candidate/rejection journal | PARTIAL | `evaluate_expiry_squeeze_features` returns configured ELIGIBLE/REJECTED observations with exact decision-time values, configuration fingerprint and source-event hashes. `ExpirySqueezeRecorder.record_feature_evaluation` persists each result with `action_authorized=false`; the workstation service appends idempotently to a derived journal bound to source/config fingerprints and exposes integrity-checked rows in the Research Lab. Corrupted/unreadable source and derived journal files are listed with explicit reasons instead of omitted. Missing configured spread/index evidence is rejected and preserved. No genuine market observations or full contract-discovery / multi-candidate pipeline is available. |
| Future labels | PARTIAL | `generate_future_path_labels` computes elapsed 1/3/5/10/15/30-minute premium-path return, premium multiple, MAE/MFE, time-to-extreme, and candle completeness from exact-identity option candles; output includes hashes of its source candidate and candles. `persist_elapsed_future_path_labels` appends distinct hash-chained OUTCOME_LABEL events and is idempotent over its supplied replay set. It requires explicit `as_of` and never assigns an R unit or stop/target touch without a defined risk rule. Synthetic fixtures cover gating, persistence, missing candles, and causal future-window behavior. No genuine session is labeled and pipeline-level separation remains unverified. |
| Replay completeness | PARTIAL | Journal integrity and event order are verified before yielding. No normalized bar/feature replay pipeline exists yet. Source authenticity and adversarial whole-file rewriting are not proven by an unsigned hash chain. |
| Cost/fill model | NOT READY | Actual bid/ask and spread, brokerage/statutory charges and slippage evidence or pre-registered conservative scenarios. LTP is not an executable fill. |
| Session sample and splits | NOT READY | Multiple genuine complete sessions, documented exclusions/gaps, chronological development/validation/test separation, and frozen protocol. No small-winner selection or same-session tuning/certification. |

## Causal replay contract

1. Replay consumes only the immutable normalized event snapshot available by the historical decision timestamp.
2. Each derived 1-minute/4-minute bar and feature records its input event sequence range, calculation version, session anchor, and completeness state.
3. A missing, future, duplicate, stale, or out-of-order input is rejected or explicitly quality-labeled. Cross-session history is permitted only by `SENSEX_4M_CROSS_SESSION_101_COMPLETED_V1` with explicit source session IDs and the stated age/gap checks; no future backfill/interpolation is permitted.
4. The candidate record stores the exact decision-time feature snapshot and all rejection reasons. Rejected candidates remain in the dataset.
5. Outcome labels are emitted only after the relevant horizon passes and live in a separate label record. Replay code used for candidate decisions cannot access those labels.
6. Replay output includes journal/session digest, code revision, schema/config version, source identity, data-quality summary, time boundaries, cost/fill assumptions, and counts of excluded/invalid events.
7. No performance result is considered reproducible unless a second run over the same immutable event snapshot and frozen configuration emits byte-equivalent decision records.

## Required acceptance evidence before strategy research

- Contract discovery: missing fields, duplicates, same display symbol across distinct exchange identities, CE/PE and expiry distinctions.
- Timestamp integrity: timezone conversion, future/stale/out-of-order/duplicate events, session and holiday boundaries.
- Bar aggregation: explicit 09:15-anchored and any alternate anchor fixtures; partial first/last bars; 101-bar warm-up under the selected cross-session policy; source/session evidence and integration into a normalized bar pipeline remain required.
- Feature causality: changing any future event cannot change an earlier feature/candidate; no label is visible during decision replay.
- Candidate evidence: every eligible and rejected candidate persists, including negative and incomplete cases.
- Journal recovery: exact replay, corruption/truncation rejection before first event, source-file immutability, restart/replay equality.
- Economics: spread-aware conservative fill assumptions and cost scenarios are versioned and visible; no zero-cost profitability inference.
- Protocol: configuration and hypothesis registered before evaluation; development and truly unseen sessions are disjoint and chronological.

## Explicit non-conclusions

No strategy has been validated, no edge is established, no ₹8.90 fill is established, and no particular strike/expiry or premium band is approved. The 71400 PE remains a historical example only. The current recorder/replay tests validate software mechanics on fixtures, not market data quality, causal feature correctness, fills, or profitability.

## Session-boundary decision gate — policy selected, source blocked

Option 2 is selected in [the session-boundary decision record](../production/EXPIRY_SQUEEZE_SESSION_BOUNDARY_OWNER_DECISION.md): carry completed bars across sessions while preserving the exact 101-bar requirement. `SENSEX_4M_CROSS_SESSION_101_COMPLETED_V1` requires explicit source session IDs, exact 240-second spacing within a session, chronological non-reused session blocks, no incomplete or future bars, and no more than seven calendar days from the oldest selected bar close to the newest. `aggregate_completed_4m_option_bars` and `build_causal_101_bar_window` implement the deterministic aggregation-to-window path on normalized journal events. A transition between source session IDs may include exchange closures; no session ID is inferred from calendar dates.

The policy is implemented and fixture-tested, but genuine replay remains blocked because no authenticated provider supplies the required bars or trustworthy session IDs. No strategy eligibility or performance claim follows from a valid fixture window.

### Milestone 2 audit status

No genuine SENSEX session or option-chain observation was obtained or replayed in this audit. Fixture tests establish importer and history-window mechanics only. Prior-session volume comparability remains an explicit limitation; authenticated source/session evidence and a complete causal feature pipeline are still required before strategy evaluation. See [the Milestone 2 evidence report](../production/QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md#milestone-2-research-integrity-audit).

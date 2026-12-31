# OOS Evidence Contract and Artifact Assessment — Milestone 4

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Decision:** **OOS INDEPENDENCE NOT ESTABLISHED. NO VALID OUT-OF-SAMPLE EDGE ESTABLISHED.**  
Historical artifacts were read and hashed only; no builder or research calculation was run to regenerate them.

## Evidence ladder

| Level | Minimum claim | Phase 17/18/19 status | Evidence and limit |
|---|---|---|---|
| 1. Syntactic validity | Rows can be parsed and required values satisfy the input schema. | **PARTIALLY VERIFIED** | `core/research/oos_validation/execution.py::_validate_oos_rows` validates row types, timestamps and OHLCV geometry at execution. `research/phase11e/common.py::validate_bars` independently reports zero malformed, non-finite, invalid-OHLC and missing-volume fields for the local cached Phase 17/19 row sets. This does not authenticate their origin. |
| 2. Chronological order | Unique, strictly ordered timestamps. | **VERIFIED for inspected caches/artifact statements** | Both cached inputs sort to strictly increasing timestamps; the read-only quality report found 0 duplicates and 0 out-of-order rows. Phase 18 artifact also records strict unique ordering. |
| 3. Expected interval continuity | Every expected interval exists under a declared cadence rule. | **VERIFIED for current local caches under the 60-second check** | `validate_bars` found zero one-minute gaps in 11,461 Phase 17 rows and 11,899 merged Phase 19 rows. This establishes continuity under that code's `delta > 60` gap rule, not correctness of the exchange's source feed. |
| 4. Exchange-session correctness | Timestamps align with a versioned venue calendar/session contract. | **UNKNOWN / NOT REQUIRED AS AN EXCHANGE-SESSION CLAIM FOR THIS PERPETUAL DATA** | The dataset is described as BTCUSDT perpetual. No session calendar validation is present in the OOS row validator. No claim of venue-specific trading-session correctness is made. |
| 5. Traceable provenance | Source, instrument, retrieval and transformations are recorded and linked. | **PARTIALLY VERIFIED** | Artifacts identify Delta `/v2/history/candles`, BTCUSDT, 1m, requested/received rows, range, and data hash; they also explicitly state row-level venue identity is absent. This is artifact-level acquisition metadata, not row-level proof. |
| 6. Authenticity / independent verification | An independent trusted source confirms observations and source identity. | **UNVERIFIED** | No provider was contacted and no independent venue signature/receipt is present. Hash equality proves local bytes match the artifact's canonical row hash, not that Delta originated them. |
| 7. Immutable dataset identity | Exact evaluated rows are bound to a stable digest and preserved bytes. | **PARTIALLY VERIFIED** | We independently recomputed the scripts' canonical row digest for both local caches; both match the recorded dataset hashes. The caches are local, git-ignored files; the raw file SHA is also recorded below. Immutable archival/chain-of-custody outside this workspace is not established. |
| 8. Freeze-before-evaluation | Dataset and protocol were locked before any evaluation and not reused to tune. | **PARTIALLY VERIFIED / INDEPENDENCE UNKNOWN** | Phase 17/19 artifacts state the fresh span was strictly after the recorded discovery boundary and the frozen strategy was not retuned. This audit did not establish a complete experiment ledger or prove that all analysis choices were outcome-blind. |
| 9. Independent parameter selection | Final test outcomes did not influence any candidate, parameter, or reporting choice. | **UNKNOWN** | The artifacts report no new confirmatory family / preregistration claims for their respective runs, but the full experiment history and all earlier selection decisions are not proven by these JSON files alone. |
| 10. Reproducible evaluation | Frozen inputs, code, dependencies, settings and deterministic outputs can be reproduced. | **PARTIALLY VERIFIED** | Artifact statements claim byte-identical regeneration with the same cache; dataset row hashes match current local caches. This milestone did not run artifact builders or historical backtests, and no complete pinned environment/source-archive is bound to each result here. |

Passing a lower evidence level does not imply a higher one.

## Preserved artifact and cache identities

SHA-256 values below were calculated read-only on 2026-11-23. “Artifact file” hashes the checked-in JSON bytes. “Canonical rows” uses the existing builder convention: sorted by `time`, JSON with sorted keys and compact separators. “Cache file” hashes the local ignored source-cache bytes.

| Phase | Checked-in artifact file SHA-256 | Embedded canonical row digest | Local cache file SHA-256 | Rows / result |
|---|---|---|---|---|
| 17 | `2de23e5db8711895bb3050d08b2b88d6b052da2aa685c8a9d0516f70e688bb19` | `247d8f11dcd34d4975eea550f97b1fe79600cb060a9e6ade7b172bca26b89c54` | `986fdae1189f5695c710a3315a44fe3c649bed66687a0a18ea73247c338ef2ef` | 11,461 fresh rows; artifact final decision `OOS_BLOCKED`; zero adequate periods. |
| 18 | `95cef0271ae746f26abe4a2661e270e573bdaeab746ba1483ae64d23cf63fdd2` | `247d8f11dcd34d4975eea550f97b1fe79600cb060a9e6ade7b172bca26b89c54` | Same Phase 17 input cache | Six periods, 0 fills, 0 completed trades; `OOS_BLOCKED`. |
| 19 | `95537d42d1459f51559c7a02fea27e68fe69e59a9ec0a2d0933238c572ad2be3` | `4feccebb3c546de365927b16668195fe871c0cca088b7b1cef8c0bf755aaaab1` | `cdb26be325a50b10196d681d8194a87eb83dc7d20c1ceffd15b9f4bde2b0e2ac` | 11,899 merged rows; 0 completed trades; `OOS_BLOCKED`. |

Read-only cache checks using `research/phase11e/common.py::load_raw_bars` and `validate_bars` found:

- Phase 17: 11,461 rows, timestamps 1788601500–1789289100, zero gaps/duplicates/out-of-order/missing volume/invalid OHLC/non-finite values.
- Phase 19: 11,899 rows, timestamps 1788601500–1789315380, same zero-count quality findings.
- Canonical row digests exactly match the values recorded in the Phase 17/18 and Phase 19 artifacts.

This verifies local cache consistency against artifact digests. It does **not** independently authenticate venue/source, prove a trusted acquisition chain, or show that all research choices were frozen before evaluation.

## Minimum future OOS evidence contract

Before any result may be described as independently evaluated, preserve a versioned, immutable manifest binding:

1. Actual source bytes and content digest, provider/source identity, retrieval method/time, instrument/contract and venue.
2. Exchange/event timestamps, timezone convention, interval, finality, expected-cadence checks, gaps, duplicates, corrections and any exclusions.
3. Calendar/session version where sessions apply; explicitly mark where continuous-market data has no session-calendar claim.
4. Transformation and cleaning lineage, schema/code/dependency versions, and a freeze time before evaluation.
5. Chronological train/validation/final-test assignments; label/feature information intervals and justified purge/embargo; experiment family and parameter-selection ledger.
6. Execution, fill, cost, slippage and holding/censoring assumptions, plus deterministic output evidence tied to those exact inputs.
7. Independent provenance evidence appropriate to the source. A hash alone is not source authentication.

Missing or unsupported provenance must be marked `UNKNOWN`/`UNVERIFIED`, not filled from current defaults or reconstructed from a claim in a report.

## Research status

Phase 17 is a feasibility assessment: it explicitly says the fresh data was not run through the strategy. Its `N=2 fills` refers to the separate baseline reference and is not a fresh OOS result. Phase 18 and Phase 19 did run their documented fresh/extended evaluation paths and report zero fills and zero completed trades. All three artifacts are `OOS_BLOCKED` or insufficient for a valid edge claim. Current test success cannot cure those evidentiary limits. **NO EDGE ESTABLISHED.** No artifacts or strategy pins were changed.

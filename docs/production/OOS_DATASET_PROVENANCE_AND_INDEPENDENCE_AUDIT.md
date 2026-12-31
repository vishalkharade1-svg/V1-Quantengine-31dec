# OOS Dataset Provenance and Independence Audit — Milestone 3

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Research conclusion:** **OOS INDEPENDENCE NOT ESTABLISHED. NO EDGE ESTABLISHED.**

## Claim levels

| Claim | Evidence in current code/artifacts | Status |
|---|---|---|
| Syntactically valid input | `core/research/oos_validation/execution.py::_validate_oos_rows` checks mappings, integer timestamps, finite positive OHLC, nonnegative volume and valid OHLC geometry. | CONFIRMED for inputs passing that function |
| Chronologically ordered | `_validate_timestamps` requires positive integer timestamps in strictly ascending unique order; `split_bars` independently rejects duplicate or descending times. | CONFIRMED for that API boundary |
| Interval-continuous | OOS validation checks no expected timeframe delta. Historical artifact quality fields report zero gaps/missing intervals, but source caches are git-ignored and were not independently re-read here. | UNVERIFIED independently |
| Session-correct | Artifacts describe BTCUSDT perpetual data, but the OOS row validator has no exchange calendar/session check. | UNVERIFIED |
| Traceable provenance | Phase 17/19 result artifacts record Delta history endpoint, symbol, timeframe, ranges, row counts, schema/version labels and content hashes. They also explicitly say row-level venue identity is absent. | PARTIALLY VERIFIED as recorded artifact metadata |
| Authentic / independently verifiable | Hashes identify bytes only if the corresponding immutable input bytes and trusted acquisition evidence are available. Current cached source files are not present in the checked-in paths examined; no provider was contacted. | UNVERIFIED |
| Frozen before evaluation | Artifacts report deterministic regeneration from the same cache and a strict fresh-after boundary; this audit did not independently reproduce those runs or prove pre-registration/untouched experiment history. | UNVERIFIED independently |

Passing syntax and ordering does not prove continuity, session correctness, provenance, authenticity, or freeze-before-evaluation.

## OOS executor and split behavior

`run_frozen_oos` validates the supplied rows, converts them to `Candle`, and calls the canonical `Backtester`; it does not acquire data. `_validate_oos_rows` does not require provider identity, exchange/instrument identifiers on each row, source and receive timestamps, declared cadence, session calendar, correction history, or dataset snapshot signature. `split_bars` divides the supplied ordered list into contiguous index slices without shuffling; its “completeness” is the presence of rows within each slice, not completeness against an exchange clock. `validate_freshness` checks timestamps exceed a supplied discovery boundary, not the data's source authenticity.

The checked-in Phase 17 artifact records 11,461 fresh BTCUSDT 1-minute rows, SHA-256 `247d8f11…`, Delta `/v2/history/candles` acquisition metadata, and explicitly records row-level venue identity absent, zero-cost assumptions, unavailable funding/microstructure, and OOS blocked due inadequate sample. Phase 19 records 11,899 merged rows with hash `4feccebb…`, zero completed fills, row-level venue identity absent, and `OOS_BLOCKED`. These are historical artifact statements, not independently authenticated data findings. No artifact was rebuilt or altered.

## Fold and selection independence

### Canonical `WalkForwardTester`

`core/validation/walk_forward.py::WalkForwardTester.run` slices ordered input by list index: a training window ends where its immediately following test window starts. Candidate selection, when configured, chooses the candidate by the in-sample metric; the selected config then runs on the following test slice. Positive `step < test_size` makes test windows overlap; `run()` sums each fold's trades and P&L, so those aggregate totals can count the same observations more than once. Constructor validation now rejects `step <= 0`, preventing non-advancing iteration; that guard was added in Milestone 2 and is not changed here. The tester does not itself validate source ordering, timestamps, dataset provenance, test-window uniqueness across folds, or experiment-family multiplicity. Reused mutable candidate config objects are passed to the runner; whether a particular runner mutates them must be established per caller.

### ML temporal split

`core/research/ml/split.py` sorts opportunities by `decision_bar`, timestamp, bar, then input order and builds chronological train/validation/OOS blocks without random shuffling. Its expanding `walk_forward` accepts caller-selected purge/embargo counts (defaults zero). It does not derive those counts from each label's observation horizon. Phase 11F manifests record purge=150 and embargo=25, but the audited documentation/artifacts do not establish that these values were derived from the actual maximum overlap of feature/label information. This is not evidence of leakage by itself; it leaves the justification unverified.

`core/research/ml/analyzer.py` obtains snapshots and outcomes separately and fits target models on selected train indices, then reports validation/OOS predictions. The output path uses feature snapshots paired with outcomes already available to the analyzer. Full historical experiment selection, preprocessing fit boundaries for every model/caller, target horizon overlap, and whether any OOS observations informed later strategy choice are not proven by split unit tests alone.

## Independence determination

Chronological index partitioning and freshness controls are **CONFIRMED controls**, not proof of independent OOS inference. Source authenticity, continuous interval/session coverage, immutable pre-evaluation dataset freeze, complete experiment registry, final-test non-reuse, label horizon overlap, and global preprocessing/selection isolation are not established for all reported research. Therefore:

> **OOS INDEPENDENCE NOT ESTABLISHED. NO VALID OUT-OF-SAMPLE EDGE ESTABLISHED.**

## Required future evidence

1. Immutable dataset manifest bound to actual bytes: source/provider, exchange, instrument/contract identity, interval, timestamps/timezone, retrieval time/method, content hash, session calendar version, gaps/duplicates, correction/transform lineage, and freeze time.
2. Expected-cadence/session validation separate from row-level OHLCV validation; gaps must be enumerated, never silently interpolated.
3. Frozen chronological development/validation/final-test protocol with explicit strategy/config/code versions and an experiment registry covering all variants examined.
4. Per-feature and per-label information windows, with purge/embargo derived only from demonstrated temporal overlap or holding/label horizon.
5. Evidence that preprocessing/model fitting uses training observations only and final test outcomes did not drive candidate selection.
6. Non-overlapping evaluation accounting or explicit overlap-adjusted aggregation.

No historical identity pin, artifact, OOS threshold, strategy rule, or research result was changed.

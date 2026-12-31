# Local Candle Dataset Catalog

**Status: metadata-only; PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

## Scope

The authenticated workstation's Research Lab displays summaries for supported
local candle cache files found under the repository's fixed `data/history`
directory. The reader currently recognizes JSON files with schema
`gate-a-raw-v1`. It is read-only and returns no raw OHLCV rows.

For each supported file the catalog reports its filename, byte size, SHA-256
fingerprint, declared symbol and timeframe, row count, valid and invalid
timestamp counts, duplicate timestamp count, estimated missing intervals,
irregular spacing pairs, UTC coverage endpoints, optional declared dataset
identity, filesystem modification time, and the explicit
`UNVERIFIED_LOCAL_CACHE` evidence status. Unsupported schema files are counted
separately; unreadable, oversized, changing, or malformed candidates are not
presented as valid datasets.

## Evidence limits

- A filename, declared symbol/timeframe, row count, or dataset identity is
  local metadata and is not independently authenticated.
- SHA-256 fingerprints the observed file bytes; it is not a provider
  signature, chain of custody, or tamper-resistance guarantee.
- Timestamp gaps and duplicates are diagnostics. A gap estimate is not proof
  of complete interval continuity or exchange-session correctness.
- The catalog does not establish canonical instrument identity, source
  provider identity, complete experiment-history independence,
  freeze-before-evaluation, label/outcome boundary independence, or
  reproducibility in a pinned environment.
- Presence in the catalog does not make a dataset eligible for backtesting or
  confirmatory OOS evaluation. No result, profitability, or edge is implied.

## Implementation and validation boundary

The metadata summary is produced by
`core/monitoring/paper_workstation.py::local_candle_dataset_inventory` and
attached to the read-only `research` workstation section. The Research Lab
renders the metadata and, for an authenticated local PAPER administrator,
offers a separate diagnostic replay using the selected cache SHA-256 and UTC
date range. The replay service independently reopens and rehashes the fixed
cache file, validates ordered candle rows, then invokes the canonical
`backtesting/backtester.py::Backtester` with a fresh in-memory pipeline,
simulator, and account. It does not use exchange connectivity or runtime PAPER
trade state. Job summaries are stored atomically under the current user's
`%LOCALAPPDATA%\QuantEngine\research\backtests`; raw candle rows and detailed
trade records are not stored in the job record.

The endpoint is available only when the explicitly enabled local-development
PAPER workstation mode is running, and only `PAPER_ADMIN` receives the
`research.run` permission. The service uses the built-in InstitutionalPipeline
strategy identity and requires the existing policy manager to provide an
explicit saved target. Missing policy is a refusal; this feature never saves a
target, changes strategy status, or activates a strategy. Replay history is
limited to 100 summaries, one pending/running job, 32 MiB per source file, and
100,000 candle rows. A process restart marks an unfinished job `INTERRUPTED`;
there is no automatic retry or resume.

Every result is tagged
`DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE`. Local row order, valid timestamps and
OHLCV syntax are checked, but provider authenticity, complete continuity,
session correctness, complete experiment-history independence, freeze-before-
evaluation, reproducibility, label/outcome boundary independence and OOS
independence are not established. Results must not be presented as
confirmatory performance or an edge. See
[Local diagnostic backtests](LOCAL_DIAGNOSTIC_BACKTEST.md).

The focused catalog test in
`tests/test_paper_workstation_readonly.py::test_local_candle_catalog_exposes_only_unverified_metadata`
uses a temporary directory and confirms timestamp diagnostics, unsupported
schema counting, and omission of raw data.

**The catalog is informational. OOS independence remains NOT ESTABLISHED.**

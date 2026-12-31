# Data & Reproducibility Audit V1

## Dataset identity

- Service datasets are content-addressed (SHA-256 of file bytes); `_read_dataset`
  re-hashes and re-parses on every use, rejects duplicates/mixed ordering/
  misalignment, and preserves original bytes for descending sources.
- Entry-precision dataset: fetched via canonical `DeltaHistory.candle_rows`
  (unauthenticated public endpoint), sha256
  `4663526903ccac1cadd0b3aab790a96fe3acbfc4040fd33332c7b7b8d5d0563f`,
  19,935 bars, [1787391900, 1788601500).
- **Refetch reproducibility (verified this audit):** re-fetching the identical
  span reproduced the identical SHA-256 (19,935 rows, MATCH) — venue history
  for finalized bars is stable, inputs are reproducible.

## Run identity (RP-02)

Canonical jobs persist: dataset_sha256, config_fingerprint (strategy, policy
snapshot/version, selected RR, variant incl. direction, HTF descriptor,
execution assumptions, walk-forward config, software-environment identity
with replay source hashes, data timing class), output_fingerprint,
decision ledger with journal content identity. Existing
`test_strategy_lab.test_canonical_job_fingerprints_ledger_and_reproduction`
verifies EXACT_MATCH reproduction via `reproduce_job`.

## Data quality findings

- Venue volume degeneracy is the dominant quality ceiling: BTC 1m ~85–88%
  zero-volume (passes ≤95% admission), ETH ~95–99%, SOL/DOGE/XRP/PAXG
  ~99–100% (fail). Measured on fetched/journal data this audit; thresholds
  unchanged.
- Missing bars: experiment span 1.12% missing (225 bars) — gaps block
  qualification integrity (coverage gap flag) but not discovery, per
  existing governance.
- Timing class of fetched public history: CLASS_B_HISTORICAL_FINALIZED
  (finalized historical bars; not point-in-time receipt-verified Class A).
  Results are diagnostic, never relabeled OOS.

## Holdout integrity

- EP1 window registered consumed in `core/research/untouched.py`
  CONSUMED_WINDOWS and appended to `research_coverage_v3.json` windows.
- Classifier verified after registration: EP1 span → PREVIOUSLY_CONSUMED;
  ACCUM post-G5 tail → NEW_UNTOUCHED. No contaminated classification changed.
- `oos_topup` remains CONTAMINATED_FOR_OOS (SEEN_EXTENSION); untouched by
  this audit.

## NON_REPRODUCIBLE items

None for the experiment runs (inputs refetch-identical; fingerprints recorded).
Historical evidence batches (evidence_v2*) recorded fingerprints, dataset
hashes and windows; their original temp driver scripts were not retained,
so exact rerun requires reconstructing configs from the evidence files +
preregistrations — documented limitation, evidence itself untouched.

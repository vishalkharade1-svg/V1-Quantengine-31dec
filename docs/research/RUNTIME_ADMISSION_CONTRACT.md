# Runtime Accumulation Admission Contract V1

Schema: `runtime-window-admission/v1` (existing canonical store,
`core/research/runtime_admission.py`); rules: `runtime-admission-rules/v1`
(mechanical readiness in `core/research/accumulation.assess_readiness`).

## States

Terminal-ish decision states persisted by the store: `ADMITTED_FOR_RESEARCH`,
`REVIEW_REQUIRED` (mechanical pass without verified journal evidence),
`BLOCKED` (any mechanical/governance gate failure), plus derived display
states `REVOKED` and `EXPIRED` (freshness deadline passed). Live-window
preview maps readiness `INSUFFICIENT_HISTORY` → operator label
"ACCUMULATING" (not a persisted distinct state; the persisted status is
BLOCKED with reason codes and full measurements). `VALIDATING` is the
transient evaluation phase (no persisted record); `QUARANTINED` is a usage
classification for invalid-record windows in the accumulation session
contract. No parallel state system was introduced.

## Admission record

Subject (immutable identity): window_id, session_id, provider, exchange,
market_type, symbol, timeframe, dataset_sha256 (content hash), start/end
(exclusive), evidence_source=CANONICAL_RUNTIME_JOURNALS,
evidence_fingerprint (deliveries + rows + freshness profile hash).
Result: schema, validation_rule_version, status, readiness, reasons,
measurements (unique/expected bars, missing %, zero-volume %, invalid,
duplicates, out-of-order, misaligned, freshness_ok/limit/age, provenance
checks, holdout classification, cost compatibility), usage_classification,
evidence_verified, valid_until_timestamp (end + freshness limit).
Persistence: SQLite (`runtime-window-admissions.sqlite3`), append-only
decisions + revocations tables; see ADMISSION_PERSISTENCE_AND_LIFECYCLE.md.

## Reason codes (readiness reasons, verbatim from assess_readiness)

USAGE_GOVERNANCE_BLOCKED · DATA_INTEGRITY_FAILED (invalid/duplicates/
out-of-order/misaligned/zero-volume) · INSUFFICIENT_HISTORY (<5,000 unique
closed bars) · INSUFFICIENT_CONTINUITY (ratio <0.90 or missing >10%) ·
PROVENANCE_INCOMPLETE · FRESHNESS_BLOCKED · COST_PROFILE_BLOCKED ·
ADMISSION_READY (pass). Suggested mandate codes map: INSUFFICIENT_UNIQUE_BARS
→ INSUFFICIENT_HISTORY; STALE_DATA → FRESHNESS_BLOCKED;
PREVIOUSLY_CONSUMED/HOLDOUT_CONTAMINATED → USAGE_GOVERNANCE_BLOCKED via
holdout_clear=false; COST_PROFILE_UNAVAILABLE → COST_PROFILE_BLOCKED;
FEATURE_WARMUP_INSUFFICIENT → covered by the 5,000-bar floor (≫200-bar
warmup); VALIDATION_INCOMPLETE → validator exceptions raise (fail-closed,
no record admitted).

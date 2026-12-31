# Admission Persistence & Lifecycle V1

Store: `RuntimeAdmissionStore` (SQLite WAL, synchronous=FULL) at
`<state_root>/runtime-window-admissions.sqlite3` (production:
`%LOCALAPPDATA%\QuantEngine\research\backtests\runtime-window-admissions.sqlite3`).

## Lifecycle

- **Assessment** — `preview` is pure (no writes). `assess_and_record`
  (Class-A terminal path) always appends a new decision row.
  `record_current` (live-window path, added this task) is idempotent:
  identical subject+result returns the existing decision; changed
  evidence appends a new decision and supersedes as "current" for its
  (session, symbol, timeframe) group. All rows are retained.
- **Revocation** — explicit append-only revocation records; `verify`
  fails closed for revoked ids. Re-recording identical evidence after
  revocation returns the REVOKED decision (never resurrects); changed
  evidence creates a new decision.
- **Revalidation** — `_verify_current_runtime_admission` re-derives
  evidence before any downstream use; fingerprint change or rebuild
  failure revokes the old admission automatically.
- **Expiry** — admitted decisions carry `valid_until` = window end +
  freshness limit; `verify`/`list_decisions` surface EXPIRED after it.
- **Restart** — decisions/revocations persist in SQLite; reopening the
  store restores identical state (ADM-11). Corrupt/unreadable store
  raises fail-closed (no silent empty admission).
- **Concurrency** — dedup check + insert serialized with BEGIN IMMEDIATE
  (ADM-17: 8 threads → exactly 1 decision row). Cross-process writers
  share the same SQLite locking.

## Immutable vs revocable

A specific admitted *snapshot* (subject hash) is immutable evidence;
current eligibility for a window is revocable (revocation, expiry, or a
superseding BLOCKED revalidation). History is never erased or overwritten.

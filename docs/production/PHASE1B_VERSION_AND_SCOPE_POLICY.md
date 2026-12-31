# Phase 1B — Version Ownership and Scope Policy

## Versions

Each immutable definition snapshot is keyed as `<strategy_id>#metadata-<metadata_version>`. `strategy_version` is a required semantic version supplied by the owner/operator. Any metadata, implementation reference, or scope change must supply a new, unused semantic version and increments metadata version. Existing snapshots are retained. A strategy update does not rewrite Trade identity or ownership.

Policy version is a separate counter. A successful changed selected-policy write increments it; policy reset removes the explicit selection, advances the policy version when the effective policy changed, and forces configuration review when the previous PAPER-ready state depended on the target. A captured Trade keeps the strategy, definition and policy version values captured at entry.

The current repository does not contain a central historical Trade ownership database. Existing PAPER Trade snapshots remain the ownership evidence; this phase does not transfer them or reconcile them into a new ledger.

## Scope

Symbols and timeframes are normalized and validated. Scope update requires the caller's expected metadata version and an inspectable trade inventory. If that inventory is unavailable, or any open Trade belongs to the strategy, the update is rejected. Historical Trades remain linked to their original strategy ID/version.

Different strategies may intentionally use overlapping instruments/timeframes, so the implementation does not assume overlap alone is a conflict. No central strategy router currently arbitrates arbitrary overlapping registrations; this remains an integration limitation requiring explicit runtime routing before multi-strategy PAPER operation.

## Concurrency and persistence limits

The API uses optimistic version checks. Manager methods serialize in-process mutations under an `RLock` and persist through atomic file replacement. This does not provide cross-process compare-and-swap, SQLite transactions, or demonstrated OS-crash/power-loss durability. A single manager instance is assumed for writes.

# Phase 1C — Trade ID Uniqueness Design

**Status: DESIGN ONLY — no identifier policy selected or implemented.**

## Evidence inspected

- `core/execution/order_registry.py::OrderRegistry.mark_filled` assigns a trade ID to both the registered order and the Trade.
- `OrderRegistry._mint_trade_id` uses `order_id` (or `setup_id`, falling back to `TRADE`) plus an in-memory counter in `self._seq`. The counter is initialized with the registry and is not persisted by this method.
- `core/paper_trading/paper_lifecycle_store.py` schema version 1 defines `positions.trade_id TEXT PRIMARY KEY`; `decisions.order_id` and `orders.order_id` are unique within that one database.
- `PaperRuntime`/`RealTimeEngine` use a configured per-instrument/timeframe lifecycle-store path. Independent databases therefore have independent uniqueness domains.
- `PaperLifecycleStore.load_state` and `_validate_lifecycle_ledger` check consistency among decision, order, position and Trade snapshot references. A local primary-key collision refuses the insert; it does not provide cross-database uniqueness.

These findings establish the present mechanism, not that trade IDs are globally unique. No ID-generation migration or historical records were changed for this audit.

## Design alternatives

| Approach | Uniqueness / restart / concurrency | Compatibility and auditability | Failure handling and operational cost |
|---|---|---|---|
| Existing sequential registry ID | Unique only per registry counter and base string. Counter resets with a new registry, so same order identity can mint the same suffix after restart. Concurrent independent registries do not coordinate. | Human-readable chain to order; existing persisted IDs remain unchanged. | Local SQLite PK catches a collision in one DB. Collision across databases is invisible. Lowest migration cost; insufficient if uniqueness is required outside a store scope. |
| UUID trade ID | Collision probability is extremely low across processes and restarts; no shared counter. | New IDs differ in format; old IDs can remain as historical values. Audit link to order must continue to be stored separately. | Requires collision rejection and tests for generated/duplicate IDs. No central infrastructure; slightly less human-readable. |
| Database-generated ID | Unique within the database that generates it; restart and concurrent inserts are serialized by database constraints. | Requires a database-backed allocation step before downstream references are finalized. Existing IDs can remain in a legacy column or be migrated only under a separately approved mapping. | A local database does not solve uniqueness across instrument databases. Adds ordering/transaction coupling and needs clear behavior if allocation commits but the fill does not. |
| Composite identity from existing fields | Potentially unique only if every component is itself stable and its scope is explicit (for example store/runtime scope plus order ID plus fill sequence). | Preserves provenance and can retain old IDs, but changing serialization or key interpretation risks historical compatibility. | Components and canonical encoding must be validated; missing or reused order IDs fail closed. Requires collision tests across restarts, registries and stores. |
| Persistent monotonic sequence | Unique within the sequence authority if allocation is atomic and durable; survives restart. Multiple databases still have separate sequences unless one shared authority exists. | Predictable and auditable; requires sequence storage and a strategy for keeping existing string IDs. | Allocation and fill publication can be split by failure. Needs transaction/locking tests and an explicit scope. Greater operational and migration cost than current code. |

## Requirements that must be decided before implementation

1. Define the uniqueness domain: one registry, one instrument/timeframe lifecycle database, one PAPER installation, or all historical and future records across installations.
2. Establish whether IDs are externally referenced by reports, APIs, archives or downstream databases, and inventory format assumptions before changing generation.
3. Define collision behavior at every boundary: reject and halt; never overwrite, silently rename, or recreate a historical Trade under a new ID.
4. Test concurrent registry instances, process restart with reused order/setup IDs, and collisions across separate lifecycle databases.

## Recommendation

**Do not replace the current IDs yet.** The inspected evidence proves only per-registry counter behavior and per-database SQLite uniqueness. It does not establish that a global identifier is an actual consumer requirement, nor map every historical external reference. The smallest evidence-supported next step is a read-only consumer/record-format inventory and explicit owner decision on uniqueness scope. If global uniqueness is required, compare UUID and a durable central allocator against that scope and migration inventory before choosing.

## Proposed validation (not run)

- Two fresh `OrderRegistry` instances receive the same order ID and independently fill: detect a duplicate ID.
- Recreate a registry after process restart and reuse the same order/setup IDs.
- Persist identical trade IDs into one database (must fail without overwrite) and into two separate instrument databases (demonstrate current domain).
- Concurrent allocation under the selected future authority.
- Load legacy IDs unchanged and reject any migration that changes historical links.

No test was run for this design document. No ID was generated, migrated, or rewritten.

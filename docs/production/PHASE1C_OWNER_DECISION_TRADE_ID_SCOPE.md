# Phase 1C — Owner Decision: Trade ID Uniqueness Scope

**Decision package only. No identifier policy or historical ID has been changed.**

## Evidence basis

The current evidence is documented in [the Trade ID design](PHASE1C_TRADE_ID_UNIQUENESS_DESIGN.md) and the [durable identity matrix](PHASE1C_RESTART_IDENTITY_ARCHITECTURE.md): `OrderRegistry._mint_trade_id` builds an ID from an order/setup base plus an in-memory per-registry sequence; the counter is not persisted by that method. `PaperLifecycleStore` makes `positions.trade_id` a primary key inside one SQLite lifecycle database. Realtime lifecycle DB paths can be separated by instrument/timeframe. These facts establish neither cross-database nor global uniqueness.

The existing ID is useful for tracing order → Trade, and persisted references must not be rewritten as a side effect of adopting a new scheme. The complete downstream consumer and external archive inventory remains a prerequisite, not an established result of this package.

## Choose the required uniqueness domain

| Domain | Would guarantee if correctly implemented | Does not guarantee | Restart/concurrency and migration implications |
|---|---|---|---|
| Per registry | No collision among IDs minted by one live `OrderRegistry` instance, assuming its counter and keys are not corrupted | No uniqueness across a second registry, restart, instrument DB, or installation | Current behavior is closest to this scope. Counter resets on new registry. Minimal compatibility impact, but consumers must never treat the ID as globally unique. |
| Per lifecycle database | No duplicate `positions.trade_id` row in that database; SQLite rejects a duplicate primary key | No uniqueness across databases or installations | Database constraint handles concurrent writes to one DB. Existing IDs remain. A failed insert must remain a conflict, never overwrite. |
| Per PAPER installation | No collision among all runtimes under one installation if they share an atomic identifier authority | No uniqueness across cloned installations, imported archives, or independent installations | Requires shared durable allocator or globally collision-resistant IDs. Per-instrument stores currently do not share a sequence. Migration must preserve old IDs and add collision handling. |
| All historical and future records | A single namespace across installations, archives and future records, if every source participates | Cannot guarantee uniqueness for unknown archives or disconnected systems without a registry/namespace protocol | Highest operational burden. Requires archived ID inventory, import rules, namespace allocation, duplicate quarantine and immutable legacy references. Existing historical IDs cannot be rewritten without a separately approved map. |

## Identifier mechanisms (no selection made)

| Mechanism | Fit by domain | Compatibility / audit | Failure and complexity |
|---|---|---|---|
| Existing sequence ID | Per-registry, with a DB constraint giving a separate per-DB duplicate barrier | Human-readable order trace; legacy IDs unchanged | Restart can reuse suffix for a reused base; independent registries collide. Collision should reject and halt the affected lifecycle. Lowest complexity only while scope stays local. |
| UUID | Suitable candidate for installation/global namespaces with probabilistic collision resistance | New format; keep legacy identifiers as-is and preserve order linkage as a separate field | Validate syntax and reject any actual collision. Requires call-site and format inventory; no counter coordination. |
| Persistent monotonic sequence | Suitable within one shared allocator/database authority | Can maintain ordered identifiers, but changing format or sequence source needs a compatibility mapping | Atomic durable reservation required; allocator commit followed by fill failure leaves a gap. Multiple per-instrument DBs still need a shared authority for installation scope. |
| Database-generated ID | Suitable within the database that allocates it | Can be introduced as an internal surrogate while retaining externally visible legacy ID | Requires allocation before dependent records; separate databases remain separate namespaces. Cross-boundary failure and schema migration complexity. |
| Composite identity from existing fields | Can represent a scope such as installation + runtime/store + order + fill ordinal if each component is stable | Preserves provenance but canonical encoding/versioning becomes a public compatibility contract | Missing/reused order IDs or changed scope identifiers can collide. Needs explicit parsing, normalization, collision tests and compatibility rules. |

No scheme is preferred before the actual uniqueness domain and consumers are known. A DB primary key is a local safety constraint, not a substitute for the owner selecting scope.

## Owner decision required

**Which uniqueness domain is required for PAPER Trade IDs: per registry, per lifecycle database, per PAPER installation, or across all historical and future records?**

After that choice, a separate implementation authorization must approve the identifier mechanism, legacy-ID preservation/mapping, duplicate quarantine behavior, and test scope. Until then, keep existing IDs and report global uniqueness as **NOT ESTABLISHED**.

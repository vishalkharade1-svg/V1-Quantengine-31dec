# Phase 1C Closeout and Phase 1D Roadmap

**Authorization status: OWNER DECISIONS REQUIRED — NO IMPLEMENTATION AUTHORIZED.**

This roadmap translates the Phase 1C evidence into a dependency order. It is not approval to begin any stage. It does not authorize Phase 2, shared portfolio risk, live trading, broker changes, strategy activation, or target saving.

## Evidence baseline

Use the [Phase 1C gap register](PHASE1C_REMAINING_GAPS_MASTER_REGISTER.md) and the linked designs as evidence. Current facts include: per-registry in-memory Trade-ID sequencing plus per-database primary-key enforcement; coordinator checks in the supported PAPER path but no requester identity at low-level simulator mutation APIs; mutable Trade origin attributes; separate simulator/store state transitions; and an unresolved historical digest mismatch. The latest read-only current digest was `a257a6...`, not the earlier `4ef0cce...`; neither matches the historical pin.

## Dependency-ordered stages

### Stage 0 — Owner decisions

- Choose Trade-ID uniqueness domain: per registry, lifecycle DB, PAPER installation, or all historical/future records. See [Trade ID scope decision](PHASE1C_OWNER_DECISION_TRADE_ID_SCOPE.md).
- Choose ownership boundary: controlled PAPER facade or explicit requester identity at every simulator mutation boundary; define whether simultaneous PAPER runtimes are supported. See [ownership decision](PHASE1C_OWNER_DECISION_OWNERSHIP_BOUNDARY.md).
- Approve/revise the origin identity versus operational mutability contract, including whether a separately stored opening baseline is required. See [identity mutability decision](PHASE1C_OWNER_DECISION_IDENTITY_MUTABILITY.md).
- Define the operator/authority that resolves ambiguous lifecycle outcomes and the required evidence; define the desired durability claim (process crash versus OS/power loss). See [Phase 1D proposal](PHASE1D_VALIDATION_AUTHORIZATION_PROPOSAL.md).
- Separately decide whether trusted mint-time historical source and research records exist for read-only investigation. See [historical evidence decision](PHASE1C_HISTORICAL_EVIDENCE_DECISION.md).

**Gate:** no implementation prompt until each applicable decision is explicit. Historical investigation may be independently declined while preserving its unresolved status.

### Stage 1 — Trade-ID implementation proposal

1. Inventory code, APIs, reports, database files, archives and external consumers of current IDs.
2. Map existing formats and collision domains across registry instances, restarts, stores and imports.
3. Select only the owner-approved scope and propose an identifier scheme.
4. Define old-ID preservation, import collision quarantine, transaction sequence, idempotency and rollback behavior.

**Gate:** separate implementation approval with exact file/schema scope and legacy compatibility tests. Do not rewrite historical Trade IDs.

### Stage 2 — Ownership enforcement proposal

1. Inventory all callers of restore, candle update, stop/target mutation, exit, close, status/quantity updates, persistence and order route.
2. Trace direct simulator access, Trade reference exposure, adapters, and tests for backtest compatibility.
3. Specify the selected ownership boundary and stale/multiple-runtime fencing behavior.
4. Define missing/mismatched identity refusal and ambiguous-after-mutation behavior.

**Gate:** separate approval of API/caller changes and migration behavior. Do not infer a requester from display symbol/current pipeline.

### Stage 3 — Origin identity proposal

1. Finalize the immutable origin and historical configuration reference field list separately from mutable operational fields.
2. Inventory every writer and serialization/deserialization path.
3. Design controlled operational update APIs and identity validation at restore/update/persistence.
4. Decide whether validation can rely on existing linked evidence or requires a new durable baseline/schema.

**Gate:** if schema changes are needed, obtain explicit schema/migration approval. Do not freeze all of `Trade` or alter existing stop/target semantics.

### Stage 4 — Phase 1D lifecycle validation

After separate test authorization, execute the bounded exception, process-termination, SQLite failure, corruption and recovery matrix in an isolated disposable copy. Record state at each boundary and prove unresolved outcomes remain blocked without automatic retry or duplicate accounting. Keep OS-crash and power-loss tests separate and do not claim those guarantees from process termination.

**Gate:** a test report with exact failure injection evidence and recovery classifications. This stage validates; it does not authorize recovery implementation by itself.

### Stage 5 — Implementation authorization

Only after prior gates, prepare one bounded implementation prompt per approved control. Each prompt must name files/functions, schema/migration requirements, old-record behavior, compatibility, tests, failure semantics, rollback plan, preservation checks and acceptance criteria. Any broader state-machine, shared-ledger, or live execution work requires separate scope and authorization.

## Explicit exclusions and status

- No stage above was implemented by this package.
- No runtime code, schema, migration, test, saved policy, strategy behavior, historical pin, or research artifact was changed.
- Phase 1D runtime work and Phase 2 remain unauthorized.
- **PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**

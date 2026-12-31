# Phase 1C — Origin Identity Mutability Design

**Status: DESIGN ONLY — no Trade model, persistence schema, or mutation behavior changed.**

## Current evidence and classification

`core/backtesting/trade.py::Trade` is a `@dataclass(slots=True)`, not a frozen dataclass. Fields such as `trade_id`, `strategy_id`, `strategy_version`, `policy_version`, `metadata_version`, `policy_capture_id`, `canonical_id`, `direction`, and `entry_time` are ordinary assignable attributes. `Trade.validate_executable` validates execution geometry and direction but does not freeze or cryptographically bind origin fields.

`TradeSimulator.open_trade` copies strategy/version/capture/canonical identity from its setup/order input. `OrderRegistry.mark_filled` assigns `trade_id`, `setup_id`, and `order_id`. Lifecycle serialization uses `dataclasses.asdict`. Restore reconstructs a Trade using `Trade(**raw)` and validates it; the lifecycle store cross-checks a subset of identity and context references. These checks detect some cross-record mismatches at load time, not arbitrary mutation before a subsequent serialization.

| Classification | Fields / behavior | Evidence and limit |
|---|---|---|
| Immutable origin identity by intended semantics | `trade_id`, `strategy_id`, `canonical_id`, `direction`, `entry_time` | Assigned at creation or fill and not intentionally updated by normal stop/target management. The Python object does not enforce immutability. `direction` is also encoded in canonical setup identity and checked at lifecycle scope validation. |
| Immutable historical configuration references by intended semantics | `strategy_version`, `metadata_version`, `policy_version`, `policy_capture_id` | Copied from captured policy/order and cross-checked on SQLite load. They remain assignable attributes; capture ID is an opaque UUID reference, not a content digest. |
| Mutable operational state | `stop_loss`, `take_profit` where an authorized operation permits it, `status`, exit fields, P&L, `bars_held`, trailing state/history, MFE/MAE, stale-update counters, account/runtime snapshots | `TradeSimulator` changes stop/trailing fields and close fields during normal operation. These cannot simply be frozen with all origin fields. The inspected runtime currently has no independent target-setter API. |
| Derived/reconstructed values | `Trade` instance reconstructed from `trade_json`; defaults such as `tick_size` can be filled from simulator configuration when zero; canonical identity can be parsed to validate exchange/instrument/timeframe/direction | Reconstruction is not proof the original strategy implementation artifact remains available. Derived values must not replace missing historical origin references. |
| Unknown / not established | Whether every external caller refrains from mutating identity fields; whether persisted DB changes are detected if all related snapshots are coherently edited; byte-level history of every update | No general field guard, database signature, hash chain over Trade snapshots, or adversarial direct mutation test establishes these guarantees. |

## Candidate controls

| Option | Protects | Does not protect / cost |
|---|---|---|
| Validate identity at management/persistence boundaries | Detects missing, malformed or changed origin references when compared with authoritative linked records; low migration cost | Does not stop mutation between checks; if all linked records are changed consistently, ordinary equality checks may accept it. |
| Controlled update methods | Makes operational changes explicit and can reject attempts to change origin fields; moderate caller migration | Direct attribute mutation remains possible unless references are hidden or object design changes. Does not protect manual database edits. |
| Immutable identity value object | Separates origin fields from mutable operational Trade state and simplifies comparisons | Requires API and serialization compatibility design; nested objects can still be replaced unless guarded. Does not provide cryptographic tamper resistance. |
| Dataclass-level restrictions | Frozen identity container or custom `__setattr__` can prevent accidental in-process assignment | A fully frozen Trade conflicts with legitimate stop, status and close updates; custom protections are easy to bypass via deserialization/reflection and are not a database integrity mechanism. |
| Persistence-layer consistency validation | Compares current snapshot identity with initial/captured linked identity before update; supports fail-closed restore | Current transaction model does not retain an immutable baseline for every origin field. Database administrator/manual coherent edits remain outside ordinary checks. Needs schema/history decisions if a separate baseline is stored. |

## Recommendation and boundary

Start with a field-by-field write inventory and tests around controlled persistence/update boundaries. If protection is approved, an immutable origin value object plus persistence comparison is a narrower candidate than freezing `Trade` wholesale. Keep operational stop/target/status updates mutable through explicit methods. Any new baseline column or migration needs separate schema approval.

Accidental mutation prevention and malicious/manual database tampering are distinct goals. Application-level immutable structures and equality checks can reduce programming errors; they do not prove cryptographic authenticity. Signing, external anchoring or an append-only trusted audit would be a separate security design, not implied by SQLite persistence.

## Proposed tests (not run)

Attempt origin-field assignment through supported update methods and assert rejection; verify stop/trailing/close updates still work; mutate one origin field between restore and persistence and require conflict; alter only one linked SQLite copy and require conflict; separately document that coordinated edits to every local copy are not detectable without an external integrity anchor.

No source, schema or historical data changed.

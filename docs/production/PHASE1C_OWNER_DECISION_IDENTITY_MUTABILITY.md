# Phase 1C — Owner Decision: Origin Identity Mutability

**Decision package only. No Trade model, schema or migration changed.**

## Field contract to preserve

The completed [durable identity matrix](PHASE1C_RESTART_IDENTITY_ARCHITECTURE.md) found that Trade is a mutable dataclass. The current lifecycle store validates linked identity values at load, but the model does not prevent assignment to origin fields. This package does not classify every mutable field as identity.

| Category | Current semantic fields | Required treatment |
|---|---|---|
| Immutable origin identity | `trade_id`, `strategy_id`, canonical instrument/setup identity (`canonical_id`), position `direction`, entry/creation reference (`entry_time`; store `created_at` is a separate persistence timestamp) | Assigned at originating creation/fill and never silently rewritten during restore or management. Missing/ambiguous values fail closed. |
| Immutable historical configuration references | `strategy_version`, `metadata_version`, `policy_version`, `policy_capture_id` | Remain references to the decision that opened the Trade. New definitions or policies apply to new decisions and do not replace a Trade's capture. |
| Mutable operational state | `stop_loss` where trailing/approved management updates it; `take_profit` only through an authorized operation; `status`, exit fields, P&L, quantity where a valid partial/adjustment contract exists, bars/trailing state and account snapshots | Change only through the supported lifecycle operations and persist consistently. This task does not authorize new operational semantics. |
| Derived/reconstructed | Parsed canonical identity components; Trade reconstructed from stored JSON; fields filled by documented defaults during restore | Derived values may validate stored identity but must not substitute for missing historical origin references. |
| Unknown/unverified | Whether every caller avoids direct mutation; whether coherent edits of all local DB copies are detectable | Do not claim immutable or tamper-resistant without controls and adversarial evidence. |

## Protection choices

| Option | Protects | Does not protect / tradeoff |
|---|---|---|
| Boundary validation | Rejects missing, malformed or inconsistent identity at restore/manage/persist boundaries; smallest initial change | Does not prevent in-memory mutation between checks or coordinated changes to every compared record. |
| Controlled update methods | Makes allowed operational changes explicit; can reject attempts to change origin fields through supported methods | Public attributes/references can still bypass methods unless access is constrained; broad caller migration may be needed. |
| Immutable origin identity value object | Separates origin references from operational Trade state and gives one comparison unit | Requires serialization/API compatibility work; replacement of the object still needs guarding; not cryptographic DB protection. |
| Dataclass-level restrictions | Prevents common accidental attribute assignment if carefully scoped to origin fields | Freezing the whole Trade would break legitimate stop/target/status/close updates. Custom setters do not protect a database edited outside the process. |
| Persistence-layer baseline comparison | Detects origin identity changes before snapshot update by comparing against a preserved opening reference | Requires the baseline to be separately retained and trusted; a new column/schema migration may be needed. Does not detect coherent tampering of all local copies. |

## Proposed minimum contract (approval requested)

1. Freeze the *meaning* of origin fields: trade identity, strategy identity, definition/policy versions, capture reference, canonical instrument identity, direction, and original entry timestamp do not change after accepted fill.
2. Keep operational state mutable only through authorized lifecycle APIs; do not freeze `Trade` wholesale or alter stop/target behavior in this package.
3. Validate immutable origin values at restore and before each supported mutation/persistence boundary against the opening capture and linked lifecycle record.
4. Missing or mismatched origin values block management and preserve the historical record; no current configuration fallback or silent repair.
5. State explicitly that application-level validation prevents accidental inconsistency but does not establish cryptographic tamper resistance.

## Owner decision required

**Approve or revise this minimum origin-identity contract, and choose whether a separately stored opening baseline is required (which may require schema/migration approval)?**

Implementation requires a field-writer inventory, compatibility plan, controlled mutation tests, and separate authorization for any schema change. No broad immutability framework is proposed.

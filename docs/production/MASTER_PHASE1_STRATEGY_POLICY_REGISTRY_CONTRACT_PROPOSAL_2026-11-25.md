# Phase 1 — Strategy and Policy Registry Contract Proposal

**Date:** 2026-11-25
**Status:** DESIGN PROPOSAL — NOT IMPLEMENTED
**Scope:** Strategy identity, metadata, selected policy, policy version, and audit provenance only

## 1. Safety and repository boundary

The active checkout was verified at `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`, branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`. Before preparing this proposal, a preservation copy of all staged/modified/untracked worktree paths was made at `C:\Users\Admin\Projects\quantengine-phase1-registry-preservation-20261125-153000`; its inventory reports 196 status entries and the expected HEAD. This report is the only new file for this continuation. No tests were run for this documentation-only proposal.

The application remains PAPER / RESEARCH ONLY — LIVE NO-GO. No strategy was activated, no target was saved, and the existing legacy policy configuration was not modified.

## 2. Current contract and gap

`core/setup/strategy_key.py` defines one built-in stable ID. `PipelineRegistry` and `SymbolPipeline` pass that ID through `PipelineContext`; `TradeSetupBuilder`, `DecisionEngine`, and `RiskEngine` carry it to an `OrderIntent`. PAPER policy captures and `Trade` snapshots preserve the ID. Phase 1 added rejection of malformed or contradictory active IDs and blocks a restored open Trade when current pipeline identity differs.

`TradingPolicyManager` stores the global 0.5:20 default, per-ID policy overrides, registration markers, and timestamped audit rows in schema version 2. Its audit list is truncated to the latest 10,000 records. A policy capture UUID is a linkage reference; it is not a semantic policy version. `PipelineRegistry.strategy` is a display/configuration string and is not an identity source. The API currently updates policy by `strategy_id`, but does not manage a strategy definition record.

The required metadata registry is therefore incomplete. The saved legacy risk policy has no selected target, and this proposal does not infer or save one.

## 3. Proposed record shape

One strategy definition should be keyed only by validated stable `strategy_id`, with a record containing:

| Field | Proposed type/constraint | Authority |
|---|---|---|
| `strategy_id` | `strat_` plus exactly 32 lowercase hexadecimal characters; immutable primary key | Definition identity |
| `name` | Non-empty display label; mutable only through audited metadata update | Operator-provided metadata; never an identity fallback |
| `strategy_version` | Explicit non-empty version string; does not replace stable ID | Strategy author/release process |
| `symbols` | Explicit normalized list; empty list is invalid for an executable definition | Explicit strategy association |
| `timeframes` | Explicit normalized list; empty list is invalid for an executable definition | Explicit strategy association |
| `selected_policy` | Validated `TradingPolicy`; R:R numerator 0.5 and denominator 1–20, plus the existing supported strategy risk/exit fields | Policy authority |
| `status` | Required explicit value, recorded verbatim from a future approved status vocabulary | Metadata only until status transition and execution semantics are approved |
| `created_at_utc` | UTC timestamp set once by registry on first successful creation | Registry |
| `updated_at_utc` | UTC timestamp updated on every accepted mutation | Registry |
| `policy_version` | Monotonic positive integer; starts at 1 and increments only when selected policy changes | Registry |
| `metadata_version` | Monotonic positive integer; starts at 1 and increments when name/version/symbol/timeframe/status metadata changes | Registry |

No status vocabulary is specified here. Until one is approved and implemented, `status` must not independently grant or deny execution. Existing policy validation, runtime mode controls, kill-switches, risk gates, and the blocked legacy-policy behavior remain authoritative.

The current `TradingPolicy` fields are the only established per-strategy risk configuration contract. Numeric portfolio limits remain unresolved and must not be added or inferred as part of this registry.

## 4. Proposed mutation and audit contract

The registry should expose distinct operations rather than implicit registration from `get()`:

1. `register_definition(...)` requires all identity metadata and a valid initial policy or an explicitly permitted default.
2. A newly created strategy with no explicit selected target receives the owner-approved 0.5:20 default only after a valid definition is explicitly registered.
3. An existing strategy with unresolved legacy min/max bounds cannot be registered for active use without an explicit selected target. Legacy bytes remain preserved as migration evidence.
4. `update_metadata(...)` cannot change `strategy_id`; it writes an audit event and increments metadata version.
5. `set_policy(...)` validates the whole effective policy, writes a new policy version and audit event atomically, and leaves existing Trade captures untouched.
6. `get()` and `capture()` never create a definition, infer an ID, infer a selected target, or silently register a typo. Missing definitions fail closed.
7. Removing a selected override, if that operation remains supported, means restoring the approved global default and increments policy version; it must not erase prior audit events.

Each audit record should include sequence, event ID, stable strategy ID, operation type, actor/source, UTC timestamp, validation result, previous and new metadata/policy versions, and previous/new canonical record digests. The audit collection is application-append-only and must not be truncated. A hash chain can make accidental or unauthorized edits detectable, but cannot prove protection against an actor who can rewrite both the registry and the full chain; do not call it immutable against privileged filesystem access without a stronger storage authority.

Registry write and audit append must either persist together or leave the previous effective definition intact. The existing JSON temp-file replacement pattern can provide atomic replacement for one file, but does not by itself establish OS-crash/power-loss durability. No new durability claim follows from this proposal.

## 5. Policy capture and lifecycle propagation

Every policy capture used for an active decision should bind:

- `capture_id` (unique lifecycle link),
- `strategy_id`,
- `strategy_version`,
- `policy_version`,
- symbol and timeframe association used for the decision,
- the complete canonical selected policy values,
- a digest of the canonical definition/policy payload.

The selected `strategy_id` must match `PipelineContext`, candidate, `OrderIntent`, captured policy, registry-owned order, and persisted `Trade`. Policy changes create a new version; they never rewrite prior Trade records or captures. Recovery validates the persisted strategy/policy version and blocks mismatches. A runtime pipeline configured for a new strategy ID cannot assume ownership of a restored Trade.

Existing `Trade` and `PaperLifecycleStore` records currently bind the stable strategy ID and policy capture ID, and store policy values in candle context, but do not carry semantic strategy/policy versions. Introducing those fields requires an additive schema migration and backward-compatibility behavior for historical records; do not silently classify old captures as a newly versioned policy.

## 6. Persistence and legacy migration proposal

The operator-saved legacy file must remain byte-identical until a separate authorized save/migration operation. A future versioned registry payload should preserve the original legacy bytes and their SHA-256, retain unrelated settings, and contain explicit definition records. Legacy `min_rr`/`max_rr` ranges are not selected targets. Existing strategies without explicit target selection remain blocked. New definitions can use default 0.5:20 only when their explicit registration is distinguishable from migration of an existing legacy strategy.

Migration should be previewable, validate duplicate IDs and conflicting associations, and require operator selection for ambiguous existing strategies. No automatic assignment from symbol, timeframe, name, entry mode, or the built-in default ID to a strategy definition is proposed.

## 7. Call-path and interface impact

| Area | Required follow-up |
|---|---|
| `core/setup/strategy_key.py` | Keep stable ID validation; add definition model only after status/version field contract is accepted |
| `core/runtime/pipeline_registry.py` / `core/scanning/symbol_pipeline.py` | Accept/validate an explicitly registered definition; do not derive ID from `strategy` display string |
| `core/pipeline/pipeline_context.py` | Carry definition/policy version snapshot beside stable ID without making mutable global lookup authoritative mid-candle |
| `core/setup/trade_setup_builder.py` | Copy stable ID and definition version to candidate |
| `core/setup/decision_engine.py` / `core/risk/risk_engine.py` | Resolve exact registered definition and policy version; reject missing/mismatched versions |
| `core/risk/trading_policy.py` | Add registry CRUD, schema migration, semantic versions, unbounded append-only audit, and fail-closed reads |
| `core/risk/order_intent.py` / `core/backtesting/trade.py` | Carry strategy version and policy version without changing frozen identity inputs |
| `core/paper_trading/paper_trading_engine.py` / `core/runtime/paper_lifecycle_coordinator.py` / `core/paper_trading/paper_lifecycle_store.py` | Capture, persist, validate, and recover definition/policy versions; add additive migration rules |
| `core/monitoring/api_server.py` and dashboard | Add authenticated definition registration/update and display effective backend version; never accept display name as identity |
| Research/backtesting adapters | Capture exact registry version in result provenance; leave frozen historical paths unchanged |

## 8. Required tests before implementation can be accepted

- Explicit registration requires stable ID, name, version, symbol/timeframe scope, status, and valid policy.
- Duplicate ID conflicts are rejected; name collisions do not alias identity.
- A definition with absent identity or unsupported policy cannot be activated or captured.
- New definition uses default 0.5:20 only under explicit new-definition registration.
- Existing legacy definition requires explicit selected target; byte evidence is preserved.
- Updating one definition/policy does not mutate another strategy or old captures.
- Policy and metadata version increments are deterministic and separately scoped.
- Failed persistence leaves old definition, policy, and audit sequence authoritative.
- Audit sequence is append-only and hash-chain validation detects tampering/truncation.
- Restart restores exact strategy and policy version or blocks; never reassigns a Trade.
- Candidate, OrderIntent, capture, Trade, and SQLite identity/version mismatch fails closed.
- API authorization and failed-save behavior; no false UI success.
- Frozen OOS 1:6 and historical digest inputs remain unchanged.
- Legacy helper `recheck_rr` remains unchanged unless a separate compatibility finding authorizes work.

Tests should run only in a fresh disposable copy because `tests/conftest.py` can restore manifest-covered files.

## 9. Decisions still required before coding

The owner or project authority must settle:

1. The accepted `status` values and which status, if any, permits admission. This proposal intentionally does not use status as an execution grant.
2. Whether a `strategy_version` string is authored by the strategy maintainer or generated by the registry, and what change requires a new strategy version versus only a policy version.
3. Whether symbol/timeframe scope is immutable for one strategy version or can be expanded by audited metadata update.
4. Whether per-strategy risk configuration contains only existing `TradingPolicy` fields or later includes independently approved numeric risk controls.
5. Whether the audit hash chain in the same policy file is sufficient evidence or an external append-only authority is required.
6. How to migrate the built-in stable ID from the current ambiguous legacy global/instrument policy to an explicit named/versioned definition without selecting a target on the owner’s behalf.

These questions affect active admission and historical provenance. Do not infer answers from current display strings, generated IDs, or legacy bounds.

## 10. Next bounded step

Approve or amend the six registry decisions above. Then implement the registry in an isolated schema/API layer, first against temporary policy files and test databases. Keep the current saved runtime policy untouched and keep the existing strategy blocked until its target is explicitly saved. Only after definition/version linkage tests pass should the active setup-to-Trade path be switched to require registry-backed versions. Portfolio work remains out of scope.

**Phase 1 remains PARTIAL.** This document is a proposal and does not constitute implementation, policy approval, strategy activation, or authorization to change saved runtime policy.

## 11. Implementation follow-up — 2026-11-25

The proposal above records the design state before the bounded implementation follow-up. Core registry support is now present in the working tree: explicit definition registration, metadata/policy versions, scope-checked captures, schema-3 persistence, and a hash-chained application audit log. OrderIntent/Trade/PAPER lifecycle records carry and compare the versions. Focused policy, PAPER lifecycle, backtest, and API tests passed in a disposable isolated copy; see [the Phase 1 identity, policy, and restart report](MASTER_PHASE1_IDENTITY_POLICY_AND_RESTART_REPORT_2026-11-25.md) for exact commands and limitations.

The implementation does not resolve the owner decisions listed in Section 9. Status remains descriptive only; the audit chain remains in the same mutable policy file; crash/power-loss durability is not established. No authenticated definition-registration API or metadata UI was implemented, so existing UI/API cannot yet create the definition needed to save the blocked built-in strategy's selected target. The saved runtime policy was not changed, no target was selected, and no strategy was activated. Historical digest divergence remains unresolved. **This proposal's “not implemented” status is historical; the current Phase 1 registry status is PARTIAL, not complete.**

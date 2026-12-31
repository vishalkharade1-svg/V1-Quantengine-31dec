# Phase 1C — PAPER Trade Ownership Rules

## Governing rule

A PAPER Trade belongs to the strategy recorded in its durable historical `Trade.strategy_id`. The current pipeline identity is checked as an authorization condition; it is never a replacement value for the persisted owner. If owner identity or instrument scope cannot be established, preserve the record and block unsafe processing.

## Immutable identity references

The existing `Trade` model and lifecycle store use these references:

- `trade_id`: one logical trade, linked to the order and decision records.
- `strategy_id`: creating strategy and historical owner.
- `strategy_version` and `metadata_version`: strategy definition/version references.
- `policy_version` and `policy_capture_id`: policy version and the immutable capture identifier used for entry.
- `canonical_id`: exchange, instrument ID, timeframe, direction, entry mode and setup identity; this is instrument/setup scope, not a strategy ID.
- `symbol`, `direction`, and `entry_time`: persisted execution context.

The `PaperLifecycleStore` also retains the full captured `TradingPolicy` values and links them to the Trade through lifecycle context. Existing stop, target, quantity, remaining quantity, P&L and status fields are mutable operational state; their mutation does not authorize changing the immutable identity references.

## Permitted PAPER management

The supported runtime route is `PaperRuntime` → `BrokerEngine.run_candle` → lifecycle `before_pipeline` → pipeline/decision/risk → route → simulator management → lifecycle persistence. Before processing a candle for an open Trade, the runtime checks:

1. The persisted canonical instrument identity against the runtime exchange, instrument ID and timeframe.
2. The Trade symbol against the runtime and candle symbol.
3. The persisted Trade strategy ID against the currently configured pipeline strategy ID.
4. The linked policy-capture, strategy and version values during SQLite restore.

If these checks succeed, the existing owning pipeline can continue management and close the Trade through the established stop, target or authorized exit route. Strategy policy and exit behavior are unchanged by Phase 1C.

## Prohibited cross-strategy operations

When Strategy B is configured and the restored Trade belongs to Strategy A, runtime restore retains the Trade as A and marks the lifecycle halted. `run_candle` then raises before pipeline processing or simulator stop/target evaluation. B cannot adopt the Trade, replace its capture, update its stop/target, or close it through the supported PAPER runtime path. Reconfiguration to A permits the existing owner path to continue.

No manual stop/target/close API route was found in the inspected monitoring routes. The low-level `TradeSimulator.update` and `request_exit` methods do not accept a requester identity, so arbitrary in-process callers that bypass `PaperRuntime` are not protected by a universal capability check. This remains an explicit boundary, not a claim that every possible caller is authorized.

## Missing or conflicting ownership evidence

- Missing/malformed `strategy_id`, policy capture, version, or lifecycle linkage is rejected by store validation or lifecycle restore; current configuration is not used to fill gaps.
- Missing/malformed canonical instrument identity or a runtime instrument mismatch raises a lifecycle conflict before accepting the Trade.
- A conflicting preloaded in-memory Trade versus SQLite authority is rejected.
- Duplicate/mismatched trade/order/decision records are rejected by lifecycle ledger validation; repeated valid restore is idempotent.
- If simulator JSON state or an already-open Trade is supplied without a lifecycle store, `PaperRuntime` now refuses construction. It does not delete or rewrite the input state.
- No automatic ownership reassignment, historical record deletion, or inferred policy migration is supported.
- The store has no separate quarantine subsystem. A conflict remains preserved in SQLite and startup fails closed with a diagnostic exception.

## Configuration and historical behavior

Current strategy registration and policy updates apply to new entries through the normal policy path. Existing Trade references and captured policy values remain as persisted. The Phase 1C restart test upgrades Strategy A's current definition and policy, then proves the earlier Trade still carries its original versions and capture. The historical frozen OOS R:R policy, identity pins, and research artifacts are not changed.

## Explicit boundary

These rules cover normal PAPER runtime restart and lifecycle processing. They do not establish atomic crash recovery, OS-crash/power-loss durability, portfolio reservation recovery, or safety for direct low-level simulator calls. Those are not claimed and any broader recovery work belongs to a separately authorized phase.

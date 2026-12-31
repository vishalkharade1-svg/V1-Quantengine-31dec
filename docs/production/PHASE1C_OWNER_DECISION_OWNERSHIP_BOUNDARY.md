# Phase 1C — Owner Decision: PAPER Ownership Boundary

**Decision package only. No method signature or runtime behavior changed.**

## Current evidence

The supported coordinator path validates the restored Trade owner and instrument before management; `before_pipeline` repeats owner/instrument checks, `before_route` verifies registered-order and policy-capture identity/version, and `route_authorized` limits routing to the registered pending order. The Strategy A → restart with B test verifies that B is blocked in this supported lifecycle path. Details and the operation-level coverage limits are in [the ownership design](PHASE1C_OWNERSHIP_ENFORCEMENT_DESIGN.md) and [matrix](PHASE1C_RESTART_IDENTITY_ARCHITECTURE.md).

At lower levels, `TradeSimulator.update(candle)` and `request_exit(timestamp, exit_price, reason)` accept no requester strategy identity. They operate on `current_trade`. Thus, these methods cannot independently prove that their caller owns the Trade. A mutable Trade reference can also be changed by code holding it. A stale runtime/process lease or cross-runtime fencing rule has not been established.

## Options

| Concern | Option 1 — Controlled PAPER management facade | Option 2 — Explicit requester identity at simulator mutation boundaries |
|---|---|---|
| Security boundary | A PAPER-specific coordinator/facade holds the management capability and validates stored owner, instrument and requester before calling simulator mutation. Direct raw simulator access must be unavailable or clearly unsupported in the PAPER composition. | `update`, `request_exit`, and future stop/target/close mutation APIs require requester identity and validate it against the Trade owner on each call. |
| Legacy callers | Requires inventory of all PAPER callers and composition changes; can avoid changing general backtest APIs if facade is mode-specific. | Every caller and test must provide identity or use a separately explicit non-PAPER API. Defaults that infer identity would weaken the boundary. |
| Backtesting compatibility | Can leave backtest simulator semantics unchanged if the PAPER facade is exclusive and verified. | Risks imposing strategy-owner semantics on backtesting and research users of the shared simulator; needs separate interfaces or careful mode-specific authorization. |
| Trade object exposure | Facade is strongest if mutable Trade references do not escape; otherwise callers may mutate fields directly and bypass it. | Checks simulator method calls but does not prevent direct mutation of a returned Trade object unless reference exposure is also addressed. |
| Stale/multiple runtimes | Does not alone fence a stale process. Needs a separately designed durable lease/epoch or exclusive store ownership rule. | Requester ID alone does not prove freshness; two runtimes claiming the same strategy can both pass. Fencing remains needed if concurrent runtimes are supported. |
| Test implications | Test every public PAPER facade entry; prove internal simulator mutation cannot be reached through supported paths without authority; preserve backtest behavior. | Test every mutation API for missing, malformed, matching and mismatched requester IDs; update all callers and ensure no bypass/legacy overload exists. |
| Residual limits | Does not resist manual DB tampering, process-level code with direct object access, or crashes between mutation and persistence. | Does not resist manual DB tampering, unauthorized direct attribute mutation, or stale runtime without fencing. |

Neither option is sufficient if callers can bypass the chosen API boundary or if direct mutable references remain unrestricted. The full caller/API inventory is a prerequisite before selecting either.

## Required fail-closed contract for either option

- Ownership comes from durable Trade identity and linked policy/lifecycle evidence, never from a display symbol or the currently configured pipeline alone.
- Missing, malformed or conflicting requester/owner identity rejects the requested mutation before state changes.
- Preserve conflicting records; do not infer ownership, adopt a Trade, auto-reassign it, or automatically retry an ambiguous transition.
- Stale or concurrent runtime ownership must be explicitly fenced or declared unsupported; an in-memory halt is not cross-process fencing.
- A rejection must leave Trade and lifecycle evidence unchanged, or mark the lifecycle unresolved if mutation/persistence may already have begun.

## Owner decision required

**Should PAPER ownership be enforced through a controlled PAPER-only management facade (Option 1), or by requiring explicit requester identity at every simulator mutation boundary (Option 2)?**

Approval must also state whether multiple simultaneous PAPER runtimes are supported. No implementation should proceed until callers, reference exposure, and stale-runtime semantics are inventoried. No live or broker path is included.

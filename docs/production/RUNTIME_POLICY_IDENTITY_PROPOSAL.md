# Runtime Policy Identity Proposal

**Date:** 2026-11-22  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**Baseline HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Why this proposal exists

The Phase 22 strategy identity intentionally fingerprints the frozen alpha source and three runtime-infrastructure files. It does not fingerprint `core/risk/trading_policy.py`, the current authoritative runtime RR policy. The November 20 risk-floor milestone changed that authority from a 1:1 minimum to a hard 6:1 minimum. The separate Phase 206 observation and historical research identities are already blocked/unregistered, so this proposal does not amend or replace them.

The missing authority from those hashes does not explain the current `f79…` to `2fab…` worktree digest difference; that delta is fully attributed in `STRATEGY_IDENTITY_ROOT_CAUSE_AUDIT.md`. It does leave a scope gap if a release reviewer needs an identity for effective execution-policy behavior. Keep frozen alpha identity and runtime product-policy identity separate.

## Proposed identity layers

### 1. Runtime policy implementation fingerprint

Create a separately named, versioned source fingerprint for the policy implementation and its validation/decision boundary. The proposed initial ordered source set for review is:

```text
core/risk/trading_policy.py
core/backtesting/accounting.py
core/setup/decision_engine.py
core/risk/risk_engine.py
```

`trading_policy.py` owns defaults, the minimum floor, maximum bounds, per-instrument lookup, override validation, policy snapshot, and persistence. A read-only consumer search on this branch finds additional direct consumers and enforcement seams:

| File | Policy use observed |
| --- | --- |
| `core/backtesting/accounting.py` | `risk_reward_allowed()` resolves policy by symbol and enforces fixed-target min/max R:R. |
| `core/risk/costs.py` | Post-cost R:R validation calls the fixed-target gate and reads policy bounds to explain refusal. |
| `core/risk/risk_engine.py` | Evaluates per-symbol RR, trailing enablement, and trailing parameters before setup admission. |
| `core/setup/decision_engine.py` | Applies runtime RR and trailing policy to candidate decisions. |
| `core/paper_trading/paper_trading_engine.py` | Rechecks planned RR at paper fill and promotes/copies trailing parameters. |
| `core/live/broker_engine.py` | Applies per-symbol auto-exit behavior and checks route RR/trailing policy. Presence here does not authorize live use. |
| `core/monitoring/api_server.py` | Exposes policy snapshots and calls global/instrument setters and reset operations. The HTTP handler requires a valid bearer token, and setters also enforce paper-capable engine state. |
| `core/backtesting/trade_simulator.py` | Copies trailing policy fields into trades and applies them during simulation. |
| `core/backtesting/trailing_stop.py` | Implements trailing stop calculations and method validation used by simulation. |
| `core/backtesting/trade.py` | Validates the persisted/in-flight trailing fields consumed by the simulator. |
| `core/risk/order_intent.py` | Carries trailing policy fields from risk admission toward paper and routing seams. |
| `config/risk_settings.py` | Supplies exit-mode constants and frozen-era settings to consumers; its `TRADING_MIN_RISK_REWARD` assignments are not the policy authority used by the direct runtime gate. |


The policy fields are not all enforced at the same layer. RR bounds flow through `risk_reward_allowed()`; trailing parameters are copied into order/trade data and then consumed by simulation or routing; opposite-signal exit is read in the broker engine. The API handlers are the explicit mutation surface found by this search. Any implementation set must also account for the settings and serialization rules that decide how these fields are initialized and carried. A source-list search alone cannot prove behavior closure.
This makes the four-file candidate list above incomplete as an implementation fingerprint. At minimum the named direct consumer and mutation/API seams must be reviewed, and each must be traced through its imported helpers and settings before a source set is approved. The policy state file is runtime input rather than source; include its validated semantic state through the effective-state fingerprint, never by hashing raw operator JSON bytes. This proposal does not assert a complete transitive policy authority closure.

Use the existing explicit file-order plus per-file SHA-256 construction and CRLF-to-LF normalization, or version a new canonical algorithm separately. Do not add these files to the Phase 22 core or legacy-nine lists, and do not recompute any historic digest.

### 2. Effective runtime policy snapshot fingerprint

Separately fingerprint the validated effective policy state returned by `TradingPolicyManager.snapshot()` (global policy, per-instrument policies, and accepted bounds). This covers state that source hashing cannot capture, including operator overrides loaded from `data/runtime/risk_policy_overrides.json`.

Source inspection also shows that the current manager snapshot is not itself a canonical payload. It preserves operator display keys for instrument overrides and includes `production_ready: false`; key spelling must be normalized for semantic identity, while readiness should be returned as separate governance metadata rather than treated as policy semantics. `TradingPolicy.validate()` calls `float()` for numeric checks but does not require numeric field types first: numeric strings can be accepted, and booleans can pass for positive trailing activation/distance or non-negative trailing step fields. The booleans on the two explicit boolean fields are type-checked. Therefore “passed `validate()`” alone does not prove the strict input contract proposed below. Before any fingerprint registration, either establish canonical typed values through a reviewed validation boundary or define a compatibility-preserving canonicalizer that explicitly rejects unsupported representations; do not silently hash incidental Python coercions.


The existing tests establish additional compatibility constraints: `tests/test_trading_policy.py` covers bounds, global/instrument overrides, formatting aliases, duplicate normalized keys, reset, and legacy below-floor in-memory migration without rewriting the file. `tests/test_phase158_snapshot_neutrality.py` pins policy-file and manifest byte stability. `tests/test_api_server_9pf.py` exercises authenticated risk-policy routes. These tests do not establish rejection behavior for numeric strings or booleans in all numeric policy fields. A new fingerprint canonicalizer must not silently alter the manager's legacy load/save behavior; any stricter manager validation requires a separate behavior change and focused review.
A candidate state payload shape for review is:

```json
{
  "schema": "quantengine.runtime-policy-state.v1",
  "bounds": {
    "min_rr": [6.0, 20.0],
    "max_rr": [1.0, 20.0],
    "trailing_methods": ["R_DISTANCE"],
    "trailing_step_r": [0.0, null]
  },
  "global": {
    "min_rr": 6.0,
    "max_rr": 20.0,
    "trailing_enabled": true,
    "trailing_activation_r": 1.0,
    "trailing_distance_r": 0.5,
    "trailing_method": "R_DISTANCE",
    "trailing_step_r": 0.0,
    "auto_exit_on_opposite_signal": true
  },
  "instruments": {}
}
```

This is illustrative, not a registered schema. The canonicalizer should emit a total effective state: defaulted fields are materialized, trailing method normalization follows the validator, instrument keys use lookup normalization, and bounds are explicit. The `production_ready` flag and display-key spelling are excluded from the hash and reported separately as metadata. If an input representation cannot be converted under the reviewed accepted-type contract, return no state digest and report the reason; do not hash a partial snapshot.Before hashing, define and test a versioned canonical data contract:

- Normalize instrument keys by the same canonical key function used for lookup, sort them, and reject collisions after normalization.
- Include every validated `TradingPolicy` field and the active hard bounds.
- Serialize finite numeric values consistently; reject NaN, infinities, booleans masquerading as numbers, and unsupported types.
- Use explicit schema/version, sorted keys, stable separators, UTF-8, and LF termination. Do not include timestamps, random IDs, filesystem paths, credential material, or user display labels that do not change policy semantics.
- Produce no digest unless the state has passed `TradingPolicy.validate()` and no alias collision exists.

The source implementation hash and effective state hash answer different questions. Neither should be called a registered strategy identity by itself.

## Registration and release behavior

The initial implementation and effective-state fingerprints must be labeled `OBSERVED_UNREGISTERED` until a separately reviewed release baseline is approved. A mismatch should block claims that a run used the registered policy. An unchanged digest must not certify live readiness, profitability, provider credentials, or research validity.

The `get_versioned_identities()` strategy API should continue to report the existing Phase 14, Phase 22, and Phase 206 facts without relabeling them. If a future API exposes a policy fingerprint, it should return an explicit registration state and baseline reference instead of relying on a fixed architecture `version` string to imply registration.

## Required verification before implementation

- Enumerate every consumer of `trading_policy()`, `risk_reward_allowed()`, global settings, exact-instrument overrides, and trailing-stop bounds.
- Confirm that the proposed source closure covers order-time and paper/backtest gates; identify separately governed live adapters without activating them.
- Demonstrate deterministic source and state digests across repeated calls, process restarts, Windows/Linux line endings, and mapping insertion orders.
- Demonstrate identical effective hashes for semantically equivalent instrument aliases and different hashes for a changed global policy, per-instrument policy, bound, or validation rule.
- Test rejected values, NaN/infinity, aliases that collide after normalization, empty/missing policy files, legacy below-floor persisted data, and policy-override restoration.
- Verify identity reads do not mutate or persist policy state; do not trigger setters, migration writes, network calls, or order submission.
- Run the focused policy, order-gate, identity, and release-gate suites; run the full suite only when environment and known Windows baseline blockers make the result interpretable.
- Keep existing historical pins byte-for-byte unchanged and preserve the current Phase 206 `approved_for_research: false` observation until full governance and research recertification is complete.

## Decision and limits

Recommendation: review and implement these as **separate runtime-policy fingerprints**, with explicit unregistered status, after confirming the source closure. Do not fold product execution policy into the frozen alpha identity merely to make the current worktree digest match an older observation. Do not register a fingerprint based only on source equivalence or a green focused suite.

This proposal is documentation only. It changes no source code, risk setting, execution control, credential, historical pin, registration record, or research artifact. It does not authorize policy changes or live trading. PAPER / RESEARCH ONLY; LIVE NO-GO.

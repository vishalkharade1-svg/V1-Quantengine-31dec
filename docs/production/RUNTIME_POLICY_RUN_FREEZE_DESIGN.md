# Runtime Policy Run-Freeze Design

**Date:** 2026-11-22  
**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch:** `codex/production-hardening-next`  
**HEAD:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Status:** Proposal for review; **IDENTITY SCHEMA NOT APPROVED**  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO

## Purpose and limits

The companion [lifecycle audit](RUNTIME_POLICY_LIFECYCLE_AND_HISTORICAL_SEMANTICS_AUDIT.md) established that `TradingPolicyManager` has no run-wide freeze/version boundary. This document specifies design options and acceptance evidence for closing that lifecycle gap before a runtime-policy digest or full research-context digest is computed.

This is documentation only. It does not authorize schema implementation, policy validation changes, an execution behavior change, historical migration, or live execution. Current settings and policy behavior remain unchanged.

## Verified current behavior

- `TradingPolicy` is a frozen dataclass of scalar fields, but manager setters replace `_global` or an instrument override with a new object.
- `TradingPolicyManager.get()` returns the current object reference under a short lock. A retained reference stays old after replacement; a later lookup may return the new object.
- `snapshot()` copies the current global/override values under the manager lock, but runtime consumers do not receive or use that snapshot.
- The lock protects individual `get()`, `snapshot()`, replacement, and reset operations. It does not cover a whole order lifecycle or research run.
- `RiskEngine.analyze()` stores a policy and separately calls `risk_reward_allowed()`, which performs another policy lookup. Paper-fill code similarly reads a policy then calls the separately resolving RR gate. Concurrent changes can split those checks across states.
- `policy_override()` temporarily swaps manager-global state and releases the lock while its body executes. It is not isolated by thread or run.
- `set_global()` and `set_instrument()` assign in-memory state before persistence. If persistence fails, source inspection shows no rollback. The HTTP route also reads current state, merges a partial update, then calls a setter as a separate operation; concurrent partial updates can be based on stale state.
- Risk-engine order creation copies some trailing settings into the order, which gives that copied order fields, but RR, fill, route, and auto-exit consumers can perform later policy reads. This partial copy does not establish a consistent order/run policy.

## Freeze-scope decision

“Run” has two different lifetimes in this application. The design must choose the applicable scope explicitly:

| Workload | Recommended consistency boundary | Reason |
| --- | --- | --- |
| Bounded backtest/OOS/research execution | One immutable effective policy/config snapshot from run start through completion. | A reproducibility claim needs one stable context for all simulated decisions. Frozen OOS is a distinct semantics path and should mark product TradingPolicy not applicable. |
| Long-lived PAPER runtime | Immutable policy context per accepted order/intent, with a monotonically versioned active configuration for new orders. Bind the same context to downstream checks for that order through fill/close. | Freezing the entire process forever would prevent legitimate operator policy changes; re-reading mutable global policy at each gate risks inconsistent treatment of one order. |

The per-order choice does not authorize LIVE. If governance instead requires a process-wide PAPER snapshot, that operational restriction must be explicitly approved and represented as an operator-visible lifecycle rule.

## Required design contract

### Snapshot creation and ownership

1. Read and validate the complete effective policy source once under the manager lock. Include global defaults after materialization, normalized instrument overrides, all policy fields, active bounds, and the configuration/code version needed to interpret them.
2. Preserve enough raw-source validation evidence to detect malformed data before normalization discards it. Empty canonical keys, unknown fields, unknown schema versions, and alias collisions must result in “identity unavailable”; never hash a partial post-load snapshot.
3. Construct a deep immutable value object. It must not retain references to manager-owned mutable dictionaries or caller-owned nested objects. Current policy values are scalar, but the design must not rely on shallow immutability if the schema later adds nested fields.
4. Assign the snapshot a process-local monotonic generation/version for concurrency control. The generation is operational metadata, not a digest and not a historical strategy identity.
5. Resolve every instrument through that frozen context using one documented normalization function. A single order must not mix global and per-instrument values from different generations.

### Mutation and publication

1. A configuration mutation creates a candidate complete state, applies the requested update atomically against the latest state, validates the entire candidate, persists it successfully, and only then publishes it as the next active generation. If persistence fails, active state and durable state must remain consistent; no silent in-memory-only policy change.
2. Concurrent partial updates must serialize as transformations over the latest generation or fail with a detectable stale-version conflict. They must not overwrite another update using a stale `get()`/merge/set sequence.
3. Existing runs/orders retain their frozen context. New contexts use the new generation. Record the generation transition without secrets or credential material.
4. A temporary test/research override must be explicit context passed to the run (or another isolation mechanism proven not to mutate manager-global state). A process-global override whose lock is released during execution is not an acceptable isolation boundary for concurrent work.
5. Decide and document how reset, process restart, failed persistence, and legacy below-floor migration affect generation and context identity. Preserve the existing no-rewrite legacy migration unless a separate approved behavior change says otherwise.

### Consumer propagation

A frozen context must flow through every policy decision for its declared scope. At minimum, review and cover:

- `core/risk/risk_engine.py:RiskEngine.analyze`
- `core/setup/decision_engine.py:DecisionEngine.analyze`
- `core/backtesting/accounting.py:risk_reward_allowed`
- `core/risk/costs.py` post-cost gate
- `core/paper_trading/paper_trading_engine.py` paper fill
- `core/live/broker_engine.py` route and opposite-signal paths (audit only; no LIVE enablement)
- downstream order/trade trailing parameter use in `core/risk/order_intent.py`, `core/backtesting/trade_simulator.py`, `core/backtesting/trade.py`, and `core/backtesting/trailing_stop.py`

No relevant consumer should silently fall back to the process-global manager if a context is required. If an old API remains callable without context, its semantics and allowed scope must be explicit and must not be used to claim a context-bound research result.

### Provenance binding

A bounded research-run record should bind the immutable snapshot/version to the run’s start/end and include the observed configuration identity status. A long-lived paper process should bind each order/intent and each policy-sensitive decision to its policy generation. If a transition or consumer cannot be tied to one generation, report the affected run/order identity as unavailable/incomplete.

Keep identifiers separate:

- Existing strategy digest: unchanged historical source-set contract.
- Policy state digest: future, independently versioned effective state; not approved here.
- Execution-gate attestation: separate mode/safety decision; never include secret bytes.
- Research-context digest: parent context referencing applicable child identities and data/economics/execution/software provenance.
- Run event ID and policy generation: operational record identifiers, not deterministic identity digests.

Frozen OOS runs must use the frozen research semantics and record TradingPolicy applicability as not applicable, with the frozen threshold/executor/revision context. Do not include current product policy merely because it is available in the process.

## Concurrency and failure acceptance matrix

No tests were added or run for this design. These are acceptance requirements for a later approved implementation.

| Scenario | Required observable result |
| --- | --- |
| Setter races with snapshot creation | Snapshot contains one complete old or new generation, never a mixture. |
| Mutation occurs between RR admission and order creation | Both checks use the same context, or the operation detects a generation conflict and stops before accepting the order. |
| Mutation occurs between order creation and paper fill/route | The accepted order continues with its bound context, or is rejected with explicit stale-context handling; it cannot silently adopt new policy mid-lifecycle. |
| Two simultaneous partial updates touch separate fields | Both updates are preserved in serialized generations or one receives an explicit conflict; no lost update. |
| Persistence/replace fails during policy update | Active generation does not silently advance beyond durable state; error and prior state remain observable. |
| Temporary override executes alongside another run/thread | Override is isolated to its explicit context; unrelated work continues with its own context. |
| Caller mutates original input or returned snapshot | Frozen internal context is unchanged. |
| Exact alias spellings resolve one override | Same normalized instrument/context for supported aliases; collision/unsupported symbols fail closed. |
| Policy file contains ignored empty key, unknown top-level field, or unsupported version | No policy digest/context identity; error identifies invalid source without echoing secrets. |
| Legacy below-floor file is loaded | Existing in-memory floor behavior and no-rewrite guarantee remain unchanged; resulting effective generation is explicitly recorded. |
| Frozen OOS runs while product policy changes | Frozen OOS gates remain under frozen semantics; unrelated PAPER order contexts cannot alter its behavior. |
| A policy-sensitive consumer lacks required context | Fail closed or mark the run/order context incomplete; never fall back silently. |

Acceptance requires deterministic reconstruction across process restarts from the exact versioned durable state, cross-platform canonicalization, alias/collision tests, and an audit trace showing every policy-sensitive decision attached to one context/generation. Existing historical pins and artifacts must remain byte-for-byte unchanged.

## Questions requiring design approval

1. Is the consistency unit a whole bounded run for research and an accepted order lifecycle for PAPER, or is a stricter process-wide freeze required?
2. Should a policy update during an open order affect its exit/auto-exit behavior? The per-order proposal freezes all policy fields, but the product owner must explicitly accept that operational semantics.
3. Are partial setter inputs intended to replace omitted values with defaults, as direct manager calls currently do, or should all mutations be merge-based? Do not change behavior implicitly.
4. What is the supported symbol character and Unicode contract, given current normalization is ASCII-separator removal plus Unicode-aware uppercase?
5. What is the transaction/rollback contract when durable persistence fails after a candidate update?
6. How should current execution settings be frozen alongside TradingPolicy without mixing execution-gate state into the policy digest?
7. What run-record retention and privacy rules apply to policy generation events and safe gate attestations?

## Recommendation and approval status

Proceed first with design approval on run scope, persistence atomicity, and order-lifecycle semantics. Then specify strict source parsing and typed canonical state. Only after those decisions should a separate implementation proposal define the exact policy schema and consumer API. Add concurrency/failure tests before connecting any identity to gates or persisted research results.

**IDENTITY SCHEMA NOT APPROVED.** No implementation or behavior change is authorized by this document. PAPER / RESEARCH ONLY; LIVE NO-GO.

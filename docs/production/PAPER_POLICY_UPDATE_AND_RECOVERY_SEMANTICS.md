# PAPER Policy Update, Order-Lifecycle, and Recovery Semantics

**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch / expected baseline:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Decision status:** D1–D10 are approved with qualifications recorded in `PAPER_POLICY_LIFECYCLE_OWNER_DECISIONS.md`; implementation of those selected PAPER lifecycle semantics is authorized. Runtime-policy identity schema/digest remains **NOT APPROVED**.

**Implementation update (2026-11-22):** see `PAPER_POLICY_LIFECYCLE_IMPLEMENTATION.md` for the bounded implementation and verification record. This update supersedes earlier provisional / not-authorized status text below. It does not approve an identity schema, live behavior, or release.

## Executive findings

The canonical PAPER simulator has no durable policy-version boundary today. `TradingPolicyManager` returns a frozen scalar `TradingPolicy` object on each call, but its active global/instrument references can be replaced. Different stages independently read policy, and the order, trade, persisted state, and journal do not record which policy generation governed them.

In the normal PAPER candle path, `RiskEngine` produces and registers an `OrderIntent` as `PENDING`, then `PaperTradingEngine.run_candle()` calls `_execute_signal()` during that same candle. A successful all-or-nothing simulator fill immediately marks that registered order `FILLED`. The PAPER simulator does not implement exchange-style partial fills. If a PAPER fill gate returns early, the code inspected does not show a later retry loop for that registered pending intent; the cycle context is reset on the next candle. The pending registry record is process-local and not included in `PaperTradingEngine`'s state file. This means “pending order survives policy update/restart” is not an established supported PAPER lifecycle; current behavior is incomplete/ambiguous and requires an explicit product decision before implementation.

Once a `Trade` opens, the simulator copies exit mode, trailing settings, initial stop, stop/target, and other trade terms into that object. `TradeSimulator.update()` manages stop/target/trailing state from the `Trade` fields; it does not look up `TradingPolicy`. Thus a policy update does not currently rewrite an open trade’s copied exit parameters. The trade has no reference to the policy that supplied them, so the effective semantics are partly sticky but not auditable. Other settings such as account sizing, fill costs, risk limits outside `TradingPolicy`, and execution gates have separate sources and are not frozen by this observation.

**Owner-selected direction (provisional):** a successfully published policy version applies to future decisions; accepted intents retain captured context through the fill attempt; open positions retain captured management terms until close, with future amendments explicit, per-position, validated, and auditable. No general emergency overlay is selected initially, and opposite-signal auto-exit remains inactive/not applicable in canonical PAPER. Missing or conflicting context must never be replaced with current defaults. These semantic selections do not constitute formal approval or implementation authorization. The remaining issues below concern architecture and acceptance evidence.

## Evidence reviewed and current call path

### 1. Policy loading, replacement, and lookup

`core/risk/trading_policy.py` defines frozen `TradingPolicy` scalar fields. `TradingPolicyManager._load()` reads the repo-anchored JSON policy file or leaves compiled defaults in place when absent. `get()` returns the current global/instrument object while holding a short lock. `set_global()`, `set_instrument()`, `reset_instrument()`, and `policy_override()` replace references; the lock is not held for a full run or order lifecycle. A previously returned `TradingPolicy` object remains unchanged, but later manager lookups may see a replacement. Setter state is assigned before `_persist()` and the inspected code has no rollback if persistence fails.

No durable generation/version value is attached to those objects or changes. `snapshot()` returns a copy for inspection, but the PAPER consumers examined use `trading_policy()` / `risk_reward_allowed()` rather than a shared frozen context.

### 2. Candidate and decision creation

The feed path enters `PaperTradingEngine.run_candle(candle)`, which resets the pipeline cycle, publishes candle/account values into `PipelineContext`, then calls `pipeline.on_candle(...)` before fill processing.

`DecisionEngine.analyze()` in `core/setup/decision_engine.py` reads `trading_policy(symbol)` for trailing settings and separately calls `risk_reward_allowed(...)` on some paths. `RiskEngine.analyze()` in `core/risk/risk_engine.py` similarly reads the policy to validate geometry/R:R and materialize trailing terms into a new `OrderIntent`. Its RR helper performs a separate manager lookup. Therefore a concurrent replacement can occur between related reads; the returned immutable object alone does not make the overall decision atomic.

RiskEngine uses additional risk/sizing inputs from account state and `config/risk_settings.py`; those are not all members of `TradingPolicy` and are not covered by a policy-only snapshot.

### 3. Order creation and status

`RiskEngine.analyze()` creates/registers an `OrderIntent` through `OrderRegistry.create()` in `core/execution/order_registry.py`. The registry stamps it `PENDING` and tracks setup/order identifiers, status, and optional bar metadata. It is a process-memory registry; `PaperTradingEngine._persist_state()` does not serialize it.

The canonical PAPER engine takes `context.order`, falling back to `context.execution_signal`, then applies kill-switch, geometry, and RR checks. It calls `trading_policy(symbol)` again to promote fixed-target orders to trailing mode and copy trailing fields, then calls `risk_reward_allowed(...)`, which performs another current policy lookup. A fill may also pass through `TradeSimulator.open_trade()` and its post-cost gate in `core/backtesting/trade_simulator.py` / `core/risk/costs.py`, which re-resolves active policy through `risk_reward_allowed()`.

On successful `open_trade()`, `_mark_order_filled()` invokes `OrderRegistry.mark_filled()` and links order/trade IDs. The simulator fill is all-or-nothing. In this PaperTradingEngine path, the fill attempt occurs synchronously after pipeline evaluation in the same candle. I found no PAPER call to `OrderRegistry.advance()` or a pending-order retry loop in `PaperTradingEngine`/`PaperRuntime`. If the PAPER fill path returns before open, no explicit terminal reject/cancel is apparent in that function, so a registry entry can remain pending in memory without a demonstrated future fill path. This behavior must be characterized before product semantics promise pending-order survival.

### 4. Position creation, management, and closure

`TradeSimulator.open_trade()` copies the order's direction, entry, stop/target, exit mode, trailing activation/distance/method/step, risk and economics, plus setup/order identifiers into a `Trade`. The `Trade` dataclass in `core/backtesting/trade.py` stores those terms and mutable trailing state, but no policy generation/reference.

`TradeSimulator.update()` evaluates the active stop/target and invokes `_apply_trailing()` using configuration copied on the `Trade`. It does not query `TradingPolicy`. `request_exit()` exists as a simulator method, but `rg` inspection found no canonical PAPER call site for it and no PAPER consumer of `TradingPolicy.auto_exit_on_opposite_signal`; that field currently does not establish an opposite-signal exit in this simulator path. Position sizing for later orders is performed by risk code from current account/risk inputs; it is not a re-sizing of the already-open `Trade`.

`TradeSimulator._close_trade()` creates the closed trade outcome, adds it to `TradeRegistry`, clears `current_trade`, persists simulator state if configured, and logs factual IDs/outcome. `PaperTradingEngine._book_closed_trades()` updates account realized counters from the closed trade. The report delegates to analytics over current account/ledger and does not include policy provenance.

### 5. Journal, persistence, shutdown, restart

When configured, `PaperRuntime.process_closed_candle()` calls the engine and then `ResearchJournal.on_bar_observed()` with the context and trade registry. Journal records capture factual setup/order/trade data and lifecycle identity; inspected `OrderRecord`/`TradeRecord` fields do not carry policy version. Journal observer exceptions are caught by PaperRuntime, so the journal is not a transactional part of the simulated fill.

`PaperTradingEngine._persist_state()` writes schema, bar count, account, and exported open Trade to its optional `state_path`. `TradeSimulator` has a separate optional state format for the open Trade and update sequence. These writes are atomic temp-file replacements individually, not a transaction with OrderRegistry, policy configuration, or ResearchJournal. The Paper engine load path restores account and Trade but not order registry/policy context. Trade fields may preserve copied management parameters for an open position; they cannot prove which policy supplied those values. Closed trades are in the in-memory registry and may be journaled; current engine state file does not serialize the full closed ledger.

No claim is made here about operating-system crash durability beyond the code's file replacement operations. The key finding is semantic: current files do not persist a policy version/reference or an effective-policy history.

## Proposed policy-version lifecycle

This is a conceptual lifecycle only; it is not an identity/digest format.

1. **Constructed:** requested source is parsed into a complete candidate; malformed/conflicting/unsupported material values produce no effective candidate.
2. **Validated:** candidate passes the approved source/type/bounds/normalization contract as a whole.
3. **Published/effective:** candidate becomes active only at a defined atomic boundary after required durable update succeeds. That point governs newly started decisions.
4. **Captured:** each logical decision captures one immutable effective version before policy-sensitive evaluation; the same captured values govern its gate checks and registered intent.
5. **Referenced:** accepted order and then position/trade lifecycle retain the originating reference and the effective values needed for operation/recovery.
6. **Superseded:** a newer version governs new decisions; it does not silently mutate existing order/position semantics.
7. **Retained:** keep a version while any pending/open lifecycle references it, and for the approved audit/record retention period after closure.
8. **Archived:** only after no active reference remains and the record-retention policy permits it. Deletion must not make historical lifecycle records falsely appear complete.

Missing, corrupt, unsupported, or conflicting versions must not fall back to the current manager/defaults. For active state, preserve observed facts, flag provenance as unavailable, block new order creation, and require an explicitly approved recovery action. If an open trade's persisted management fields are valid, the owner must decide whether protective updates continue from those exact fields while new entries are halted; if fields are invalid, do not invent a current policy or synthetic exit price.

## Update semantics decision matrix

| Scenario | Existing evidence | Required invariant | Candidate behavior | Unresolved decision |
|---|---|---|---|---|
| New decision after update | Manager replacement affects subsequent calls; no generation boundary. Decision/RiskEngine use multiple lookups. | One decision sees one complete effective version. | Publish the new complete version atomically; decisions whose capture starts after publication use it. Decisions already captured finish under their captured version or fail explicitly. | Define exact capture point relative to candidate generation and update publication. |
| Pending order during update | OrderRegistry marks registered intents PENDING. Canonical PAPER attempts fill in same candle; no durable registry or later PAPER retry loop was found. | Order cannot be silently requalified under a different version. Pending lifecycle is either explicitly supported or explicitly terminaled/unresolved. | If durable pending PAPER orders are supported, retain original context to fill/expiry/cancel; policy update applies to new decisions. Do not silently re-evaluate with new defaults. | Decide whether this simulator needs multi-candle pending orders; define a real retry, cancel, or unresolved-state path and test it. |
| Open position during update | Trade captures trailing/exit terms; update uses Trade fields, not manager. No policy reference exists. | Existing position management cannot silently change or be misattributed. | Retain originating terms and reference through close. New policy only affects later decisions/positions. | Approve sticky management behavior, including auto-exit semantics; current auto-exit field has no found PAPER consumer. |
| Update during risk evaluation | RiskEngine and `risk_reward_allowed()` make distinct manager lookups. | Candidate, checks, sizing inputs in policy scope, and intent are tied to one version. | Capture before policy-sensitive decision work and pass explicitly; on capture/version conflict, do not register an order. | Define how non-`TradingPolicy` risk settings and account changes are coordinated; a policy-only freeze does not bind them. |
| Update during order creation | Intent is built and registered in memory; status initially PENDING. No order-bound version. | Registration is bound to the exact context used for qualification. | Atomically attach the captured context/reference before the accepted intent becomes visible. | Define whether registration/persistence is part of the effective acceptance transaction. |
| Update during fill processing | Paper fill re-reads trailing and RR policy; post-cost checks can re-read again. | Fill does not combine intent policy and current policy. | Fill uses order-captured context; if it is missing, reject before creating Trade. | Decide whether an independently approved stricter emergency gate may refuse a previously valid intent. |
| Update during open-position update | TradeSimulator update reads stored Trade terms and mutates trailing state. | Position behavior is deterministic from persisted position state and approved overlays. | No active-policy lookup for ordinary stop/target/trailing progression. | Define emergency protective overlay semantics and whether policy updates can trigger any action on open exposure. |
| Restart with pending order | OrderRegistry is not persisted by PaperTradingEngine; no policy ref exists. | Never resume/reconstruct a pending intent from current defaults. | With current storage, treat prior pending context as unavailable and do not fill; preserve/record unresolved status. Future recovery requires atomic durable order+context history. | Define terminal status and operator recovery path; determine whether this pending state should exist at all in canonical PAPER. |
| Restart with open position | State can restore account and open Trade (one of two state files); no policy ref. | Do not relabel old position with current policy. Preserve its exact stored exit terms. | Restore factual Trade fields; if valid, continue only the approved stored-term management while halting new entries until policy provenance is resolved; otherwise halt and require manual PAPER resolution. | Approve run continuation versus full PAPER pause; define source of truth if engine and simulator state files disagree. |
| Missing historical policy version | Historical records have no policy version/reference. | Historical semantics are only what retained artifacts directly establish. | Mark `LEGACY_CONTEXT_UNAVAILABLE`; do not infer current defaults. Preserve pins/artifacts unchanged. | Define display and reporting labels/retention without changing historical data. |
| Conflicting persisted versions | No version field exists today; future multi-file state could disagree. | An order/trade must not have two competing effective contexts. | Reject identity/context claim, halt new PAPER order creation, preserve files and observed Trade facts, require deterministic reconciliation. | Define precedence/repair authority and whether existing open position management can continue from embedded fields. |

## Pending-order semantics

The proposed stable contract is: an order, if the product supports an order lifecycle that can outlive the decision candle, retains its originating policy context. A later update governs newly captured decisions and does not silently alter the accepted order. A fill gate must use the captured context; a separately approved emergency constraint may veto the fill but cannot relabel the original context.

This cannot be treated as current behavior. The existing PAPER path registers PENDING then tries the fill immediately; it has no demonstrated persistent retry/expiry path. Before implementation, the owner must choose one of these coherent contracts:

- **Same-candle only:** PENDING is an internal transient; failed fill becomes an explicit terminal status before next candle, and no carryover is allowed.
- **Durable pending simulation:** order stays active across candles; it has durable intent, lifecycle transitions, originating context, deterministic fill/expiry/cancel rules, and restart behavior.
- **No automatic continuation on ambiguity:** unsupported/refused state becomes `UNRESOLVED`, blocks a replacement for that setup, and cannot later fill without an explicit new decision.

The current code does not clearly implement the first or second contract on every fill rejection path. Selecting one is a prerequisite, not an assumed property.

## Open-position semantics and safety tightening

The recommended default for ordinary policy updates is **sticky position management**: active-policy replacements govern new decisions; they do not rewrite an open trade's stop, target, trailing method/distance/activation, sizing, or exit rules. The originating management terms and their source reference remain attached for the life of the position. Risk sizing for a future order is distinct from changing the quantity/risk of an existing position.

No general “tighten policy” behavior is approved. A narrower emergency overlay could be considered only as a separate documented mechanism with all of the following: exact allowed monotonic actions; a clear definition of “tighter” for long and short stops/targets; no widening or increased exposure; atomic application to the open position; explicit precedence versus the originating context; persisted old/new terms and reason; idempotent retry/recovery; and adversarial tests proving it cannot loosen protection or create an unintended market exit. The current repository does not establish that contract. A generic policy update should therefore not be treated as a safe tightening signal.

`auto_exit_on_opposite_signal` is present in `TradingPolicy`, but no consumer was found in the canonical PaperTradingEngine/TradeSimulator route. Its intended PAPER position semantics remain unresolved and should not be represented as active behavior until wired and separately approved.

## Concurrent update and atomicity requirements

A policy update racing with candidate evaluation, risk validation, order registration, fill qualification, or position handling must resolve at a defined boundary:

- For a decision: capture one complete effective context before policy-sensitive reads; carry it through DecisionEngine/RiskEngine checks and intent registration. A version change before capture selects old or new as one whole version. A change after capture cannot affect that decision.
- For fill: use the version referenced by the accepted order. Current policy may veto only through a separately specified emergency mechanism.
- For position update: use persisted position terms; any overlay is a distinct explicit event, not an implicit lookup.
- For update publication: validate and persist candidate before making it active, or specify another transaction contract that guarantees no unreported memory/disk divergence. Current setter order does not provide rollback on persist failure.

A lock around an individual lookup is insufficient. Required atomicity is at logical decision capture/publication and at the record transition that binds a decision context to its order. No policy-version digest is needed to state this invariant; this document does not define one.

## Persistence and recovery requirements

A future approved implementation would need a coherent durable record containing, at minimum:

- Complete versioned effective policy values and interpretation/schema version, without credentials.
- Version publication/effective event and safe actor/source metadata.
- Decision reference and its order ID/setup ID.
- Order lifecycle status and terminal reason, including unresolved/refused fill states.
- Position/trade reference to the same originating decision/context.
- Captured management terms and any explicit subsequent amendment/overlay events.
- Update ordering sufficient to recover whether policy publication preceded shutdown.
- Integrity checks and a defined atomic write/recovery protocol spanning policy, order, and position records.

Current JSON temp-file replacement per state file is not a cross-file transaction. `OrderRegistry` is not in the PaperTradingEngine state payload, and neither policy version nor context is present in engine/simulator state or journal records. Until this is solved, restart must not reconstruct active order context from the latest `risk_policy_overrides.json` or compiled defaults.

Fail-closed behavior proposal:

- **Pending order, context absent/corrupt/conflicting:** do not fill or retry it; mark unresolved/cancelled only under an approved explicit transition; block a duplicate setup order until operator resolution.
- **Open trade, stored terms valid but context absent:** do not relabel it. Preserve exact position facts and terms; halt new entries. Continue existing stored-term protective management only if explicitly approved; otherwise pause PAPER and request operator resolution.
- **Open trade, stored terms invalid or conflicting state files:** no current-policy substitution and no synthetic exit. Halt new entries and automated state mutation; preserve evidence and require explicit resolution.
- **Policy update persistence failure:** prior effective version remains authoritative; report update failure. Do not expose a memory-only newer state as effective.
- **Unknown version/schema:** do not interpret with current code defaults; preserve bytes, mark unsupported, fail closed for new orders and complete provenance claims.

## Policy-version retention

A superseded version must remain available while any pending order, open position, unresolved lifecycle, or retained record requires interpreting it. A closed trade's audit record must either retain the necessary immutable policy values/reference or refer to a durable version object retained for the defined audit period. Garbage collection must be reference-aware and crash-safe. Archival eligibility and duration are owner/governance decisions; no retention period is inferred here.

If a version is missing or corrupt, do not silently replace it with the current version. If two records disagree on the referenced version, mark the lifecycle conflicted and suppress claims that it was governed by one known policy. Keep historical OOS and strategy identity records distinct; no backfill or artifact regeneration is authorized.

## Acceptance-test readiness

`POLICY_FREEZE_ACCEPTANCE_TEST_SPEC.md` is consistent with the architecture direction but some cases cannot be made exact until the product decisions above are approved.

| Readiness | Cases | Why |
|---|---|---|
| Can be specified now at invariant level | PF-02 unsupported/malformed input; PF-04 decision replacement race; PF-05 concurrent updates; PF-06 persistence failure; PF-07 decision/fill version consistency; PF-11 mixed/incomplete report provenance; PF-12 secret exclusion; PF-13 historical artifact preservation | These can assert all-or-nothing context, no silent fallback, race determinism, or no change to historical evidence. Exact schema-specific inputs still await schema approval. |
| Require owner/product behavior decision | PF-08 pending update/retry; PF-09 open position update; PF-14 partial fill | PAPER pending lifecycle contract, open-position policy, and partial-fill scope are not established. Current simulator has no partial fills. |
| Require persistence and recovery design first | PF-10 restart at lifecycle transitions; restart variants in PF-08/PF-09; cross-record conflict checks | Current registry, policy references, and PAPER state are not atomically persisted together. Test expectations depend on the selected transaction and recovery contract. |
| Require context API/schema approval | PF-01 deterministic context capture; PF-03 canonical keys/collisions; complete PF-15 platform matrix | Current generation/schema/canonicalization contract is unapproved. |

The current test suite was not run for this documentation task. No test has been represented as passing. Existing Phase206/207 tests or live broker partial-fill/reconciliation behavior are not substitutes for PAPER policy lifecycle coverage.

## Owner selections and remaining architecture questions

The semantic choices are recorded provisionally in the owner register. Formal approval remains unrecorded. The following engineering details remain before an implementation design can be reviewed:

1. Specify exact same-candle terminal statuses for each normal refusal, and the unresolved state/stop behavior for ambiguous or inconsistent outcomes. No refusal may auto-retry.
2. Define the exact context capture/publication boundary and the record linkage that keeps an accepted intent on its captured version through fill. Ordinary updates affect future decisions; no separate emergency veto is approved initially.
3. Define the authoritative, integrity-checked, internally consistent Trade predicate required for restart continuation. Until implemented and tested, uncertain state pauses for operator resolution and new decisions/fills remain blocked.
4. Specify conflict detection and operator reconciliation without overwriting or auto-merging engine, simulator, order, or policy evidence.
5. Design process-crash recovery, mid-write failure handling, and cross-record inconsistency detection. Do not claim OS-crash/power-loss durability without separate platform evidence.
6. Define the owner-selected retention rule’s operational details: reference tracking, archive integrity, owner, and the audit period the owner must choose.
7. Inventory and specify separate linked TradingPolicy, execution-gate attestation, PAPER decision-context, and bounded research-run-context records. Keep credentials out; do not combine them into one digest or overstate the evidence each record proves.
8. Update acceptance criteria after architecture is approved. Semantic selection alone does not authorize implementation, tests, or release.

## Dependency-ordered next steps

The owner has provisionally selected D1–D10. The remaining work is to convert those selections into a reviewable architecture; the choices do not authorize implementation.

1. Specify D1/D2’s same-candle state transitions, explicit terminal refusal outcomes, unresolved handling, and captured-context passage to fill.
2. Specify D3/D5 position lifecycle: sticky captured management terms, explicit per-position amendment, and inactive PAPER opposite-signal auto-exit.
3. Specify D7’s no-merge conflict response, then define D6’s authoritative/integrity-checked/consistent Trade predicate. Until that predicate is architected and tested, uncertain restart state pauses for operator resolution.
4. Define D10’s separate linked records and their evidence/claim boundaries before choosing persisted context structures.
5. Design D8 for process-crash recovery, mid-write failure handling, and cross-record inconsistency detection. Do not claim OS-crash/power-loss durability without separate platform evidence.
6. Define D9 active/unresolved reference tracking, an owner-approved audit period, and integrity-checked archival.
7. Revise acceptance criteria against the architecture. Obtain architecture approval and then separate explicit implementation authorization before code or test changes.
8. After authorization, run the approved focused and canonical verification while preserving historical pins and artifacts; test acceptance and release authorization remain separate.

## Change and verification record

Documentation-only deliverable. No source or test files, policy manager, identity or persistence schema, execution behavior, strategy/risk thresholds, credentials, historical pins, OOS artifacts, or live controls were changed. No tests were run. No commit or push was made.

At inspection start: branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`; 0 staged paths, 61 unstaged tracked paths, 46 untracked files. Preservation records (status, staged/unstaged binary diffs, untracked inventory and SHA-256 list):

`C:\Users\Admin\Projects\quantengine-baseline-logs\paper-policy-semantics-20261122-133531-774\`

**D1–D10: OWNER-SELECTED (PROVISIONAL); FORMAL APPROVAL NOT RECORDED. Runtime-policy identity: NOT APPROVED. Policy-freeze implementation: NOT AUTHORIZED. PAPER / RESEARCH ONLY; LIVE NO-GO.**

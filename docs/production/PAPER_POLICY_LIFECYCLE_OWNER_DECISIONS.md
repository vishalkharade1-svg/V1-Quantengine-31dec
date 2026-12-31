# PAPER Policy Lifecycle Owner Decisions

**Repository:** `vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch / expected baseline:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Governance status:** D1–D10 were subsequently explicitly approved by the repository owner on 2026-11-22, with the qualifications listed below. Implementation of those selected PAPER lifecycle semantics is authorized. Runtime-policy identity schema/digest remains **NOT APPROVED**.

## Purpose and decision rules

### Owner approval and implementation authorization update — 2026-11-22

The owner explicitly stated: “i approve those selected choices, u are authorized to implement them.” This approves the D1–D10 selections and authorizes implementation of those PAPER lifecycle semantics. The provisional-status and no-implementation statements in the historical decision text below describe the register when it was first written and are superseded by this update. No identity digest/schema, live execution, credential change, release, commit, or push is authorized by this approval.

This register turns the open product and recovery questions in `PAPER_POLICY_UPDATE_AND_RECOVERY_SEMANTICS.md` into owner-reviewable choices. The six source documents listed in the task were read from the current worktree; current behavior claims below reflect those documents and the inspected implementation, not an assumption that proposals are already implemented.

“Recommended default” is technical advice, not an approval. The owner has now selected the recommendations provisionally; this selection is recorded separately from formal approval, which remains unrecorded. A semantic decision or approval does not authorize code or test changes. Implementation requires separate explicit authorization after architecture, persistence, and acceptance criteria are ready.

## Decision register

### D1 — Pending-order product contract

- **Exact question:** Does canonical PAPER permit an order to remain pending beyond the candle on which RiskEngine creates it?
- **Why required:** Current `OrderRegistry` uses `PENDING`, but that state alone does not establish an enduring PAPER order contract. The simulator, storage, and recovery implications differ substantially by choice.
- **Current implementation evidence:** `RiskEngine.analyze()` registers an intent through `OrderRegistry.create()` in `core/execution/order_registry.py`. `PaperTradingEngine.run_candle()` runs the pipeline and then synchronously calls `_execute_signal()` in `core/paper_trading/paper_trading_engine.py`. Successful `TradeSimulator.open_trade()` is all-or-nothing. PaperTradingEngine does not persist OrderRegistry, and no PAPER retry/`advance()` path was found in the reviewed `PaperTradingEngine`/`PaperRuntime` route. Early returns in `_execute_signal()` do not establish a consistent terminal status for every rejection path.
- **Available alternatives and consequences:**
  1. **Same-candle-only attempt with explicit terminal outcome.** Fits the current synchronous simulator shape; requires every refusal to transition the registered intent to a clear terminal state and no later fill. Simpler restart semantics, but it needs a precise terminal status/reason and tests for each return path.
  2. **Durable multi-candle pending lifecycle.** Requires a PAPER fill/expiry/cancel state machine, stored order terms/context, durable registry/event history, restart/retry rules, and atomic relationship to position creation. This is a material product and persistence expansion; it cannot be borrowed from live broker partial-fill behavior.
  3. **No automatic continuation after unresolved/refused fill.** Any ambiguous or failed transition becomes explicitly unresolved and never retries automatically. Strongly limits silent behavior, but needs operator or explicit new-decision resolution and duplicate-setup rules.
- **Dependencies:** D2 (policy during pending), D7 (conflicting state), D8 (persistence), D9 (retention), PF-08/PF-10.
- **Recommended default, if evidence supports one:** Alternative 1 for ordinary known fill refusal, plus Alternative 3 for ambiguous/inconsistent failure. This best matches the synchronous all-or-nothing simulator actually present and avoids implying a durable order facility that does not exist. Owner confirmation is required; this recommendation is not approval.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D2 — Policy update and pending orders

- **Exact question:** If a PAPER intent has been accepted under policy version N and remains pending, does it retain N through a fill attempt? May a separately approved safety veto prevent that fill?
- **Why required:** Current fill path performs fresh manager lookups after order creation, so policy replacement can alter eligibility/terms during one logical lifecycle.
- **Current implementation evidence:** `RiskEngine.analyze()` reads `TradingPolicy` and separately invokes `risk_reward_allowed()`. `_execute_signal()` reads current policy for trailing promotion and invokes a fresh RR lookup; `TradeSimulator.open_trade()` may invoke post-cost checks that resolve policy again. `OrderIntent` and journal records have no policy reference. In current PAPER, the intended fill attempt is same-candle; durable pending behavior is unsettled under D1.
- **Available alternatives and consequences:**
  1. **Accepted order retains originating context; updates apply only to later decisions.** Makes the order decision coherent and auditable; requires explicit context attachment through fill and, if applicable, persistence/recovery.
  2. **Update cancels/invalidates pending orders.** New policy cannot be bypassed by old pending intent; requires deterministic cancellation at publication, terminal event, and race ordering. Current PAPER has no demonstrated cancel path for every refusal.
  3. **Re-evaluate under new policy.** New policy constrains eventual fill; changes the meaning of an accepted order and may make the outcome differ from its original decision. Requires explicit revalidation/amendment event and atomic rules; cannot silently substitute policy.
  4. **Unresolved orders do not proceed automatically.** Safest when state/context is missing, but requires explicit terminal/unresolved status and resolution workflow.
- **Safety veto subdecision:** Either no post-acceptance veto beyond the captured order context, or a distinct, separately authorized emergency veto with defined scope and audit record. A normal policy update must not be called an emergency veto.
- **Dependencies:** D1 first; D4 for any emergency veto; D7/D8 for persisted pending lifecycle; PF-07/PF-08/PF-10.
- **Recommended default, if evidence supports one:** Alternative 1 for a supported accepted order; Alternative 4 for missing/mismatched context. Do not re-evaluate silently. Do not add a veto until D4 is approved.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D3 — Open-position policy

- **Exact question:** Do captured stop, target, trailing, sizing, and exit-management terms remain sticky until the open PAPER position closes?
- **Why required:** New policy versions may supersede the version from which a position's management terms were copied.
- **Current implementation evidence:** `TradeSimulator.open_trade()` copies stop/target, exit mode, trailing values, risk/economics, and identity fields into `Trade`. `TradeSimulator.update()` in `core/backtesting/trade_simulator.py` uses Trade fields for stop/target/trailing and does not look up `TradingPolicy`. The Trade has no policy reference. Current `auto_exit_on_opposite_signal` has no found consumer in canonical PaperTradingEngine/TradeSimulator. Existing position quantity is not rescaled by later policy; future order sizing uses later account/risk inputs.
- **Available alternatives and consequences:**
  1. **Sticky captured management through close.** Matches the present data flow for copied exit terms and avoids silent reinterpretation; requires persisting captured terms/reference and defining treatment for `auto_exit_on_opposite_signal`.
  2. **Apply selected new policy terms to open positions.** Could change management in response to operator updates; requires a field-by-field applicability list, atomic amendment event, old/new terms, and deterministic restart behavior. Broadly applying an entire new policy risks unrelated changes.
  3. **Require explicit per-position amendment.** Maintains original terms unless an identified operator action amends them; provides clear audit boundary but needs amendment authority, validation, and persistence.
- **Dependencies:** D4 (if any emergency tightening), D5 (auto-exit), D6/D7/D8 (recovery), D9 (retention); PF-09/PF-10.
- **Recommended default, if evidence supports one:** Alternative 1 for ordinary policy updates, with Alternative 3 as the only future path for deliberate changes to an individual open position. This aligns with current Trade-captured management fields; it is not an approval.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D4 — Emergency protective overlay

- **Exact question:** Is an emergency mechanism required to change or veto behavior for existing pending orders/open positions when the ordinary policy version changes?
- **Why required:** A generic policy replacement is not proven to be safely monotonic for every instrument, direction, position state, or lifecycle stage.
- **Current implementation evidence:** No separate PAPER emergency policy overlay was established in the reviewed simulator path. `TradingPolicy` has entry bounds and trailing fields; `kill_switch_active()` blocks fills, but this is not a persisted per-position tightening protocol. Existing Trade stop management uses stored terms.
- **Available alternatives and consequences:**
  1. **No overlay.** Lowest complexity; existing positions remain under captured terms and new policy applies to later decisions. Does not offer an immediate policy-update mechanism to tighten existing exposure.
  2. **Separate emergency veto for unfilled orders only.** Can stop a fill without modifying an existing position; must define trigger, order cancellation/terminal state, precedence, idempotency, persistence, and non-secret audit event.
  3. **Separate position-protective overlay.** Could modify an open position only under a narrow allowlist; requires precise monotonicity rules for long/short stops, targets, trailing state, gap handling, retries, recovery, and rollback prohibition. “Tighter” cannot be inferred from a scalar policy change.
- **Required specification if an overlay is chosen:** exact permitted monotonic operations; precedence over captured context; no increased exposure or loosening; atomic application; durable before/after terms and reason; idempotent recovery; operator authority; adversarial proof that no unintended market exit or relaxation is possible.
- **Dependencies:** D2/D3 first; D7/D8/D9 for durable operation; PF-07/PF-09/PF-10.
- **Recommended default, if evidence supports one:** Alternative 1 unless the owner establishes a concrete operational requirement. Do not treat ordinary policy updates as an overlay.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D5 — Opposite-signal auto-exit in PAPER

- **Exact question:** Should `TradingPolicy.auto_exit_on_opposite_signal` control canonical PAPER position closure?
- **Why required:** A policy field exists, but the reviewed PaperTradingEngine/TradeSimulator route does not consume it; deciding to implement it would change execution behavior.
- **Current implementation evidence:** Search of `core/paper_trading`, `core/backtesting`, `core/runtime`, `core/setup`, and `core/risk` found the field declaration/validation in `core/risk/trading_policy.py` and a live broker path, but no canonical PAPER consumer. `TradeSimulator.request_exit()` exists but no PaperTradingEngine call site was found. PAPER close logic presently follows simulator stop/target/trailing outcomes.
- **Available alternatives and consequences:**
  1. **Keep inactive in PAPER.** No behavior change; configuration could mislead operators unless explicitly surfaced as unsupported/not applicable.
  2. **Add PAPER opposite-signal exit using the position's originating context.** Requires defining signal timing, close price, interaction with same-candle stop/target ordering, pending intent, and recovery/audit event. Changes PAPER behavior and requires explicit approval.
  3. **Deprecate/remove the setting in a separate change.** Reduces ambiguous configuration but risks compatibility and must preserve existing external/config contracts.
- **Integration point if later approved:** `PaperTradingEngine.run_candle()` after `pipeline.on_candle()` and before or in a carefully specified relation to `TradeSimulator.update()`; an approved captured position context must govern the action. Calling `TradeSimulator.request_exit()` alone is insufficient until bar ordering, price evidence, and stop/target collision precedence are specified.
- **Dependencies:** D3 and D8; PF-09/PF-10 and a new explicit signal/exit-ordering case if enabled.
- **Recommended default, if evidence supports one:** Alternative 1, explicitly label the setting's PAPER applicability as inactive until a separate behavior change is approved.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D6 — Restart with valid open Trade but missing policy provenance

- **Exact question:** When persisted Trade fields are valid but no policy version/reference is available, should PAPER continue management using those exact stored Trade terms while blocking new entries, or pause all automated PAPER activity for operator resolution?
- **Why required:** Current Trade state can carry operational parameters without proving their source policy or that related state files agree.
- **Current implementation evidence:** `TradeSimulator` and `PaperTradingEngine` can restore an open Trade from state, but state lacks policy reference. PaperTradingEngine state stores account/open Trade; OrderRegistry and policy transition history are absent. The two optional state files are separate and can conflict. Existing tests do not establish a PAPER policy recovery contract.
- **Available alternatives and consequences:**
  1. **Continue stored-term protective management; block new entries.** Preserves stop/target/trailing values already in Trade and maintains paper simulation; risks continuing from incomplete/inconsistent cross-file state and needs an explicit rule for proving Trade validity/source of truth.
  2. **Pause all automated PAPER activity for operator resolution.** Avoids acting on ambiguous provenance; stops simulated protective progression and requires resolution procedure. Appropriate when persisted states conflict or Trade terms are invalid.
  3. **Conditional split:** continue management only when one authoritative, integrity-checked Trade record is internally valid and consistent; otherwise pause. More nuanced but requires a formal reconciliation predicate and conflict policy.
- **Dependencies:** D3, D7, D8, D9; PF-10.
- **Recommended default, if evidence supports one:** Alternative 3 is the most defensible target contract, with Alternative 2 as the fail-closed result for any inconsistency. Current repository does not provide the required cross-record reconciliation proof, so this default cannot be applied before persistence design.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D7 — Conflicting persisted state

- **Exact question:** What should happen if PaperTradingEngine state, TradeSimulator state, order records, and policy/version records disagree?
- **Why required:** They are separate persistence surfaces; no cross-file transaction or current policy reference ties them together.
- **Current implementation evidence:** `PaperTradingEngine._persist_state()` and `TradeSimulator._persist_state()` each temp-write and replace their own file. Paper state includes account and exported open Trade; simulator state includes update sequence and open Trade; OrderRegistry is not part of PaperTradingEngine payload. Neither stores a policy version. A partial success can leave conflicting views.
- **Available alternatives and consequences:**
  1. **Fail closed, preserve all files, mark lifecycle conflicted, block new orders and automated repair.** Strongest evidence preservation; operator resolution needed and management pause policy depends on D6.
  2. **Select a declared authoritative journal/state and rebuild projections.** Enables recovery if one event log is complete and integrity-checked; no such authoritative policy lifecycle log is established currently.
  3. **Automatic merge of compatible facts.** Could reduce downtime but risks inventing order/position linkage or sequence; only safe after deterministic merge conditions are formally proved.
- **Dependencies:** D8 before implementation; D6/D9; PF-10/PF-11.
- **Recommended default, if evidence supports one:** Alternative 1 until an authoritative event source and replay proof exist. Never auto-select current policy as authority.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D8 — Persistence and durability contract

- **Exact question:** What failure model must policy publication and PAPER lifecycle persistence survive, and what constitutes a committed update/transition?
- **Why required:** Current per-file temp replacement is not an atomic transaction across policy, orders, positions, account, and journal, and does not prove power-loss durability.
- **Current implementation evidence:** `_persist()` for manager, PaperTradingEngine, and TradeSimulator use temporary files and replacement. No evidence in the reviewed contract establishes file flush-to-disk plus directory-entry durability, a transaction across files, or replayable cross-file event ordering. Existing byte-stability tests do not prove crash consistency.
- **Failure cases and alternatives:**
  1. **Process crash only:** require complete temp-file replacement semantics and restart validation after process termination; simpler, but says nothing about kernel/power loss.
  2. **OS crash/power loss:** require a platform/filesystem-specific durability design and tests; `flush()` or `FlushFileBuffers` alone must not be claimed as directory-entry durability without evidence. More restrictive platform contract may be required.
  3. **Mid-write/replace failure:** require old active state to remain authoritative or a detectable incomplete state; publish policy only after durable acceptance under the chosen contract.
  4. **Cross-file inconsistency:** use an atomic single-store transaction or a recoverable append/event ordering with integrity checks; separate file replacements are insufficient to guarantee a cross-record transaction.
- **Dependencies:** D1/D2/D6/D7 before storage design; D9; PF-06/PF-10/PF-15.
- **Recommended default, if evidence supports one:** Define separate guarantees per failure class and fail closed on any state whose commit status is uncertain. Do not claim OS/power-loss durability until platform evidence and adversarial tests establish it.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D9 — Policy-version retention and archival

- **Exact question:** How long must superseded versions and lifecycle references remain available, and when may they be archived or garbage-collected?
- **Why required:** Active orders/positions, unresolved states, and retained audit reports may need old versions to interpret history/recover exact behavior.
- **Current implementation evidence:** No version history/retention system exists in the inspected policy manager or PAPER state. Current policy JSON is the latest persisted configuration, not an historical version store.
- **Available alternatives and consequences:**
  1. **Retain versions indefinitely.** Simplest reference resolution, increasing storage and privacy/operations burden over time.
  2. **Retain while referenced, then apply a defined audit period.** Bounded storage with reference-aware collection; requires reliable reference graph, retention owner, and archival integrity.
  3. **Store complete policy values in each order/trade record.** Reduces dependence on a shared version store but duplicates data, requires schema/version rules, and still needs audit retention and tamper handling.
- **Missing/corrupt version handling:** Preserve lifecycle facts; mark policy provenance unavailable; do not substitute current defaults. Active lifecycle handling follows D6/D7.
- **Dependencies:** D1–D8 for lifecycle references; PF-10/PF-11/PF-13.
- **Recommended default, if evidence supports one:** Retain any version while referenced by active or unresolved lifecycles, then use an owner-approved audit retention period with integrity-checked archival. Duration is a governance choice and cannot be inferred here.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

### D10 — Research-context boundary

- **Exact question:** Which non-`TradingPolicy` inputs must be captured to reproduce a PAPER decision, while keeping policy state separate from execution-gate attestation and full research-run provenance?
- **Why required:** TradingPolicy alone does not determine order sizing, data acceptance, fill, or realized outcome. A policy digest cannot safely claim full decision reproducibility.
- **Current implementation evidence:** `RiskEngine` reads account state and risk settings; PaperTradingEngine uses paper cost profile, fill slippage, mark-to-market option, kill switch, candle data gate, instrument/timeframe, simulator tick/gap assumptions. Execution mode/safety gate is separately resolved. Research journal uses strategy/instrument/event facts but has no policy reference. Historical OOS reports do not establish current TradingPolicy semantics.
- **Available alternatives and consequences:**
  1. **Narrow policy context only.** Captures effective TradingPolicy values and interpretation, but supports only a narrow claim about policy gates/exit terms; cannot claim a decision or run is fully reproducible.
  2. **PAPER decision context as a parent referencing policy plus required runtime inputs.** More complete reproducibility; requires a controlled inventory of inputs, capture times/defaults, data/fill/economic assumptions, software/schema versions, and secret exclusion.
  3. **Full research-run context separate from PAPER order context.** Appropriate for bounded backtest/OOS, not a substitute for per-order lifecycle context in a long-lived PAPER process.
  4. **Layered independent records.** Keep policy state, execution-gate attestation, and full decision/research context separate and link them explicitly; highest complexity but avoids semantic conflation.
- **Dependencies:** D1–D9 for the PAPER context; separate strategy identity and execution-gate design. PF-01/PF-02/PF-04/PF-07/PF-11/PF-12/PF-15.
- **Recommended default, if evidence supports one:** Alternative 4, with any context claim scoped to its actual evidence. A narrow policy identity must not be labeled a full decision or research-run identity. Do not collapse gate attestation or credentials into it.
- **Owner selection status:** OWNER-SELECTED (PROVISIONAL; see exact selection below). **Formal approval:** NOT RECORDED.

## Decision dependency order

The owner has provisionally selected all ten recommendations. This graph orders the remaining detailed design work; it does not turn selections into formal approval or implementation authorization.

```mermaid
graph TD
    D1[D1 same-candle-only pending contract] --> D2[D2 captured context through fill]
    D1 --> D7[D7 conflict handling]
    D2 --> D4[D4 no general overlay initially]
    D3[D3 sticky position terms] --> D4
    D3 --> D5[D5 PAPER auto-exit inactive]
    D3 --> D7
    D7 --> D6[D6 conditional restart recovery]
    D1 --> D8[D8 persistence and durability]
    D2 --> D8
    D4 --> D8
    D6 --> D8
    D7 --> D8
    D10[D10 separate linked context records] --> D8
    D8 --> D9[D9 retention and archival]
    D5 --> ARCH[Architecture approval]
    D9 --> ARCH
    D10 --> ARCH
    ARCH --> AUTH[Separate implementation authorization]
```

Ordered design sequence:

1. Carry the D1/D2 same-candle and captured-context contract into the PAPER order state machine; specify explicit terminal outcomes and unresolved/no-retry behavior.
2. Carry D3 sticky position terms and D5 inactive/not-applicable PAPER auto-exit into the position lifecycle design. Any future amendment remains explicit, per-position, validated, and auditable.
3. Record D4 as no general emergency overlay initially; keep any future overlay separate from ordinary policy updates.
4. Define D7 conflict detection and no-merge handling, then D6 conditional recovery. Until an authoritative, integrity-checked, internally consistent Trade state is architected and tested, uncertain restart state pauses for operator resolution.
5. Define D10’s separate linked records and claim boundaries before selecting persisted context structures.
6. Design D8 for demonstrable process-crash recovery, mid-write handling, and cross-record inconsistency detection. Make no OS-crash/power-loss durability claim without separate platform evidence.
7. Define D9 active/unresolved reference retention and owner-approved audit retention/archival.
8. Obtain architecture approval and separate explicit implementation authorization. Test acceptance and release authorization remain independent gates.

## Acceptance-test impact

The case IDs refer to `POLICY_FREEZE_ACCEPTANCE_TEST_SPEC.md`. “Can be finalized now” means invariant-level assertions can be written without choosing behavior; schema or platform details may still be pending. No tests are added or run in this milestone.

| Decision | Affected cases | Readiness classification | Blocking dependency |
|---|---|---|---|
| D1 Pending-order contract | PF-07, PF-08, PF-10, PF-14 | Same-candle/terminal/unresolved semantics selected provisionally; implementation and restart cases await architecture and formal approval. | D2; D7/D8 if persistence spans records. |
| D2 Update and pending orders | PF-04, PF-05, PF-07, PF-08, PF-10 | Captured-context/no-ordinary-veto semantics selected provisionally; race invariant is decision-neutral; lifecycle implementation awaits context and persistence design. | D1, D4. |
| D3 Open-position policy | PF-07, PF-09, PF-10, PF-11, PF-14 | Sticky terms and explicit amendment selected provisionally; lifecycle/restart tests await architecture; PF-14 only if PAPER partial fills are separately introduced. | D5, D6/D7/D8; D4 if later revisited. |
| D4 Emergency overlay | PF-07, PF-08, PF-09, PF-10 | No general overlay selected initially; tests must not expect a policy update to alter/veto an active lifecycle. Any future overlay needs a separate decision/design. | D2 and D3. |
| D5 Opposite-signal auto-exit | PF-09, PF-10; exit-ordering case only if reapproved | Inactive/not-applicable selected provisionally; no PAPER auto-exit behavior test should be added. Any future activation is separately blocked by approval and persistence design. | D3; D8 for future activation. |
| D6 Restart with valid Trade/missing provenance | PF-10, PF-11 | Conditional recovery selected; authoritative/integrity-checked Trade predicate and exact recovery test remain blocked by persistence architecture. Uncertain state pauses. | D7, D8, D9. |
| D7 Conflicting persisted state | PF-10, PF-11 | Preserve/no-merge/block/reconcile selected provisionally; exact state authority and recovery evidence await persistence architecture. | D8; informs D6. |
| D8 Persistence/durability | PF-06, PF-10, PF-15 | Process-crash, mid-write, and cross-record requirements selected; implementation tests await architecture. No OS/power-loss claim without platform evidence. | D1/D2/D4/D6/D7/D10. |
| D9 Version retention | PF-10, PF-11, PF-13 | Active/unresolved retention selected; audit duration remains owner-set and archival design/integrity test await D8. | D8 and retention procedure. |
| D10 Context boundary | PF-01–PF-04, PF-07, PF-11–PF-13, PF-15 | Separate linked records selected; exact input schemas and canonicalization remain identity/context-schema dependent. | Context inventory; separate schema approval. |

Across the matrix, PF-01/PF-03/PF-12 need context schema/canonicalization approval; PF-02 can assert rejection/unavailable at invariant level but exact accepted defaults need schema approval; PF-04/PF-05/PF-06 can be finalized as atomicity invariants; PF-08/PF-09 require product decisions; PF-10 requires both decisions and persistence architecture; PF-11 can assert no stronger claim than evidence but exact mixed-context reporting depends on schema; PF-13 can be finalized as unchanged-artifact evidence; PF-14 is out of scope unless PAPER partial fills are explicitly added; PF-15 requires a supported-platform contract and then actual runs.

## Owner selections recorded provisionally

The owner instruction dated 2026-11-22 accepts the prior recommendations for now, with the following exact qualifications. These are recorded as **OWNER-SELECTED (PROVISIONAL)**. The owner did not expressly authorize the status `APPROVED`; formal approver identity, approval date, and formal approval rationale are therefore not recorded. These selections do not authorize code, schema, test, or release work.

| Decision | Owner-selected choice and qualification | Selection evidence | Formal approval |
|---|---|---|---|
| D1 | Same-candle-only fill attempt. Every normal refusal has an explicit terminal outcome. Ambiguous or inconsistent outcomes become unresolved and never retry automatically. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D2 | Accepted intents retain captured policy context through the fill attempt. Ordinary updates affect future decisions only. Missing/mismatched context prevents automatic continuation. No separate emergency veto initially. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D3 | Open positions retain captured management terms until close. Any future amendment is explicit, per-position, validated, and auditable. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D4 | No general emergency protective overlay initially. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D5 | Opposite-signal auto-exit remains inactive/not applicable in canonical PAPER until separately approved. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D6 | Conditional recovery is the target contract. Continue only after authoritative, integrity-checked, internally consistent Trade state is established. Until that predicate is architected and tested, uncertain restart state pauses for operator resolution. Missing policy provenance never uses current defaults. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D7 | Preserve conflicting records; do not auto-merge. Block new decisions/fills and require explicit reconciliation. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D8 | Require demonstrated process-crash recovery, mid-write failure handling, and cross-record inconsistency detection. Make no OS-crash/power-loss durability claim without separate platform evidence. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D9 | Retain policy versions while active or unresolved records reference them. Afterwards use an owner-approved audit retention period and integrity-checked archival. | Owner instruction, 2026-11-22 | NOT RECORDED |
| D10 | Use separate linked records for TradingPolicy state, execution-gate attestation, PAPER decision context, and bounded research-run context. Do not combine them into one digest or overstate any record's proof. | Owner instruction, 2026-11-22 | NOT RECORDED |
## Approval ledger

The owner has explicitly approved the choices and authorized implementation of the selected PAPER lifecycle semantics.

| Decision ID | Selection status | Formal approval | Approver | Approval date | Selection / approval reference |
|---|---|---|---|---|---|
| D1 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D2 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D3 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D4 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D5 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D6 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D7 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D8 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D9 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
| D10 | APPROVED | APPROVED | Repository owner via Codex session | 2026-11-22 | Owner message approving selected choices and authorizing implementation. |
## Governance status and verification boundary

- Runtime-policy identity schema/digest: **NOT APPROVED**.
- Implementation of approved D1–D10 PAPER lifecycle semantics: **AUTHORIZED**. Any further scope expansion requires separate authorization.
- PAPER policy-update behavior: **APPROVED** with the exact qualifications in D1–D10.
- PAPER / RESEARCH ONLY; LIVE NO-GO.
- This milestone is documentation-only: no source/test changes, policy manager changes, persistence schema, historical pin updates, artifact rebuilds, research calculations, execution controls, commits, or pushes.

## Preservation record

Before review, branch was `codex/production-hardening-next`, HEAD was `501014b59ce2d325846eb751ea2d407a42f5a49f`, with **0 staged**, **61 unstaged tracked**, and **47 untracked** files. Tracked diffs and untracked inventory plus SHA-256 hashes were captured outside the repository:

`C:\Users\Admin\Projects\quantengine-baseline-logs\paper-policy-owner-decisions-20261122-134208-603\`

The only intended addition for this milestone is this register and the required strict-manifest update. No tests were run. No commit or push was made.


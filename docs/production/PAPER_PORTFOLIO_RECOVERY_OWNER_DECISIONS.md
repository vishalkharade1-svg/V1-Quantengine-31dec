# PAPER Portfolio Recovery — Owner Decision Record

**Status:** PR1–PR4 APPROVED WITH OPEN IMPLEMENTATION DETAILS; PR5–PR10 UNDECIDED  
**Purpose:** Prepare the owner review required by `PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md`  
**Implementation:** NOT AUTHORIZED BY THIS RECORD  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Runtime-policy identity:** NOT APPROVED

This record converts the design's unresolved product and architecture choices into explicit decisions. “Recommended default” is a technical recommendation only. PR1 and PR3 were explicitly approved earlier on 2026-11-23. The owner subsequently approved the PR1 same-account strategy clarification and the PR2/PR4 architecture and lifecycle recommendations on 2026-11-23. PR5–PR10 remain undecided. Approved directions do not settle the open parameters listed below and do not authorize implementation, tests, release, or live execution.

## Decision register

| ID | Decision | Alternatives and consequences | Recommended default | Dependencies | Owner approval |
|---|---|---|---|---|---|
| PR1 | What is the shared portfolio boundary? | **One configured PAPER portfolio/account namespace**: all its instruments share one initial-capital balance, available-capital calculation, portfolio risk budget, reservation ledger, realized P&L ledger, and recovery/reconciliation barrier. **Per strategy/timeframe portfolios**: separate budgets and databases; requires the owner to define whether same-account exposure may be double allocated. **Per process session**: simplest but does not identify restart/backup continuity and risks opening a fresh budget against existing Trades. | **Owner-approved:** one shared PAPER portfolio across configured instruments; all strategies using the same configured PAPER account share its budget unless a separate portfolio is explicitly created and approved. The stable non-secret namespace must be independent of display symbol and process lifetime. Do not derive separate capital namespaces silently from strategy, symbol, or timeframe. | Approval covers the shared configured-instrument boundary and same-account strategy sharing. A stable identifier, approved sub-budget process, duplicate-identity controls, schema keys, store path, startup discovery, and migration still require design. | `APPROVED` |
| PR2 | What portfolio risk model architecture governs the portfolio? | **`PortfolioRiskManager` unchanged** preserves its risk-gate semantics but lacks shared-capital reservations. **`PortfolioState` unchanged** provides shared-capital reservations but uses different risk units and limit behavior. **One explicit contract with a single reservation authority** can use `PortfolioState` concepts for shared capital/reservations while explicitly preserving selected risk constraints; it must not keep two independent ledgers. | **Owner-approved direction:** define one explicit portfolio risk contract with one atomic reservation authority, using `PortfolioState` as a conceptual starting point for capital/reservations and explicitly carrying forward selected risk constraints. Neither existing class is adopted unchanged; no silent semantic conversion. Exact limits, units, currency, and accounting inputs remain open. | PR1, PR3, PR4, PR5. Implementation details depend on PR3 accounting clarifications and PR5 authority topology. | `APPROVED — DIRECTION; PARAMETERS OPEN` |
| PR3 | What account/equity and P&L basis does the shared portfolio use? | **Portfolio starting basis + portfolio-wide realized net P&L**: needs one persisted basis and exactly-once close events. **Sum of per-instrument Accounts**: risks multiplying starting balances and requires a rule for duplicated initial capital. **Equity including unrealized P&L**: requires valuation timing and consistency rules. Daily/weekly limits additionally need explicit timezone and rollover. | **Owner-approved:** ₹2,000 INR initial total capital; 100% realized net profit becomes reusable after authoritative close reconciliation; realized losses are deducted after the same reconciliation; unrealized profit is excluded from reusable capital. Accounting capital remains distinct from deployable risk capital. No cost values or risk-model behavior are selected by this approval. | Approved accounting basis and realized-P&L treatment must be implemented only after PR2 selects/reviews a risk model against these semantics. Remaining accounting details below must be resolved before a complete capacity implementation. | `APPROVED` |
| PR4 | When does a reservation become capacity-consuming, and how do refusals release it? | **Reserve only after all deterministic route checks** reduces phantom holds but still needs atomic check-plus-reserve and a clear fill boundary. **Reserve before fill attempt** protects capacity across the attempt but every normal no-fill refusal must atomically cancel; ambiguous outcome remains unresolved. **No reservation model** is incompatible with configured shared caps. | **Owner-approved lifecycle direction:** complete deterministic checks first where possible; atomically create a uniquely linked `HELD` reservation before the same-candle fill attempt; atomically terminalize and cancel on a proven normal no-fill refusal; retain an unresolved hold and block on ambiguous outcome; atomically link a successful fill/Trade; release and book net P&L exactly once only with authoritative close reconciliation. No automatic retry. | PR2, PR3, PR5. Exact error/refusal classification, persisted transitions, and transaction protocol require design under the chosen PR2/PR5 contract. | `APPROVED — SEMANTICS; IMPLEMENTATION DETAILS OPEN` |
| PR5 | Which persistence topology is authoritative? | **One portfolio-scoped lifecycle DB** can transactionally own reservations, decisions/orders, Trades/positions, shared accounting and checkpoints. **Portfolio DB + per-instrument authoritative DBs** needs a saga/outbox and global blocking during split states; no cross-file atomic commit. **Rebuild from per-instrument records** cannot prove global completeness or current portfolio configuration from current evidence. | One portfolio-scoped SQLite authority for all coordinated realtime PAPER state. Instrument DBs, if retained, are rebuildable projections tagged with the source sequence. | PR1–PR4; platform/failure contract PR7. | `UNDECIDED` |
| PR6 | What happens to legacy open Trades without reservation provenance? | **Continue after deterministic reconstruction** requires complete stores, known portfolio config/history, and evidence-backed unique links; current data does not meet this. **Remain blocked for operator resolution** preserves the current fail-closed contract. **Explicit migration** requires a separately approved evidence standard and per-record authorization. | Keep startup blocked. Permit a separately reviewed, evidence-backed migration only after full store discovery and explicit owner/operator authorization. Never auto-create or release a reservation. | PR1–PR5; migration and operator procedure. | `UNDECIDED` |
| PR7 | What concurrency and process ownership contract applies? | **Single process/single writer** is simpler but startup must prevent a second engine from using the same portfolio DB. **Multiple writers** requires database-level serialized cap checks, idempotency, locking and contention behavior. | Require one active writer per portfolio initially, enforced by an explicit process lock; still perform cap check plus reservation write atomically in the database. Treat unsupported second writer as blocked. | PR1, PR5; determines acceptance tests. | `UNDECIDED` |
| PR8 | What durability/platform guarantee is required? | **Process-crash recovery** requires transaction boundary tests and reopen/replay evidence. **OS-crash/power-loss recovery** requires a named platform/filesystem/storage contract and separate fault testing. | Require tested process-crash and mid-write recovery. Make no OS-crash or power-loss claim until a separate supported-platform evidence package exists. | PR5, PR7; blocks any durability claim. | `UNDECIDED` |
| PR9 | Who may resolve conflicts and what evidence is required? | **Remain permanently fail-closed pending offline engineering** has no in-product resolution path. **Authorized operator workflow** can resume only from independently verified evidence and requires immutable audit records. **Automatic merge/release/reconstruction** risks hiding conflicting state and is not acceptable under current D7 semantics. | Keep the system blocked. Design an authorized workflow that displays original evidence, requires explicit action/reason, preserves pre-resolution records and reruns all global invariants before resume. No automatic repair. | PR5–PR8; D7; separate operator-tool authorization. | `UNDECIDED` |
| PR10 | What retention applies to reservation and resolution events? | **Retain while active/unresolved, then archive under a fixed owner-approved period** supports recovery and audit. **Indefinite retention** simplifies evidence continuity but needs storage/privacy policy. **Time-based deletion without reference checks** can break recovery links. | Retain every active/unresolved reference; archive only after all lifecycle references close and an owner-approved duration elapses. Do not invent a duration or delete referenced events. | PR5, PR9; D9 owner retention decision. | `UNDECIDED` |

## Owner-approved positions — recorded 2026-11-23

The owner explicitly approved the PR1 and PR3 choices below, then approved the PR1 same-account strategy clarification and PR2/PR4 recommendations summarized in the register. These approvals do not approve a portfolio identifier, schema, runtime behavior, implementation, tests, or release. The remaining PR3 accounting details and PR2 risk parameters below remain open.

| Item | Proposed value | Formal approval |
|---|---|---|
| Initial capital | ₹2,000 INR total | `APPROVED` |
| Portfolio boundary | One shared portfolio across all configured instruments | `APPROVED` |
| Realized net profit reuse | 100%, after authoritative completed-close reconciliation | `APPROVED` |
| Realized losses | Deduct after authoritative completed-close reconciliation | `APPROVED` |
| Unrealized profit reuse | Excluded | `APPROVED` |

### PR1 — approved shared portfolio boundary

- One shared PAPER portfolio covers all configured instruments.
- Initial total portfolio capital is **₹2,000 INR**. It is one total amount, not ₹2,000 per instrument, strategy, or timeframe. For example, five instruments in this portfolio do not each receive an independent ₹2,000 balance.
- All participating instruments share one initial-capital balance, available-capital calculation, portfolio-wide risk budget, reservation ledger, realized P&L ledger, and recovery/reconciliation barrier.
- The portfolio namespace must remain stable across process restarts and must not derive from a display symbol or process lifetime.

All strategies using the same configured PAPER account share the same budget unless a separate portfolio is explicitly created and approved. This clarification was approved by the owner on 2026-11-23. Still undecided: the stable non-secret portfolio identifier; whether an explicitly approved strategy sub-budget is permitted; and how duplicate identities or accidental budget duplication are prevented. Do not silently use strategy, symbol, or timeframe as a separate capital namespace.

### PR2 — approved architecture direction

The owner approved the recommendation to define one explicit portfolio risk contract with a single atomic reservation authority, using `PortfolioState` as the conceptual starting point for shared capital and reservations while explicitly preserving selected risk constraints. Neither `PortfolioState` nor `PortfolioRiskManager` is approved unchanged, and two independent ledgers are not approved. The following remain unresolved before the detailed model can be implemented: risk units and caps; which existing constraints carry forward; deployed capital versus risk reservation amounts; currency/FX basis; shared risk windows; local Account projection semantics; and how approved PR3 accounting inputs feed capacity. This is approval of an architecture direction, not implementation authorization.

### PR4 — approved reservation lifecycle direction

- Complete deterministic non-mutating checks before reservation where possible.
- Atomically create a uniquely linked `HELD` reservation before the one same-candle fill attempt.
- For a proven normal no-fill refusal, terminalize the order and cancel that exact reservation atomically.
- For an ambiguous fill, exception, or unknown commit outcome, retain an unresolved hold and block new decisions/fills for the affected shared portfolio; never retry automatically.
- On successful fill, link the fill and Trade to the reservation and transition it exactly once.
- On close, book net realized P&L exactly once and release the matching reservation only after authoritative close reconciliation.
- On restart, validate the complete shared portfolio before enabling any member runtime.

The owner approved these lifecycle semantics on 2026-11-23. Exact refusal/error classification, transition schema, database transaction design, and operator resolution remain architecture details; PR5 remains undecided. This approval does not authorize implementation.

### PR3 — approved accounting basis and profit/loss treatment

The approved accounting relationship is:

`Portfolio Capital = Initial Capital + Cumulative Realized Net P&L - Withdrawals`

For this decision, Initial Capital is ₹2,000 INR. Realized Net P&L means gross realized trade P&L less all applicable configured costs. No brokerage, tax, exchange-cost, slippage, or other cost amounts are specified here; the existing configured cost model is subject to future review.

- **Profit reuse:** 100% of realized net profit becomes eligible for subsequent PAPER decisions only after (1) the Trade has an authoritative completed-close state, (2) the close event and accounting effect are durably recorded, (3) applicable configured costs are accounted for, (4) the portfolio ledger has reconciled the close, and (5) any associated reservation release is validated.
- **Loss treatment:** realized net losses reduce shared portfolio capital immediately after authoritative close reconciliation, under the same accounting process. A loss is not isolated to an instrument-local balance while shared portfolio capital remains unchanged, and it is never booked twice.
- “Immediately” means only after all the above authoritative commit and consistency conditions succeed. Displayed profit, pending or partial close, uncertain fill, or unresolved lifecycle conflict does not increase available capital. A loss likewise does not alter the shared balance until its authoritative close reconciliation succeeds.
- Unrealized or temporary mark-to-market profit is excluded from reusable capital. Whether unrealized valuation may affect risk calculations without becoming reusable capital remains undecided.
- Duplicate close events must be idempotently rejected or recognized without duplicate accounting. Open Trade reservations continue to constrain available risk capacity; releasing a reservation does not itself create profit. Profit reuse does not override risk limits, lot-size constraints, or existing decision gates. The proposal implies no borrowing or leverage; the engine may reject a trade when minimum eligible contract exposure exceeds available capacity. Any accounting or reservation conflict blocks new PAPER decisions until reconciliation.
- Accounting capital is not the same as deployable risk capital. The risk model independently determines permitted exposure and reservation capacity; ₹2,000 or later accounting capital must not be interpreted as permission to risk the full amount on one trade. PR2's architecture direction is approved, but its risk parameters remain open and must be reviewed against this approved accounting basis before migration. Preserve current behavior pending separate implementation authorization.
- The proposed formula subtracts withdrawals, but whether withdrawals are supported and whether deposits or withdrawals require separately audited events remain undecided.

Still undecided:

1. Whether withdrawals are supported.
2. Whether unrealized P&L is excluded from available capital.
3. Whether unrealized valuation may affect risk calculations without becoming reusable capital.
4. Commission, brokerage, taxes, exchange charges, slippage, and other cost treatment.
5. Exactly-once close-event and P&L-booking semantics.
6. Partial-fill and partial-close treatment.
7. Daily and weekly loss-limit timezone and rollover semantics.
8. Whether initial capital can change after portfolio initialization.
9. Whether authorized deposits or withdrawals require a separately audited event.

### Illustrative accounting example (not a forecast)

| Event | Net P&L | Portfolio accounting capital |
|---|---:|---:|
| Initial capital | — | ₹2,000 |
| Trade A closes | +₹150 | ₹2,150 |
| Trade B closes | +₹100 | ₹2,250 |
| Trade C closes | -₹80 | ₹2,170 |

The example illustrates full realized net profit reuse after authoritative reconciliation and immediate realized loss deduction under the proposed accounting process. It is not a performance forecast or evidence of a trading edge, and it does not imply that all accounting capital may be risked on the next trade.

## Recommended review order

1. PR1 shared instrument and same-account strategy boundary is approved; document the stable identifier and any sub-budget mechanism in architecture.
2. PR2 architecture direction and PR3 capital/P&L headline semantics are approved; resolve the remaining risk-model parameters and PR3 accounting details together.
3. PR4 reservation lifecycle semantics are approved; specify exact refusal classification, transition persistence, and atomicity under PR5.
4. Resolve PR5 authoritative persistence topology. A portfolio-scoped SQLite authority remains a technical recommendation only.
5. Resolve PR6 legacy open-Trade migration.
6. Resolve PR7 concurrency and PR8 durability.
7. Resolve PR9 conflict-resolution authority.
8. Resolve PR10 retention.
9. Review the recovery design against all recorded decisions.
10. Obtain **separate implementation authorization** after design acceptance. Decision approval alone does not authorize code changes. Test acceptance and release authorization are separate gates.

The accounting basis and selected risk model must be agreed before implementing shared reservation capacity or portfolio recovery.

## Approval ledger

| Decision ID | Status | Approver | Approval date | Rationale/reference |
|---|---|---|---|---|
| PR1 | `APPROVED` | Owner | 2026-11-23 | Explicit owner approvals: “pr1 and pr3 approved” and later “i approve all suggetions”; includes the shared configured-instrument boundary and all strategies on the same configured PAPER account sharing one budget unless a separate portfolio is created and approved. |
| PR3 | `APPROVED` | Owner | 2026-11-23 | Explicit owner message: “pr1 and pr3 approved”; covers ₹2,000 INR initial total capital, 100% realized net profit reuse after authoritative close reconciliation, realized loss deduction after reconciliation, and exclusion of unrealized profit from reusable capital. Remaining accounting details remain open. |
| PR2 | `APPROVED — DIRECTION; PARAMETERS OPEN` | Owner | 2026-11-23 | Explicit owner message: “i approve all suggetions”; approves one explicit risk contract and atomic reservation authority, `PortfolioState` concepts as the starting point, explicit preservation of selected constraints, and no unchanged class or dual-ledger adoption. Risk parameters remain open. |
| PR4 | `APPROVED — SEMANTICS; IMPLEMENTATION DETAILS OPEN` | Owner | 2026-11-23 | Explicit owner message: “i approve all suggetions”; approves the linked HELD reservation, same-candle attempt, atomic normal no-fill cancellation, unresolved hold on ambiguity, exactly-once fill/close linkage and global recovery barrier described above. |
| PR5–PR10 | `UNDECIDED` | `UNASSIGNED` | `UNRECORDED` | Pending explicit owner review |

## Hard constraints pending decisions

- Existing open-Trade recovery with an external portfolio callback continues to fail closed.
- Any missing, unavailable, stale, corrupt, duplicated, orphaned, or conflicting instrument/portfolio evidence blocks the entire shared portfolio; no partial activation.
- No automatic reservation creation, release, merge, current-policy substitution, or timestamp/amount inference.
- Existing uncommitted source/tests, historical identity pins, and research artifacts remain unchanged.
- This document does not approve an identity schema, persistence schema, implementation, release, or live execution.

**PAPER / RESEARCH ONLY — LIVE NO-GO.**  
**Runtime-policy identity remains NOT APPROVED.**  
**Policy/reservation recovery implementation remains NOT AUTHORIZED.**

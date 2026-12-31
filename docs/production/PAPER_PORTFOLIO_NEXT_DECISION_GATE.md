# PAPER Portfolio Next Decision Gate

**Date:** 2026-11-23  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Implementation:** NOT AUTHORIZED  
**Runtime-policy identity:** NOT APPROVED  
**Canonical records:** [owner decision register](PAPER_PORTFOLIO_RECOVERY_OWNER_DECISIONS.md), [PR2/PR4 preparation](PAPER_PORTFOLIO_PR2_PR4_DECISION_PREPARATION.md), [reservation recovery design](PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md), and [current state audit](QUANTENGINE_CURRENT_STATE_AUDIT.md).

## Purpose

List the remaining owner and architecture gates before a shared PAPER portfolio implementation can be authorized. This document does not select unanswered parameters or change approval status.

## Existing owner decisions

| Decision | Recorded status | Scope and remaining limit |
|---|---|---|
| PR1 — shared portfolio boundary | APPROVED | One shared PAPER portfolio across configured instruments; strategies on the same configured PAPER account share the budget unless a separately approved portfolio exists. Stable identifier/schema remains design work. |
| PR2 — risk contract direction | APPROVED — DIRECTION; PARAMETERS OPEN | One explicit contract and atomic reservation authority; neither existing manager is adopted unchanged. Risk units, limit values, equity basis, currency, and account-projection rules remain unresolved. |
| PR3 — accounting headline | APPROVED | ₹2,000 total initial capital; realized net profit reusable after authoritative completed-close reconciliation; realized loss deducted after reconciliation; unrealized profit excluded from reusable capital. Detailed booking and cost rules remain unresolved. |
| PR4 — reservation lifecycle direction | APPROVED — SEMANTICS; IMPLEMENTATION DETAILS OPEN | Deterministic checks first; unique HELD reservation before same-candle attempt; cancel only on proven no-fill; ambiguous result remains unresolved/held; fill and close accounting link exactly once; no automatic retry. Exact error mapping/transaction semantics remain unresolved. |
| PR5 — authoritative persistence topology | UNDECIDED | Portfolio-scoped SQLite is a technical recommendation only. Owner selection is required before any concrete authority topology is adopted. |
| PR6–PR10 | UNDECIDED | Legacy Trade migration, writer/process ownership, durability scope, operator resolution, and retention still require explicit decisions. |

## PR2 owner parameter gate

For every parameter below, the owner decision must state a value, unit, calculation basis, scope, and whether it changes after realized P&L. Until then, it is **UNRESOLVED — OWNER DECISION REQUIRED**.

| Parameter | Decision required | Required evidence/context |
|---|---|---|
| `MAX_PORTFOLIO_RISK=0.03` | Is 0.03 a fraction of initial ₹2,000, reconciled portfolio equity, or another basis? | Persist exact selected basis and equity snapshot used for the decision. |
| ₹60 illustrative cap | Only if 3% of ₹2,000 is selected, does the owner approve ₹60 as an initial aggregate risk ceiling? | This arithmetic is not an approved parameter until explicitly selected. |
| Risk / notional / margin | Which quantities are separately capped and reserved? | Define risk amount, deployed/notional amount, and margin in native and portfolio currency. |
| Capacity after P&L | Does realized net P&L change limits, only available capital, or both? | Tie to PR3 booking and reservation reconciliation. |
| Unrealized P&L | Do unrealized losses affect risk eligibility even though unrealized gains are not reusable capital? | Define valuation source, timestamp, stale-data behavior, and failure response. |
| Concurrent positions | Maximum count portfolio-wide and any separate per-instrument/per-strategy cap. | One cross-instrument count source and open-position definition. |
| Aggregate/per-instrument exposure | Maximum notional/deployed capital by portfolio and instrument. | Units, aggregation, concentration and contract multiplier treatment. |
| Directional exposure | Net and/or gross exposure rules. | Direction and hedge/offset semantics. |
| Correlation groups | Whether limits apply; group membership and update authority. | Versioned group assignment and missing-correlation behavior. |
| Daily/weekly losses | Values, realized/unrealized inclusion, reset boundary and timezone. | Session calendar, holiday and daylight-saving treatment. |
| Currency/FX | Source, conversion timestamp, precision, stale/missing behavior. | Native instrument currency and INR valuation provenance. |
| Strategy/timeframe scope | Confirm common limits across all strategies sharing PR1 portfolio. | Separate sub-budget only by explicit portfolio creation/approval. |
| `PortfolioRiskManager` controls | Which count, exposure, direction, correlation and loss controls are retained? | Existing fields do not constitute approval. Document units and changed semantics. |
| `PortfolioState` concepts | Which shared equity, available/reserved, and reservation concepts are used? | Existing absolute-risk/notional semantics are not presumed correct unchanged. |
| Local `Account` | Reporting projection only, or any remaining eligibility authority? | Prevent local account summation from duplicating shared starting capital. |

**Illustration only:** if the owner chooses 3% of initial capital, `0.03 × ₹2,000 = ₹60`. This does not establish what is reserved, whether exposure may exceed ₹60, or whether the limit changes after P&L.

## PR3 accounting details gate

Approved headline formula: `Portfolio Capital = Initial Capital + Cumulative Realized Net P&L - Withdrawals`.

The following details remain open and must be resolved before accounting implementation:

1. Evidence and calculation of gross realized P&L; point value, multiplier, quantity, currency and rounding.
2. Commission, brokerage, taxes, exchange/regulatory charges, spread, slippage and funding; no values are invented here.
3. Net P&L definition and whether each cost is captured once across fill and close events.
4. Partial fills, partial closes, multiple close events and trade aggregation.
5. Exactly-once close operation identity, deduplication and unknown commit resolution.
6. Reservation release timing relative to authoritative close and accounting commit.
7. Unrealized valuation source/failure handling and whether losses can reduce eligibility.
8. Accounting capital versus available, reserved, deployed, margin, and risk capacity.
9. Daily/weekly loss windows, timezone, market calendar and reset boundary.
10. Withdrawals, deposits and separately audited external-capital events; no deposits are implied by the approved formula.
11. Initial-capital amendment policy after initialization.
12. FX source, time, precision and unavailable/stale behavior.
13. Local per-instrument `Account` reconciliation without summing its starting balances as independent portfolio capital.

The full row-by-row evidence/test register remains in the canonical PR2/PR4 preparation document. No local `Account` or reservation release may independently create realized profit. ₹2,000 must not be multiplied by instrument, strategy, or timeframe.

## PR4 exact outcome gate

The lifecycle direction is approved; exact evidence classification is not complete. The minimum target classifications are:

| Evidence | Required target result | Owner/architecture closure needed |
|---|---|---|
| Deterministic validation fails before hold | No reservation; terminal refusal | Define validation order and which checks are deterministic. |
| Capacity decline | No reservation; terminal decline | Define atomic capacity-check/reserve boundary. |
| Reservation transaction definitely rolls back | No held reservation; inspect operation result | Define how rollback certainty is established. |
| Reservation commit is unknown | UNRESOLVED; hold capacity and block | Define read-only operation-ID lookup and unresolved recovery. |
| Simulator/provider proves normal no-fill | REJECTED and exact reservation CANCELLED atomically | Exact evidence/error mapping remains **UNRESOLVED — IMPLEMENTATION BLOCKER**. |
| Later route gate refuses after hold | REJECTED plus exact cancellation in one authority transaction | Specify every downstream gate and stable reservation link. |
| Fill is confirmed and persisted | FILLED; Trade and reservation link to ACTIVE state once | Define confirmed fill evidence and transaction scope. |
| Fill result ambiguous/exception after possible fill | UNRESOLVED; retain hold; block; no retry | Unknown outcomes never imply no-fill. |
| Close confirmed and reconciled | Close, net P&L booking, and reservation release exactly once | Define authoritative close predicate and cost completeness. |
| Close commit unknown | UNRESOLVED; inspect operation ID; no duplicate booking | Define transaction recovery and replay semantics. |
| Exact duplicate operation and payload | Idempotent acknowledgment only | Define canonical payload equality. |
| Same operation ID with different payload or wrong prior state | Conflict; preserve evidence and block | Define conflict/operator path. |

Do not turn generic timeout, exception, or adapter error into a no-fill result absent verified provider/simulator semantics.

## PR5–PR10 gate

- **PR5:** owner must choose persistence authority. One portfolio-scoped SQLite database is recommended, not selected. Any retained per-instrument store must be explicitly non-authoritative projection or use an approved saga/outbox. SQLite does not provide cross-database atomic commit.
- **PR6:** define legacy open Trade migration and what evidence authorizes any per-record reconciliation. Current behavior remains fail-closed where portfolio provenance is missing.
- **PR7:** define one-writer/multi-writer ownership, exclusion lock, and concurrency tests.
- **PR8:** require process-crash/mid-write evidence; OS-crash and power-loss claims require separate named platform/storage evidence.
- **PR9:** define operator identity, permitted actions, evidence display, approval/audit and resume predicate. No automatic merge, release, or repair.
- **PR10:** define owner-approved retention duration, active-reference rules and archive integrity. No duration is assumed.

## Minimum authorization sequence

1. Owner resolves PR2 parameter register and PR3 accounting details together.
2. Owner/architecture review resolves exact PR4 outcome evidence and transaction requirements.
3. Owner explicitly resolves PR5 topology.
4. Resolve PR6–PR10 as required by the selected topology and risk boundary.
5. Review an implementation blueprint and acceptance matrix against every approved choice.
6. Obtain separate, explicit implementation authorization. Approval of semantics alone is not implementation authorization.
7. Complete tests and owner test acceptance; release authorization remains a separate later gate.

Until these gates are met, no portfolio recovery implementation, schema migration, or operator tooling is authorized. **PR5–PR10 remain UNDECIDED.**

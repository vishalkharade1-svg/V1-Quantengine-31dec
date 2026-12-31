# PAPER Portfolio PR2 and PR4 Decision Preparation

**Purpose:** Evidence-backed, documentation-only preparation for owner decisions PR2 (portfolio risk model) and PR4 (reservation lifecycle).  
**Repository state reviewed:** `codex/production-hardening-next` at `501014b59ce2d325846eb751ea2d407a42f5a49f`; extensive pre-existing uncommitted work was preserved.  
**Owner decisions:** PR1 and PR3 are approved; PR2 architecture direction and PR4 lifecycle semantics are approved with open details. PR5 remains `UNDECIDED`. See `PAPER_PORTFOLIO_RECOVERY_OWNER_DECISIONS.md` for the approval ledger.  
**Implementation:** NOT AUTHORIZED.  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO.

## Executive findings

1. The canonical `main.py` PAPER startup calls `build_paper_engine()` without a `portfolio_manager` or `portfolio_state`. `RealTimeEngine` therefore constructs a default `PortfolioRiskManager()` with no caps and leaves `portfolio_state` unset. This default object does not enforce the approved shared ₹2,000 capital budget.
2. `risk_settings.STARTING_BALANCE` is ₹2,000, but `RealTimeEngine._reconcile()` constructs an independent `PaperRuntime` and `Account` for each instrument using that same starting balance. `RealTimeEngine.performance()` sums each runtime's starting balance. Five instruments therefore begin with five local ₹2,000 account bases in the current implementation; this is not one shared ₹2,000 portfolio and is not evidence that the PR1/PR3 decisions have been implemented.
3. `PortfolioRiskManager` provides portfolio risk/exposure gates when configured, but it is not a capital reservation ledger. The current default constructor does not receive the configured `MAX_PORTFOLIO_RISK` value. Its state is in memory and keyed by display symbol.
4. `PortfolioState`/`SharedCapital` provide explicit shared-capital accounting and reservation buckets when explicitly injected. Their current `can_accept()` then `reserve()` path is not atomic or locked, and their defaults do not materialize the approved ₹2,000 basis. They are not persisted or linked durably to PAPER Trade identities.
5. The configured real-time path reserves in `RealTimeEngine._portfolio_gate()` before later `BrokerEngine._route()` validation checks. A later normal refusal is terminalized by the PAPER lifecycle coordinator, but the route does not cancel the reservation. This can leave risk/capital reserved for a rejected order.
6. Close handling calls the in-memory portfolio-release callback before the per-instrument lifecycle store commits the completed Trade/account snapshot. Those writes are not one transaction. Recovery with an open Trade and an external portfolio-release callback currently fails closed because the reservation cannot be restored.
7. There is no demonstrated guarantee that simultaneous instrument callbacks serialize the shared-capital check and reservation. Subscription workers call their candle callback directly; the per-instrument lifecycle lock does not protect the shared portfolio object across runtimes. Oversubscription is a code-grounded concurrency risk, not a race reproduced in this documentation-only review.

**Owner-approved direction:** do not select either existing class unchanged as the complete shared portfolio authority. Define one explicit portfolio risk contract with a single atomic reservation authority, using `PortfolioState` concepts as the starting point for shared capacity and reservations while explicitly preserving selected risk constraints. Do not run two independent ledgers or silently migrate units, limits, or realized-P&L semantics. The owner also approved the PR4 lifecycle direction below. Detailed parameters and PR5 persistence authority remain prerequisites to implementation and recovery claims.

## Scope and evidence reviewed

Inspected current implementation and relevant existing tests/design records:

- `main.py`: PAPER mode startup and arguments passed to `build_paper_engine()`.
- `config/risk_settings.py`: `STARTING_BALANCE`, `MAX_TOTAL_EXPOSURE_PCT`, and `MAX_PORTFOLIO_RISK`.
- `core/runtime/paper_main.py`: `build_paper_engine()` arguments and `RealTimeEngine` construction.
- `core/runtime/realtime_engine.py`: `RealTimeEngine.__init__`, `_reconcile`, `_portfolio_gate`, `_portfolio_release`, `performance`.
- `core/runtime/paper_runtime.py`: per-instrument runtime and account construction.
- `core/live/broker_engine.py`: `_route`, `_book_closed`, `run_candle`.
- `core/runtime/paper_lifecycle_coordinator.py`: `restore`, `before_route`, `after_route`, `after_candle`, `on_error`.
- `core/risk/portfolio.py`: `PortfolioRiskManager.order_allows`, `_allows`, `register_open`, `_register`, `release_closed`, `_release`.
- `core/risk/portfolio_state.py`: `CapitalCandidate`, `PortfolioState.can_accept`, `reserve`, `release`, `cancel`.
- `core/risk/capital.py`: `SharedCapital.can_reserve`, `reserve`, `release`, `cancel`.
- `core/risk/allocator.py`: `CapitalAllocator.allocate`, `release`, `cancel`.
- `data/realtime/stream_worker.py`: `SubscriptionWorker._on_candle` callback dispatch.
- `tests/test_portfolio_capital_8b.py`, `tests/test_portfolio_manager.py`, `tests/test_portfolio_contract.py`, `tests/test_paper_runtime_h3_lifecycle.py`.
- `docs/production/PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md`, `PAPER_RUNTIME_H3_IMPLEMENTATION.md`, and `PAPER_POLICY_LIFECYCLE_ADVERSARIAL_AUDIT.md`.

No application tests were run; this milestone is documentation-only. Findings below distinguish direct code facts from inferred risks and recommendations.

## Current PAPER runtime and risk authority

### Actual startup path

`main.py` calls `build_paper_engine(lifecycle_store_dir=...)` and does not pass a portfolio manager/state. `build_paper_engine()` forwards the optional parameters as received. `RealTimeEngine.__init__()` constructs `PortfolioRiskManager()` with no arguments when the manager is absent and stores the optional state as `None`.

During `RealTimeEngine._reconcile()`, each instrument gets its own `PaperRuntime` and local `Account(starting_balance=...)`. `risk_settings.STARTING_BALANCE` currently equals 2,000. The global `performance()` view sums starting balances across active runtimes. Thus the current account objects and aggregate report are per-instrument/accounting surfaces, not the approved one-shared-portfolio accounting ledger.

### Risk model comparison

| Property | `PortfolioRiskManager` | `PortfolioState` + `SharedCapital` |
|---|---|---|
| Main purpose | Aggregate portfolio risk, position count, exposure, direction/correlation, and daily loss gates. | Shared available/reserved capital, risk/exposure limits, and reservation lifecycle. |
| Runtime default | Constructed with no arguments in canonical `RealTimeEngine`; caps are neutral/disabled. | Not constructed by the canonical builder; must be explicitly injected. |
| Initial basis | Optional equity; absent basis means equity follows realized P&L and starts at zero. | Optional capital/equity; absent basis gives zero available capital. No automatic ₹2,000 binding. |
| Reservation identity | `open_by_symbol`; no stable reservation ID. Repeated registration aggregates on symbol. | In-memory `res-N` IDs and reservation rows; `_reservation_by_symbol` separately maps symbols to IDs. IDs and mapping are process-local. |
| Capacity | Does not calculate reserved/available capital. | `available_capital = max(0, deployment_cap - reserved_capital)`; capital is checked against candidate notional. |
| Risk units | `max_portfolio_risk <= 1` is treated as a fraction of equity when equity is positive; values greater than 1 retain legacy absolute-risk semantics. Config includes `MAX_PORTFOLIO_RISK = 0.03`, but canonical `PortfolioRiskManager()` is not passed it. | `max_portfolio_risk` is an absolute risk amount. Percentage exposure/directional/correlation constraints are separate settings. |
| Release | `release_closed()` removes the whole symbol aggregate and books P&L in memory. | `release(id, pnl)` removes a reservation and books P&L in memory; missing IDs are silently popped/no-op. |
| Concurrency | Gate and registration are separate calls without an observed shared lock. | `can_accept()` and `reserve()` are separate calls without an observed shared lock; `CapitalAllocator.allocate()` sequences a batch but is not used by the real-time gate path. |
| Persistence/recovery | In-memory only in this path. | In-memory only in this path; no durable reference from Trade/order to reservation. H3 restore refuses an open Trade when an external release callback exists. |

These classes are not semantically interchangeable. Choosing one by class name alone would leave important parts of approved PR1/PR3 unsupported or change risk units and capacity behavior.

## Concurrent decisions and common-budget risk

The `PortfolioState` real-time gate performs `can_accept(candidate)` and then `reserve(candidate)`. Both are individually unsynchronized, and `reserve()` explicitly assumes a prior successful decision. The `PortfolioRiskManager` path likewise performs `order_allows(order)` then `register_open(order)` in separate calls. No portfolio-wide lock or database transaction surrounds either pair.

Each `SubscriptionWorker` invokes its candle callback directly. The transport is shared across workers, but no callback serialization contract is established in the inspected code. `PaperRuntimeLifecycle._lock` is per runtime/store instance; it does not serialize calls from different instruments against the shared portfolio object. Therefore, two instruments can both inspect the same remaining capacity and then both register/reserve against the stale pre-update view if callbacks overlap. Exact oversubscription is a supported code-grounded risk; it was not dynamically reproduced because tests were not run.

**Required invariant for any future selected model:** capacity check and reservation creation must be one serialized operation against one authoritative shared portfolio state. A deterministic two-instrument barrier test must force both candidates to reach the check together and demonstrate that at most the capacity-eligible set succeeds.

## Reservation and order lifecycle findings

### Before fill

`BrokerEngine._route()` calls the portfolio gate before its later geometry, gross-R:R, post-cost, and executable-Trade checks. In the `PortfolioState` branch, `_portfolio_gate()` immediately creates a capital/risk reservation and stores its ID by symbol. In the manager branch, it immediately registers risk/notional against the symbol.

If a later route validation returns early, no portfolio cancellation/release is called on that return path. `PaperRuntimeLifecycle.after_route()` can terminalize a still-pending order as `REJECTED` and persist that terminal decision, but it has no reservation ID and does not invoke the portfolio cancellation callback. This is a concrete lifecycle ordering gap: normal rejection can coexist with a retained in-memory reservation/exposure. Existing `PortfolioState.cancel()` can express a no-fill cancellation, but the canonical gate path does not currently wire it to all refusal outcomes.

### Fill or uncertain outcome

The successful PAPER route opens a Trade through `TradeSimulator`; Trade/order lifecycle persistence occurs in the Paper lifecycle coordinator's later route/candle steps. The portfolio reservation is in memory and is not transactionally bound to the stored decision/order/Trade. If a fill or SQLite commit outcome is uncertain, the lifecycle coordinator can mark/halt its local lifecycle, but there is no durable portfolio reservation event to prove whether capacity remains held or was consumed.

### Close and realized P&L

`BrokerEngine._book_closed()` adds the closed Trade to the per-instrument registry, books the local account P&L, and invokes `RealTimeEngine._portfolio_release()`. The lifecycle coordinator persists the Trade/account/candle state later through `after_candle()`. These operations are not one transaction. A crash or store error can leave the portfolio callback and instrument store on different sides of the close. Immediate PR3 profit reuse therefore cannot be claimed from current runtime wiring.

The portfolio release lookup is keyed by symbol. Missing mappings silently skip PortfolioState release; duplicate symbols across exchange/instrument namespaces can conflate ownership. `PortfolioRiskManager` also keys by display symbol and removes the complete symbol aggregate on close, which assumes at most one active Trade per symbol in that manager.

### Restart

Each `PaperRuntimeLifecycle` restores its instrument SQLite database independently. If an open Trade exists and the engine has a `portfolio_release` callback, `restore()` raises `LifecycleConflict` because it cannot prove the external reservation. This is correctly fail-closed but means the current architecture does not resume shared portfolio state. There is no all-instruments staging and publish barrier in the current coordinator.

## PR2 decision preparation — risk-model alternatives

### Option A: `PortfolioRiskManager` as the sole authority

**Advantages:** preserves the class's existing risk dimensions and documented fractional `MAX_PORTFOLIO_RISK` interpretation when properly configured; minimal conceptual change for risk-only callers.

**Gaps against approved PR1/PR3:** no explicit available-capital or reserved-capital calculation; no reservation IDs; symbol-only ownership; in-memory state; default runtime passes no caps or equity; close booking is not linked to authoritative Trade persistence. It cannot alone prove one ₹2,000 shared balance or safe profit reuse.

**Migration risk:** silently wiring settings into this class changes actual PAPER behavior because current canonical construction has neutral caps; using its running realized-P&L basis with zero equity would also produce different effective limits.

### Option B: `PortfolioState` as the sole authority unchanged

**Advantages:** has an explicit shared capital envelope and reserve/cancel/release vocabulary that maps naturally to PR1 and PR4; tests cover sequential multi-candidate allocation and basic lifecycle.

**Gaps:** no canonical ₹2,000 construction in runtime; `max_portfolio_risk` is absolute, unlike the configured 0.03 fraction semantics; it has no daily-loss window equivalent in the inspected state; reservation identities are in-memory and weakly linked; transition operations do not enforce that a reservation passed through the required state; no global concurrency lock or persistence.

**Migration risk:** adopting its defaults or mapping current config directly changes capacities and rejection behavior. Existing tests show intended standalone behavior, not end-to-end crash recovery or concurrent canonical runtime guarantees.

### Option C: one explicit portfolio contract with a single atomic reservation authority — owner-approved direction

**Advantages:** can represent the approved one-capital/one-ledger boundary and preserve chosen risk dimensions without making two independent state objects compete as authorities. A reservation can be tied to order, decision, Trade, policy/cost context, and exactly-once close accounting.

**Costs:** requires PR2 to settle risk units, cap derivation, treatment of notional versus risk capital, daily/weekly windows, correlation groups, symbols/instrument identity, and interaction with local `Account` state. PR4 and PR5 must then define reservation transitions and authoritative persistence. It is not achievable by simply passing both existing objects to `RealTimeEngine`.

**Owner-approved direction:** Option C, using `PortfolioState` concepts as a starting point for shared capital/reservations and explicitly carrying forward selected risk constraints. Neither existing class is approved unchanged, and this does not authorize implementing a silent merger. The risk-unit, currency, cap, daily/weekly window, and local Account questions below still require resolution before the architecture is complete.

### PR2 details still requiring owner/architecture resolution

1. Should the 3% `MAX_PORTFOLIO_RISK` fraction apply to the ₹2,000 accounting capital (initially ₹60 risk budget), and should that budget change only with reconciled realized net P&L?
2. What exactly is reserved: expected loss/risk amount, notional/deployed capital, margin, or separate amounts for more than one constraint?
3. Are `max_positions`, total notional, direction, correlation, per-instrument, and daily loss constraints all required in the shared portfolio contract? Which existing configured values and units apply?
4. Are risk budgets/correlation identities shared across strategies and timeframes within the approved portfolio boundary?
5. What currency is the portfolio ledger denominated in, and how are non-INR instrument values converted, if applicable? No portfolio-level currency-conversion operation was established in the inspected reservation path.
6. Which local per-instrument `Account` fields remain reporting projections, and which persisted portfolio values govern entry eligibility?
7. Must existing PAPER behavior remain neutral until a separate migration approval, or should future enablement begin only with an explicitly configured portfolio model? No runtime change is authorized by this review.

### PR2 portfolio risk parameter register

All rows below remain **UNRESOLVED — OWNER DECISION REQUIRED** unless explicitly marked as an already approved PR1/PR3 headline. Code facts describe present implementation only; they do not approve a runtime limit. The context and acceptance columns are proposed evidence requirements, not an implemented schema or approved identity format.

| Control | Purpose; current value/evidence | Unit and calculation basis requiring decision | Equity/capital basis and scope | Effect of realized P&L | Decision-context evidence required | Acceptance evidence required | Owner status |
|---|---|---|---|---|---|---|---|
| Initial shared basis (PR3 dependency) | Owner-approved ₹2,000 INR total across the shared portfolio; not per instrument or strategy. | INR accounting capital; not itself risk amount, notional, margin, or permission to deploy the full balance. | Portfolio-wide; strategy/symbol/timeframe do not create extra capital namespaces. | Realized net P&L changes accounting capital after authoritative close reconciliation under the approved headline rule. | Portfolio reference, approved starting-capital event/version, currency, source and sequence. | Multiple strategies/instruments cannot multiply the ₹2,000 basis; repeated startup does not reinitialize capital. | **APPROVED headline; detailed lifecycle open** |
| `MAX_PORTFOLIO_RISK` | `config/risk_settings.py` contains `0.03`; `PortfolioRiskManager` interprets a value `<=1` as a fraction of positive equity, but canonical `RealTimeEngine` constructs that manager without passing this setting. | If a fraction, candidate cap formula is `0.03 × selected equity basis`; do not coerce to 3 currency units or 0.03%. Whether portfolio risk means sum of per-Trade loss-at-stop, risk units, or another measure is unresolved. | Owner must select initial capital, reconciled accounting equity, or another basis; scope must be the single portfolio if used as the portfolio cap. | If reconciled equity is selected, cap may change after realized net P&L; frequency and floor/negative-equity handling are unresolved. | Limit value and unit, basis value and event sequence, each included reservation's risk amount and calculation inputs, config/version reference. | Boundary tests for fractions/absolute values, exact cap, just below/above cap, post-profit/loss behavior, and no silent unit conversion. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Illustrative 3% arithmetic | Example only: `0.03 × ₹2,000 = ₹60`. | ₹60 would be a risk cap only if 3% of initial ₹2,000 is selected and “risk” is defined in matching INR units. | Initial shared basis example only. | If reconciled equity is selected instead, later realized P&L changes the base according to a still-unresolved formula. | Example inputs must be labeled illustrative, with basis and unit visible. | Verify example arithmetic and test that examples are not silently read as configuration. | **NOT AN APPROVED PARAMETER** |
| Risk amount vs notional/deployed capital vs margin | `PortfolioState` candidate carries risk and capital separately; shared capital checks candidate capital, while its `max_portfolio_risk` is an absolute amount. | Keep separate fields: risk-at-stop (definition unresolved), gross notional/deployed capital, and margin/secured amount. No conversion among them without explicit contract. | Portfolio-wide totals plus separately identified per-instrument/position dimensions as owner selects. | Risk/deployment headroom may change with reconciled P&L; whether reservation notional changes with equity is unresolved. | Each amount, unit/currency, contract multiplier, quantity, entry/stop, margin basis, source and normalized inputs. | Tests with equal risk/different notional, equal notional/different margin, contract multipliers, costs and minimum lot constraints. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Maximum concurrent positions | `PortfolioRiskManager` supports `max_positions`; canonical runtime's default instance has no configured cap. No owner-selected value is recorded. | Integer count of what constitutes a position (Trade, instrument, strategy leg, or netted group) unresolved. | Likely portfolio-wide under PR1, but netting/strategy-leg counting is unresolved. | Usually count-based; whether realized P&L affects the count is not applicable unless owner defines dynamic caps. | Counted open/held positions and scope key; pending/unresolved treatment. | Concurrent multi-instrument entries, multiple strategies, pending holds, partial fills, and close/recovery cases. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Aggregate notional/deployed-capital ceiling | `MAX_TOTAL_EXPOSURE_PCT=25.0` exists in settings and is consumed by the per-runtime RiskEngine path; this does not establish a shared portfolio cap. | If adopted as percent points, candidate formula is `equity × pct / 100`; whether this is gross notional, deployed capital, or margin is unresolved. | Must distinguish current per-instrument gates from a portfolio-wide aggregate. | If based on reconciled equity, realized P&L may change the cap; approved basis and timing unresolved. | Aggregate included positions/holds, per-item notional/margin, base equity, unit, percentage, and configuration version. | Cross-instrument aggregate boundary, exact percent arithmetic, duplicate positions and close-release cases. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Per-instrument limit | `PortfolioRiskManager` has `max_per_symbol_notional`; it keys by display symbol in the reviewed implementation. No portfolio value is approved. | Absolute currency vs percent vs margin cap unresolved; instrument identity must not collapse by display symbol. | Portfolio-wide enforcement partitioned by canonical instrument identity (exchange/instrument/timeframe) only if owner selects it. | Basis changes only if the owner selects a P&L-linked amount/percentage. | Canonical instrument key, amount and unit, cap/config reference, current exposure. | Same display symbol across exchanges; aliases; per-instrument cap and shared total cap interaction. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Directional exposure | `PortfolioRiskManager` supports `max_directional_risk_pct`; no active value is passed by canonical builder. | Direction labels, absolute risk vs percent of equity, hedge/netting treatment and formula unresolved. | Portfolio-wide across all approved members unless owner defines another group. | If percent-of-equity, realized P&L changes limits only if reconciled equity is the selected basis. | Direction classification, risk amount, basis, current directional reservations, configuration/version. | Opposite-direction positions, hedged exposure, simultaneous entries and boundary values. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Correlation-group exposure | `PortfolioRiskManager` and `PortfolioState` expose correlation-group controls; no owner-selected groups/limits are established here. | Group assignment source/version, risk aggregation, overlapping groups, missing group handling and percentage/absolute units unresolved. | Portfolio-wide; exact membership and time-varying classification unresolved. | Depends on chosen risk basis; no independent P&L rule approved. | Group ID and source/version, instrument membership, risk inputs and limit basis. | Group membership changes, missing/unknown group, simultaneous group exposures and reclassification. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Daily loss limit | PM supports a daily realized-P&L gate, but its in-memory window persistence/rollover is not a shared durable portfolio contract. | Amount or percent, gross/net, close-time attribution, and inclusive threshold formula unresolved. | Portfolio-wide vs any sub-limit must be chosen; local Account windows are not automatically authoritative. | Loss accumulates from authoritative realized P&L; reset boundary and restarts must preserve the same window. | Close event IDs, net P&L/cost references, timezone, day key, window start/end, limit/version. | Before/at/after threshold, duplicate close, restart across boundary, late close and timezone tests. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Weekly loss limit | No approved shared portfolio weekly contract is established by the inspected risk classes. | Amount/percent, definition of week, timezone and rollover boundary unresolved. | Portfolio-wide unless owner chooses otherwise. | Reconciled realized P&L only unless an unrealized risk rule is separately approved. | Close IDs, weekly key/window, timezone, limit/version. | Week boundary, daylight-saving if applicable, restart, late events and duplicate booking. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Currency and FX conversion | Approved capital is INR; inspected reservation path does not establish portfolio-level FX conversion provenance for non-INR instruments. | Rate source, timestamp, bid/ask/mid convention, conversion direction, rounding and stale/missing FX failure behavior unresolved. | Convert each required risk/capital measure to a selected portfolio unit without mixing currencies. | Conversion may vary by event/time; realized booking must preserve the rate used and applicable cost currency. | Native currency, normalized INR amount, FX pair/rate/source/time, precision and provenance. | Deterministic FX replay, stale/missing rate fail-closed, rounding and cross-currency portfolio totals. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Unrealized P&L and loss | Owner approved that unrealized profit is not reusable capital. Whether unrealized P&L can affect risk eligibility is still open. | Valuation source, mark time, fees, adverse-move treatment, stale/missing market data response and loss inclusion unresolved. | Separate reusable accounting capital from any risk-only mark-to-market basis. | It must not book realized capital; whether it tightens risk capacity is unresolved. | Mark source/time, position, unrealized value/currency, freshness, policy/config reference. | Unrealized gain never increases reusable capital; if risk use is later approved, losses/valuation failure act as specified and stale marks fail closed. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Local `Account` relationship | Current `PaperRuntime` creates a local Account per instrument; aggregate performance sums local starting balances. That is not a valid shared starting-capital authority under approved PR1. | Projection fields, allocation of shared realized P&L to local views, treatment of local drawdown/statistics and reconciliation formula unresolved. | One portfolio basis; local Accounts may be projections only if approved and reconciled, never independent capital bases for the same portfolio. | Reconciliation after each authoritative close must avoid duplicating P&L. | Portfolio sequence, local Account version, assigned instrument projection basis, realized-event IDs and reconciliation differences. | No summing of local starting balances; projection rebuild and mismatch blocks affected/shared decisions. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| Existing `PortfolioRiskManager` controls to preserve | Existing class exposes max risk, max positions, total exposure, per-symbol notional, directional/correlation risk, daily loss, equity, and groups; default runtime wiring does not configure them. | Owner must select each applicable field, exact value/unit, keying and formula; “preserve all” is not assumed. | Explicit portfolio contract only; no silent adoption of defaults or current config values. | As specified per selected control. | Every selected control and its source/config version in decision context. | One-to-one parity or documented intentional migration for each selected behavior. | **UNRESOLVED — OWNER DECISION REQUIRED** |
| `PortfolioState` concepts | Owner approved it as a conceptual starting point for shared capital/reservations, not as an unchanged implementation. | Distinguish `SharedCapital` equity/deployment/available buckets from absolute max risk and separate percentage caps; define units and atomicity. | One shared authority; no parallel independent PM ledger. | Shared equity update after authoritative realized P&L only under approved PR3 details. | Equity basis, deployment cap/unit, active reservation list and risk-contract version. | Equivalence tests against the approved contract, including zero/missing basis rejection, oversubscription races and replay. | **DIRECTION APPROVED; DETAILS UNRESOLVED** |

No value in this table, including the existing `0.03` or `25.0` settings, is a newly approved runtime parameter. In particular, **3% of ₹2,000 equals ₹60 only as illustrative arithmetic**; whether that is the portfolio's risk cap and what counts as “risk” remain owner decisions.

## PR3 accounting contract — decision register

The rows distinguish approved headlines from detailed rules still requiring owner decisions. Technical rules below are proposals for architecture and test design, not a claim about current runtime behavior.

| Accounting item | Approved headline | Proposed technical rule for review | Unresolved owner decision | Required evidence / tests |
|---|---|---|---|---|
| Initial capital | ₹2,000 INR total for the shared portfolio; never multiplied by instrument or strategy. | One portfolio initialization event; local Account starts cannot mint independent portfolio capital. | Stable portfolio namespace, when/how initialization occurs, whether amendment is ever allowed. | Single initialization across N instruments; duplicate init rejected; persisted identity and sequence. |
| Gross realized P&L | No separate calculation rule approved. | Derive from authoritative fill/close quantity and price with instrument contract multiplier and direction; retain native currency. | Exact Trade/fill arithmetic, contract multiplier/source, partial-close and adjustment treatment. | Long/short, partial, multiplier, rounding and replay tests. |
| Configured costs | Net P&L includes all applicable configured costs; no values selected. | Capture the exact cost profile/version/inputs applied to each fill/close and link evidence to the accounting event. | Commission, brokerage, taxes, exchange costs, slippage and other cost scope/values. | Cost-source completeness; missing/unknown config blocks booking; no invented defaults. |
| Net realized P&L | Reconciled net profit is 100% reusable; realized loss reduces portfolio capital. | `net = gross realized P&L - applicable costs`, all in a documented portfolio currency. | Cost allocation across partial fills/closes and currency conversions. | Recompute from immutable fill/cost evidence; exact arithmetic and duplicate replay tests. |
| Partial fills / partial closes | Not specified by headline approval. | Book only economically completed quantities/events; retain residual open quantity and its reservation. | Whether partial close makes a proportional amount reusable, and how costs/fees allocate. | Split/reordered partial events, retries, residual risk and final close reconciliation. |
| Exactly-once close booking | Duplicate booking prohibited by approved headline safeguards. | Unique close operation/event ID with expected Trade/reservation version; exact replay returns prior result, changed payload conflicts. | Authoritative definition of “completed close” and correction/adjustment handling. | Duplicate exact delivery, same ID/different payload, crash before/after commit. |
| Reservation release | Release does not create profit; reuse follows authoritative close reconciliation and validated release. | Close P&L and matching reservation release in one authority transaction, or a versioned recoverable protocol if PR5 selects distributed projections. | Exact release boundary with partial/failed close and uncertain commit. | Release only exact Trade-reservation match; no symbol/amount inference; close/release once. |
| Unrealized P&L | Unrealized profit is excluded from reusable capital. | Keep mark-to-market separate from accounting capital and realized-P&L ledger. | Whether unrealized losses tighten risk capacity; valuation source/freshness and failure behavior. | Gain never raises reusable capital; stale/invalid valuation behavior per approved risk rule. |
| Shared equity / available / reserved / deployed capital | Shared capital basis is approved; deployable risk is distinct. | Candidate decomposition: accounting equity, active reservations, deployed/notional exposure, available capital, and risk capacity are separate quantities; no formula adopted until PR2 is resolved. | Exact available-capital formula, deployment ceiling, margin treatment and treatment of unresolved holds. | No conflation across units; equality/boundary and active reservation tests. |
| Risk capacity | ₹2,000 accounting capital does not authorize risking the full amount. | Capacity comes only from the approved PR2 controls, recalculated from explicit basis and active reservations. | Risk units, cap values, equity reference, P&L update timing and negative-balance response. | Limits before/after reconciled profit/loss and multiple active reservations. |
| Daily/weekly windows | No window/timezone headline decision yet. | Persist window key and timezone with each booking; do not infer current window from machine-local time. | Calendar/session definition, timezone, rollover instant, late events, holiday/week definition. | Boundary, restart, DST/timezone if relevant, delayed close and duplicate event tests. |
| Withdrawals / deposits | Formula includes subtraction of withdrawals; support and deposit treatment are unresolved. No new external funding implied. | If authorized, each movement is an explicit separately audited event; do not mutate initial capital silently. | Whether either is supported, approval authority, dates, limits and effect on capacity. | No unapproved movement; duplicate movement ID; audit and reconciliation tests. |
| Initial-capital amendment | ₹2,000 starting capital approved; amendment behavior not approved. | No change without explicit versioned capital adjustment event and authorization. | Whether amend, deposit, withdraw, or create new portfolio is permitted. | Immutable original initialization; unauthorized amendment blocked. |
| Currency / FX | Starting basis is INR; conversion policy not approved. | Retain native amount and FX source/rate/time for every normalized booking. | FX source, rate convention, freshness, rounding, failed conversion handling. | Deterministic replay and unavailable/stale FX blocks. |
| Local per-instrument Accounts | ₹2,000 must not be duplicated across instruments; local accounts are not separate shared capital. | Treat local Account state as projection/reporting only if owner/architecture accepts it; reconcile each projection to portfolio sequence and assigned events. Never sum their starting balances as the shared basis. | Which fields project shared values, allocation of P&L/statistics, whether local account entries remain needed. | Multi-instrument account projection reconciliation; stale/missing projection blocks its consumer but cannot override portfolio authority. |

**Approved PR3 core:** `Portfolio Capital = Initial Capital + Cumulative Realized Net P&L - Withdrawals`, with ₹2,000 INR initial shared capital and realized net P&L available only after authoritative close reconciliation. The formula does not approve withdrawals, deposits, costs, FX, partial-close treatment, or the formula for deployable/available risk capital.

## Authority versus projection model

The recommended target, **subject to PR5 owner approval**, is one portfolio-scoped SQLite database as the only authority for coordinated realtime PAPER lifecycle and reservation facts. This is not an approved persistence topology and no database/schema is being implemented in this milestone.

### Proposed authoritative records

- Stable portfolio identity, membership, approved configuration/risk-contract version and capital initialization/adjustment events.
- Shared portfolio accounting/risk basis, calculated totals, active reservations and reservation transition events.
- Decisions and captured PAPER decision contexts.
- Order attempts, fills and terminal outcomes.
- Open/closed Trade lifecycle, close and accounting events.
- Operation IDs, event sequence, schema version and recovery checkpoint.
- The references needed to bind each decision/order/fill/Trade/reservation/close without matching on display symbol, amount, or approximate time.

### Permitted instrument-level projections

Possible instrument-level databases or caches may serve query/reporting or compatibility only. Each projection must carry the source portfolio sequence/checkpoint and enough identity to compare it to the portfolio authority. A projection:

- Cannot override the shared authority.
- Cannot independently authorize reservation, fill, close, P&L booking or release.
- Is not a second authoritative lifecycle database.
- Must be reproducible from the authority; if it is missing, stale, corrupt or mismatched, rebuild from the authority or block its consumer. Never interpret it as an empty portfolio.
- Must surface source sequence, local sequence, staleness and mismatch explicitly.

The authority itself—not an instrument projection—must prove global completeness and recovery. Startup must discover the configured portfolio and its member universe, validate the portfolio database and membership/configuration, recover all authoritative lifecycle records, and establish the full-portfolio barrier before enabling any PAPER decisions or subscriptions. If retained projections exist, validate sequence and rebuildability against the authority; do not use projection content as evidence for an authoritative fact already held centrally.

If a future PR5 choice retains independently authoritative instrument databases, that is a different architecture. It requires an owner-approved durable outbox/saga with operation IDs, idempotent replay, watermarks and explicit global blocking through every split state. Separate SQLite transactions do not form a cross-database atomic transaction.

## PR4 closed outcome taxonomy — design, not provider mapping

The state labels below are proposed design classifications for the owner-approved PR4 semantics. They do **not** establish that current code or any provider error can safely be mapped to a definitive no-fill outcome. The exact refusal/error classifier is **UNRESOLVED — IMPLEMENTATION BLOCKER**. Unknown errors default to `UNRESOLVED`.

| Case | Evidence required | Required classification / transition | Proposed one-database boundary | Portfolio blocked? | Retry | Required audit evidence |
|---|---|---|---|---|---|---|
| Deterministic validation fails before reservation | Specific deterministic validation result; prove no reservation operation committed. | No reservation; terminal refusal/decline. | Decision outcome may commit with no reservation in one transaction. | No, if the outcome and no-reservation fact are authoritative and consistent. | No fill retry for this same-candle intent. | Decision ID, validation code/version, input/context refs, operation ID. |
| Capacity check declines | Serialized portfolio state and exact rejected limit calculation. | No reservation; terminal capacity decline. | Recompute capacity and record decline atomically in the authority. | No, unless state is corrupt or check result cannot be persisted. | No automatic retry of this intent. | Basis/limit inputs, current reservations, rejection reason, operation ID. |
| Reservation transaction definitely rolls back | Transaction/operation ID inspection proves none of its writes committed. | No held reservation; operation outcome is aborted. | Transaction rollback; read-only verify on reopen. | No if absence is proven; otherwise yes. | No fill attempt. Any new decision requires a new decision/op ID after state is verified. | Aborted operation and verified state/checkpoint. |
| Reservation commit outcome unknown | Commit exception or process interruption without proof of commit/rollback. | `UNRESOLVED`; preserve candidate hold if present; block. | Read-only lookup by operation ID. | Yes, shared portfolio. | Write/fill retry prohibited until exact prior operation is resolved. | Original operation ID, database state, exception/termination evidence. |
| Capacity decline transaction commit unknown | Cannot prove whether decline or reservation committed. | `UNRESOLVED`; block; inspect operation ID. | Read-only lookup; no second capacity operation. | Yes. | Read-only inspection only. | Decision and operation records, current ledger sequence. |
| Simulator/broker definitively proves no fill | Explicit documented response semantics plus evidence no Trade, position, or economic fill mutation occurred. No generic exception is sufficient. | `REJECTED`; exact `HELD` reservation becomes `CANCELLED` atomically. | Order terminal outcome + reservation cancellation + operation event in one transaction. | No after committed consistent transition. | Same intent never retried automatically. | Classifier/version, exact response category, order/reservation IDs and no-fill evidence. |
| Later route gate refuses after a reservation | Deterministic gate result and no fill side effect; identify exact reservation by ID. | `REJECTED` + exact reservation `CANCELLED`. | Terminal refusal and cancellation atomically; cannot persist one without the other. | Yes if transaction outcome or matching reservation is uncertain. | No. | Gate code/version, decision, order, reservation and operation IDs. |
| Fill confirmed and persisted | Authoritative fill evidence plus Trade creation and exact order/reservation links. | Order `FILLED`; Trade exists; reservation becomes `ACTIVE` exactly once. | Fill, Trade/position, reservation activation and checkpoint in one transaction. | No after complete commit and invariants pass. | Duplicate exact event idempotent; no second fill. | Fill ID, operation ID, Trade ID, reservation ID, quantity/price/context refs. |
| Fill outcome ambiguous | Missing/contradictory fill evidence, unknown response, partial mutation, or status mismatch. | `UNRESOLVED`; retain held capacity; block. | Persist unresolved operation if possible; otherwise preserve DB/logs and block. | Yes, shared portfolio. | No fill retry; read-only inspection only. | Inputs, order/Trade/reservation state, op ID, logs, DB sequence. |
| Exception after possible fill | Simulator may have mutated state or external response could represent a fill. | `UNRESOLVED`; never infer no-fill or cancel. | Inspect operation/Trade state; transaction design must ensure complete commit or no authoritative partial state. | Yes until uniquely resolved. | No fill retry; read-only inspection only. | Exception boundary, in-memory/durable state, op/fill IDs. |
| Close authoritatively confirmed | Exact Trade and close/fill evidence; costs; matching active reservation; no prior close operation applied. | Close once; book net P&L once; release matching reservation once. | Trade close, P&L event, account/portfolio totals and reservation release in one authority transaction. | No after complete reconciled commit. | Exact duplicate payload is idempotent; no second booking. | Close/op IDs, Trade/reservation IDs, gross/cost/net evidence, sequence. |
| Close commit outcome unknown | Unknown whether close, P&L or release committed. | `UNRESOLVED`; no duplicate accounting. | Read-only inspect by operation ID; reconcile complete transaction result. | Yes. | No write retry until operation is proven absent or applied; never replay economic close blindly. | Original operation ID, query result, ledger/event sequence and preserved error. |
| Exact duplicate event delivery | Same operation ID and byte/semantic payload plus same expected prior version. | Return/reuse original result; no extra economic mutation. | Unique op ID constraint; no duplicate P&L or state transition. | No if identical replay is proven. | Idempotent replay only for exact match. | Original op result; optionally a non-economic duplicate-observed audit. |
| Same operation ID, different payload | Operation ID exists but payload/hash or expected state differs. | Conflict; preserve both evidence sets; block. | Reject before mutation; append conflict evidence if supported without overwriting original. | Yes, shared portfolio. | No retry with reused ID; operator/architecture resolution. | Original/new payload refs, conflict reason, sequence. |
| Unexpected prior reservation state/version | Expected transition version differs or event is out of order. | Conflict; no auto-merge or inferred transition; block. | Validate expected state/version within transaction; rollback attempted change. | Yes for affected portfolio. | No state-changing retry until explicit resolution. | Expected/observed version, related operation IDs, original records. |
| Recovery sees missing/stale projection | Authority is valid but projection source sequence absent or behind. | Rebuild projection from authority or keep that consumer blocked; never infer no open lifecycle from projection. | Projection rebuild is downstream/idempotent and cannot write authority facts. | Whole portfolio only if projected data is required for safe operation and cannot be rebuilt; otherwise block affected consumer. | Projection rebuild may retry; no fill/order retry. | Authority checkpoint and projection source/local sequence. |
| Recovery sees corrupt/unsupported authority or incomplete member set | Integrity/schema/config or configured membership validation fails. | `UNRESOLVED`/conflict; preserve original DB; no partial activation. | Read-only validation; no automatic migration/repair. | Yes, entire shared portfolio. | Read-only diagnosis only. | DB hash/path, schema/integrity result, expected vs discovered membership, checkpoint. |

No provider-specific broker error is mapped to “definitive no-fill” here. For the simulator, `None` or an exception is not sufficient by itself until the exact method contract and absence of mutation are tested and documented. That mapping remains **UNRESOLVED — IMPLEMENTATION BLOCKER**.

## PR5 decision dependency and approval boundary

- **PR1:** shared portfolio scope and same-account strategy membership approved at the recorded level.
- **PR2:** one risk contract/atomic reservation authority direction approved; all values, units, formulas and retained risk controls remain open.
- **PR3:** ₹2,000 shared initial capital and realized net P&L headline approved; detailed accounting table above remains open.
- **PR4:** reservation lifecycle direction approved; exact no-fill/ambiguity mapping and transaction/recovery protocol remain open.
- **PR5:** authoritative persistence topology remains **UNDECIDED**. One portfolio-scoped SQLite database is recommended, not owner-approved. PR5 must be decided before selecting the concrete authority/projection topology or claiming cross-record atomicity/recovery.
- **PR6–PR10:** retain the existing owner-decision register status; no change is made here.

Even after these decisions, architecture acceptance, test acceptance, implementation authorization and release authorization remain separate gates. This closure does not grant implementation authorization.

## PR4 approved reservation lifecycle direction

| Stage | Owner-approved lifecycle direction | Required property |
|---|---|---|
| Before reservation | Complete deterministic geometry, policy, economics, kill-switch and other non-mutating checks first where possible. | Rejected candidates consume no portfolio capacity. |
| Accepted intent | Atomically create a uniquely identified `HELD` reservation linked to the specific portfolio, instrument, decision, order, captured context, amount and risk model version. | No symbol-only mapping; duplicate requests are idempotent or conflicting, never double-reserved. |
| Same-candle fill attempt | Hold capacity through the one permitted attempt. On a proven normal no-fill refusal, atomically terminalize the order and cancel the exact held reservation. | Rejected intent and reservation cannot disagree. No automatic retry. |
| Successful fill | Atomically link fill evidence and Trade to the held reservation and transition it to active. | No state where fill exists but reservation ownership is ambiguous. |
| Ambiguous fill, exception, or unknown commit result | Retain capacity as unresolved; stop affected portfolio decisions/fills and preserve all evidence. | Never release based only on an exception or assume a failed fill. |
| Open Trade | Keep the reservation active and constrain portfolio risk/capacity until authoritative close. | Policy updates do not silently rewrite the captured lifecycle. |
| Close | Commit completed Trade, net P&L exactly once, account/portfolio accounting update, and reservation release as one authoritative operation or an explicitly recoverable protocol. | Reuse released capacity and realized P&L only after reconciliation; release alone is not profit. |
| Restart | Validate all instrument lifecycle records and portfolio reservation ledger before enabling any runtime. | Missing, stale, duplicate, orphan, mismatched or corrupt state blocks the whole shared portfolio. |

The owner approved this lifecycle direction on 2026-11-23. The current implementation does not consistently provide these semantics. The exact refusal/error taxonomy, persisted transition schema, transaction boundaries, operator-resolution evidence, and PR5 authority topology remain to be designed and accepted before implementation.

### PR4 implementation and architecture details still open

1. Which exact refusal/error classes prove “no fill” and permit cancellation? If terminal refusal persistence fails, the reservation must remain unresolved.
2. Which outcomes are ambiguous and therefore retain the reservation and block the whole shared portfolio?
3. What transaction or recoverable protocol will make fill/Trade/reservation activation and close/P&L/reservation release consistent under the eventual PR5 topology?
4. What operator evidence and authority will resolve a held/unresolved reservation? Automatic release, merge, or reconstruction is not approved.

## Decision compatibility and dependencies

- Approved **PR1** requires one shared portfolio boundary and common budget. Per-instrument account objects may remain, but cannot each represent independent starting capital for that same portfolio.
- Approved **PR3** requires the shared starting basis and realized net P&L to be reconciled once. Neither class alone currently proves the required durable close/release sequence.
- **PR2 direction is approved**, but risk units, caps, currency, and which current risk constraints carry forward must be resolved before exact reservation capacity can be defined.
- **PR4 lifecycle semantics are approved**, but exact refusal classes, persistence transitions, and atomicity protocol remain to be designed before acceptance tests and implementation can be finalized.
- **PR5** must define authoritative persistence before cross-record atomicity or restart recovery can be claimed. The existing design recommends one portfolio-scoped SQLite authority, but PR5 remains undecided.
- All strategies using the same configured PAPER account share the budget unless a separate portfolio is explicitly created and approved; this PR1 clarification was approved by the owner on 2026-11-23.

## Recommended owner review order

1. Resolve remaining PR2 risk units and cap parameters against PR3's approved accounting capital and realized P&L rules.
2. Resolve PR3 accounting details that affect capacity: costs, exactly-once close evidence, partial close, time windows/timezone, deposit/withdrawal support, currency basis, and unrealized valuation treatment.
3. Complete PR4 architecture details: refusal/error taxonomy, transaction/recovery protocol, and operator-resolution evidence.
4. Resolve PR5 persistence authority and process-crash/cross-record recovery contract.
5. Re-review the architecture and finalize acceptance criteria against all recorded decisions.
6. Obtain separate implementation authorization. Semantic approval does not authorize code, tests, deployment, or release.

## Owner-approved target invariants (test acceptance pending)

1. Default configuration cannot imply multiple independent ₹2,000 capital budgets for instruments sharing one configured account.
2. One portfolio risk calculation observes orders from all member instruments/strategies and uses explicitly documented units and configured bounds.
3. Two synchronized simultaneous reservations cannot exceed the chosen common budget or risk cap.
4. Every reservation has a stable unique owner link to portfolio, instrument, decision/order and eventual Trade; display-symbol collisions do not merge ownership.
5. A route refusal after eligibility does not leave an active reservation; order terminal state and reservation terminal state agree atomically.
6. Successful fill transitions the held reservation exactly once; duplicate fill/replay cannot reserve twice or create a second Trade.
7. Ambiguous fill/commit outcomes retain an unresolved hold and block new shared-portfolio decisions.
8. Close books net realized P&L exactly once and releases the matching reservation only with authoritative close evidence.
9. Close write failure, process termination at transaction boundaries, and restart either reconstruct one consistent state or block; no default substitution or automatic release occurs.
10. Multi-instrument recovery validates every configured store and the shared ledger before any runtime accepts decisions; one unavailable or corrupt member blocks all members.
11. A valid process-crash recovery claim is backed by terminate/reopen tests. OS-crash and power-loss claims require separate supported-platform evidence.
12. Existing per-symbol risk, local Account, backtest, OOS, and historical strategy-identity semantics are compared before migration; no historical pins or artifacts are rewritten.

## Remaining status

- PR1 shared configured-instrument portfolio boundary: **APPROVED**.
- PR1 clarification covering all strategies on the same configured PAPER account: **APPROVED**.
- PR2 risk model architecture: **APPROVED DIRECTION**; risk parameters and limits remain open.
- PR3 ₹2,000 capital and realized net P&L decisions: **APPROVED**; listed accounting details remain open.
- PR4 reservation lifecycle semantics: **APPROVED DIRECTION**; implementation details remain open.
- PR5 persistence authority: **UNDECIDED**.
- Portfolio reservation persistence/recovery: **NOT AUTHORIZED**.
- Runtime-policy identity: **NOT APPROVED**.
- Tests: **NOT RUN**.
- Release classification: **PAPER / RESEARCH ONLY — LIVE NO-GO**.

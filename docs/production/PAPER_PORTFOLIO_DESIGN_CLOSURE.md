# Shared PAPER Portfolio Design Closure

**Milestone:** documentation-only design clarification  
**Repository:** `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`  
**Branch / HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Preservation snapshot:** `C:\Users\Admin\Projects\quantengine-shared-paper-closure-20261123-023404`  
**Implementation authorization:** NOT GRANTED  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO

## Scope and documents reviewed

Reviewed the current owner decision register, PR2/PR4 decision-preparation document, portfolio reservation recovery design, H3 implementation record, PAPER lifecycle implementation record, and PAPER lifecycle adversarial audit. Inspected current code only to establish existing behavior and evidence, including `main.py`, `config/risk_settings.py`, `core/runtime/realtime_engine.py`, `core/runtime/paper_main.py`, `core/runtime/paper_runtime.py`, `core/live/broker_engine.py`, `core/runtime/paper_lifecycle_coordinator.py`, `core/risk/portfolio.py`, `core/risk/portfolio_state.py`, `core/risk/capital.py`, `data/realtime/stream_worker.py`, and `core/paper_trading/paper_lifecycle_store.py`.

Application code and tests were not edited. No tests were run. No PR5 or implementation approval was inferred from the technical recommendation.

## Design closure findings

### Authority and projections

The recommended target is one portfolio-scoped SQLite database as the sole authority for coordinated realtime PAPER lifecycle/reservation/accounting facts, **subject to PR5 owner approval**. Authoritative facts include portfolio identity/membership/configuration version, accounting and risk state, decisions/contexts, order attempts/fills/outcomes, reservations/events, open/closed Trades, accounting events, operation IDs/sequences, and recovery checkpoints.

Any retained instrument-level store is a non-authoritative query/reporting or compatibility projection. It cannot authorize or override portfolio lifecycle facts; it must expose source/local sequence and staleness, and be rebuilt from the authority or block its consumer. Missing/stale projection state is never treated as an empty portfolio. Startup must discover configured membership, validate the shared authority and all relationships, reconcile projections if present, then publish runtimes/enable subscriptions only after a global recovery barrier. Independent authoritative instrument DBs require a separate approved outbox/saga and global blocking; cross-database SQLite transactions are not atomic.

### PR2 — portfolio risk contract

The approved direction remains one explicit risk contract with a single atomic reservation authority, using `PortfolioState` concepts as the capital/reservation starting point while explicitly preserving owner-selected risk constraints. Neither existing class is approved unchanged; dual independent ledgers are not approved. The new parameter register lists the formula, units, equity basis, scope, realized-P&L behavior, context evidence, acceptance evidence, and approval status for each control.

Still unresolved: whether `MAX_PORTFOLIO_RISK=0.03` applies to initial ₹2,000 or reconciled portfolio equity; the meaning of risk amount versus notional/deployed capital versus margin; position count, aggregate/per-instrument, directional, correlation and daily/weekly constraints; currency/FX conversion; unrealized-loss treatment for eligibility; local Account projection semantics; and which `PortfolioRiskManager` controls to preserve. ₹60 is documented only as illustrative `3% × ₹2,000` arithmetic, not an approved cap. Existing config or class support does not establish owner approval.

### PR3 — shared accounting

Approved headline semantics remain: ₹2,000 INR total shared initial capital; 100% realized net profit reusable after authoritative completed-close reconciliation; realized losses deducted after reconciliation; unrealized profit excluded from reusable capital. The formula remains `Portfolio Capital = Initial Capital + Cumulative Realized Net P&L - Withdrawals`.

The accounting register separates gross realized P&L, configured cost evidence, net P&L, partial fills/closes, exactly-once close, reservation release, unrealized P&L, equity/available/reserved/deployed capital, risk capacity, loss windows/timezone, deposits/withdrawals, capital amendments, FX, and local Account reconciliation. Cost values, partial-close rules, window semantics, deposits/withdrawals, FX and projection details remain unresolved. Local Account balances must not be summed as separate starting capital.

### PR4 — outcome taxonomy

The design-preparation document now distinguishes pre-reservation decline; proven rollback; unknown commit; definitive no-fill; later route refusal; confirmed fill; ambiguous fill/exception; confirmed close; unknown close commit; duplicate exact event; reused operation ID with different payload; unexpected state/version; and projection/authority recovery conflicts.

Known design rule: exact no-fill evidence permits atomic `REJECTED` + exact reservation `CANCELLED`; ambiguity retains an unresolved hold and blocks the shared portfolio; fill/Trade and close/P&L/release are exactly once; no automatic fill retry or release by display symbol. **Exact provider/simulator error mapping is UNRESOLVED — IMPLEMENTATION BLOCKER.** No generic error or exception is represented as proof of no fill. Unknown outcomes default to unresolved.

## Status and dependencies

| Decision | Recorded status after this closure |
|---|---|
| PR1 shared portfolio and same-account strategy boundary | APPROVED at recorded level |
| PR2 one explicit risk contract / single reservation authority direction | APPROVED DIRECTION; parameters unresolved |
| PR3 ₹2,000 and realized net P&L headline semantics | APPROVED; detailed accounting unresolved |
| PR4 reservation lifecycle semantics | APPROVED; exact outcome mapping and transaction details unresolved |
| PR5 persistence topology | UNDECIDED; one portfolio SQLite authority remains a technical recommendation |
| PR6–PR10 | Existing statuses retained; UNDECIDED |

PR5 must be decided before selecting the concrete authority/projection topology or claiming cross-record atomicity/recovery. Architecture acceptance, test acceptance, implementation authorization, and release authorization remain distinct gates.

## Current behavior and contradictions

The reviewed canonical PAPER startup does not inject a shared portfolio manager or `PortfolioState`; `RealTimeEngine` creates a neutral `PortfolioRiskManager()` and local per-instrument Accounts use the configured starting balance. This current implementation is not the approved shared ₹2,000 accounting portfolio. `PAPER_RUNTIME_H3_IMPLEMENTATION.md` confirms H3 is partial: per-instrument lifecycle stores do not persist/restore external shared reservations, so restart with an open Trade and external portfolio-release callback fails closed. The current source also reserves before later route gates and performs close release separately from instrument-store completion; the design taxonomy describes target behavior, not existing behavior.

The owner decision register had already recorded PR1–PR4 approvals with open details and PR5–PR10 undecided. This closure preserved those statuses. The single-database architecture remains a recommendation only. No OS-crash or power-loss durability is established.

## Changed paths and validation

Changed in this milestone:

- `docs/production/PAPER_PORTFOLIO_PR2_PR4_DECISION_PREPARATION.md` — added PR2 parameter and PR3 accounting registers, authority/projection hierarchy, closed design-level PR4 taxonomy, and PR5 dependency gate.
- `docs/production/PAPER_PORTFOLIO_RESERVATION_RECOVERY_DESIGN.md` — clarified the proposed authority hierarchy, projection constraints, and startup order while preserving PR5 as undecided.
- `docs/production/PAPER_PORTFOLIO_DESIGN_CLOSURE.md` — this closure summary.
- `BUILD_MANIFEST.sha256` — canonical manifest refresh, if required by strict verification.

The owner decision register was inspected but its approval statuses were not changed in this closure. No application code, tests, runtime configuration, identity pins, research results, credentials, or execution controls changed.

Preservation comparison: all 60 paths in the initial untracked-file inventory remain present. Hashes are unchanged except for the two intentionally updated design documents. The closure report adds one new untracked file, bringing the inventory to 61 paths. The initial 72 modified tracked paths remain modified; the only tracked hash change during this milestone is the canonical manifest. Final status: 0 staged paths, 72 unstaged modified tracked paths, 61 untracked files (represented by 11 `git status --short` entries because the documentation directory is untracked as a directory).

Validation: `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` wrote 2,744 entries; `python scripts/generate_manifest.py --verify --strict` returned `MANIFEST_PASS (0 problems)`; `git diff --check` completed with no output (exit code 0). The closure document has no fenced code blocks; its Markdown tables and internal file references were reviewed. No tests were run or represented as run.

**DOCUMENTATION DESIGN CLOSURE: PARTIAL** — the proposed authority hierarchy, PR2/PR3 parameter registers and PR4 taxonomy are explicit, but risk/accounting parameters, PR4 exact outcome mapping and PR5 remain unresolved.  
**IMPLEMENTATION: NOT AUTHORIZED**  
**H3: PARTIALLY IMPLEMENTED / OPEN**  
**RUNTIME-POLICY IDENTITY: NOT APPROVED**  
**PAPER / RESEARCH ONLY — LIVE NO-GO**  
**OS-CRASH / POWER-LOSS DURABILITY: NOT ESTABLISHED**

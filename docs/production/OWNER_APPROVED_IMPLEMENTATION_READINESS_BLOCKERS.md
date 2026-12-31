# Owner-Approved Portfolio and Exit Policy Implementation — Readiness Blockers

**Assessment:** BLOCKED BEFORE IMPLEMENTATION — specified semantics are approved, but several required contracts and prerequisites are absent or ambiguous. No runtime source, test, configuration, identity pin, or frozen artifact was changed for this assessment.

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.

## Repository and preservation

- Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`
- Branch / HEAD: `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`
- External pre-work preservation snapshot: `C:\Users\Admin\Projects\quantengine-owner-implementation-preservation-20261124-135850`
- Snapshot records the pre-work status, separate staged and unstaged patches, tracked/untracked path hashes, and copies/hashes for all 92 pre-existing untracked files.
- The starting worktree contained extensive pre-existing changes. They remain user-owned; this assessment did not restore, normalize, or replace them.

## Source evidence reviewed

- `core/risk/trading_policy.py`: policy is persisted as global plus instrument overrides in JSON. `TradingPolicy.min_rr` defaults to 6, validation rejects values below 6, and legacy persisted values are raised to 6 on load. It is not a strategy-scoped selected target.
- `core/monitoring/api_server.py::risk_policy_set` and `core/monitoring/dashboard.html`: existing authenticated PAPER policy UI edits global/instrument `min_rr` and `max_rr`; it has no strategy selector. Settings are policy bounds, not a selected target used to derive `take_profit`.
- `core/setup/trade_setup_builder.py`: the strategy element of canonical setup identity is currently `candidate.entry_mode`. `SetupCandidate` has `entry_mode` but no distinct stable strategy key. Treating entry mode as strategy identity would silently conflate entry mechanics with strategy configuration.
- `core/setup/decision_engine.py`, `core/risk/risk_engine.py`, `core/backtesting/accounting.py::risk_reward_allowed`, `backtesting/backtester.py`, and `core/paper_trading/paper_trading_engine.py`: policy bounds are used in active validation; frozen OOS mode separately uses `FROZEN_ERA_MIN_RR = 6.0` from `core/research/strategy_identity.py`.
- `core/risk/portfolio.py::PortfolioRiskManager` and `core/risk/portfolio_state.py::PortfolioState`: shared risk/reservation state is in-memory and supports optional caps with multiple units/bases. The repository does not currently have the owner-selected single portfolio-scoped authoritative SQLite ledger.
- `core/paper_trading/paper_lifecycle_store.py` and `core/runtime/paper_lifecycle_coordinator.py`: the existing lifecycle store is per configured PAPER lifecycle and intentionally refuses recovery when an external portfolio reservation cannot be proven. It does not implement the approved central portfolio authority or global multi-instrument recovery barrier.
- `core/backtesting/trade_simulator.py`: trailing updates are based on completed candle close; stops/targets are then evaluated using OHLC. The owner-approved “starts immediately” behavior and the supplied 100/80, 230/200, 330/300 example do not specify how intrabar peaks, same-candle stop movement, or stop-versus-target ordering interact. The existing simulator also records a both-touched candle as ambiguous while applying stop-first accounting; certification exclusion must be verified end-to-end before relying on it.
- `docs/production/MILESTONE9_M8_INDEPENDENT_VERIFICATION_AND_RECOVERY_AUDIT.md`: reports unresolved M8 integration issues in generic walk-forward state certification, order/Trade linkage and re-entry, and incomplete outcome-boundary propagation. This assessment did not rerun or repair those findings.

## Decisions that are implementable only after the following blockers are resolved

| Area | Verified gap or ambiguity | Required answer or prerequisite |
|---|---|---|
| R:R meaning | Current policy is a min/max admission range. Owner-selected R:R is described as a target distance derived from initial risk. | Confirm the active contract is one exact selected target R:R per strategy, and how legacy persisted min/max ranges migrate. An old minimum of 6 and maximum of 20 cannot reveal the operator's intended selected target. |
| Strategy key | Current runtime exposes entry mode, not a distinct strategy configuration identifier. | Define the stable strategy key and how it is exposed in the UI and carried through candidate, decision, order, trade, persistence, and audit records. Define precedence where a legacy instrument override and a strategy override both exist. |
| Active 6:1 versus historical identity | Active policy gates have a 6 floor. Frozen OOS explicitly retains a historical 6 floor, and `config/risk_settings.py` is included in historical strategy digests. | Confirm that removing the active floor must leave frozen OOS behavior and recorded identity pins untouched. A source change to a pinned strategy-core file changes the current digest even if the historical pin is preserved. |
| Portfolio risk limits | Owner approves centralized automatic risk evaluation but explicitly leaves numeric risk-per-trade, aggregate exposure, and daily-loss limits unresolved. Existing managers permit disabled limits and mix absolute and percentage units. | Supply approved units, equity/capital basis, thresholds, reset timezone, currency/FX rules, and handling of unrealized losses before the new authority may approve trades. No defaults were invented. |
| Portfolio accounting | ₹2,000 starting capital and realized net P&L headline direction are approved. Deposits, partial-close allocation, cost timing and other accounting details are expressly unresolved. | Define exactly-once close events, partial close booking, cost allocation, withdrawal/deposit events, and consistency between portfolio totals and local Account projections before coding the ledger/migration. |
| Trailing stop | Existing `R_DISTANCE` configuration requires positive activation and distance and updates on close. The owner requires immediate start and gives one worked example but prohibits inventing undocumented triggers. | Confirm the intended parameterization and timing (including whether activation is 0R, whether peak means intrabar high/low or completed close, and what happens when a newly moved stop is crossed within that candle). Specify defaults without deriving universal values from the example. |
| Opposite-signal reversal | A broker-engine opposite-signal path exists; the canonical PAPER engine does not expose an equivalent confirmed-signal close-and-reopen transaction. Shared reservations and authoritative close reconciliation are not yet available. | Complete the portfolio authority and close reconciliation prerequisites first; define the confirmed-signal evidence and idempotency linkage for close-to-reversal. Never emulate this with a direct simulator close followed by an unreserved entry. |
| PR5/7/8 recovery | Central SQLite writer, migration, global barrier, and operator reconciliation are new architecture. Existing per-instrument stores and in-memory portfolio state do not provide them. | Approve and implement a schema/transaction design, migration plan, writer ownership, supported platform durability contract, and recovery acceptance matrix. M9's order/Trade re-entry and linkage findings need a separate narrow remediation first. |
| PR6 migration | No central portfolio ledger or validated source-of-truth migration report currently exists. | Inventory and reconcile each source database and specify quarantine/report format before migration. Do not synthesize balances or reservations. |
| Decision 11 research | The prior-session experiment is authorized, but no genuine session data or provider source is established in the repository evidence reviewed. | Obtain provenance-verified sessions and define the comparison dataset before making any market-data claim. No provider was contacted and no data was fabricated. |
| Decision 12 ambiguity | The simulator records ambiguous trades, but the full path from trade flags through every certified performance/OOS consumer has not been independently revalidated here. | Verify all certification consumers exclude ambiguous outcomes while retaining diagnostics before claiming the approved policy is implemented. |

## Safe next sequence

1. Separately remediate and test the M9 order/Trade linkage and re-entry defect, and replace generic fold-isolation certification with an explicit state contract.
2. Resolve the exact selected-target R:R contract, stable strategy identifier, legacy policy migration, and override precedence.
3. Resolve numeric portfolio risk parameters and the accounting details that are explicitly open.
4. Design and review the portfolio-scoped SQLite authority, migration/quarantine plan, single-writer transaction model, and recovery barrier; then implement only under the owner authorization already granted, with the unresolved parameters closed.
5. Integrate strategy policy capture, order/trade context, trailing management, and confirmed same-timeframe opposite-signal lifecycle through that authority.
6. Run staged focused tests and safe restart/failure tests. Do not claim OS-crash or power-loss durability without platform-specific evidence.
7. Verify ambiguous-result exclusion in all certified reporting paths and run the separate SENSEX prior-session experiment only on genuine, provenance-backed observations.

## What was not performed

- No application source, production test, runtime configuration, policy store, portfolio database, historical identity pin, research result, credential, or frozen artifact was changed.
- No implementation or migration was started.
- No application tests were run; the M9 issues remain inherited evidence, not fresh test results from this assessment.
- No commit or push occurred.

**Implementation status: NOT STARTED — BLOCKED ON THE SPECIFIC CONTRACTS ABOVE.**

**PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**

## Owner decision clarification — active versus frozen 1:6 R:R (2026-11-24)

**APPROVED: Active 1:6 floor removed; historical frozen OOS 1:6 rule and identity evidence preserved unchanged.** This section records the owner decision and an implementation map. It does not implement runtime changes. The active 6:1 enforcement below remains present pending a separately authorized runtime change after strategy-key and legacy-configuration contracts are resolved.

### Repository-wide R:R occurrence classification

| Occurrence | Classification | Evidence and consequence |
|---|---|---|
| `core/risk/trading_policy.py::DEFAULT_MIN_RR`, `MIN_RR_FLOOR`, `TradingPolicy.validate`, `TradingPolicyManager._load`, `snapshot` bounds | **Active trading enforcement — confirmed** | Default is 6.0; values below 6 are rejected; loading a persisted lower `min_rr` clamps it upward to 6. This is the current active floor. |
| `core/backtesting/accounting.py::risk_reward_allowed` | **Active policy gate — confirmed** | Compares measured R:R to `policy.min_rr` and `policy.max_rr`; it does not itself hardcode 6, but receives the policy whose current validation/loading imposes the floor. |
| `core/setup/decision_engine.py::DecisionEngine` | **Active trading gate plus frozen branch — confirmed** | With a runtime policy capture (or ordinary runtime policy lookup), fixed-target R:R is checked through `risk_reward_allowed`. Only when frozen runtime is explicitly requested and no capture exists does it check `FROZEN_ERA_MIN_RR`. |
| `core/risk/risk_engine.py::RiskEngine` | **Active order-admission gate plus frozen branch — confirmed** | Captured/active policy is used on the normal path. The separate frozen branch checks `FROZEN_ERA_MIN_RR` when frozen runtime is requested and there is no policy capture. |
| `backtesting/backtester.py` pending-order and actual-entry validation | **Active runtime-policy gate plus frozen branch — confirmed** | Normal path uses the active policy bounds. The frozen branch checks `FROZEN_ERA_MIN_RR` for initial and actual-fill validation. Both branches must remain separate in a later implementation. |
| `core/paper_trading/paper_trading_engine.py::_run_candle` and its PAPER order gate | **Active PAPER gate — confirmed** | Captures the trading policy and passes it to the R:R admission helper. Its current behavior inherits the manager's 6.0 floor. |
| `core/risk/costs.py` post-cost R:R checks | **Active policy-dependent validation — confirmed** | The post-cost check uses the resolved policy's min/max bounds; it therefore inherits the active floor. It must eventually use the selected strategy target contract without introducing a second hardcoded minimum. |
| `core/monitoring/api_server.py::risk_policy_set`, `GET /risk-policy`, and `core/monitoring/dashboard.html` | **Active configuration surface — confirmed** | The UI/API edits global or instrument-level `min_rr` and `max_rr` bounds, not a selected target or strategy-scoped setting. The dashboard currently exposes those old fields. |
| `config/risk_settings.py::TRADING_MIN_RISK_REWARD` and `core/execution/economics.py::TRADING_MIN_RISK_REWARD` | **Compatibility declarations; active consumer not found** | Repository source search found assignments but no active source call site reading these declarations. `config/risk_settings.py` is part of the historical strategy digest input, so this task did not edit it. |
| `config/risk_settings.py::MIN_RISK_REWARD` | **Frozen-era/historical compatibility evidence — preserve** | It is not read by ordinary active source gates in the searched call paths. The frozen rule is explicitly held in `core/research/strategy_identity.py`; do not repurpose or edit this digest input in this documentation task. |
| `core/research/strategy_identity.py::FROZEN_ERA_MIN_RR = 6.0` | **Historical frozen OOS rule — preserve unchanged** | This dedicated constant remains the frozen-era floor. Its consumers are the explicit frozen branches in decision, risk, and backtest paths described above. It is distinct from the runtime policy manager. |
| `scripts/phase26_order_trace.py` frozen threshold fields; `scripts/build_phase18_artifact.py` and `scripts/build_phase19_artifact.py` text describing `RR>=6` | **Frozen evidence/reporting — preserve** | Trace output labels the frozen-era value; artifact builder text describes historical zero-fill evidence. Do not rewrite historical artifacts or builders to make them resemble the new active policy. |
| `config/trading_profile.py` profile values `min_rr` 3.0, 2.5, and 2.0 | **Unclear/inactive in searched source paths** | Definitions exist, but no production source consumer was found by repository search. Do not silently connect these legacy profiles to the new strategy setting. |
| Test assertions and historical documents containing 6.0/6:1 | **Tests/documentation/history** | Many tests assert historical or current 6:1 behavior. They are not runtime call sites. A later implementation must update only tests for active behavior and preserve frozen identity/OOS assertions. |
| `core/execution/friction_hurdle_gate.py` default post-fee hurdle 1.25 | **Separate gate; interaction requires explicit review** | It is not the old 6:1 rule, but it can impose a post-cost threshold. Before implementation, trace each PAPER caller and ensure it cannot silently replace the selected target policy with a different minimum. No change was made here. |

The inventory search covered the repository's Python sources for `min_rr`, `max_rr`, `DEFAULT_MIN_RR`, `MIN_RR_FLOOR`, `FROZEN_ERA_MIN_RR`, and comparison/reporting patterns for 6.0 or 6:1. Literal `6.0` occurs widely as ordinary numeric values unrelated to R:R; those are not classified as R:R floors without a corresponding R:R gate or context.

### Frozen-policy and identity preservation evidence

- `core/research/strategy_identity.py::FROZEN_ERA_MIN_RR` remains 6.0 and was not changed.
- Its frozen branches in decision, risk, and backtest validation remain distinct from normal active-policy checks; no runtime source was edited in this task.
- The historical Phase 14 strategy pin constant remains `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6`; this task did not modify its source or recorded pin.
- The frozen Phase 33 artifact was checked read-only. `research/results/phase33_oos_readiness_snapshot.json` SHA-256 remains `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`.
- Historical results remain evidence for the historical frozen policy only. They are not evidence for a future active 1:1–1:20 policy.

### Saved legacy policy and migration proposal

The existing `data/runtime/risk_policy_overrides.json` was read without modification. It currently contains a global `min_rr: 1.0`, `max_rr: 20.0` range and no instrument overrides. It contains no selected-target field and no strategy overrides. Current code clamps the global minimum to 6.0 in memory when loading it. Thus the saved `1.0–20.0` range does **not** prove that the operator selected a 1:1 target.

Safe migration proposal for a future separately authorized implementation:

1. Preserve the old JSON bytes and record the legacy values as migration evidence.
2. Do not infer `target_rr` from `min_rr` or `max_rr`, even when the range endpoint is 20.
3. Mark each global/instrument legacy configuration without an explicit strategy target as requiring operator selection; block active admission for affected scopes until selected, unless a separately approved explicit default applies.
4. Write selected strategy targets only to a versioned new-format field after the operator selects them; record who/when/what changed through the approved audit mechanism.
5. Keep frozen OOS evaluation on its dedicated historical constant and historical artifacts, without reading the new active strategy configuration.

This proposal does not authorize editing the current JSON file and does not choose precedence between instrument and strategy settings.

### Exact eventual implementation map and remaining prerequisites

| Eventual change point | Required work after prerequisites |
|---|---|
| `core/risk/trading_policy.py` | Replace the active 6 floor/range semantics with selected R:R values in `[1, 20]`, default 20; add a distinct stable strategy key and versioned storage/migration behavior. Do not alter `FROZEN_ERA_MIN_RR`. |
| `core/setup/setup_candidate.py`, `core/setup/trade_setup_builder.py`, `core/risk/order_intent.py`, `core/pipeline/pipeline_context.py` | Carry a stable strategy identifier distinct from `entry_mode` through decision/order capture; currently `entry_mode` is used as the strategy component of canonical identity. |
| `core/setup/decision_engine.py`, `core/risk/risk_engine.py`, `core/risk/costs.py`, `core/backtesting/accounting.py::risk_reward_allowed`, `backtesting/backtester.py`, `core/paper_trading/paper_trading_engine.py` | Resolve one active selected strategy R:R and derive/validate the target distance from entry and initial stop; preserve the separate frozen OOS branches. |
| `core/monitoring/api_server.py` and `core/monitoring/dashboard.html` | Add a strategy-scoped selected-target control, default/override display, range validation, confirmation, save, and audit display. Existing global/instrument min/max controls do not meet this contract. |
| Active policy and API tests | Cover selected values 1 and 20, invalid out-of-range values, default/strategy override resolution, legacy ambiguity fail-closed behavior, target derivation, and active gates accepting ratios below 6 when selected. Keep frozen OOS assertions and historical pins unchanged. |
| `core/research/strategy_identity.py` frozen branches and historical artifacts | No semantic change intended; add separation regression coverage only where safe. Do not regenerate artifacts or rewrite pins. |

Still required before implementation: define the stable strategy key; choose the precedence for any simultaneously configured instrument override and strategy selection; specify behavior while a legacy min/max configuration lacks a selected target; and isolate the active runtime policy contract from the frozen OOS identity contract. The approved owner decision resolves active-versus-frozen 1:6 semantics, but these configuration-schema contracts are not selected here.

**APPROVED: Active 1:6 floor removed; historical frozen OOS 1:6 rule and identity evidence preserved unchanged.**

**No runtime implementation was performed. The active source still contains the 6:1 floor pending the separately scoped implementation and remaining configuration contracts.**

## 2026-11-24 implementation addendum — revised active `0.5:N` policy

The owner subsequently replaced the proposed active `1:1–1:20` setting with a fixed numerator policy: **active selected R:R is `0.5:N`, where integer N is 1–20; the default is `0.5:20`.** The literal ratio uses the repository's reward-distance / initial-risk-distance convention, so the active target multiple is `2 × N`. The frozen historical `FROZEN_ERA_MIN_RR = 6.0` contract remains separate.

The bounded implementation is recorded in [STRATEGY_SPECIFIC_RR_05_TO_20_IMPLEMENTATION.md](STRATEGY_SPECIFIC_RR_05_TO_20_IMPLEMENTATION.md). Active policy is now stored by stable `strat_<32 lowercase hex>` ID in schema version 2; the built-in InstitutionalPipeline uses `strat_00000000000000000000000000000001`. Missing IDs and legacy existing strategy selections fail closed. A new strategy must be explicitly registered to receive the approved default when an unresolved legacy file exists. Legacy min/max ranges are retained as embedded original-byte evidence and are never converted into a selected target.

The current saved legacy file contains a global range and no instrument overrides; its existing global trailing and opposite-exit values match the in-memory defaults and are carried into v2. If a legacy file contains instrument-level trailing or opposite-exit settings, the migration requires explicit strategy-scoped management values before writing v2. No saved runtime policy was changed in this milestone.

**APPROVED: Active R:R policy is `0.5:1` through `0.5:20`, default `0.5:20`; frozen historical OOS 1:6 evidence remains unchanged.**

**Runtime implementation was performed only for active strategy-specific R:R configuration and target validation. Trailing-stop mechanics, opposite-signal behavior, shared portfolio persistence, and live execution authority were not changed.**

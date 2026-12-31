# Milestone 6 — Cost and Research Integrity Remediation

**Status:** implementation and focused verification complete within the authorized scope. This is not a full-suite or production-readiness claim.

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.

## Repository and preservation

- Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`
- Branch: `codex/production-hardening-next`
- HEAD at start and end: `501014b59ce2d325846eb751ea2d407a42f5a49f`
- External preservation snapshot: `C:\Users\Admin\Projects\quantengine-milestone6-preservation-20261123-213556`
- Environment: Windows 10 build 19045, x64; CPython 3.12.10 x64; pytest 9.0.3.
- No existing tracked or untracked work was removed. The snapshot retains the pre-milestone tracked diffs and untracked-file hashes. In-scope existing test files were extended additively; historical pins and artifacts were not rewritten.

## Cost resizing and calculator contract

Previously, actual-entry resize could mutate a registry-owned order before audit/cost calculation. An exception could leave quantity changed while costs remained stale. The simulator could also apply a second notional cap after the cost basis had been calculated. Milestone 6 stages a candidate copy, supplies the actual entry before sizing/audit, calculates sizing and caps before costs, and only publishes validated candidate fields to the registry-owned order after the simulator returns a matching Trade.

`Backtester._resize_for_actual_entry` now requires a two-element tuple/list result from the existing duck-typed `compute(position_value)` interface. Supported amounts are `numbers.Real` scalars (including supported NumPy real scalars) and `Decimal`, excluding booleans, text, bytes and complex values. Values must be finite and nonnegative; malformed arity, conversion errors, calculator exceptions and invalid values are not converted to zero. Decimal and other accepted values are converted to the existing float accounting representation after validation; this preserves the existing representation but can lose precision for high-precision Decimal inputs. No new fee schedule or production cost assumption was introduced.

The final notional cap is applied before cost calculation. In `TradeSimulator.open_trade`, the validated-sizing path rejects any subsequent quantity/notional change. Known refusal before simulator mutation rejects the registry-owned order. Exceptions after simulator mutation may have begun set a halted/unresolved condition; they are not represented as a proven no-fill and are not retried automatically. The focused tests cover candidate immutability, actual entry, cap and cost basis, malformed calculator results, audit refusal, simulator refusal, post-mutation uncertainty, registry terminal state, zero/dust handling and duplicate invocation. Natural built-in cost-calculator failure was not demonstrated; the injected exception tests establish only the failure boundary.

## Walk-forward reporting semantics

Overlapping test windows remain available as rolling diagnostics. Each fold retains its own metrics and boundaries. The result reports repeated test exposure, omitted ranges when `step > test_size`, and explicitly named `exposure_sum_*` diagnostics. Overlapping folds do not expose pooled `total_trades` or `net_profit` as independent totals. Independent aggregate values require disjoint test ranges, an explicit distinct `runner_factory`, known closed/no-open fold state, and matching starting balances. No combined equity curve or pooled drawdown is computed.

This is a compatibility change for consumers that assumed aggregate totals were always numeric. Repository call-site inventory found no production consumer requiring pooled overlapping totals; tests and diagnostic output were updated. A generic runner that cannot prove fresh state or boundary closure is marked non-independent instead of being silently treated as independent. Fold state and crossing-position behavior remain dependent on what the runner exposes; unknown state prevents an independent aggregate.

## Outcome-aware purge and embargo

ML and OOS boundary code now accepts explicit feature-availability and actual outcome interval evidence. It excludes missing, invalid, unresolved, or cross-boundary outcome observations from confirmatory evaluation and records exclusion reasons. Train outcomes reaching an evaluation boundary are purged; evaluation outcomes extending past the block boundary are excluded. Feature availability must precede the decision time. Generic chronological splits without sufficient outcome evidence remain available as diagnostics and are explicitly uncertified for independence. No arbitrary maximum holding horizon was added. When an outcome horizon is unbounded or missing, independence is unavailable rather than presumed.

OOS report serialization adds boundary metadata only when supplied evidence changes the report, preserving legacy serialization where no outcome evidence is provided. Synthetic deterministic 9M report identifiers changed due to the new finite-horizon/boundary exclusions; only test expectations were adjusted. Historical strategy identity pins, Phase 11F/11G frozen geometry, Phase 17/18/19 artifacts, and Phase 33's frozen artifact were not modified or rebuilt.

## Verification evidence

All commands below ran on the final Milestone 6 source tree unless noted. Durations are pytest-reported wall durations.

| Command | Result | Exit |
|---|---:|---:|
| `python -m pytest tests/test_cost_resize_failure_m4.py tests/test_backtester.py tests/test_backtester_hardening.py tests/test_backtester_breakout.py tests/test_backtester_economics_wiring_66.py tests/test_trade_simulator.py tests/test_accounting_9q.py tests/test_verified_corrections_phase4.py -q` | 95 passed, 13 subtests, 5.70 s | 0 |
| `python -m pytest tests/test_walk_forward.py tests/test_walkforward_overlap_m4.py tests/test_quant_math_11b.py -q` | 81 passed, 2 subtests, 3.53 s | 0 |
| `python -m pytest tests/test_outcome_boundary_m6.py tests/test_research_ml_9g.py tests/test_researcher_9l.py tests/test_researcher_9m.py tests/test_oos_temporal_validation_phase1.py -q` | 140 passed, 8.32 s | 0 |
| `python -m pytest tests/test_oos_validation_18.py -q` | 41 passed, 2 failed, 34 subtests, 3.40 s; both failures are the known historical strategy identity expectations | 1 |
| `python -m pytest tests/test_readiness_16.py::TestFrozenRecords::test_strategy_hash_pinned -q` | 1 failed, 1.77 s; expected `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`, observed `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e` | 1 |

The two identity node IDs in the OOS validation run were `TestStrategyIdentity.test_historical_pin_and_unregistered_identity_are_separate` and `TestStrategyIdentity.test_no_strategy_mutation_after_runs`. Both still encounter the current `strategy_core` digest `a6267624…` where historical evidence expects `f79aa68f…`. This milestone did not change identity pins; these are not claimed fixed.

The canonical full suite was not run. The prior 59-failure full-suite result remains historical and is not a final-tree result. Phase 33 builders and artifact-writing tests were not run.

## Changed paths and remaining boundaries

Relative to the preservation snapshot, tracked paths changed for this milestone are `backtesting/backtester.py`, `core/backtesting/trade_simulator.py`, `core/research/ml/analyzer.py`, `core/research/ml/split.py`, `core/research/oos/engine.py`, `core/research/oos/oos_types.py`, `core/research/oos/period.py`, `core/research/oos/validator.py`, `core/validation/walk_forward.py`, `tests/test_backtester_breakout.py`, `tests/test_research_ml_9g.py`, `tests/test_researcher_9m.py`, `tests/test_verified_corrections_phase4.py`, `tests/test_walk_forward.py`, and `BUILD_MANIFEST.sha256`. Existing untracked paths with intended additive changes are `tests/test_cost_resize_failure_m4.py`, `tests/test_walkforward_overlap_m4.py`, `docs/production/QUANTENGINE_CURRENT_STATE_AUDIT.md`, `docs/production/QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md`, and `docs/production/QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md`; new paths are `tests/test_outcome_boundary_m6.py` and this report. The other 82 original untracked files remain hash-identical to the preservation snapshot. The repository remains broadly modified from prior milestones; the snapshot records the initial inventory and diffs.

Remaining risks: source authenticity and full experiment-history independence are unverified; the historical strategy identity mismatch remains; Windows capture/recovery failures remain open; Phase 33 migration remains unauthorized; shared portfolio PR5 remains undecided and unimplemented; runtime-policy identity remains not approved; OS-crash and power-loss durability are not established. No live execution, broker/provider access, credential action, strategy change, cost assumption change, historical pin rewrite, or artifact rebuild occurred.

**No commit or push occurred.**

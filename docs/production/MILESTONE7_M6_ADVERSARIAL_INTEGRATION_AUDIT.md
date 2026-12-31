# Milestone 7 — Milestone 6 Adversarial Integration Audit

**Verdict: PARTIAL / FAIL for independent fold certification and complete outcome-boundary integration.** The principal M6 cost-sizing safeguards pass the focused regression groups, but injected partial registry mutation leaves a conflicting fill state, unresolved state is not durable across restart, and the fold/outcome code has reproducible false-certification and propagation gaps. No remediation was implemented in this audit.

**Classification: PAPER / RESEARCH ONLY — LIVE NO-GO. NO EDGE ESTABLISHED.**

## 1. Repository and preservation

- Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`
- Branch and HEAD: `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`
- Environment: Windows 10 build 19045 x64; CPython 3.12.10 x64; pytest 9.0.3.
- Milestone 6 snapshot verified readable: `C:\Users\Admin\Projects\quantengine-milestone6-preservation-20261123-213556`.
- New pre-audit snapshot: `C:\Users\Admin\Projects\quantengine-milestone7-preservation-20261123-233237`.
- M7-start status: 0 staged, 88 modified tracked paths, 89 untracked files (177 porcelain entries when expanded).
- The M6 snapshot records its pre-M6 worktree as 78 modified tracked paths and 87 untracked files. M6 added 10 newly modified tracked files and changed four already-modified tracked paths in scope (plus the manifest); the earlier tracked work remains present. M6 left 82 of the original 87 untracked files hash-identical, made five intended additive edits, and added two files. M7 added one report and only additive audit notes.
- Relative to the M6 snapshot, all 87 prior untracked files are present; 82 hashes match and five have the additive M6 edits (three audit documents and two characterization tests). The two M6 additions remain present. The M6 tracked patch and M7-start tracked hashes are preserved externally. No credentials were inspected.

The final repository status after this documentation-only audit will include this new report and additive changes to the current-state audit, roadmap, and milestone evidence report. The HEAD and branch remain unchanged.

## 2. Milestone 6 implementation surface

Relative to the captured M6 snapshot, the exact tracked changed paths are:

- `backtesting/backtester.py`
- `core/backtesting/trade_simulator.py`
- `core/research/ml/analyzer.py`
- `core/research/ml/split.py`
- `core/research/oos/engine.py`
- `core/research/oos/oos_types.py`
- `core/research/oos/period.py`
- `core/research/oos/validator.py`
- `core/validation/walk_forward.py`
- `tests/test_backtester_breakout.py`
- `tests/test_research_ml_9g.py`
- `tests/test_researcher_9m.py`
- `tests/test_verified_corrections_phase4.py`
- `tests/test_walk_forward.py`
- `BUILD_MANIFEST.sha256`

Existing untracked paths changed by M6: `tests/test_cost_resize_failure_m4.py`, `tests/test_walkforward_overlap_m4.py`, `docs/production/QUANTENGINE_CURRENT_STATE_AUDIT.md`, `docs/production/QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md`, and `docs/production/QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md`. M6 added `tests/test_outcome_boundary_m6.py` and `docs/production/MILESTONE6_COST_AND_RESEARCH_INTEGRITY_REMEDIATION.md`. These are pre-existing M6 changes under audit; none were edited in M7.

### Cost call paths

Research/backtest callers instantiate `Backtester` and reach `Backtester.run` → `_execute_signal` → `_process_pending_orders`. The actual-entry branch obtains the executable price, applies R:R/directional checks, stages `_resize_for_actual_entry`, then calls `TradeSimulator.open_trade(..., validated_sizing=True)`. A normal returned Trade is compared for quantity, entry, commission and slippage; the candidate is copied to the registered `OrderIntent`, then `OrderRegistry.mark_filled` links the order and Trade. Closed-trade accounting is later performed by `_book_closed_trades` using the simulator registry delta.

`TradeSimulator.open_trade` still has other direct callers, including `core/paper_trading/paper_trading_engine.py`, `core/live/broker_engine.py`, and research helpers. Those routes use the default `validated_sizing=False` unless separately specified; they do not use the Backtester’s staged actual-entry cost candidate. This audit did not exercise live or broker execution. The M6 transactional guarantee must therefore be described as applying to the Backtester actual-entry route, not every simulator caller.

### Walk-forward and outcome call paths

`WalkForwardTester.run` calls `_train` and `_test` per rolling window, records test ranges/indices/timestamps and per-fold reports, then sets the legacy aggregate fields only for non-overlapping ranges under its current state predicate. ML splitting is called by `MlAnalyzer`, but also by `ResearcherExperiments`, `DiscoveryRunner`, and `ConditionalMlEngine`; those latter callers currently call `temporal_split` without passing per-observation outcome evidence. The canonical 9M OOS engine calls `partition` without its new `outcomes` parameter, while its per-period evaluator does apply a separate exit/search-window filter.

## 3. Cost integrity findings

### Verified behavior: PARTIAL PASS

`Backtester._resize_for_actual_entry` copies the order, sets actual entry, computes risk-distance quantity, runs the PositionManager audit, applies the max-allocation cap before cost calculation, and calculates costs from the resulting notional. `TradeSimulator.open_trade(validated_sizing=True)` re-audits and refuses if the audit would alter quantity/notional. The Trade’s quantity, entry, commission and slippage are checked against the candidate before registry fill. The focused cost group passed. Existing tests cover uncapped and capped actual entry, cost basis, calculator exceptions and malformed/negative/non-finite results, Decimal/NumPy values, audit failure, pre-mutation refusal, post-mutation ambiguity and duplicate calls.

This is not a proof for arbitrary simulator adapters. `_simulator_proves_no_fill` compares only `current_trade` identity and trade-registry count. That is sufficient for the inspected built-in simulator’s current mutation order (`current_trade` is assigned before `_persist_state`), but it cannot prove absence of side effects from a custom simulator/persistence hook that writes elsewhere without changing either observable.

### Confirmed injected failure: partial registry transition can remain falsely FILLED

In `OrderRegistry.mark_filled`, order trade ID and `FILLED` status are assigned before the Trade receives its corresponding ID/link. In `Backtester._process_pending_orders`, an exception from `mark_filled` calls `_mark_unresolved_and_halt`. `OrderRegistry.mark_unresolved` accepts only `PENDING`; the helper ignores its false return. An injected transition that sets the order `FILLED` and then raises leaves the order `FILLED` with `trade_id="partial-trade-link"`, while the open Trade has an empty `trade_id`. The run halts, but the records contradict each other and are not marked unresolved.

Reproduction used the existing M6 helper to complete simulator fill, then replaced `registry.mark_filled` with a function that sets `order.trade_id` and `order.status = "FILLED"` before raising. Observed: `_fill` returned false; order remained `FILLED`; Trade remained `OPEN` with no matching `trade_id`; halt flag was true; a subsequent `mark_unresolved` returned false. This is a confirmed failure-boundary defect under injected partial transition failure. It is not evidence that ordinary dataclass assignments naturally raise. Recommended next action: separately authorize an atomic/rollback-safe fill linkage transition and inject failures between each order/Trade assignment.

### Restart/re-entry boundary: NOT DURABLE

`_fill_halted_reason` is an in-memory Backtester field reset by `Backtester.reset`. `OrderRegistry` is in-memory in the inspected Backtester/PipelineContext path. `TradeSimulator` optionally persists its current Trade only; its `quantengine.trade_state.v1` file does not contain the pending OrderIntent, registry status, or Backtester halt reason. Therefore a process restart cannot reconstruct the full unresolved fill transition from this persistence path. A successfully set `UNRESOLVED` status prevents further calls using that same live registry, but no cross-restart lifecycle guarantee is established. Do not infer crash-safe deduplication.

### Calculator behavior: PARTIAL PASS, precision caveat

`_validated_cost_pair` preserves `compute(position_value)` and accepts exactly a tuple/list of length two whose amounts are supported `Real`/`Decimal` values, excluding bool/text/bytes/complex. It converts to float and rejects values that convert to negative or non-finite float. A diagnostic showed `Decimal("1e-1000")` converts to `0.0` and is accepted as zero commission. The documented float conversion caveat therefore includes underflow of a positive amount to zero, not only ordinary rounding. This is a reproducible precision limitation; no evidence shows production fee values approach this range.

## 4. Walk-forward findings

### Overlap reporting: PASS for the tested range arithmetic

The M6 tests and focused run verify `step < test_size`, equality, `step > test_size`, omitted tail/gap ranges, repeated timestamps, per-fold metrics, and withholding of pooled `total_trades`/`net_profit` for overlapping ranges. Exposure sums are explicitly named. Direct callers found by repository search are primarily tests and the `examples/test_validation.py` display; consumers must handle `None` legacy totals when independent aggregation is unavailable.

### Fold-state independence: FAIL

`WalkForwardTester._run_runner` checks that each factory result is a distinct callable object. Later, `run` sets `state_proven = self.runner_factory is not None`; it does not verify that the factory returns isolated Account/TradeRegistry state. It also accepts equal `starting_balance` values as the capital check, although PerformanceAnalytics reports the Account’s original `starting_balance` even if its mutable balance was shared across calls.

Synthetic reproduction: a factory returned a new closure each time, but every closure mutated the same `Account`. Three disjoint test folds completed with equal reported starting balances. The result was `aggregate_semantics="DISJOINT_FOLD_SUM"` and `independent_aggregation_available=True`, while the shared account balance changed from 100 to 118 across training/test calls. Thus the code can claim independent pooled totals for state-coupled folds. This is a confirmed M6 reporting defect. The current factory contract proves distinct callable identity only, not fresh account, positions, registry, or other captured mutable state.

Per-fold reporting remains useful; independent aggregate fields are not safe unless the factory is strengthened to provide observable fresh state or the aggregate is withheld. Open positions are counted only when the returned registry/list exposes statuses; a custom test override can set `boundary_known` directly, so this is also caller evidence rather than an independently enforced lifecycle.

## 5. Outcome interval and purge findings

### Confirmed false completion acceptance in ML interval validator

`core/research/ml/split.py::_interval` treats `complete` by truthiness, not as an explicit boolean or supported status. A diagnostic row with `complete="no"`, `result="UNRESOLVED"`, `decision_bar=1`, `window_size=2`, and `outcome_end_bar=2` returned a valid interval with no exclusion reason. This malformed/unresolved outcome can be admitted to the interval certification path. Recommended next action: separately authorize strict accepted completion/status values and add malformed-marker tests.

### Empty split falsely labeled CERTIFIED

`temporal_split([], outcomes={})` and `walk_forward([], outcomes={})` both returned `independence_status="CERTIFIED"`. The code derives certification from an empty exclusion list without requiring any evaluated rows/folds. Empty or unevaluable input must not be represented as certified independence. This was reproduced with read-only calls.

### Feature/timestamp semantics and legacy split callers

`FeatureSnapshot` and `extract_causal_window` document that features use bars strictly before `decision_bar`; using `window_size` to infer `decision_bar - 1` is consistent with that producer contract, but only for those canonical snapshots. Generic split inputs without a decision bar or explicit feature end remain unverified/excluded when outcome evidence is supplied. Interval fields are numeric bar indices; timezone-aware and timezone-naive datetime intervals are not supported as outcome boundaries.

Without outcome evidence, the legacy `TemporalSplit.to_dict()` still emits `chronological: true` and `no_temporal_leakage: true` unconditionally. The splitter falls back to input order when datetime timestamps cannot convert to float. A reversed datetime fixture remained in input order and returned those true flags. Current outcome-aware use marks the boundary status unverified, but consumers of legacy fields can still over-read those booleans.

### Propagation is incomplete: FAIL for a repository-wide claim

`MlAnalyzer.analyze` passes an outcomes map to the ML split, but `ResearcherExperiments`, `DiscoveryRunner._oos`, and `ConditionalMlEngine` call `temporal_split` without `outcomes=`. Their code can still calculate/report OOS statistics from chronological slices without applying actual outcome-end exclusion. These outputs are not certified by the new interval filter.

The 9M `OosEngine` calls `partition` with fixed `purge_bars`, `embargo_bars`, `outcome_bars`, and a derived maximum expiry, but does not pass per-record outcomes. Thus `partition`'s new discovery-to-OOS and within-period actual-interval filter is inactive in the canonical engine path. `OosEngine._evaluate_period` independently checks candidate/baseline exit bars and entry search windows against the period boundary, which is useful and passed focused tests, but discovery outcome crossing and partition-level certification remain based on the fixed horizon metadata. The `leak_guard` status is descriptive; the inspected engine does not use it as a gate before producing period results. Feature availability intervals are not checked in `_outcome_fits_period`.

The generic ML walk-forward still accepts caller-supplied integer `purge_bars` and `embargo_bars`; when no outcome map is passed the result stays `UNVERIFIED_OUTCOME_BOUNDARIES`, but legacy split serialization still says `no_temporal_leakage: true`. No arbitrary maximum holding period was introduced.

## 6. Failure-transition table

| Failure point | Observed behavior | Classification |
|---|---|---|
| Before candidate staging / during sizing | Candidate is local; exception is routed to registry rejection | Proven pre-fill refusal, focused tests pass |
| During cap/cost calculation | Candidate is not published; registered order retains old economics and is rejected | Proven pre-fill refusal, focused tests pass |
| Simulator validation returns no Trade before mutation | Registry order is rejected; simulator current Trade unchanged | Proven pre-fill refusal, focused tests pass |
| Simulator mutates `current_trade` then raises | Comparator sees mutation; order becomes `UNRESOLVED`, processing halts | Injected path passes; no restart durability |
| Candidate publication fails after Trade creation | Halt/unresolved attempt after simulator acceptance | Fail-closed in process; cross-record recovery not established |
| `mark_filled` raises before any mutation | Unresolved transition can mark pending order | Not independently reproduced in this audit; expected from method contract |
| `mark_filled` raises after partial order mutation | `FILLED` order can remain mismatched because unresolved transition only accepts `PENDING` | Confirmed injected defect |
| After fill registration, before close accounting | Account booking happens only after a later simulator close; simulator persistence stores current Trade, not the order/account ledger | Restart/exactly-once accounting not proven |

`_book_closed_trades` books the newly closed registry slice once in the normal in-memory pass. No crash/restart test establishes exactly-once account booking across the close persistence boundary.

## 7. Test and artifact evidence

| Command | Result | Exit |
|---|---:|---:|
| `python -m pytest tests/test_cost_resize_failure_m4.py tests/test_backtester.py tests/test_backtester_hardening.py tests/test_backtester_breakout.py tests/test_backtester_economics_wiring_66.py tests/test_trade_simulator.py tests/test_accounting_9q.py tests/test_verified_corrections_phase4.py -q` | 95 passed, 13 subtests, 5.61 s | 0 |
| `python -m pytest tests/test_walk_forward.py tests/test_walkforward_overlap_m4.py tests/test_quant_math_11b.py -q` | 81 passed, 2 subtests, 3.38 s | 0 |
| `python -m pytest tests/test_outcome_boundary_m6.py tests/test_research_ml_9g.py tests/test_researcher_9l.py tests/test_researcher_9m.py tests/test_oos_temporal_validation_phase1.py -q` | 140 passed, 8.30 s | 0 |
| `python -m pytest tests/test_paper_trading.py tests/test_order_lifecycle_phase26.py tests/test_trade_simulator.py tests/test_accounting_9q.py -q` | 64 passed, 76.96 s | 0 |
| `python -m pytest tests/test_oos_validation_18.py -q` | 41 passed, 2 failed, 34 subtests, 3.67 s | 1 |
| `python -m pytest tests/test_readiness_16.py::TestFrozenRecords::test_strategy_hash_pinned -q` | 1 failed, 1.71 s | 1 |
| `python -m pytest tests/test_phase33_oos_readiness_snapshot.py::TestPhase33Snapshot::test_artifact_exists_and_is_blocked tests/test_phase33_oos_readiness_snapshot.py::TestPhase33Snapshot::test_snapshot_binds_current_dataset tests/test_phase33_oos_readiness_snapshot.py::TestPhase33Snapshot::test_no_hypothesis_or_execution -q` | 3 passed, 1.91 s | 0 |

The two exact OOS failure nodes are `TestStrategyIdentity.test_historical_pin_and_unregistered_identity_are_separate` and `TestStrategyIdentity.test_no_strategy_mutation_after_runs`. Both observed `strategy_core=a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e` versus historical expected `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. No pin changed.

Phase 33 SHA-256 before and after the read-only nodes: `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4` (identical). The builder-preservation node was deliberately not run because it executes the builder against the frozen canonical artifact. The full suite was not run: the suite contains artifact-writing tests (including that Phase 33 builder test and the conftest artifact watchlist), and running them would violate the no-frozen-artifact-write restriction. No full-suite pass is claimed. Windows tests were not run in this audit.

The read-only synthetic probes reproduced: (1) shared mutable state falsely certified as independent by `runner_factory`; (2) empty ML splits labeled `CERTIFIED`; (3) truthy string completion marker accepted for unresolved outcome; (4) aware datetimes left in input order while serialization claims chronological/no leakage; (5) partial `mark_filled` mutation leaving an inconsistent FILLED order; and (6) positive Decimal underflow to zero cost.

## 8. Findings and verdict by area

- **Cost candidate sizing and simulator equality: PARTIAL PASS.** Main tested actual-entry path is consistent; custom persistence side effects and exceptional fill-link mutation remain gaps.
- **Calculator contract: PARTIAL PASS.** Invalid common values are rejected; finite positive Decimal underflow can become zero.
- **Failure lifecycle/restart: FAIL for restart assurance.** Injected partial registry transition leaves an inconsistent FILLED state, and unresolved/halt state is not durable.
- **Walk-forward overlap arithmetic: PASS for tested index/timestamp ranges.** Overlapping pooled totals are withheld.
- **Fold independence assertion: FAIL.** Distinct runner callable identity does not prove distinct state; reproduced false independent aggregate.
- **Outcome interval boundary primitives: PARTIAL.** Ordinary interval exclusion works in focused cases; malformed completion and empty-input false certification reproduced.
- **ML/OOS propagation: FAIL as a complete integration claim.** Multiple consumers omit outcome evidence; canonical 9M partition call omits it and retains fixed-horizon discovery guard.
- **Historical pins/frozen artifacts: PASS for preservation.** Identity failures remain; Phase 33 hash unchanged.

## 9. Changed files and final verification

M7 changes are documentation-only: this report plus additive M7 sections in `QUANTENGINE_CURRENT_STATE_AUDIT.md`, `QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md`, and `QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md`, with the canonical manifest refresh. No application source, production test, pin, or research artifact was changed.

Final documentation/integrity verification:

- `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` — exit 0; 2,773 entries.
- `python scripts/generate_manifest.py --verify --strict` — exit 0; `MANIFEST_PASS (0 problems)`.
- `git diff --check` — exit 0, no output.
- Local Markdown target validation — pass for the four changed audit documents.
- M7 preservation comparison: all 89 M7-start untracked files remain present; three intended additive documents differ, zero unexpected hash changes, and one new M7 audit file exists. Of all tracked hashes captured at M7 start, only `BUILD_MANIFEST.sha256` changed.
- Final: branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`, 0 staged, 88 modified tracked paths, 90 untracked files. No commit or push.

## 10. Prioritized remediation proposal (not authorized here)

1. Make fill linkage atomic or make partial-link failure transition every involved record to a durable conflict state; test failures between each assignment.
2. Replace the `runner_factory is not None` proof with an enforceable fresh-state contract; withhold pooled totals where the contract cannot be observed.
3. Validate outcome completion with strict supported booleans/statuses; never certify empty partitions.
4. Pass actual outcome intervals through the canonical 9M partition call and relevant researcher/discovery/conditional-ML callers; consume the independence status before presenting confirmatory OOS metrics.
5. Correct or remove unconditional chronological/no-leakage booleans for timestamp inputs the splitter cannot order.
6. Explicitly guard Decimal conversion underflow if nonzero costs must never collapse to zero.

**M7 audit status: PARTIAL — required full-suite verification was not run to protect frozen canonical artifacts, and the reproduced defects remain unresolved. No production changes were made. No commit or push occurred.**

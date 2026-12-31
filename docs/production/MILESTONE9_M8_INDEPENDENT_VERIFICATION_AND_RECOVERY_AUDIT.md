# Milestone 9 — Independent M8 Verification and Recovery Audit

**Verdict: FAIL — REPRODUCED INTEGRITY DEFECTS**
**Classification: PAPER / RESEARCH ONLY — LIVE NO-GO**
**Research status: NO EDGE ESTABLISHED; repository-wide OOS independence NOT ESTABLISHED**

## 1. Scope and evidence labels

This is an audit of the current M8 implementation. No application source or production test code was changed. A FAIL verdict means the bounded audit reproduced integrity problems in fold independence certification and order/Trade re-entry semantics; it does not mean every M8 change failed.
Prior evidence reviewed: [M7 adversarial audit](MILESTONE7_M6_ADVERSARIAL_INTEGRATION_AUDIT.md) and [M8 remediation report](MILESTONE8_TARGETED_INTEGRITY_REMEDIATION.md).

Evidence is separated as follows:

- **M9 verified:** inspected in the current checkout or reproduced with a bounded test/diagnostic.
- **Prior milestone record:** reported in M7/M8 documents, not treated as M9 test evidence unless rerun here.
- **Unverified:** not established by source inspection or an M9-safe test.

## 2. Repository and preservation baseline

- Repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`
- Branch: `codex/production-hardening-next`
- Starting and ending HEAD: `501014b59ce2d325846eb751ea2d407a42f5a49f`
- Environment: Windows 10 x64, build 19045; CPython 3.12.10; pytest 9.0.3.
- Initial status: 0 staged, 91 modified tracked paths, 91 untracked files (182 status entries with `--untracked-files=all`).
- External M9 preservation snapshot: `C:\Users\Admin\Projects\quantengine-milestone9-preservation-20261124-001500`.
- Snapshot contents verified: root, branch, HEAD, status, 2,684 tracked-file hashes, 91 untracked-file hashes and copies, and the unstaged patch. All 91 pre-existing untracked paths remained present and SHA-256 identical at the M9 baseline check.
- The checkout provided in the desktop context was a non-Git `Downloads` export. The named authentic `Projects` repository was found and verified before audit work; no branch switch or checkout repair was performed.

The final state should contain only the new M9 report and the required canonical manifest refresh as M9 changes. All pre-existing modifications remain user-owned. No reset, clean, restore, stash, commit, or push was performed.

## 3. M8 implementation surface inspected

The M8 report describes these relevant paths; source was re-opened independently:

- Walk-forward state certification: `core/validation/walk_forward.py`, especially `_run_runner` (209–246), `_state_handles` (248–272), and aggregate certification (496–526).
- Cost staging and publication: `backtesting/backtester.py`, `_resize_for_actual_entry` (1444–1556), `_validated_cost_pair` (1559–1590), `_publish_candidate` (approximately 1595–1610), actual simulator handoff and registry completion (1210–1278), and unresolved handling (1612–1643).
- Order states: `core/execution/order_registry.py`, `create` (111–173), `mark_filled` (386–424), `mark_unresolved` (444–463), `pending` (233–235), and `terminal` (267–271).
- Simulator mutation and JSON state: `core/backtesting/trade_simulator.py`, `_load_state` (98–111), `_persist_state` (134–156), and `open_trade` (160 onward, persistence after Trade creation).
- PAPER lifecycle persistence, distinct from Backtester: `core/runtime/paper_lifecycle_coordinator.py` (`after_route`, `on_error`, `_unresolved`, `restore`); `core/paper_trading/paper_trading_engine.py` (constructor and candle error boundary); `core/paper_trading/paper_lifecycle_store.py` (`finish_order`, `mark_candle_unresolved`, `load_state`, `_validate_lifecycle_ledger`).
- Interval filtering: `core/research/ml/split.py` (`_interval`, `_apply_outcome_boundaries`, `temporal_split`, `walk_forward`), `core/research/oos/period.py` (`partition` and outcome filtering), `core/research/oos/report.py` (boundary metadata and report identity), plus all caller paths listed in Section 6.
- Accounting and fill consistency: `core/backtesting/trade_simulator.py`, `core/backtesting/trade.py`, `core/backtesting/accounting.py`, and `core/analytics/performance.py`.

M8’s source edits are already part of the user-owned worktree. Their exact diff is not attributed to M9. M9 did not modify those files.

## 4. Walk-forward fold-state isolation

### Verified implementation behavior

A factory returning a callable distinct by object identity is not sufficient by itself. `WalkForwardTester._run_runner` also exposes common handles for the returned Account, Account state, trade registry/containers, and enumerated Trade objects, rejects visible identity reuse, and requires a caller-supplied validator to return the exact boolean `True`. Missing validators, false results, and raised exceptions withhold independent aggregation in the tested paths. Overlapping ranges also withhold the pooled aggregate while retaining per-fold metrics and explicitly named exposure sums.

The implementation explicitly acknowledges at `_state_handles` that closure state may not be returned. The validator’s completeness is therefore a caller contract; object identity checks cannot prove arbitrary hidden dependency isolation.

### Reproduced false certification

A read-only diagnostic created a fresh runner closure, Account, AccountState, TradeRegistry, and Trade for every fold. Each closure captured a shared mutable dictionary not included in the returned state handles; the shared sequence changed the closed Trade P&L. An identity-only validator returned `True` because the exposed handles did not alias.

Observed output:

```text
runner_calls 6
fold_test_profits [2.0, 4.0, 6.0]
state_independence VALIDATED_FRESH_MUTABLE_STATE
aggregate_semantics DISJOINT_FOLD_SUM
independent_aggregation_available True
aggregate_net_profit 12.0
```

Thus a shared hidden mutable dependency can affect results while `independent_aggregation_available=True` is emitted. The report’s `VALIDATED_FRESH_MUTABLE_STATE` label overstates what the validator has established. This is a **confirmed integrity defect** in the certification contract. Different callable identity, different root object identity, and different exposed nested handles are evidence of non-aliasing only for those objects; they do not prove complete isolation.

**Minimal remediation recommendation for a separate milestone:** require a verifiable runner-state bundle/contract that names every mutable dependency relevant to results, or withhold independent aggregation for generic runners whose hidden state cannot be enumerated. Do not attempt to introspect arbitrary Python closures and call that proof. Preserve per-fold diagnostic metrics.

### Other adversarial cases

- Validator missing/false/raising: fail closed in code; fresh M9 walk-forward test group passed, including existing M8 tests for absent contract and shared exposed Account.
- Same runner returned by factory: rejected by `ValueError`; covered by existing regression.
- Shared root Account/Trade container: exposed identity collision sets the state proof false; covered by existing regression.
- Distinct runner closures with hidden/shared state or fresh roots sharing an omitted nested dependency: **not detected** when the validator checks only provided handles; reproduced as above.
- Runner mutation of an omitted hidden dependency: can influence subsequent fold metrics without changing the exposed handle identities; demonstrated by the shared sequence/P&L reproduction.

## 5. Order/Trade linkage and restart/re-entry

### In-process transition

The M8 regression injects a failure after mutating the registry order to `FILLED` with a partial `trade_id`, and after assigning the Trade’s `order_id`. `Backtester._process_pending_orders` catches the exception and calls `_mark_unresolved_and_halt`. `OrderRegistry.mark_unresolved` changes the registered order from `FILLED` to `UNRESOLVED`, preserving assigned fields; `_fill_halted_reason` prevents later calls in that Backtester instance. The M8-focused regression passed in M9.

M9 independently reran the same failure using the test fixture with a temporary simulator state file. Observed:

```text
fill_result False
order_status_after_exception UNRESOLVED
order_trade_id partial-trade-link
trade_order_id m6-cost-ORDER-1
trade_trade_id
in_process_halt_set True
restart_trade_present True
restart_trade_order_id m6-cost-ORDER-1
restart_trade_trade_id
restart_registry_orders 0
reused_intent_status_after_new_registry_create PENDING
pending_count 1
```

This confirms the state is blocked in the same registry/process, but the order and Trade are not linked consistently after the injected partial transition: the order has a `trade_id`; the persisted Trade does not. The Trade simulator JSON stores only the current Trade and update sequence; it does not store the OrderRegistry, fill-halt reason, or a completed order-to-Trade linkage record.

`OrderRegistry.create` on a new registry unconditionally sets the supplied object to `PENDING` after registration. Reusing the same `UNRESOLVED` OrderIntent in a new registry therefore resets it to fill eligibility. In the temporary restart probe, the simulator’s open Trade remained present and separately blocks another fill while open; this does not prove safety after Trade closure, a simulator reset, lost Trade state, or another caller bypassing that one-position check. No persistent registry restore protocol prevents this re-entry.

**Classification:** in-process unresolved transition is **partially verified and blocked**; cross-restart order/Trade consistency and deduplication are **not safely recoverable** from Backtester plus the simulator JSON path. This is a confirmed re-entry gap for a restored/reused unresolved OrderIntent, not evidence that an actual process-crash duplicate fill occurred in production.

### Separate PAPER SQLite lifecycle path

The configured `PaperTradingEngine` rejects competing TradeSimulator JSON persistence when a lifecycle store is configured. The lifecycle coordinator writes `UNRESOLVED` order/candle state on an exception when its SQLite writes succeed. `PaperLifecycleStore.load_state` rejects unresolved/in-progress candles and decisions before returning state; `_validate_lifecycle_ledger` also checks persisted decision/order/position relationships. This is a separate PAPER runtime mechanism and must not be conflated with Backtester’s in-memory OrderRegistry or its optional Trade-only JSON snapshot.

M9 inspected this path but did not run crash-injection or restart tests against its SQLite store. Its source-level fail-closed startup behavior is verified; its process-crash transaction recovery is **not independently tested here**. No OS-crash or power-loss guarantee is established.

### Order status and visibility limitation

`UNRESOLVED` is assigned as a string in `mark_unresolved`, is not included in `OrderRegistry.terminal()`, and has no dedicated accessor; `pending()` does correctly exclude it. Consequently generic callers using only `terminal()` do not see unresolved orders as terminal records. This is a lifecycle visibility limitation; no duplicate-fill path through `terminal()` was demonstrated in M9.

**Minimal remediation recommendation for a separate milestone:** define restore semantics for unresolved intents, prohibit `create()` from converting a preserved unresolved object to `PENDING`, persist an atomic order/Trade linkage and halt/reconciliation record for any restart-supported Backtester route, and add a recovery test matrix. Do not claim durable recovery from an in-memory halt flag.

## 6. Outcome-interval and OOS caller inventory

Classification applies to the caller’s emitted/consumed evidence contract, not merely whether a helper accepts interval arguments.

| Caller / function | Method and evidence actually supplied | How result is used | Classification |
|---|---|---|---|
| `core/research/ml/analyzer.py::MlAnalyzer.analyze` | Calls `temporal_split` and `walk_forward`; passes an outcome map only when nonempty. The split helper requires explicit feature end, complete supported outcome, and actual end interval. | Split metadata is serialized; model metrics are still computed on retained split indices even when the status is unverified or partially certified. Metrics are diagnostic, not a repository-wide certificate. | `DIAGNOSTIC_ONLY` |
| `core/research/conditional_ml/engine.py::ConditionalMlEngine.run` | Calls `temporal_split` with no `outcomes=` argument. | Uses chronological indices for calibration/model diagnostics and includes split metadata showing unverified boundaries. | `DIAGNOSTIC_ONLY` |
| `core/research/researcher/experiments.py::ResearchExperimentRunner` OOS block | Calls `temporal_split(outcomes, ...)` without separate interval evidence. | Hard-codes `confirmatory_independence=False` and diagnostic interpretation in the report. | `DIAGNOSTIC_ONLY` |
| `core/research/discovery/discovery_runner.py::DiscoveryRunner._oos` | Calls `temporal_split(outcomes, ...)` without separate interval evidence. | Hard-codes `confirmatory_independence=False` and diagnostic interpretation. | `DIAGNOSTIC_ONLY` |
| `core/research/oos/engine.py::OosValidationEngine.run` partition | Calls `period.partition(...)` without `outcomes=`; `OosReport.build_report` carries the boundary review in metadata as unverified/diagnostic. | Period replays still run. Partition boundary metadata is removed from the historical report-ID payload and kept in metadata; it is not full-run provenance. | `DIAGNOSTIC_ONLY` |
| `core/research/oos/engine.py::_evaluate_period` → `core/research/oos/validator.py::evaluate_period/evaluate_pool` | Supplies a per-period `evaluation_end_bar` and `require_outcome_boundary=True`; candidate and baseline replay outcomes must have matching decision bars and valid in-period exit/search boundaries to enter the scored pool. | This is a local simulated outcome-boundary filter. It does not establish source authenticity, feature provenance, experiment-history independence, or complete research-run independence. | `INTERVAL_CERTIFIED` |
| `core/research/oos/engine.py::_subevals` → `evaluate_pool` | Subgroup/robustness calls omit `evaluation_end_bar` and do not require boundary evidence. | Their metrics feed regime/symbol/direction robustness summaries. The helper does not boundary-filter those subgroup outcomes. | `UNVERIFIED` |
| `core/validation/walk_forward.py::WalkForwardTester.run` | Uses caller runner/factory and exposed state identity handles; it receives no per-row feature/outcome intervals. It checks only returned open-position state for fold-end censorship. | Per-fold outputs are diagnostic. A separate state-isolation false certification was reproduced in Section 4. | `UNVERIFIED` |
| `core/research/oos_validation/periods.py::split_bars` and `core/research/oos_validation/execution.py::run_frozen_oos` | Validate ordered unique integer timestamps and candle structure, then replay bars; no feature/outcome interval evidence is accepted by the splitter. | Produces an execution funnel, not a certified independent OOS result. | `UNVERIFIED` |

### Shared interval helper behavior and residual boundaries

M9 inspected and tested the M8 split contracts. The focused outcome group passed. A read-only adversarial probe confirmed malformed string/integer completion flags, missing endpoints, zero-length/reversed intervals, and missing decision-bar endpoints do not receive `CERTIFIED`; empty splits are `NO_EVALUABLE_OBSERVATIONS`. Timezone text without a numeric decision-bar endpoint produces no evaluable certified rows. Existing tests cover invalid completion, missing feature evidence, incomplete outcomes, duplicate decision bars, reversed order/chronology, and empty splits.

The helpers reject duplicate `decision_bar` identities. They do not separately reject overlapping outcome intervals within the same retained partition; the current status describes cross-partition outcome-boundary checks, not statistical independence among all exposures. The adversarial probe showed no special overlap exclusion reason. Timezone-aware/naive timestamp interval conversion and the complete set of actual caller combinations are not comprehensively tested. Missing evidence remains diagnostic or unverified in listed callers.

The 9M subgroup calls without boundary arguments are particularly important: main per-period replays have a local boundary check, but subgroup outcomes used for robustness are not constrained by that same period boundary. This is a confirmed **evidence-propagation gap**; it prevents treating robustness/subgroup conclusions as interval-certified.

**Repository-wide conclusion:** OOS independence remains **NOT ESTABLISHED**. Some individual split/replay paths enforce outcome boundaries, but callers omit evidence, some consumers continue producing diagnostic metrics, and one 9M subgroup path does not pass its boundary to the shared evaluator.

## 7. End-to-end cost, quantity, and simulator consistency

M9 re-opened the actual-entry path and reran cost, Backtester, simulator, and accounting tests.

Verified sequence: actual entry is chosen before `_resize_for_actual_entry`; a copied candidate is built; actual-entry stop distance determines quantity; PositionManager audit and final allocation/notional cap are applied; candidate risk/notional fields are updated; costs are computed from final capped notional; candidate is validated and published; simulator performs a consistency audit and refuses if it would change quantity/notional; the Trade is checked against candidate quantity, entry, commission, and slippage before successful fill registration. Accounting consumes the Trade and applies the stored costs on close.

`_validated_cost_pair` requires callable duck-typed `compute(position_value)`, accepts exactly a 2-item tuple/list, accepts supported `Real`/`Decimal` values (including tested NumPy scalars), rejects bool, text, bytes, complex, malformed arity, negatives, non-finite values, conversion failures, and positive values that underflow to accounting `0.0`. It does not replace the production fee schedule. The existing test specifically verifies `Decimal("1e-1000")` is rejected before candidate publication.

**Bounded cost verdict: PASS for the tested actual-entry/simulator handoff.** This does not establish every external custom calculator or every application route. Failure after simulator mutation remains an unresolved lifecycle case as described in Section 5; in-memory unresolved status is not a durable transaction.

## 8. Historical identity and frozen artifact preservation

- Phase 33 canonical artifact SHA-256 read-only check: `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`, matching the recorded value.
- The Phase 33 builder and artifact-writing tests were not run.
- No Phase 33 artifact, Phase 17/18/19 artifact, or strategy identity pin was modified by M9.
- Safe cross-platform digest tests ran: two passed; they wrote only temporary LF/CRLF fixtures.
- Read-only current identity calculation: historical Phase 14 pin `c52e648ca24fb03b9ba818ebb766e32b035b48df201d5a2a1b254d04f7f3d5a6`; current strategy-core digest `a626762473c8c51a9163464142c851b655ad26489e0e2d7f8296ad70179d020e`; current composite canonical digest `ca327024b78c0778577371f492cf184e79313f622cff0a14da87a10dd315acb6`.
- The historical observation expected by `tests/strategy_identity_evidence.py` is `f79aa68f87002fb692d4fa985dfa5da23ba46ab77dbbf348e94232069ec4879e`. The isolated historical observation test failed because observed core `a626…` differs from recorded observation `f79…`. The Phase 14 pin `c52…` is a distinct registered identity and the test’s first pin equality passed.
- No pin or source was changed to hide this mismatch. The failure is historical identity evidence, not attributed to M8.

## 9. Test evidence

All tests below ran in the verified Windows 10 / CPython 3.12.10 / pytest 9.0.3 environment. Each pytest command completed with the test harness reporting 2,774 covered files, no start problems, no test-written files, and no guard restorations. No Phase 33 builder/test ran.

| Exact command | Exit | Result | Duration |
|---|---:|---|---:|
| `python -m pytest tests/test_walk_forward.py tests/test_walkforward_overlap_m4.py -q` | 0 | 16 passed; 2 subtests passed | 3.42 s |
| `python -m pytest tests/test_cost_resize_failure_m4.py tests/test_backtester_breakout.py -q` | 0 | 33 passed; 13 subtests passed | 6.55 s |
| `python -m pytest tests/test_outcome_boundary_m6.py tests/test_oos_temporal_validation_phase1.py -q` | 0 | 27 passed | 3.91 s |
| `python -m pytest tests/test_research_ml_9g.py tests/test_researcher_9m.py -q` | 0 | 82 passed | 7.77 s |
| `python -m pytest tests/test_registry.py tests/test_order_lifecycle_phase26.py -q` | 0 | 9 passed | 84.90 s |
| `python -m pytest tests/test_accounting_9q.py tests/test_trade_simulator.py -q` | 0 | 35 passed | 2.36 s |
| `python -m pytest tests/test_strategy_identity_cross_platform_phase9.py -q` | 0 | 2 passed | 2.32 s |
| `python -m pytest 'tests/test_oos_validation_18.py::TestStrategyIdentity::test_historical_pin_and_unregistered_identity_are_separate' -q` | 1 | 1 failed: observed strategy core `a626…`; expected historical observation `f79…` | 2.19 s |

Additional read-only inline diagnostics (exit 0):

- Walk-forward hidden shared closure state reproduction: independent aggregation incorrectly returned `True` with fold profits `[2.0, 4.0, 6.0]`.
- Order-link interruption and isolated temporary restart probe: order changed to `UNRESOLVED`, Trade persisted without `trade_id`, new registry had no order, and re-registering the same intent changed it back to `PENDING`.
- Outcome-boundary malformed/empty/timezone/overlap probes described in Section 6.
- Strategy digest and Phase 33 SHA calculations described in Section 8.

Not run: canonical full suite; Phase 33 builder/tests or any frozen-artifact writer; live or PAPER runtime session; crash/power-loss tests; SQLite crash injection; historical full identity suite. Passing bounded groups are not a full-suite or system-wide correctness claim.

## 10. Findings and severity

### High — false walk-forward independence certification

- **Path:** `core/validation/walk_forward.py::_state_handles`, `_run_runner`, aggregate decision (209–272, 500–526).
- **Scenario:** a fresh factory runner returns fresh visible state but shares an unreturned mutable closure dependency used to produce fold outcomes; identity-only validator returns `True`.
- **Impact:** pooled disjoint fold totals can be labeled independent even though a mutable dependency spans folds.
- **Evidence:** M9 inline reproduction emitted `independent_aggregation_available=True` and `DISJOINT_FOLD_SUM`, with fold profits increasing from the shared closure counter.
- **Status:** reproduced, confirmed defect.
- **Action:** separate bounded fix to make certification depend on an explicit, verifiable complete state contract or withhold pooled independent aggregation.

### High — unresolved OrderIntent can be re-enabled on registry re-entry

- **Path:** `core/execution/order_registry.py::create` (146–152), `mark_unresolved` (444–463); `backtesting/backtester.py::_mark_unresolved_and_halt`; `TradeSimulator._persist_state`.
- **Scenario:** after an ambiguous partial fill/link transition, restore/reuse the unresolved intent in a new registry. `create()` sets its status to `PENDING`; no order registry or halt record is persisted by the simulator JSON path.
- **Impact:** an ambiguous attempt can become fill-eligible again after re-entry. The currently restored open Trade blocks a second fill while open, but does not provide durable deduplication across close/reset/lost-state conditions.
- **Evidence:** M9 isolated probe reproduced `UNRESOLVED -> PENDING`; the Trade-only state file restored no registry order or halt reason.
- **Status:** reproduced re-entry defect/limitation; no actual production duplicate execution claimed.
- **Action:** separate bounded lifecycle/recovery remediation; persist or reject unresolved re-registration and test all recovery states.

### Medium — partial order/Trade link remains internally inconsistent

- **Path:** `OrderRegistry.mark_filled` mutation order (386–420), `mark_unresolved` (444–463).
- **Scenario:** injected error after order `trade_id`/`FILLED` mutation but before Trade receives matching `trade_id`; unresolved transition changes only order status and retains partial fields.
- **Impact:** in-memory registry order and Trade remain mismatched, although the current Backtester instance halts.
- **Evidence:** M9 injected failure showed order `trade_id=partial-trade-link`, Trade `trade_id=""`, and matching only by `order_id`.
- **Status:** reproduced; safely blocked in the tested process but not reconciled.
- **Action:** future atomic transition or explicit conflict record; do not infer the missing link or mark a normal rejection.

### Medium — 9M robustness subgroups omit outcome boundary evidence

- **Path:** `core/research/oos/engine.py::_subevals` (calls near 407–433) and `core/research/oos/validator.py::evaluate_pool` (boundary filter only when evaluation boundary is supplied, 112–131).
- **Scenario:** subgroup outcome metrics used by robustness classification are computed without `evaluation_end_bar` / `require_outcome_boundary`, unlike main per-period evaluations.
- **Impact:** robustness subgroup evidence is not shown to obey the same per-period outcome boundary; full OOS certification cannot be inferred from per-period checks alone.
- **Evidence:** direct call-path inspection; no dedicated M9 test reproduced a final status change from a crossing outcome.
- **Status:** confirmed evidence-propagation gap; downstream result impact unquantified.
- **Action:** separate audit/fix to pass and enforce explicit boundaries for each subgroup, or keep such results diagnostic and exclude them from confirmatory classification.

### Low / limitation — unresolved status visibility

- **Path:** `OrderRegistry.terminal()` (267–271) does not include `UNRESOLVED`, and there is no dedicated unresolved accessor.
- **Scenario:** consumers relying on `terminal()` cannot see unresolved records in that view.
- **Impact:** lifecycle diagnostics can omit unresolved state unless callers inspect `all()`.
- **Evidence:** source inspection; no downstream failure reproduced.
- **Status:** limitation, not a demonstrated duplicate-fill cause.
- **Action:** make unresolved discoverable in a separately authorized lifecycle change.

## 11. Area verdicts

| Area | Verdict | Basis |
|---|---|---|
| Cost sizing and simulator consistency | **PASS — bounded** | Focused tests passed; final capped notional is cost basis; simulator rejects a second size change; malformed and underflow costs fail closed. |
| Walk-forward overlap arithmetic | **PASS — bounded** | Existing overlap/disjoint/gap/tail tests passed; overlap does not publish pooled independent totals. |
| Walk-forward state independence certification | **FAIL** | Reproduced hidden shared mutable dependency with false independent aggregate certification. |
| In-process order unresolved transition | **PARTIAL** | Injected path changes order to `UNRESOLVED` and halts, but leaves partial linkage fields. |
| Backtester order/Trade restart and re-entry | **FAIL / NOT DURABLE** | Trade-only persistence, no registry/halt persistence, and `create()` re-enables reused unresolved intent. |
| Shared SQLite PAPER lifecycle recovery | **PARTIALLY VERIFIED** | Source blocks persisted unresolved state at startup; M9 did not perform crash injection or database restart tests. |
| Shared interval helper validation | **PASS — bounded** | M8 tests and M9 probes fail closed on covered malformed/empty boundaries; within-partition overlap is not separately screened. |
| Repository-wide outcome evidence propagation | **FAIL / INCOMPLETE** | Several callers intentionally diagnostic; 9M subgroups omit evaluator boundary; no repository-wide certification. |
| Historical identity and frozen artifact | **PARTIAL** | Phase 33 hash unchanged; safe cross-platform digest tests pass; historical observation mismatch remains. |

## 12. Preservation, changed paths, and verification

M9 created only this report and refreshed the canonical manifest for it. No source or test file changed during M9. The 91 existing untracked files were hash-identical before audit testing; the M9 report is the only intended new file. The historical strategy pins and Phase 33 artifact remain unchanged.

Final preservation comparison against the M9-start snapshot: 0 staged, 91 modified tracked paths, 92 untracked files (183 status entries). All 91 pre-existing untracked files are present and hash-identical. All tracked files match their M9-start hashes except `BUILD_MANIFEST.sha256`, which was refreshed for this report. The only new untracked file is this report. No source or test file changed during M9.

Verification: `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` exited 0 and wrote 2,775 entries; `python scripts/generate_manifest.py --verify --strict` exited 0 with `MANIFEST_PASS (0 problems)`; `git diff --check` exited 0 with no output; local Markdown link validation found 2 links and 0 missing targets. The Phase 33 artifact SHA-256 remains `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`. No tests were run after writing this report. No commit or push occurred.

## 13. Recommended next bounded action

Authorize a separate M10 remediation limited to:

1. Remove false walk-forward independence certification for generic runners with hidden/unenumerated mutable state; retain fold diagnostics.
2. Prevent unresolved OrderIntent re-registration from returning to `PENDING`; define explicit recovery/restore semantics and test them. Keep durable restart claims withheld unless order, Trade, and halt/reconciliation state are atomically recoverable.
3. Propagate boundary requirements to 9M subgroup evaluators or classify subgroup robustness as diagnostic-only and prevent it from implying certified robustness.
4. Add focused regression tests for each reproduced case, including shared hidden runner state, order-to-Trade partial linkage, unresolved re-entry, and subgroup outcomes crossing boundaries.

Do not expand this into portfolio recovery, live readiness, historical pin migration, or OOS promotion.

## 14. Permanent project status

- **PAPER / RESEARCH ONLY — LIVE NO-GO.**
- **NO EDGE ESTABLISHED.**
- **OOS INDEPENDENCE NOT ESTABLISHED.**
- Runtime-policy identity remains **NOT APPROVED**.
- PR5 remains **UNDECIDED**; shared-portfolio implementation remains **NOT AUTHORIZED**.
- OS-crash / power-loss durability remains **NOT ESTABLISHED**.
- Historical credential exposure remains unresolved pending independent provider-side revocation and account-activity evidence.
- SENSEX 404-minute requirement versus cited 375-minute session remains unresolved and separate from Delta crypto execution.
- Minimum R:R remains 6.0; production cost assumptions remain unchanged.
- No broker integration or live order authority was added.
- No commit or push occurred.

# Milestone 5 — Owner Decision Readiness and Remediation Impact Assessment

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Research status:** NO EDGE ESTABLISHED; OOS INDEPENDENCE NOT ESTABLISHED  
**Purpose:** Source-backed decision preparation only. This document does not select a policy or authorize implementation.

## 1. Repository and preservation record

Verified repository: `C:\Users\Admin\Projects\ORIGINAL-QUANTENGINE-30OCT`, branch `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`. The checkout has Git metadata. Environment: Windows 10 build 19045 x64, CPython 3.12.10 x64, pytest 9.0.3.

The initial preservation comparison against `C:\Users\Admin\Projects\quantengine-milestone4-final-preservation-20261123` found all 78 modified tracked paths and all 86 then-untracked paths accounted for and hash-identical. There were no missing or unexpectedly changed files. A new pre-edit snapshot was recorded at `C:\Users\Admin\Projects\quantengine-milestone5-preservation-20261123`; it contains the status and path/hash inventories, staged and unstaged patches, copied untracked files, and repository/environment identity. Initial inventory: 0 staged paths, 78 modified tracked paths, 86 untracked paths. Only documentation additions described in the Milestone 5 closeout section of the evidence report were made after capture; no production source, tests, historical pins, or research artifacts were edited.

## 2. Cost resize and cost-integrity assessment

### Verified call path and state boundaries

`Backtester._process_pending_orders` in `backtesting/backtester.py` obtains the eligible next-bar open, applies existing entry/R:R checks, calls `_resize_for_actual_entry`, then assigns the actual entry and fill-bar fields, calls `TradeSimulator.open_trade`, and only after a returned Trade calls `OrderRegistry.mark_filled`. The only production source call site found for `_resize_for_actual_entry` is this pending-order path.

`Backtester._resize_for_actual_entry` mutates quantity and related risk/notional fields before recalculation. It invokes `PositionManager.audit` while `order.entry` still contains the setup entry. The helper then computes optional cost values using the resulting quantity times actual entry. Its broad exception handler suppresses exceptions, leaving any earlier mutations and prior cost fields in place. The accepted cost extension is duck-typed: any object with callable `.compute(position_value)` may be used.

`TradeSimulator.open_trade` in `core/backtesting/trade_simulator.py` performs another `PositionManager.manage`/audit using the now-updated actual entry. This second cap can reduce final Trade quantity after costs have already been computed. It then evaluates post-cost constraints, constructs/validates the Trade, sets `self.current_trade`, persists simulator state, and returns. Consequently, failure before Trade mutation may be a known no-fill; an exception after `current_trade` changes or persistence begins is not proof that no fill occurred. The Backtester currently has a `None` return path that does not itself terminalize the registry order; this is a lifecycle question distinct from cost formula selection.

On close, `TradeSimulator._close_trade` calculates gross P&L from direction, entry/exit and final quantity, then net P&L subtracts the Trade's commission, slippage and applicable funding through `core/backtesting/accounting.py::net_pnl`. Backtester books closed outcomes; `PerformanceAnalytics.analyze` uses Trade results for profit, win/loss, expectancy and drawdown reports. Phase 18 OOS execution (`core/research/oos_validation/execution.py::run_frozen_oos`) derives its funnel from closed Trades; OOS classification and aggregation (`core/research/oos_validation/report.py`) use those economics and counts. A bad quantity/cost pair can therefore affect Trade economics, account equity, win/loss classification, expectancy, drawdown, cost totals, walk-forward fold summaries and OOS reports.

### Reproduced examples and evidence boundary

The M4 characterization fixture reproduced a custom calculator raising after the quantity mutation: old cost fields remained while the mutated order could proceed to the simulator. A separate successful-path synthetic fixture used setup entry 100, stop 90, actual next-bar entry 115, risk amount 120, allocation cap 500 and 1% commission. The resize helper derived quantity 4.8 and commission 5.52 from actual-entry notional 552, but its cap audit used setup entry 100. The simulator subsequently capped the Trade to approximately `500 / 115 = 4.347826`, while commission stayed 5.52; a 1%-of-final-notional illustration would be about 5.00. This is synthetic arithmetic, not a historical trade or estimate of frequency.

Fresh characterization command: `python -m pytest tests/test_cost_resize_failure_m4.py -q` — exit 0, 14 passed, 3 subtests passed, 4.34 seconds wall time. Snapshot guard: 2,769 covered files, no additions/restores, pristine at test start. No source change preceded or followed this test.

The built-in `CostSpec` rejects invalid configured values at construction, and its ordinary valid-input exception trigger was not demonstrated. A custom duck-typed calculator can raise or return malformed values by contract. Invalid return handling is not a robust calculator contract today. The M4 evidence distinguishes reproduced injected failure from natural trigger: natural built-in failure under ordinary valid values remains UNVERIFIED; no trigger frequency is asserted.

### Candidate A — Transactional resize

**Proposed change points:** `Backtester._process_pending_orders`, `_resize_for_actual_entry`, `PositionManager.audit/manage`, and the sizing/cost handoff to `TradeSimulator.open_trade`; narrowly scoped tests around those boundaries. Candidate values should be calculated off the registry-owned order in temporary state. The candidate must carry `entry=actual_entry` before sizing/audit. Apply final quantity/risk/notional caps first; calculate commission/slippage against the exact final quantity/notional; validate the complete tuple; only then publish the candidate fields together to the registered intent.

This is not complete if `open_trade` independently applies another quantity cap after costs. The design must either establish one authoritative final sizing operation consumed by both the Backtester and simulator, or have the simulator reject a candidate whose consumed quantity differs from its cost basis and return a known pre-mutation refusal. The fill-eligible point is after all deterministic sizing, cost and route checks pass and before the simulator begins any operation that could create/persist a Trade. Any later uncertain mutation/persistence result must transition to unresolved and block retry; it cannot be mislabeled rejected.

| Failure point | Candidate state | Published order | Fill / registry result required by proposal |
|---|---|---|---|
| Sizing, cap or conversion fails before publication | Discard candidate | Original untouched | Known pre-fill refusal may be REJECTED; no Trade |
| Cost calculator raises or gives invalid result before publication | Discard candidate | Original untouched | Known pre-fill refusal may be REJECTED; no Trade |
| Audit/required pre-fill persistence fails | Discard candidate | Original untouched | No fill only if boundary proves simulator not entered; otherwise unresolved |
| Simulator refuses before mutation | Candidate may have been published; contract must retain a complete reason | No Trade | REJECTED only with evidence of no fill |
| Trade mutation or persistence outcome uncertain | N/A | Preserve evidence | UNRESOLVED; no automatic retry |
| Simulator accepts exact candidate | Candidate values consumed exactly | Final values match Trade | FILLED once |

Effects: final quantity and risk reflect actual entry and final cap; costs refer to that final quantity; net P&L uses the same pair. Historical comparability is not guaranteed because quantity, costs, eligibility, and later P&L may change. Required tests: success with and without an actual-entry cap; changed and unchanged quantity; calculator exception, malformed tuple, conversion error, bool/string/bytes, negative, NaN/inf; audit failure before publication; simulator refusal before mutation; exception after Trade mutation and after persistence/commit; registry identity and state; final Trade quantity/cost equality; close P&L/report propagation; repeated resize and duplicate fill invocation. Audit persistence semantics and whether the custom calculator interface has compatibility consumers remain unresolved.

### Candidate B — Fail closed on required cost failure

At the known pre-simulator boundary, calculator exception or invalid result should reject the registered order with a stable refusal reason and no fill, provided no simulator/Trade mutation has begun. Registry transition should target the registry-owned OrderIntent. A failed registry transition must preserve an unresolved conflict rather than persist a contradictory rejection. For errors after entering simulator state mutation or persistence, do not infer no-fill: retain unresolved evidence and block retries pending reconciliation.

This would prevent fills with stale economics but changes fill eligibility and thus historical results wherever a failure occurs. It does not by itself solve the successful-path late-cap mismatch; the final cap must still precede cost calculation. Tests must separately inject each calculator failure and each pre-/post-mutation failure; assert no Trade on proven pre-fill rejection, exact terminal registry status, no duplicated accounting, and unresolved state for ambiguous results. Owner decision is required because the behavior can alter research/backtest outcomes.

### Candidate C — Preserve the original order

Illustration only: quantity 10 at setup entry 100 with stop 90 risks 100 by the original distance. If actual entry gaps to 115 while stop remains 90, the same quantity risks 250 on the entry-to-stop distance and has notional 1,150 instead of 1,000. Retaining original size/costs may therefore breach intended risk or notional limits. A notional-based 1% commission example changes from 10 to 11.50; a fixed per-order fee could remain numerically equal only if its fee schedule and triggering assumptions remain valid. This option is not established as safe and can also leave a costs/quantity/notional mismatch. It would need actual-entry validation, cap proof, calculator and fee-basis evidence, and all failure tests above. It may preserve some fills while changing effective risk; history remains incomparable unless the selected behavior is separately versioned.

### Candidate D — Mark the observation invalid/unscored

Invalidity must propagate through Trade/order records, Backtester/account booking, `PerformanceAnalytics` outputs, cost reports, walk-forward fold reports, OOS execution funnel, period classifier, aggregate gates, persisted research records and any serialized artifacts. It must be impossible for an invalid Trade to enter ordinary metrics without an explicit policy. This can preserve diagnostics and exclude unsupported evidence, but it does not protect live in-memory order/Trade consistency, prevent stale costs from affecting account state, or undo erroneous lifecycle accounting. It is not a substitute for a fill-state policy. Tests need invalid status through every consumer and proof that aggregate results cannot silently count the observation as valid.

### Calculator return contract for owner review

Preserve the current extension shape `callable .compute(position_value)` unless a separate compatibility audit supports narrowing it. Proposed result contract: exactly two values `(commission, slippage)`; each is a non-boolean numeric scalar convertible without loss of meaning to the chosen accounting representation, finite and nonnegative. Reject malformed containers, wrong arity, conversion exceptions, booleans, text/bytes, negative amounts and NaN/infinity before publishing order state. Decide explicitly whether `Decimal`, NumPy scalars, and other `numbers.Real` implementations are supported; do not accidentally reject existing custom calculators or silently round through `float`. The calculator must calculate costs from the final capped Trade notional under the selected fee basis. An exception after internal calculator work is still a failed calculation; no partial result should be published.

## 3. Walk-forward overlap and aggregation decision

### Current behavior

`core/validation/walk_forward.py::WalkForwardTester.run` creates index slices and advances by `step`. The constructor rejects nonpositive step but permits `step < test_size`; `WalkForwardResult` sums every fold's trade count and net P&L. Fold reports are retained, but combined drawdown/equity path is not constructed. The generic runner protocol does not enforce fresh account/positions per fold, despite the class documentation claim; reset semantics are caller-controlled. Repository search found the example caller (`examples/test_validation.py`, train 300/test 100 with default equal step), tests (`tests/test_walk_forward.py`, `tests/test_quant_math_11b.py`) and the M4 synthetic characterization. No other caller was found in the inspected repository.

Fresh command: `python -m pytest tests/test_walk_forward.py tests/test_walkforward_overlap_m4.py -q` — exit 0, 10 passed, 2 subtests passed, 4.42 seconds wall time. Snapshot guard: 2,769 covered files, no additions/restores, pristine at test start. The tests characterize existing overlap; they do not select future reporting semantics.

### Options and impact

| Option | Compatibility and reporting | Repeated exposure / capital | Gap and evidence interpretation | Required tests |
|---|---|---|---|---|
| 1. Reject `step < test_size` | Breaking validation for existing overlap configurations and tests; default/example disjoint use remains compatible. Historical run configs must be inventoried. | Prevents repeated test timestamps by construction, not repeated positions across neighboring folds or label horizons. Runner reset remains caller-owned. | `step > test_size` still leaves untested ranges; expose exact omitted indexes/timestamps. | constructor boundary; equal/smaller/larger step; nondivisible tail; stable error; no fold run on invalid config. |
| 2. Permit overlap, report folds independently (**recommended for owner consideration**) | Preserves rolling diagnostic configuration; redesign/rename aggregate totals or label them explicitly as exposure sums, not unique pooled observations. Existing consumers of `total_trades`/`net_profit` may need migration. | Cross-fold timestamp overlap and dependence remain visible. Each fold must identify its own report and reset/carry policy; generic runner cannot prove reset. | Report covered and omitted ranges per fold. Do not pool overlapping fold totals as independent evidence. | fold-local metrics preserved; overlap metadata; no “unique total” claim; caller state reset/carry characterization. |
| 3. Deduplicate outcomes by trade identity | Requires output/API and durable identity semantics; bar timestamp deduplication is insufficient. | Trade identity must include decision/strategy/config/fold, entry/exit and portfolio-path semantics. Same timestamp can produce different trades/configurations; same trade exposure can have different exits and costs. Dedup needs a precedence/accounting rule. | Gaps still reported; dedup cannot make evaluations independent. | collisions, same bars/different trades, same economic idea/different configs, close crossing fold, costs and capital paths. |
| 4. Separate final non-overlapping OOS | Adds a distinct evaluation protocol and likely new data/artifact version; all prior tuning/selection must end before this holdout. | Requires independent final run and explicit capital/position lifecycle. | Strongest confirmatory boundary only if untouched dataset and experiment history are demonstrated; otherwise still selected/reused. | frozen boundary, no training/tuning access, reproducible single final evaluation, label horizon containment. |

Illustrative overlap from M4: for `n=14`, train 4, test 3, step 2, test windows `[4,7)`, `[6,9)`, `[8,11)`, `[10,13)` expose 12 fold indexes but only 9 unique indexes; indexes 6, 8, 10 repeat. Summed synthetic metric 96 versus unique-index sum 72. This is an arithmetic example, not performance evidence. For step 4, windows `[4,7)` and `[8,11)` omit indexes 7 and 11–13. No option is selected; the stated independent-fold preference remains recommendation only.

## 4. Purge, embargo and outcome-horizon evidence

Independence requires event intervals, not only row counts. Required fields and current evidence:

| Information | Required for defensible boundary | Current implementation/evidence | Status |
|---|---|---|---|
| Decision timestamp | Timestamp and timezone/availability convention | Inputs carry ordered bar/index time in relevant paths; full venue/timezone provenance not universal | PARTIAL |
| Feature availability interval | Every input's observation start/end and latest availability at decision | Causal feature checks exist for selected pipelines; no universal feature lineage per row | PARTIAL / UNKNOWN by dataset |
| Label start/end | Per-row outcome interval, not just a nominal horizon | `core/research/ml/split.py::walk_forward` has no per-row label-end; `Discovery9LInput` supplies fixed `outcome_horizon` | MISSING in generic split |
| Pending-order expiry | Maximum pending eligibility window | Some individual protocols encode bounded waiting; not universal across all research callers | PARTIAL |
| Position entry/exit | Actual or simulated interval for every labeled observation | Available only where a Trade record is generated; not bound to every split row | PARTIAL |
| Maximum holding horizon | Enforced finite bound or per-row exit | Phase 11G preregistration says structural stop/target exits only, no time expiry; no finite max structural holding horizon evidenced | NOT ESTABLISHED |
| Evaluation boundary | Exact chronological first/last timestamp and fold assignment | Fold slices/index geometry and OOS periods record boundaries in specific paths | PARTIAL |
| Purge/embargo rationale | Bound justified by max information/outcome overlap | ML split defaults to 0; caller integers cast/clamped and remove row counts. OOS partition records caller-supplied counts and has configured outcome-leakage metadata. Phase 11F/11G freeze 150 purge/25 embargo with feature/pending geometry, but this does not bound structural trade exits | PARTIAL; not universal proof |

`core/research/ml/analyzer.py::analyze` invokes the ML split with defaults 0/0; preprocessing/model fitting is described in M4’s walk-forward independence audit. `core/research/oos/period.py::partition` can exclude caller-specified trailing discovery and leading OOS bars, but a numeric purge/embargo is not proof unless it covers actual label end/information intervals. `core/research/oos/discovery_input.py` applies a fixed `outcome_horizon`; it cannot represent variable structural exit durations. Phase 11F’s frozen 150/25 geometry and Phase 11G preregistration are preserved; no value is changed here.

Where a strategy outcome can remain open until structural stop/target and no finite time bound is enforced, cross-boundary outcome independence cannot currently be established for those observations. Do not invent a horizon. A future contract should purge using actual per-row label end or a separately approved, verified maximum bound and should record why the embargo covers any post-boundary information overlap.

## 5. OOS evidence and Phase 33 preservation

The M4 evidence ladder remains the evidence basis; no OOS builder or artifact was run in this milestone.

| Claim | Phase 17/18/19 evidence status |
|---|---|
| Local cache bytes match canonical row digests in artifacts | PARTIALLY VERIFIED by inherited M4 read-only recomputation |
| Source authenticity/provider identity | UNVERIFIED; hashes are not source authentication and no independent provider receipt/signature was established |
| Complete experiment-history independence | UNKNOWN; full experiment and selection ledger not established |
| Freeze-before-evaluation | PARTIALLY VERIFIED from artifact statements; complete outcome-blind history not proven |
| Reproducibility with fully pinned environment | PARTIALLY VERIFIED at artifact/cache digest level; full dependency/code/source archive is not bound to each result |
| Label/outcome boundary independence | UNVERIFIED; no universal per-row label end or finite structural exit horizon |
| Reported edge | NOT ESTABLISHED; Phase 17 is feasibility-only, Phase 18/19 report zero completed fresh trades and are OOS_BLOCKED |

### Phase 33 migration safety

Inherited M4 evidence: the frozen JSON hash is `D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4`. The previous external-output comparison reported two added quality fields (`invalid_volume`, `irregular_intervals`) and `quality.integrity.monotonic` changing true→false. This M5 pass did not run the builder or Phase 33 tests; it did not freshly reproduce that difference.

Any separately authorized migration should preserve the frozen file byte-for-byte; compare exact input bytes, row order and timestamp units, builder revision, and quality semantics; explain monotonicity; version the schema; write only to a separate versioned artifact path; produce a field-level diff; verify deterministic repeated builds to that isolated path; and prove old/new readers do not conflate the artifacts. No migration is selected or authorized.

## 6. Owner decisions required

These questions are independently answerable; each remains OPEN unless owner records a choice:

1. **Cost-calculator failure:** fail closed on proven pre-fill failure, preserve original order under explicit actual-entry constraints, or mark the observation invalid? Clarify that invalid/unscored alone does not ensure lifecycle/accounting correctness.
2. **Transactional sizing/cost boundary:** approve a design where actual-entry sizing and final notional cap precede costs, with one exact quantity/cost pair consumed by the simulator; what pre-fill audit durability is required?
3. **Ambiguous simulator/persistence outcome:** require unresolved/no retry when mutation may have occurred; what evidence and operator recovery will resolve it? This cannot be called a no-fill merely due to an exception.
4. **Calculator API compatibility:** retain duck typing and define accepted numeric types and exact output structure, or version/narrow the interface after caller inventory.
5. **Walk-forward reporting:** choose among rejecting overlap, independent rolling diagnostics (recommended for consideration), formal trade-level dedup, or separate confirmatory holdout; specify the meaning of legacy pooled summary fields.
6. **Fold state:** require independent account/position reset or explicitly permit state carry, and define how each fold reports capital, open trades, drawdown, and boundary-crossing positions.
7. **Purge/embargo:** define whether per-row label end is required and how to handle labels whose structural exit has no finite maximum horizon. Caller-supplied bars alone are not evidence of sufficient purge.
8. **OOS independence claim:** what external acquisition/experiment evidence is sufficient to promote the current partial claims? Current evidence does not support independent edge.
9. **Phase 33 migration:** separately authorize a versioned artifact migration only after root cause and reader compatibility are documented.

Technical recommendations in this report are not owner approvals, implementation authorization, test acceptance, or release authorization.

## 7. Recommended implementation sequence after separate approval

1. Decide the cost failure classification and whether invalid/unscored status is needed.
2. Approve the calculator contract without unintentionally breaking supported custom calculators.
3. Specify one final sizing/cap calculation and ensure simulator consumes the same final quantity and costs; define the exact fill-eligibility and unresolved boundaries.
4. Approve walk-forward reporting semantics and compatibility handling for aggregate fields.
5. Define fold state isolation/carry and positions crossing fold boundaries.
6. Specify label/feature/outcome interval metadata and purge/embargo derivation; do not set arbitrary values where horizons are unknown.
7. Establish OOS provenance and experiment-ledger evidence before making independence claims.
8. Seek separate artifact migration approval and write only to a new isolated, versioned path.
9. Only after designs are approved, authorize implementation independently; run focused tests, adjacent regression tests, strict manifest, and diff check. Full suite is a separate verification decision.

## 8. Explicitly outside this milestone

No production source or repository tests changed. No cost policy, walk-forward policy, purge/embargo value, fill behavior, strategy, threshold, accounting rule, OOS schema, frozen artifact, historical pin, credential, execution control, or portfolio persistence behavior was changed. No provider was contacted, no artifact builder was run, and no research result was regenerated. No full canonical test suite was run. No commit or push occurred.

**COST REMEDIATION: OWNER DECISION REQUIRED — NOT IMPLEMENTED.**  
**WALK-FORWARD AGGREGATION POLICY: OWNER DECISION REQUIRED; INDEPENDENT-FOLD REPORTING IS A RECOMMENDATION ONLY.**  
**OOS INDEPENDENCE NOT ESTABLISHED. NO EDGE ESTABLISHED.**  
**PAPER / RESEARCH ONLY — LIVE NO-GO.**  
**PR5 UNDECIDED — SHARED PORTFOLIO IMPLEMENTATION NOT AUTHORIZED.**  
**RUNTIME-POLICY IDENTITY NOT APPROVED.**  
**OS-CRASH / POWER-LOSS DURABILITY NOT ESTABLISHED.**

## 9. Verification and closeout

After the documentation additions, `python scripts/generate_manifest.py --write BUILD_MANIFEST.sha256` exited 0 and wrote 2,770 entries; `python scripts/generate_manifest.py --verify --strict` exited 0 with `MANIFEST_PASS (0 problems)`. `git diff --check` exited 0 with no output. A local Markdown target check over the four changed documentation files passed with zero missing targets. No full canonical suite, OOS identity test, Phase 33 builder, or Phase 33 artifact-writing test was run.

The original 86 untracked files remain present: 83 are hash-identical to the pre-edit snapshot, and three existing documentation files have only the intended additive Milestone 5 sections. One new report accounts for the final 87th untracked file. All 78 initially modified tracked file hashes remain unchanged except `BUILD_MANIFEST.sha256`, which was refreshed through the canonical generator. Final status: 0 staged paths, 78 modified tracked paths, 87 untracked paths. The four documentation paths changed in this milestone are this report, `QUANTENGINE_CURRENT_STATE_AUDIT.md`, `QUANTENGINE_PRIORITIZED_REMEDIATION_ROADMAP.md`, and `QUANTENGINE_MILESTONE_EVIDENCE_REPORT.md`; `BUILD_MANIFEST.sha256` was updated. No source or test path changed, and no commit or push occurred.

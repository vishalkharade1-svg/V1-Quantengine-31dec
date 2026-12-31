# Walk-Forward Independence Audit — Milestone 3

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Status:** Chronological split mechanics are partly verified; statistical and experiment independence are not established.

## Implementations reviewed

### `core/validation/walk_forward.py::WalkForwardTester`

The canonical tester copies the supplied history into a list but does not sort or validate timestamps. `run()` takes a train slice `[i, i+train_size)` followed by the immediately adjacent test slice `[i+train_size, i+train_size+test_size)`. Candidate configurations, if present, are scored on that fold's training slice and the best config is run on the following test slice. No test outcome is passed to that fold's candidate selection call path. The Milestone 2 guard rejects non-positive step sizes.

If `0 < step < test_size`, test windows overlap. `WalkForwardResult` sums fold-level trade counts and P&L, so a bar/trade can be represented more than once across folds. This is a **CONFIRMED design limitation**, not necessarily forward leakage within an individual fold. Use non-overlapping OOS windows or disclose and correct overlap before treating totals as independent observations.

The tester does not enforce timestamp chronology, unique data, source provenance, calendar/session correctness, or experiment pre-registration. It passes candidate config objects to the runner by reference; mutation by a runner could affect later candidate/fold evaluation. No mutation was demonstrated in the audited core tester; each caller requires inspection.

### `core/research/ml/split.py`

`temporal_split` sorts opportunity items by decision bar, timestamp, bar, or supplied list index, then partitions train, validation and latest OOS blocks without shuffling. The `walk_forward` function builds expanding chronological folds and accepts `purge_bars` and `embargo_bars`. Defaults are zero. The splitter does not validate duplicate timestamps or feature/label content and does not infer a purge length from the actual outcome horizon.

Phase 11F artifacts record purge of 150 bars and embargo of 25 bars. Their presence proves recorded parameter values, not that those values match the maximum holding/label-overlap horizon. Required derivation evidence is **UNKNOWN** in this audit. Arbitrary nonzero purge/embargo is not a substitute for a label-horizon contract.

### Phase 11G candidate execution

`research/phase11g/execution.py::ResearchPipeline11G` appends the current candle to the event history, then obtains the candidate view. With `full_bars`, it asserts the current feed timestamp aligns with the same index before calling `candidate.signals(idx, view, context)`. Candidate signal implementations must still be reviewed to prove they only use data at or before `idx`; the adapter's alignment assertion alone cannot prove this. Its `run_candidate` executes the production Backtester under a research-only entry-mode patch and uses the same simulator. It is an experiment harness, not independent market-data provenance evidence.

### Feature fitting and labels

`core/research/ml/analyzer.py` separates feature snapshots from outcome records, builds train/validation/OOS indices, and fits target models on training indices before scoring later partitions. This is evidence of intended boundary separation in that path. This audit did not establish the target observation horizon for every target, every preprocessing transform and caller, or whether final OOS outcomes were ever used to select hypotheses in later experiments. The complete experiment registry/history is not present as proof in this review.

## Independence matrix

| Property | Result | Evidence / limitation |
|---|---|---|
| Per-fold train precedes test | CONFIRMED for canonical index slices | Does not validate input's actual timestamps or source. |
| No shuffle in audited splitters | CONFIRMED | Chronological order depends on list/index or `_sorted` key semantics. |
| Test folds do not overlap | NOT GUARANTEED | Canonical `step < test_size` allows overlap; ML step windows are disjoint by their generation logic. |
| Preprocessing fitted on training only | PARTIALLY VERIFIED | Analyzer model fit uses train indices; not all transforms/callers reviewed. |
| Label horizon cannot cross split | UNVERIFIED | Split APIs have no per-label end timestamp contract; purge defaults zero. |
| Hyperparameter choice isolated from test | PARTIALLY VERIFIED | Canonical candidate selection uses train slice, but global repeated experiment selection history is not established. |
| Final OOS untouched across experiments | UNKNOWN | No complete immutable experiment registry or owner-approved preregistration record was independently verified. |
| Dataset authenticity/continuity | UNVERIFIED | See [OOS dataset provenance audit](OOS_DATASET_PROVENANCE_AND_INDEPENDENCE_AUDIT.md). |

## Required controls before independent-evidence claims

1. Require or explicitly validate chronological source rows and immutable dataset identity at every splitter boundary.
2. Ensure scored OOS windows do not overlap when summing trade/P&L totals, or use an explicitly overlap-aware statistic.
3. Persist decision time and label end/settlement time for every supervised target; derive any purge/embargo from actual information overlap, not convention.
4. Fit all data-dependent preprocessing only inside each training fold and record fitted parameters/versions.
5. Freeze candidate family, configuration, selection metric, split plan, and final-test allocation before evaluation; retain every explored variant.
6. Keep final-test outcome access separate from selection and promotion decisions.
7. Reproduce on immutable data and configuration, and distinguish code-split tests from a validated trading edge.

The focused walk-forward, feature-causality, and ML split tests pass as recorded in the Milestone 3 evidence report. They prove specified software boundary properties only; they do not establish a statistically independent or profitable edge.

**OOS INDEPENDENCE NOT ESTABLISHED. NO EDGE ESTABLISHED.**

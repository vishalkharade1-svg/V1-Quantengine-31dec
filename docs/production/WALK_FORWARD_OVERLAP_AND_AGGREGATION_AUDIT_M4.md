# Walk-Forward Overlap and Aggregation Audit — Milestone 4

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Conclusion:** Overlapping test windows are accepted by the generic tester and fold totals are summed. Synthetic characterization confirms repeated exposures; this is a design limitation, not evidence of strategy performance.

## Implementation trace

`core/validation/walk_forward.py::WalkForwardTester.run` forms training and test slices by list index. Candidate selection, if configured, uses the train slice, then the runner evaluates the test slice. The loop advances by `step`; it does not reject `step < test_size`. The result constructor sums fold trade counts and net P&L. It has no timestamp-level deduplication or portfolio-state policy. The tester also does not enforce timestamp ordering, fold-specific holding-period censoring, or whether a caller resets capital/positions. Repository call-site search found the canonical tester in `examples/test_validation.py`, `tests/test_walk_forward.py`, `tests/test_quant_math_11b.py`, and the M4 synthetic test; no additional production call site was found.

The separate `core/research/ml/split.py::walk_forward` uses test width equal to its `step` fraction and advances by that width, yielding disjoint index blocks under its current arithmetic. Its default purge/embargo are zero and its tests do not establish label independence.

## Synthetic overlap measurements

The M4 tests use bar indexes as synthetic timestamps and a deterministic metric equal to the sum of test indexes. Holding horizons below are diagnostic entry-to-label/exit offsets; they are not simulated strategy trades.

| Case | Folds (test ranges, end exclusive) | Test exposures | Unique indexes | Repeated indexes | Synthetic summed P&L | Unique-index sum | Horizon crossings at fold end (1 / 3 / 5 bars) |
|---|---|---:|---:|---:|---:|---:|---:|
| `step == test_size`, `n=13`, train=4, test=3, step=3 | `[4,7)`, `[7,10)`, `[10,13)` | 9 | 9 | 0 | 72 | 72 | 3 / 9 / 9 |
| `step < test_size`, `n=14`, train=4, test=3, step=2 | `[4,7)`, `[6,9)`, `[8,11)`, `[10,13)` | 12 | 9 | 3 (`6,8,10`) | 96 | 72 | 4 / 12 / 12 |
| `step > test_size`, `n=14`, train=4, test=3, step=4 | `[4,7)`, `[8,11)` | 6 | 6 | 0 | 42 | 42 | 2 / 6 / 6 |
| Exact boundaries with non-divisible tail, `n=14`, step=3 | `[4,7)`, `[7,10)`, `[10,13)` | 9 | 9 | 0 | 72 | 72 | 3 / 9 / 9 |

For `step > test_size`, indexes 7 and 11–13 are untested. With `step < test_size`, the same index outcomes are included in multiple fold totals; the aggregate is not a unique-observation total. Holding windows can also extend beyond a fold boundary. Whether a real runner carries a Trade into or out of the test slice is caller-specific and not enforced by this generic class.

## Policy choices

1. **Disallow overlapping test windows:** simplest aggregate interpretation; can reject `step < test_size`. It changes accepted configurations and may break historical comparability.
2. **Allow overlap, report folds independently:** preserves rolling diagnostics while avoiding a misleading pooled total. Cross-fold dependence must remain disclosed.
3. **Deduplicate by timestamp:** requires a defined rule for trade outcomes, costs, competing configurations and overlapping position paths. Deduplicating bars alone does not deduplicate trades or capital paths.
4. **Separate final non-overlapping OOS period:** strongest clean final evaluation boundary, but requires untouched data and an experiment registry covering all prior tuning/selection.

No option is selected and no fold API or strategy result was changed. For evidence claims, independently report each fold and do not sum overlapping outcomes as independent trades unless an explicit deduplication/accounting protocol is approved and tested.

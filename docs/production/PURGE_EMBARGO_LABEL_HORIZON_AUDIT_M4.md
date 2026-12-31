# Purge and Embargo Label-Horizon Audit — Milestone 4

**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO  
**Conclusion:** Split geometry and some rationale are recorded; label and information horizons are not established for every caller. **OOS INDEPENDENCE NOT ESTABLISHED.**

## Semantics

- **Label/outcome horizon:** latest future observation that can determine a training label or outcome for a decision at time `t`.
- **Purge:** remove training decisions whose label information interval overlaps the evaluation interval.
- **Embargo:** withhold a post-boundary interval when training or dependent information could otherwise overlap an evaluation period. It is not a universal substitute for an explicit label-end timestamp.
- **Feature lookback:** historical context needed to compute a feature. It is a causal warm-up requirement; it does not, by itself, mean the feature contains future information. Reuse of observations across train/test may nevertheless create dependence and must be described separately.

Counts in bars are defensible only when bar cadence is validated and the label horizon is expressed in the same bar coordinate. Prefer explicit information intervals / label end times when the outcome horizon varies by observation.

## Caller findings

| Path | Current behavior | Horizon evidence and limitation |
|---|---|---|
| `core/research/ml/split.py::walk_forward` | Accepts `purge_bars=0`, `embargo_bars=0`; casts supplied values with `int`, clamps negative values to zero, removes the last N train rows and skips the first N test rows. | Caller input is opportunity rows; splitter does not receive per-row label end time or derive maximum outcome horizon. Fractional/bool coercion is also possible at this boundary. The 9G analyzer calls it with defaults (`train_size=.5`, `step=.25`) and does not pass purge/embargo. |
| `core/research/ml/analyzer.py::analyze`, `_run_models` | Chronologically splits snapshots; train encoding is fit on training snapshots; model fitting selects training indices. | Labels are supplied separately as outcomes; label-end/holding-period metadata is not part of split geometry. Encoding isolation is a positive control, not proof of all model selection or experiment independence. |
| `core/research/oos/period.py::partition`, `outcome_leakage` | Defaults purge and embargo to zero. `outcome_leakage` can derive a gap from configured `expiry + outcome_bars` and reports `NOT_REQUIRED`, `PROTECTED`, or `UNAVAILABLE`. | The guard depends on caller-supplied horizons; it cannot prove the horizon is complete if a trade can remain open longer or if labels have another information window. `int` conversion occurs in the engine caller. |
| Phase 11F / 11G frozen geometry | Records purge 150, embargo 25, test 1000, step 1000; fold builders enforce chronological, disjoint test blocks. | 11F documentation says purge covers Donchian-100 + swing confirmation 3 + max pending wait 5 + margin, and embargo exceeds order-expiry tail 5. This is a recorded rationale for feature/pending-order geometry. Strategy exits are structural stop/target without a stated maximum holding horizon; therefore it does not establish an upper bound on every realized-trade label. |
| Phase 11G preregistration / fresh runner | 8 hypotheses are registered; fold metrics are specified; each evaluation uses fresh fold execution. | Preregistration reduces result-driven hypothesis changes if honored, but labels can include trades with no time expiry. No evidence here proves open trades are censored/closed at the fold end with a fixed horizon or that experiment history beyond the registered family is complete. |
| `core/research/oos/discovery_input.py` | Rejects discovery rows where `decision_bar + outcome_horizon >= discovery_boundary`. | This explicitly guards one supplied fixed outcome horizon. It cannot establish independent source provenance or model all variable holding times absent a validated horizon. |

## Required derivation

For each target and strategy, record decision time, feature availability interval, label start/end, pending-order expiry, position holding/exit horizon, and evaluation boundary. Set purge from the maximum relevant training-label end that overlaps evaluation. Set embargo only for a separately demonstrated post-boundary dependence. If exits have no finite time horizon, either define and validate a censoring rule or mark cross-boundary outcome independence unavailable; do not invent a finite purge count.

The frozen `PURGE_BARS=0` / `EMBARGO_BARS=0` in the 9M OOS protocol is explicitly its current default, with an outcome-leakage guard intended to avoid invented values. It is not universal proof of independence. The 11F/11G nonzero values are recorded and preregistered, but their relationship to all trade/label horizons remains unverified.

No purge/embargo value, label, strategy, or OOS result was changed. Required next step: attach validated information intervals to labels/outcomes and test fold boundaries using those intervals, including long/unclosed trades and variable horizons.

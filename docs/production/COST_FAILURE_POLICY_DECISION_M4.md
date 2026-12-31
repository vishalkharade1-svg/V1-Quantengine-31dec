# Cost Failure Policy Decision — Milestone 4

**Status:** OWNER DECISION REQUIRED — NO OPTION SELECTED  
**Classification:** PAPER / RESEARCH ONLY — LIVE NO-GO

This document compares policy choices for the reproduced cost-resize/audit failure in [`COST_RESIZE_AND_AUDIT_FAILURE_ANALYSIS_M4.md`](COST_RESIZE_AND_AUDIT_FAILURE_ANALYSIS_M4.md). It does not authorize a behavior change.

## Options

| Option | Execution behavior | Accounting and failure semantics | Historical compatibility | Auditability and tests |
|---|---|---|---|---|
| **1. Fail closed** | A required resize, calculator or audit failure prevents fill and returns an explicit refusal. | Avoids filling with stale economics, but the current caller must distinguish known no-fill from ambiguous simulator outcomes. It changes eligibility where current code continues. | Potentially changes historical fills, trades, metrics and OOS results. Requires separately versioned reruns; old results remain. | Clear refusal event; test every exception/invalid return and ensure no Trade or registry fill. Highest protection against silent inconsistent economics. |
| **2. Transactional resize** | Compute quantity, cap, final costs and required audit in temporary state. Publish only after all succeed. | Prevents partial in-memory mutation. If audit persistence fails before fill, staged values are not published. If the fill itself may have occurred, it still requires an unresolved outcome rather than assuming no fill. | May change quantity/costs and therefore historical outcomes; exact effect depends on final-entry cap and cost calculation order. | Test atomic publication, failure before/after each stage, and consistency of final Trade fields. Audit durability and fill ambiguity need defined contracts. |
| **3. Preserve the original order** | On recalculation failure retain original quantity and original costs if the original order remains valid under its existing contract. | Avoids partial resized state, but can preserve a size based on a different entry and may violate the intended frozen risk amount after a gap. Original costs may also be stale for the actual fill. | Different from current partial mutation and potentially different from both original and resized historical outcomes. | Requires tests for validity at actual entry, risk budget and notional cap. Can be auditable, but still risks silently mismatched economics if “valid” is underspecified. |
| **4. Mark result invalid/unscored** | Preserve the diagnostic/fill record as applicable but exclude the affected observation from scored performance. Whether to allow the simulated fill is a separate choice. | Does not itself prevent account/Trade mutation. The result store and every aggregate must propagate invalid status and avoid presenting partial economics as valid. | Historical rows may need a separate quality annotation; aggregate samples and gates can change without changing fills. | Requires end-to-end invalidity propagation and tests that no report silently includes the observation. Strong forensic visibility, but insufficient alone to protect the lifecycle. |

## Questions requiring owner selection

1. Should a cost-calculation failure change fill eligibility, preserve the original order, or invalidate only the research score?
2. Is audit event persistence part of the pre-fill transaction, and what exact failure leaves the outcome known versus unresolved?
3. Should the final notional cap be applied before cost calculation so costs are based on the exact quantity booked by `TradeSimulator`?
4. Which custom cost calculators are supported, and must they satisfy a finite/nonnegative return contract?
5. How should historical runs be labeled if a selected option changes fill eligibility or cost basis?

## Decision gate

No option is selected. A separate implementation proposal must show exact source changes, failure-state behavior, historical impact, focused tests and an explicit owner decision. Until then, the confirmed defect remains open and cost-derived historical claims remain subject to this limitation.

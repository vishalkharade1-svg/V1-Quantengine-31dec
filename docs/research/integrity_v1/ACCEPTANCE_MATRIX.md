# Acceptance Matrix — Backtest Integrity & Paper Execution Realism V1

| Area | Criterion | Verdict | Evidence |
|---|---|---|---|
| Temporal integrity | No confirmed look-ahead in audited canonical paths | PASS | BT-01 prefix invariance, BT-02 HTF fail-closed, HTF bisect causal selection, builder dedup/sort, pending eligibility delay |
| Cost model | Explicit, consistent application | PARTIAL | Canonical scenarios verified (BT-05/06); zero-cost defaults reachable but labelled + qualification-blocked (F-INT-02) |
| Fill realism | Deterministic documented model | PARTIAL | Touch/intent model + gap/ambiguity rules tested (PF-01…04, BT-04); volume-blind + no partials documented (F-PF-01/02) |
| Partial fills | Correct or conservatively rejected | PASS | All-or-nothing wholesale refusal (PF-02) — conservative by design |
| Accounting | Independent recomputation, zero unexplained mismatches | PASS | Owner ledgers 6/6 reconcile; experiment ΣPnL recomputed; AC-01/02 unit reconciliation |
| Idempotency | Duplicate replay cannot duplicate execution | PASS | PF-04 stale-update skip; registry consume-once; lifecycle dedup tests |
| Restart | Persisted state restores consistently | PASS | Lifecycle resume tests; genuine replay restart restored 1500 bars/2000; unresolved restart fails closed |
| Provenance | Results identify required inputs | PASS | RP-02 job fields; dataset SHA + policy/assumptions/software identity persisted |
| Reproducibility | Identical inputs → identical outputs | PASS | RP-01 determinism; refetch SHA MATCH; canonical EXACT_MATCH reproduction test (existing) |
| E2E | Genuine-data auditable evidence | PASS | Entry-precision 3-job experiment + 1500-candle paper replay, both persisted |
| Regression | No unexplained new failures | PASS | New suites green after fixes; subsets 78/44 passed; known snapshot-guard exit marker documented |
| Safety | No live execution introduced | PASS | No live/order-submission changes; paper package token scan (existing safety tests) |

No criterion marked FAIL. PARTIAL items are documented model limitations,
not hidden defects.

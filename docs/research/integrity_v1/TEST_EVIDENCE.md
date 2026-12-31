# Test Evidence — Integrity V1

All commands run with venv python, `PYTHONPATH=<repo>`, `-p no:cacheprovider`.
Pytest exit 1 on this dirty tree is the known snapshot-guard marker
(SNAPSHOT_GUARD_TREE_NOT_PRISTINE), not a test failure; counts reported separately.

## New targeted suites (this task)

- `tests/test_backtest_integrity_v1.py` — BT-01 HTF future-mutation invariance,
  BT-02 HTF duplicate fail-closed, BT-03 builder duplicate collapse/conflict,
  BT-04 SL-first ambiguity, BT-05 costs exactly once, BT-06 zero-cost
  qualification gate, PF-01 post-cost refusal, PF-02 all-or-nothing,
  PF-03 gap-through-stop at open, PF-04 duplicate/stale update skip,
  AC-01/02 registry+analytics reconciliation, RP-01 determinism (excl.
  generated trade_id), RP-02 job provenance keys.
- `tests/test_admission_gate_v1.py` — ADM-01…ADM-20 (see admission docs).

First run: 9 failed / 25 passed — failures triaged: 2 real code defects in the
new admission `record_current` (dedup race → fixed with BEGIN IMMEDIATE;
revoked-status spread order → fixed), remainder test-parameter errors
(selected-RR target must be 4× risk for 0.5:2; submit kwarg name; snapshot
fingerprint field; simulator booking via canonical book_* calls).
Final: **34 passed** (both new files), plus existing
`tests/test_runtime_admission.py` 5 passed in the combined run (39 total).

## Regression (this task)

- Combined new+existing admission/lifecycle run: 74 passed with the 3
  initially-misparameterized integrity tests, then fixed (see above).
- Full V1 regression set (198 tests incl. direction variant): 198 passed,
  6 subtests (run before this task's admission additions; subsets below
  re-run after).
- Post-change subsets: direction+strategy_lab+autonomous+paper_safety 78
  passed; autonomous alone 44 passed (after registry edit).
- Dashboard smokes: 29/29 (V1 run; frontend changed only by admission
  lines in this task — re-run recorded in final report).

## Genuine-data verification (non-test evidence)

- Entry-precision experiment (3 canonical jobs, untouched window):
  `docs/research/entry_precision_v1.json` + assessment.
- Paper replay 1500 candles: `docs/research/paper_replay_e2e_v1.json`.
- Dataset refetch hash MATCH (466352…d5d0563f, 19,935 rows).
- Owner-instance DB recomputation: 6/6 ledgers reconcile, 0 mismatches.
- Authenticated browser/API reads: coverage+admission live; paper-account
  endpoint timed out >20s (pre-existing, documented F-AC-01).

# Strategy Lab verification record

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
No result below is a profitability, validation, or live-readiness claim.

## Experiments

- **A. Engine correctness (synthetic fixtures, tests only):** strategy-lab
  unit tests cover hashing, spec validation, timing classes, pipeline
  prefix-only context, service fingerprints/ledger/reproduction.
  Existing canonical/backtester/simulator suites pass unchanged.
- **B. Look-ahead resistance:** `PointInTimeBoundaryTests` feeds candles
  one-by-one through the real pipeline and asserts the strategy-visible
  context contains exactly the fed prefix at every step. Registry-path
  eligibility delay, invalidation-before-fill, and next-bar-open
  breakout fills are covered by the existing backtester suites.
  Residual same-bar exit ambiguity is flagged (`ambiguous=True`),
  SL-first — see architecture doc.
- **C. Genuine historical run:** service canonical replay over
  `BTCUSDT_1m_phase17_fresh.json` (11,461 rows; 400-bar window):
  COMPLETED, 0 trades, journal ledger persisted. Full-window run over
  the 5,000-bar Gate-A dataset (`sha256 91bd6378…`, window
  1788301500–1788601500, Class B, costs commission_rate 0.0005 +
  slippage_bps 2.0 USER_ASSUMED): COMPLETED, 6 closed trades
  (1W/5L), net −0.754251, modeled costs 0.652339, final balance
  1999.245749 from 2000. Decision ledger: 3,931 records
  (3,556 REJECTED, 361 ORDER_NOT_CREATED, 5 INVALIDATED, 3 EXPIRED,
  6 FILLED_CLOSED), journal failures 0.
- **D. Reproducibility:** both genuine runs were reproduced via
  `reproduce_job` and returned **EXACT_MATCH** (identical
  `output_fingerprint` 090c10f8… on the 5,000-bar run), despite new
  job_ids/timestamps — the volatile-free fingerprint works where the
  legacy result hash (embeds job_id/created_at) never could.
- **D2. Class A dataset build (genuine journals):**
  `build_class_a_dataset` over the live normalized/delivery journals
  produced a Class A BTCUSDT 1m dataset: 2,060 accepted candles
  (11 deliveries rejected, max receipt delay 315s within the 600s
  bound). The archive was then imported through the service
  (`import_terminal_archive`, sidecar provenance), a 400-bar canonical
  job stamped `CLASS_A_POINT_IN_TIME_VERIFIED` completed, and its
  reproduction returned **EXACT_MATCH**.
- **E. Configuration sensitivity:** fingerprint unit tests prove a
  changed dataset/cost/parameter changes `config_fingerprint` while
  volatile fields do not; verdict tests cover
  BLOCKED_VERSION_MISMATCH / BLOCKED_MISSING_ARTIFACT / MISMATCH.
- **F. OOS separation:** existing holdout reservations (one-use,
  chronological, operator-attested) and walk-forward overlap
  disclosure remain the mechanism; nothing is labelled certified OOS.
- **G. Risk enforcement:** existing RiskEngine gates unchanged (exact
  RR = 2N, geometry, post-cost, caps, kill-switch); rejection reasons
  now persist in the decision ledger instead of log-only.
- **H. Cost sensitivity:** campaign/service cost scenarios remain
  explicitly labelled USER_ASSUMED_NOT_VENUE_VERIFIED; the genuine
  run above books modeled costs once at close.
- **I. Application workflow:** API tests cover strategies list,
  reproduce confirm/202, reproduction verdict, 401 unauthenticated;
  dashboard smokes cover the Research Lab rendering. A live operator
  browser session was not driven in this environment.

## Test evidence (2026-12-26, venv python, `-p no:cacheprovider`)

- `tests/test_strategy_lab.py` — **23 passed** (incl. export route + checksum, Class A builder/import, long-poll progress)
- `tests/test_local_diagnostic_backtest_service.py` — **50 passed**
- `tests/test_workstation_research_backtest_api.py` +
  `test_walk_forward.py` + `test_backtester_breakout.py` +
  `test_counterfactual_simulation.py` — batch total with the above:
  **168 passed, 33 subtests passed**
- Dashboard smokes: **29/29 pass**
- `py_compile` on all touched modules: exit 0

pytest exit code is 1 on this dirty tree solely due to the
snapshot-guard plugin; pass counts above are the test results.

## Known limitations

See `STRATEGY_LAB_ARCHITECTURE.md` §Known limitations. In short:
Class B for service cache datasets without a provenance sidecar
(Class A archives buildable from live journals per D2 and importable
into the service with timing stamping), OHLC-only
execution limits,
with documented intrabar ambiguity, zero-spread canonical context,
funding NONE, one executable builtin strategy, declared-files-only
environment pinning, and no authenticated browser E2E drive.

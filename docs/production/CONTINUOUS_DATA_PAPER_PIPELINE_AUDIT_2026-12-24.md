# Continuous Data and PAPER Pipeline Audit — 2026-12-24 UTC

## Scope and safety

This is a read-only verification of the existing Delta public REST transport and its PAPER candle path. The selected transport is `DELTA_PUBLIC_REST`; no WebSocket transport was enabled. No order endpoint was called, and no strategy, risk setting, PAPER lifecycle, or LiveSafetyGate code was changed. LIVE remains NO-GO and no strategy edge is claimed.

Repository branch at inspection: `codex/production-hardening-next`, HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`. The worktree was already dirty (293 tracked changes at initial inspection); no pre-existing work was reset or cleaned.

## Data lineage verified

`https://api.delta.exchange/v2/history/candles` (public, unauthenticated) → `DeltaHistory.candle_rows` → `VerifiedRestCandleTransport` (raw journal, normalization, duplicate/order/freshness/finality/continuity gates) → verified dispatcher → subscription worker → PAPER closed-candle callback → processed chart-history SQLite.

The Global URL and candle endpoint/parameters match Delta's official API documentation. The REST adapter uses `resolution=1m`, a symbol and Unix-second start/end values. The local selected profile explicitly lists BTCUSDT, DOGEUSDT, ETHUSDT, PAXGUSDT, SOLUSDT and XRPUSDT. The public REST path has no exchange credential or order-write interface. Public candle updates do not establish complete contract terms or PAPER entry eligibility.

## Running application and current journal snapshot

At inspection, the local dashboard and application API health checks returned HTTP 200 on ports 8788 and 8789. The runtime process record points to this checkout and shows start time `2026-12-24T18:39:56Z`. A separate observation of the running application lasted exactly **1,800 seconds**, from `2026-12-24T20:13:06.581967Z` through `2026-12-24T20:43:06.974935Z` (61 samples at 30 second intervals). The raw, normalized and delivery journal files all grew monotonically across all 61 samples. Detailed file sizes and modification times are in `reports/market_data_runtime_observation_20261224.csv`.

The persisted closed-delivery journal held 6,016 actual delivery records at the snapshot. Latest per-symbol deliveries and historical accepted counts in that journal were:

| Symbol | Durable delivery records | Latest accepted candle start (UTC) | Current status |
| --- | ---: | --- | --- |
| BTCUSDT | 1,138 | 2026-12-24 20:12 | PASS for observed REST candle delivery |
| DOGEUSDT | 1,117 | 2026-12-24 20:12 | PASS for observed REST candle delivery |
| ETHUSDT | 1,135 | 2026-12-24 20:12 | PASS for observed REST candle delivery |
| PAXGUSDT | 1,117 | 2026-12-24 20:12 | PASS for observed REST candle delivery |
| XRPUSDT | 1,123 | 2026-12-24 20:12 | PASS for observed REST candle delivery |
| SOLUSDT | 386 | 2026-12-22 20:45 | BLOCKED: no fresh provider candle; preserve stale-data gate |

Every latest delivery for the five current symbols had `dispatch_allowed=true`, reason `MARKET_DATA_ACCEPTED`, and callback result `TRUE`. The chart-history SQLite database contained 8,682 rows at the snapshot, including latest 1m timestamps at 20:12 UTC for those five symbols. SOL's latest chart-history timestamp matched its stale delivery from Dec 22.

These are actual runtime journal records, not fabricated data. The per-symbol counts above are total durable delivery-attempt records, not counts from a newly reset observation interval. At a later check (20:45 UTC), accepted callback-TRUE totals were BTCUSDT 1,162, DOGEUSDT 1,140, ETHUSDT 1,158, PAXGUSDT 1,140, SOLUSDT 377, and XRPUSDT 1,146; each symbol also had a small number of blocked/rejected historical records.

Across the 1,800 second observation window, the raw REST journal appended **32 BTCUSDT, 30 DOGEUSDT, 29 ETHUSDT, 30 PAXGUSDT and 30 XRPUSDT rows**. The closed-delivery journal recorded **30 BTCUSDT, 30 DOGEUSDT, 29 ETHUSDT, 30 PAXGUSDT and 30 XRPUSDT accepted deliveries**. SOLUSDT had no raw REST rows or accepted closed deliveries during the window. Each of the five active symbols ended at candle start `2026-12-24T20:41:00Z` within the observed interval; SOL remained at its 2026-12-22 timestamp.

## Independent read-only provider check

Using the code's Global REST client with retry disabled, a 24 hour 1m query returned provider rows for BTCUSDT (1,411), DOGEUSDT (794), ETHUSDT (1,439), PAXGUSDT (1,431) and XRPUSDT (797), each ending at the queried current candle time. SOLUSDT returned zero rows in that 24 hour window and in the 2 day window. A 7 day SOL query returned old rows ending on 2026-12-20, not current data; the 14 day query was also empty. Therefore SOL remains stale/blocked. This check was read-only and made no order calls.

## Tests and compile

- Focused transport, runtime freshness-gate, entrypoint-gate and strategy-dispatch tests: **74 passed, 13 subtests passed**.
- Dashboard login recovery guidance smoke: **passed**. This validates client recovery guidance; it does not authenticate a user or establish the current password.
- `python -m compileall -q .`: **passed**.
- Full repository `python -m pytest tests/ -q`: **did not complete**. It remained at 64% with no progress for more than 20 minutes; the run had already displayed failures before interruption. `reports/full_pytest_20261224.log` preserves its progress and visible failure markers.
- A follow-up `python -m pytest tests/ -x -q --tb=short` stopped at the first failure: `tests/test_backtester_hardening.py::TestBacktesterLedgerHardening::test_final_candle_entry_stays_open_not_force_closed` (154 passed, 1 skipped, 7 subtests passed before stopping). The test expected an open simulated trade, while the current backtester blocked it with `LEGACY_FILL_BLOCKED_RR` at risk/reward 6.6667. This is outside the live data path and changing strategy or risk rules to satisfy it would violate the prompt, so it was left unchanged. Details are in `reports/pytest_first_failure_20261224.log`.
- The snapshot guard repeatedly reports that the worktree is already not pristine; its baseline mismatch notice is not a clean-tree claim.

## Changed files

- `tests/test_verified_public_candle_transport.py`: align the legacy opt-in test with the selected explicit REST transport and provide its required temporary journal directory.
- `tests/test_phase205_paper_runtime_quality_gate.py`: initialize the checkpoint lock and other production defaults in the test helper that constructs `PaperRuntime` via `__new__`.

No production pipeline code was changed in this audit: observed journals show successful current delivery for five instruments, while the remaining provider-data gap is external and must remain visible and blocked.

## Remaining acceptance gaps

1. SOLUSDT needs fresh public provider candles; a wider historical window returned only stale rows. Do not loosen freshness or dispatch gates to make it pass.
2. Durable journals and chart history prove admission and persistence, but the authenticated dashboard's live counter snapshot was not extractable in this session. This evidence does not prove a specific strategy evaluation, RiskEngine decision, simulator fill, or portfolio accounting event.
3. Contract verification remains separate from candle delivery. Incomplete terms keep PAPER execution eligibility blocked.
4. A login smoke test is not a password recovery or a successful authenticated login. `diagnose_quantengine.ps1` confirms the local admin is configured and both local health endpoints respond. Use the existing administrator username/password; no account was reset.

**Status:** PARTIAL. Five of six symbols passed the 1,800 second observation with current, admitted, persisted 1m candle delivery. SOL remains blocked on stale/empty provider history. End-to-end PAPER decision/fill evidence and a completed full repository test run remain open.

## Continuation audit — 2026-12-24 21:34 UTC

### Current running application and durable REST evidence

The checked-out branch and HEAD remain `codex/production-hardening-next` and `501014b59ce2d325846eb751ea2d407a42f5a49f`. The launcher recognized the existing local process as this checkout and reported that its dashboard and application API checks pass. Direct read-only GET checks returned HTTP 200 for `/dashboard` on port 8788 and `/api/workstation/v1/setup/status` on port 8789. No API key, password, session token, or account was changed. This confirms service availability, not successful administrator authentication.

I re-read the append-only REST, normalized-event, and closed-delivery journals plus the processed-chart SQLite cache without modifying them. The attached [30-minute evidence CSV](../../reports/market_data_window_20261224.csv) covers `2026-12-24T21:04:45Z` through `21:34:45Z`:

| Symbol | Raw provider rows | Normalized events | Accepted closed deliveries | Processed chart rows | Last accepted/processed candle UTC | Verdict |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| BTCUSDT | 31 | 31 | 30 | 29 | 21:33 | PASS for current REST delivery |
| DOGEUSDT | 30 | 30 | 30 | 29 | 21:33 | PASS for current REST delivery |
| ETHUSDT | 30 | 30 | 30 | 29 | 21:33 | PASS for current REST delivery |
| PAXGUSDT | 30 | 30 | 30 | 29 | 21:33 | PASS for current REST delivery |
| SOLUSDT | 0 | 0 | 0 | 0 | 2026-12-22 20:45 last accepted | BLOCKED: stale provider history |
| XRPUSDT | 30 | 30 | 30 | 29 | 21:33 | PASS for current REST delivery |

Every one of the 150 current closed deliveries in the five active-symbol rows had `dispatch_allowed=true`, `dispatch_reason=MARKET_DATA_ACCEPTED`, and `callback_result=TRUE`; there were no callback `FALSE` or `ERROR` records in this window. Each current symbol's latest REST provider row was the forming 21:34 candle and the latest accepted/processed closed candle was 21:33, which is the expected one-minute finality boundary. The 29 chart rows per symbol start at 21:05 because the query's 21:04:45 boundary falls after the 21:04 candle start; the latest persisted row matches the latest accepted candle. SOL's last public provider row was observed on 2026-12-22 and is not admitted as fresh data.

These are current durable runtime observations from the configured Global production REST polling path. They are not WebSocket acknowledgements. The application remains on `DELTA_PUBLIC_REST`; no transport switch was made. Delta's official API reference documents the unauthenticated historical candle GET, required `resolution`, `symbol`, `start`, and `end` values, supported minute/hour/day/week intervals, and a 2,000-candle response cap ([Delta API documentation](https://docs.delta.exchange/)).

### Replay observability correction

The replay harness had been reading `RealTimeEngine.runtimes`, whose values are detached `PaperRuntimeReadView` instances. Those views intentionally omit pipeline and broker handles. As a result, the harness reported zero processed candles even while its real engine routed candles. I corrected the in-process replay observer to read the owned runtime's processed-bar counter and pipeline/broker objects internally, while preserving detached public runtime/order snapshots. The production workstation/API path was not changed by this correction.

Evidence after the correction:

- A 60-frame `SYNTHETIC_FIXTURE` replay reported 60 frames ingested, 59 closed deliveries, 59 engine routes, 59 processed PAPER bars, and zero route errors. Strategy evaluation remained stopped and there were no setups or orders.
- A 900-frame `SYNTHETIC_FIXTURE` replay reported 899 closed deliveries, 899 routes, and 899 processed PAPER bars, with zero route errors and a reconciled unchanged PAPER balance. Strategy evaluation remained stopped, so it produced no setups, decisions, or orders. This is a truthful gate result, not evidence of a strategy signal or a real-market decision.
- With the test process explicitly starting its process-local evaluation gate, a 100-frame fixture still produced no setups; this does not authorize live strategy evaluation or entry arming.
- `python -m pytest tests/test_verified_transport_replay_phase24.py -q --tb=short -k 'captured_capture_delivers_closed_candle_to_pipeline or repair_never_routes_backfilled_history or forming_only_frames_never_create_decisions'`: **3 passed, 33 deselected**. The test harness's snapshot guard printed the pre-existing dirty-tree warning.
- After the following corrections, the full replay module `python -m pytest tests/test_verified_transport_replay_phase24.py -q --tb=short` completed with **33 passed** (10:45). The test harness's snapshot guard printed its existing not-pristine warning.
- `python -m compileall -q data/realtime/verified_replay.py tests/test_verified_transport_replay_phase24.py`: passed.

The previous four replay failures were corrected without opening any strategy or entry gate: reconciliation preserves its instrument-identity tuple key, the fault-injection case uses the harness-owned broker explicitly, shutdown assertions reflect the empty registry after cleanup, and setup-log assertions now verify that a stopped evaluation gate does not claim a strategy signal. The long synthetic setup/order expectations were replaced by a direct stopped-gate assertion because the harness starts with operator evaluation stopped and has no verified contract metadata. Those tests are not evidence of a real-market PAPER order. Risk-ratio behavior remains covered by the separate policy and DecisionEngine suites.

### Acceptance matrix and unresolved issues

| Requirement | Status | Evidence / remaining condition |
| --- | --- | --- |
| Delta Global public connectivity | GREEN for five symbols; BLOCKED for SOL | Current raw REST rows and accepted candles for BTC, DOGE, ETH, PAXG, XRP; no fresh SOL response. |
| Subscription acknowledgements | NOT APPLICABLE to the selected REST transport | No WebSocket is automatically enabled. Do not infer socket subscription state from REST polls. |
| Genuine provider provenance | GREEN for five symbols | Global endpoint journal provenance is `history_rest`; current read-only rows are recorded. SOL has no fresh rows. |
| Continuous operation | GREEN for five symbols in the observed window; BLOCKED for SOL | Repeated rows/deliveries across 30 minutes, 30 accepted rows per active symbol. |
| Closed 1-minute candle delivery | GREEN for five symbols; BLOCKED for SOL | Accepted 21:33 UTC candles and callback TRUE; SOL latest remains Dec 22. |
| Duplicate/out-of-order/freshness integrity | YELLOW | Existing gates and focused replay/freshness tests are present; the durable window does not expose all internal duplicate/out-of-order counters independently. |
| Gap detection/backfill | YELLOW | Synthetic fault-injection/recovery paths are tested, but there was no fresh SOL history to backfill and no actual REST gap-repair event was observed in this window. |
| Persistence | YELLOW | Current processed rows persist in `processed-chart-history.sqlite3`; an application restart round-trip was not performed during this continuation. |
| Indicator integration | YELLOW | Accepted production candles are processed by `PaperRuntime` and the canonical pipeline before being persisted; no authenticated per-indicator runtime snapshot was collected. |
| Strategy evaluation | BLOCKED by operator gate | Runtime defaults strategy evaluation to stopped after restart. No production strategy decisions are claimed. |
| PAPER execution and portfolio accounting | BLOCKED | No verified contract terms for the six configured Global products, no new PAPER order-intent or fill evidence, and no gate arming. The unchanged account reconciliation in synthetic replay does not establish a fill. |
| Exchange write isolation | GREEN | This audit used only public REST GETs and local read-only inspection; no order endpoint was called. |
| Full test suite | UNKNOWN / incomplete | The earlier full suite stalled at 64% and was interrupted; fail-fast encountered the separate legacy backtester RR expectation documented above. |

**P0:** none newly identified. **P1:** none newly identified in the live REST path; full-suite completion and stronger gate/counter diagnostics remain open. **P2:** SOL public candles are absent/stale; six Global contract specs are not verified for PAPER. **P3:** authenticate the local dashboard to expose operator-authorized strategy/evaluation snapshots and collect a full restart round-trip when the operator can sign in.

### Continuation changed-file register

| File | Change | Validation | Behavioral effect |
| --- | --- | --- | --- |
| `data/realtime/verified_replay.py` | Read real owned runtime counters for replay reporting; retained detached public read surfaces and detached order copies. | 60- and 900-frame synthetic replay diagnostics; focused replay tests; compileall. | Replay/test reporting only; no production transport or strategy changes. |
| `tests/test_verified_transport_replay_phase24.py` | Updated replay assertions to preserve detached public views, validate internal fault injection, assert shutdown cleanup, and enforce the default stopped operator gate. | Full replay module: 33 passed. | Test-only. |
| `reports/market_data_window_20261224.csv` | Added a reproducible aggregate of the latest 30-minute raw, normalized, delivery, and processed-chart evidence. | Re-derived from the live journals and read-only SQLite query. | Evidence artifact only. |
| `docs/production/CONTINUOUS_DATA_PAPER_PIPELINE_AUDIT_2026-12-24.md` | Added current runtime evidence, replay correction, acceptance matrix, and unresolved issues. | Compared against live journals, chart DB, test output, and current source. | Documentation only. |

**Final operational classification remains:**

PAPER / RESEARCH ONLY  
LIVE EXECUTION: NO-GO  
STRATEGY EDGE: NOT ESTABLISHED

## Continuation audit — 2026-12-25 UTC

### Restarted runtime check

The current recorded local instance is PID 13472 from this repository, started at `2026-12-25T07:22:15Z`. Both loopback ports are owned by that process. `diagnose_quantengine.ps1` passed: dashboard HTTP 200, application API first-run status HTTP 200, administrator already configured, and no newer monitored PAPER/dashboard source was detected. It also confirmed the saved profile is `DELTA_PUBLIC_REST` for the six configured symbols with a 598 second candle-age limit; the profile applies at launch. This confirms a configured administrator, not a successful password login.

At `2026-12-25T07:28Z`, the delivery journal showed each of BTCUSDT, DOGEUSDT, ETHUSDT, PAXGUSDT and XRPUSDT receiving a `MARKET_DATA_ACCEPTED` closed 1m candle with callback `TRUE` on consecutive minute starts from 07:26 through 07:29 UTC. SOLUSDT had no new provider row or delivery. A new controlled 30-minute observation is running against this restarted process; its output is `reports/market_data_runtime_observation_20261225.csv`. The earlier 30-minute observation remains valid for its recorded process/window, but the restarted process must complete this new window before the same duration can be claimed for it.

### Current authoritative public contract catalog

A read-only GET of the official Global `GET /v2/products?contract_types=perpetual_futures&page_size=100` returned HTTP 200 and all six configured products. The normalized evidence is in [delta_global_contract_catalog_20261225.json](../../reports/delta_global_contract_catalog_20261225.json). Current public fields identify live perpetual products, underlying, contract value/unit, tick size, USDT quote and settlement assets, operational trading status, and no expiry for each symbol. The official Global [contract specifications](https://global.delta.exchange/contracts) independently expose those contract values for all six symbols. Delta's Global API documentation defines order `size` as an integer and derivative order-book size as a number of contracts, verifying a one-contract quantity increment. It does not publish the minimum accepted order size. The combined normalized evidence is in [delta_global_contract_specs_20261225.json](../../reports/delta_global_contract_specs_20261225.json). Therefore quantity step is now verified, minimum size remains unknown, and complete PAPER contract eligibility stays blocked pending the missing minimum-order term.

| Symbol | Product ID | Underlying | Contract value / unit | Tick | Settlement | Minimum / step |
| --- | ---: | --- | --- | ---: | --- | --- |
| BTCUSDT | 139 | BTC | 0.001 BTC | 0.5 | USDT | UNKNOWN / 1 contract |
| DOGEUSDT | 3316 | DOGE | 100 DOGE | 0.000001 | USDT | UNKNOWN / 1 contract |
| ETHUSDT | 176 | ETH | 0.01 ETH | 0.05 | USDT | UNKNOWN / 1 contract |
| PAXGUSDT | 277715 | PAXG | 0.001 PAXG | 0.01 | USDT | UNKNOWN / 1 contract |
| SOLUSDT | 5401 | SOL | 1 SOL | 0.0001 | USDT | UNKNOWN / 1 contract |
| XRPUSDT | 187 | XRP | 1 XRP | 0.0001 | USDT | UNKNOWN / 1 contract |

### Focused test update

The command `python -m pytest tests/test_verified_rest_candle_transport_phase2.py tests/test_verified_public_candle_transport.py tests/test_phase205_paper_runtime_quality_gate.py tests/test_phase206_all_paper_entrypoint_gates.py tests/test_verified_strategy_dispatch_phase5.py -q --tb=short` completed with **74 passed, 13 subtests passed** in 31.67 seconds. Its process returned exit code 1 after the snapshot guard reported the already-dirty tree; all 74 test cases and 13 subtests passed. The separate Phase 24 replay module completed with **33 passed**. The full repository suite is still incomplete and its known backtester expectation conflict remains unresolved because changing RR/risk semantics is out of scope.

### New continuation files

| File | Purpose | Verification |
| --- | --- | --- |
| `reports/market_data_runtime_observation_20261225.csv` | 61 samples at 30 second intervals from the restarted runtime; completion is pending until the observation process exits and the final sample is collected. | Live process 13472 and three append-only market journals are sampled. |
| `reports/delta_global_contract_catalog_20261225.json` | Sanitized authoritative Global public product metadata for all six symbols; missing quantity minimum/step fields remain null. | Public read-only GET returned HTTP 200; no credentials or order routes used. |
| `reports/delta_global_contract_specs_20261225.json` | Official Global product specification fields plus the documented integer contract quantity increment; minimum accepted quantity remains null. | Public contract specifications page and Global API schema fetched read-only; no private or write endpoint used. |

This continuation does not change the operating classification: **PAPER / RESEARCH ONLY; LIVE NO-GO; STRATEGY EDGE NOT ESTABLISHED.**

## Continued runtime verification — 2026-12-25 UTC

### Restarted-process 30-minute observation

The sampler completed 61 observations at 30-second spacing from `2026-12-25T07:29:01Z` through `2026-12-25T07:59:01Z` (30 minutes). Raw REST, normalized-event, and closed-delivery journal sizes continued to advance during the window. The sample series is in [market_data_runtime_observation_20261225.csv](../../reports/market_data_runtime_observation_20261225.csv).

The append-only journals were independently aggregated for that exact window. All 150 recorded delivery outcomes were `dispatch_allowed=true`, `dispatch_reason=MARKET_DATA_ACCEPTED`, and `callback_result=TRUE`.

| Symbol | Raw REST rows | Normalized rows | Accepted closed deliveries | Unique candle starts | Gaps | Duplicates | Candle interval UTC | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| BTCUSDT | 35 | 35 | 30 | 30 | 0 | 0 | 07:28–07:57 | PASS for this REST window |
| DOGEUSDT | 30 | 30 | 30 | 30 | 0 | 0 | 07:28–07:57 | PASS for this REST window |
| ETHUSDT | 30 | 30 | 30 | 30 | 0 | 0 | 07:28–07:57 | PASS for this REST window |
| PAXGUSDT | 30 | 30 | 30 | 30 | 0 | 0 | 07:28–07:57 | PASS for this REST window |
| SOLUSDT | 0 | 0 | 0 | 0 | — | — | none | BLOCKED: provider supplied no candle rows |
| XRPUSDT | 29 | 29 | 30 | 30 | 0 | 0 | 07:28–07:57 | PASS for this REST window |

The one-row difference between raw normalized observations and accepted deliveries for XRP is preserved as observed; it is not filled with a fabricated event. BTC's five extra normalized provider rows are also retained as raw/normalized evidence, while final delivery deduplication admitted exactly one candle at each minute boundary. A read-only query of `processed-chart-history.sqlite3` found 31 persisted 1m rows per active symbol within the inspected range through `07:58 UTC`; no SOL row was present. The chart cache includes the surrounding boundary candles, so its row count is not treated as the delivery count.

This verifies 30 minutes of current REST delivery for five symbols after restart. It does not verify WebSocket subscription behavior; REST remains selected. It also does not establish strategy evaluation, PAPER order intents, fills, or portfolio changes: the operator strategy-evaluation gate remains stopped and the minimum accepted size is still unknown for all six products.

### Direct public candle endpoint check

At `2026-12-25T08:00:00Z`, read-only GET requests to `https://api.delta.exchange/v2/history/candles` were repeated for 1m windows of 15 minutes, 60 minutes, and 24 hours for all six instruments, plus a 7-day SOLUSDT request. Full sanitized counts and latest/oldest timestamps are in [delta_global_candle_window_check_20261225.json](../../reports/delta_global_candle_window_check_20261225.json).

The provider returned HTTP 200 and `success=true` for all checks, but the short 15m and 60m query windows had rows only for BTCUSDT. The 24h response contained rows for BTCUSDT (1,436), DOGEUSDT (1,383), ETHUSDT (1,389), PAXGUSDT (554), and XRPUSDT (1,171), with a latest candle timestamp of `07:59 UTC`; SOLUSDT returned zero rows in both 24h and 7d. Therefore, a successful HTTP/provider status is not evidence that a symbol has usable candles. The runtime's selected longer-window REST polling is currently delivering five symbols; direct SOL history remains unavailable across the wider retry window.

At `2026-12-25T08:40:33Z`, a second read-only 24-hour query confirmed five symbols still had public rows through `08:40 UTC`, while SOLUSDT still had zero. The running process had admitted another 42 closed candles per active symbol after the 30-minute sample ended, through `08:39 UTC`, with zero gaps and no SOL deliveries. See [delta_global_rest_followup_20261225.json](../../reports/delta_global_rest_followup_20261225.json). This extends the five-symbol runtime evidence beyond the initial 30-minute window.

### Current status and reproducibility

- `python -m compileall -q .`: passed after the latest code state.
- Focused transport and PAPER gate suites from this continuation: 74 passed and 13 subtests passed; the test runner returned 1 only because its snapshot guard flagged the pre-existing dirty worktree. The complete replay module separately passed 33 tests. See the prior continuation test record above.
- Dashboard GET `http://127.0.0.1:8788/dashboard`: HTTP 200.
- Workstation setup-status GET `http://127.0.0.1:8789/api/workstation/v1/setup/status`: HTTP 200.
- Authentication itself remains unverified because no existing operator password was supplied; no account or credential reset was performed.
- A read-only query of the local operator table confirmed active `vish` and `vishal` accounts, both with PAPER_ADMIN role. `node tests/dashboard_login_recovery_smoke.js` passed, including the case where a successful sign-in is retained when the subsequent snapshot refresh times out. This validates the frontend recovery behavior, not the user's actual password or a successful browser login.
- `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\diagnose_quantengine.ps1 -FullDependencyAudit`: passed; Python 3.12.10, required packages available, dependency consistency pass, both local listeners and both health checks pass, and no newer monitored runtime/dashboard source detected.
- Fresh full-suite command `python -m pytest tests/ -q` emitted failures across the suite and reached the same slow point near 64% as the earlier run. The Python process remained alive with minimal CPU progress and no test output for several minutes, so it was interrupted. A fresh fail-fast run `python -m pytest tests/ -x -q --tb=short` completed its first failure with **154 passed, 1 skipped, 7 subtests passed, 1 failed** in 35.95 seconds (plus two collection warnings). The first failure is `tests/test_backtester_hardening.py::TestBacktesterLedgerHardening::test_final_candle_entry_stays_open_not_force_closed`; its legacy `OrderIntent` fixture has no stable strategy ID and is blocked by the current fail-closed R:R policy. I did not weaken the policy or edit the assertion. This is outside the REST candle transport path but remains a full-suite blocker.
- The local process remains the configured `DELTA_PUBLIC_REST` runtime. No private credential or exchange write endpoint was used.

The material blockers remain: SOLUSDT has no provider candles; minimum accepted quantity is not published for any of the six Global products; authenticated runtime strategy decisions and PAPER lifecycle evidence are absent while the evaluation gate is stopped; a full persistence restart round-trip is not established; and the repository suite has an unresolved legacy test-fixture failure plus a long-running section near 64%. The quantity increment is verified as one contract for each product. The phase remains **PARTIAL**, not complete.

### Additional evidence file register

| File | Purpose | Verification |
| --- | --- | --- |
| `reports/market_data_runtime_observation_20261225.csv` | 61-point, 30-minute restarted-process journal-size and modification-time observation. | Sampler completed with exit code 0 and a final elapsed value of 1,800 seconds. |
| `reports/delta_global_candle_window_check_20261225.json` | Sanitized direct read-only candle endpoint status, row counts, and timestamp bounds for six symbols/windows. | Live GET requests at 2026-12-25 08:00 UTC; no credentials or write routes. |
| `reports/delta_global_rest_followup_20261225.json` | Post-observation runtime delivery counts and fresh 24-hour public candle response counts at 08:40 UTC. | Five active symbols have 42 additional accepted deliveries each; SOL has none. |
| `tests/dashboard_login_recovery_smoke.js` | Existing sign-in recovery smoke test, rerun to verify the previous timeout screenshot behavior. | `node tests/dashboard_login_recovery_smoke.js`: passed. |
| `docs/production/CONTINUOUS_DATA_PAPER_PIPELINE_AUDIT_2026-12-24.md` | Added the exact restarted runtime counts, direct provider window check, and current remaining blockers. | Derived from journals, read-only chart SQLite query, direct public GET checks, compileall, and prior focused test records. |

## Recorded recovery and public socket diagnostics

The following checks used isolated processes and temporary storage. The workstation remains configured for REST. No socket frames were sent to its running PAPER engine.

- A 360-second public capture per symbol at `wss://public-socket.delta.exchange` recorded a subscription echo and six `candlestick_1m` frames with consecutive starts for each of the six products, including SOLUSDT. The existing verifier still returned false for each because it received no `trades` frames. The captures and their verifier inputs are in `reports/ws_capture_20261225_extended/`. A 65-second check of the public endpoint named in the Global documentation returned heartbeats and subscription echoes without market frames. The documentation and observed behavior differ, so the endpoint choice remains an open issue.
- Replaying each captured bundle through the isolated existing PAPER runtime processed five closed candles per symbol, with zero route errors and zero gaps. No setups, orders or closed trades were produced. The replay reports and summary are in `reports/ws_replay_20261225/` and [delta_global_ws_replay_summary_20261225.json](../../reports/delta_global_ws_replay_summary_20261225.json). Replay does not establish continuous production socket operation or enable PAPER entries.
- `python -m scripts.verify_recorded_candle_restart --journal <raw-rest-candles.jsonl> --output reports/recorded_candle_restart_20261225.json` passed for all six products. The check selects three consecutive recorded rows observed after their bucket end, reconstructs a temporary transport, reopens its journals, and verifies that the previous candle is not emitted again and the next candle is emitted once. A controlled clock is used. SOLUSDT uses an older recorded window. This checks recovery of saved observations and does not establish a fresh SOL feed.
- The processed chart cache now validates positive prices and finite nonnegative volume and serializes the duplicate check and insert in one SQLite transaction. `python -m pytest tests/test_processed_candle_history.py tests/test_processed_chart_runtime.py -q --tb=short` reported 6 passed. The command returned 1 because the existing snapshot guard detected the dirty worktree. The running process requires a restart to load the cache change.

The additional changed files are `scripts/verify_recorded_candle_restart.py` for isolated recovery verification, `core/monitoring/processed_candle_history.py` for chart data validation and atomic writes, and `tests/test_processed_candle_history.py` for the corresponding checks. The new report and capture files contain the recorded evidence. The phase remains PARTIAL because the selected REST feed lacks fresh SOL candles, the contract minimum remains unknown, and production PAPER decisions and fills remain unverified.

## Historical window boundary follow-up

The historical downloader now derives an omitted start from the requested end, and rejects ordinary response rows outside their requested chunk. The bounded overlap retry remains in place. Provider-history responses now report the number of expected, present and missing closed buckets across the requested window, including missing leading and trailing intervals. The chart still displays at most 120 rows and reports whether display truncation occurred. A full requested window is not inferred from a gap-free returned subset.

The public read-only check recorded in [delta_history_boundaries_20261226.json](../../reports/delta_history_boundaries_20261226.json) queried the Global endpoint for one day of 1m history per symbol. Returned row counts were BTC 1,437, DOGE 1,381, ETH 1,390, PAXG 730, SOL 0 and XRP 1,347. No internal gaps were observed in the returned nonempty subsets. These are historical rows and do not prove ongoing delivery. The requested windows were not fully covered.

The focused boundary and provider-history test command reported 6 passed and 2 subtests passed. Its exit code was 1 because the existing snapshot guard detected the dirty worktree. An earlier invocation used an incorrect pytest class name and collected no tests. The transport suite plus boundary tests separately reported 42 passed and 11 subtests passed, with the same guard exit code.

| File | Change and validation |
| --- | --- |
| `core/exchanges/delta/delta_history.py` | Anchor default start to end and reject out-of-window rows. Covered by boundary and transport tests. |
| `data/candle_history_coverage.py` | Count closed-bucket coverage, including window boundaries. Covered by boundary tests. |
| `core/monitoring/workstation_application_api.py` | Report requested history coverage and display truncation. Covered by the focused provider-history test. |
| `tests/test_delta_history_boundaries.py` | Regression tests for timestamp bounds and coverage. |
| `tests/test_workstation_application_api_phase1.py` | Extend the provider-history fixture and coverage assertions. |
| `scripts/check_delta_history_windows.py` | Reproducible public historical-window observation. Run `python -m scripts.check_delta_history_windows --output reports/delta_history_boundaries_20261226.json`. |
| `reports/delta_history_boundaries_20261226.json` | Actual public response counts and timestamp bounds. |

The running workstation needs a restart to load the provider-history response change. No runtime transport, strategy, risk or PAPER lifecycle settings were changed in this follow-up. The phase remains PARTIAL.

### Recent delivery journal cross-check

The latest retrospective 1,800-second window in the existing closed-candle delivery journal contained 30 accepted callbacks each for BTCUSDT, DOGEUSDT, ETHUSDT, PAXGUSDT and XRPUSDT, with no duplicate starts or missing minutes between starts. SOLUSDT had zero outcomes. This is a journal aggregation, not a new timed observation or proof of strategy execution. Exact Unix bounds and last observed timestamps are in [candle_delivery_recent_20261226.json](../../reports/candle_delivery_recent_20261226.json).

The new `scripts/summarize_candle_deliveries.py` reads a journal without changing it and supports a fixed `--end` for reproducibility. Its output above was generated with `python -m scripts.summarize_candle_deliveries --journal <closed-candle-deliveries.jsonl> --seconds 1800 --end 1798196316 --output reports/candle_delivery_recent_20261226.json`. The script and report add no runtime behavior.

## Indicator continuity and alignment follow-up

The workstation technical-series read model now resets indicator warm-up at missing intervals. It reports the latest contiguous candle count, gap count, age and per-indicator readiness. The dashboard applies the same continuity rule to its display-only SMA, EMA, RSI, Bollinger and ATR calculations and avoids connecting plotted segments across missing values. Provider-history cards no longer receive processed-candle overlays. Native technical values are not applied to aggregated-timeframe charts.

The Market Intelligence workspace now includes a closed-candle alignment snapshot. It compares processed candle starts across the selected transport's instruments and reports missing, stale, lagging or degraded feeds. An aligned verdict requires every listed instrument to have a fresh processed candle at the same start and a successful feed status. This is a read-only diagnostic and does not alter strategy decisions.

The changed files are `core/indicators/technical_series.py`, `core/monitoring/paper_workstation.py`, `core/monitoring/dashboard.html`, `data/candle_alignment.py`, `tests/test_technical_series.py`, `tests/test_candle_alignment.py` and `tests/dashboard_chart_continuity_smoke.js`. The Python continuity, alignment and chart persistence tests passed 14 cases before the final freshness-label adjustment. The dashboard continuity and chart smoke checks passed, and the embedded script parsed successfully. The Python process returned 1 because of the existing dirty-tree snapshot guard. These changes require a workstation restart to load the Python read model.

### Six-symbol public socket and product-detail checks

An isolated 131.31-second connection sent the existing six-symbol candle and trade subscription payload to `wss://public-socket.delta.exchange`. A candle subscription echo and 12 candle frames were observed. Each symbol had two distinct starts, one 60-second rollover, and no nonminute steps. No trade frames were observed. A separate 75.22-second client-initiated resubscription received a candle echo and one candle frame per symbol. This does not establish automatic disconnect recovery or production PAPER delivery. Results are in [the first session](../../reports/delta_global_multiplex_20261226.json) and [the resubscription](../../reports/delta_global_multiplex_resubscribe_20261226.json). The existing evidence gate still requires trade evidence and was left unchanged.

Public `GET /v2/products/{symbol}` returned the expected product identity for all six symbols. None returned the queried minimum-order-size or quantity-step fields. The [product-detail report](../../reports/delta_global_product_details_20261226.json) records the available fields. The [Delta API documentation](https://docs.delta.exchange/) describes integer order size and a product-specific minimum-size rejection, but does not establish the minimum value for these products. PAPER eligibility remains blocked.

The new reproducible utilities are `scripts/check_delta_multiplex_candles.py` and `scripts/check_delta_product_details.py`. The final focused Python run reported 15 passed, with exit code 1 from the existing dirty-tree snapshot guard. Both dashboard chart smoke tests passed after adjusting the chart attribute assignment for the test DOM. The selected production transport remains REST.

The final expanded focused run, including historical boundary tests and the missing-runtime snapshot test, reported 21 passed and 2 subtests passed. The snapshot guard still returned exit code 1. Alignment also includes runtime instruments absent from the transport report and degrades when the transport reports an unrepaired integrity gap.

## PAPER stage invocation evidence

Added process-local observations around the existing setup, decision, execution and risk stage calls. The observations distinguish paused, disabled, validation-skipped, completed and failed calls. Decision candidate outcomes and risk intent counts are per invocation, so repeated candidates are possible. The terminal separately reports calls recorded by the PAPER adapter. These counters do not certify exchange writes or simulated fills.

The [recorded-stage report](../../reports/recorded_paper_stages_20261226.json) contains 12 isolated replays of the six captured public bundles. With the replay evaluation gate stopped, each symbol delivered five closed candles and all four strategy stages were paused five times. With evaluation requested in the isolated replay, each symbol completed five setup, decision, execution and risk stage calls. All runs had zero route errors and zero PAPER adapter calls. No candidates were accepted or rejected, and no risk intents were created. New-entry authorization remained disarmed throughout.

The replay harness uses its existing explicit-cut instrument fixture and controlled clock. It establishes stage invocation on saved exchange frames, not production contract eligibility, a fresh live feed or a simulated fill. The replay did not start or alter the workstation. The full result remains PARTIAL.

Changed files for this increment include `core/pipeline/stage_observations.py`, `core/pipeline/institutional_pipeline.py`, `core/monitoring/paper_workstation.py`, `core/monitoring/dashboard.html`, `tests/test_pipeline_stage_observations.py`, `tests/test_paper_strategy_evaluation_gate.py`, `scripts/verify_recorded_paper_stages.py` and `reports/recorded_paper_stages_20261226.json`. The focused stage/gate tests reported 4 passed, and both dashboard chart smoke tests passed. The pytest snapshot guard still reports the dirty tree. Repeat with `python -m scripts.verify_recorded_paper_stages --captures reports/ws_capture_20261225_extended --output reports/recorded_paper_stages_latest.json`.

### PAPER routing topology and isolated fill test

The active realtime `BrokerEngine` dry-run branch calls the owned `TradeSimulator.open_trade` after the existing lifecycle, portfolio and order gates. It returns before the live executor branch. The injected `PaperExecutionAdapter` is present but its `execute` method is not the fill path for this broker. Its recorded calls therefore cannot be used as a fill count. The terminal now shows the adapter call count separately from the simulator's open position and closed-trade registry count.

The isolated `test_fill_is_captured_and_restored_from_sqlite` fixture exercises a simulated fill and restart using explicitly mocked policy and book evidence. It now also intercepts `httpx.Client.send` and verifies zero calls during the PAPER candle. This is evidence for that test path and transport seam, and does not establish an actual market-triggered fill or count all possible external transports. The recorded-candle replays above created zero risk intents and fills. The new assertion is in `tests/test_paper_runtime_h3_lifecycle.py`.

The expanded execution-lifecycle test command reported 38 passed and one failure in `TestEngineIdempotency.test_risk_engine_not_called_twice_for_same_setup`. That test drives its own `WorldPipeline` and expected one order but observed zero. The new stage instrumentation is not on that test's direct `analyze` call path. No risk policy or assertion was relaxed. The final focused stage, alignment and isolated fill checks reported 9 passed, with the existing dirty-tree snapshot guard returning exit code 1.

The execution-lifecycle failure was traced to a hardcoded expected setup ID containing target 170 while the fixture actually generated target 150. The test now derives the ID from the first generated setup, verifies that it stays identical on the second pass, and still requires exactly one order. The expanded rerun reported 48 passed. The snapshot guard continues to return exit code 1.

### R:R policy discrepancy

A fresh process resolved the selected institutional strategy's fixed-target reward/risk to 4.0, while `config.risk_settings.TRADING_MIN_RISK_REWARD` is 6.0. The persisted policy contains numerator 0.5 and denominator 2. The current `risk_reward_allowed` implementation compares the submitted ratio to the selected policy value, and this check does not independently enforce the configured floor. This conflicts with the master prompt's 6:1 requirement. The terminal now reports the selected value, configured floor and comparison. No policy setting, risk calculation or lifecycle gate was changed in this increment. The discrepancy requires a decision about the intended authority before claiming risk acceptance.

### PAPER floor enforcement follow-up

The master prompt explicitly requires the existing 6.0 minimum. PAPER sizing and dry-run routing now reject planned targets below the configured floor, and the standalone PAPER fill path applies the same check. The selected policy and its persisted values remain unchanged. The live route and frozen research calculations retain their existing behavior. The terminal shows the selected ratio and floor separately and explains the PAPER refusal. This is a planned price-distance ratio, before fees and slippage.

`tests/test_paper_rr_floor.py` covers the 4.0 and 5.99 refusals, the 6.0 boundary, invalid values, the risk sizing path and a simulated PAPER route refusal. The existing focused regression run reported 75 passed and 6 subtests passed. The new floor tests reported 10 passed. The snapshot guard returns exit code 1 because the worktree differs from its frozen manifest. No real trade or live market-triggered fill is established by these tests.

Risk-stage observations also include `CONFIGURED_PAPER_RR_FLOOR` when sizing refuses a target. The count is per invocation and appears in the terminal's stage reasons. The focused floor and stage rerun reported 16 passed, and the terminal instrument and candle-chart smoke tests passed.

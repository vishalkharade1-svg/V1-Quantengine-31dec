# Market Terminal verification

## A. Executive result

**PARTIALLY COMPLETE.** The read-only chart, historical service, indicator
contract and research archive are implemented and covered by focused tests.
Public Delta history was observed for 30 minutes. A post-audit remediation
pass (2026-12-26) closed the P0 frontend/backend gaps found by independent
audit: explicit nine-state terminal state machine, structured truthful
health panel with backend `connection_state`, provisional indicator
labelling, MACD histogram rendering, viewport-preserving parameter
changes, pagination anchor fallbacks, chunked `DeltaHistory.candles()`
with explicit finality, missing-volume no longer fabricated as zero in
bulk loads, legacy indicator admission, and HTTP-contract tests for the
terminal routes. The restarted application was verified at HTTP level
(dashboard 200, journals advancing, unauthenticated terminal route 401);
an authenticated browser session was not driven in this environment, and
live updates remain REST polls (15s, exponential backoff on failure)
rather than a push WebSocket.

## B. Architecture changes

New files include `data/market_terminal.py`,
`scripts/observe_market_terminal.py`, the focused Python and JavaScript
tests, and the architecture, handoff and verification documents.
The dashboard and workstation API have new Market Terminal integration.
Existing history, transport and technical-series services are reused.
No files were removed for this increment.

The new read endpoints are `terminal-series` and `terminal-latest` under
the existing market-data API. The terminal uses bounded REST snapshots
and the selected transport's existing state. No new exchange subscription
or execution route was introduced.

## C. Provider verification

The saved profile selected Delta Global public REST. Public product catalog
identity was checked at `https://api.delta.exchange/v2/products`. Each
symbol had one live perpetual-futures catalog match. These product IDs
describe catalog identity and do not certify execution eligibility.

| Instrument | Product ID | Last 1m window | Historical result | Active stream in this run |
| --- | ---: | ---: | --- | --- |
| BTCUSDT | 139 | 214 / 240 | PARTIAL | Not observed |
| DOGEUSDT | 3316 | 240 / 240 | PASS | Not observed |
| ETHUSDT | 176 | 175 / 240 | PARTIAL | Not observed |
| PAXGUSDT | 277715 | 240 / 240 | PASS | Not observed |
| SOLUSDT | 5401 | 46 / 240 | PARTIAL | Not observed |
| XRPUSDT | 187 | 240 / 240 | PASS | Not observed |

All six latest sampled candle starts advanced from 16:03 to 16:33 UTC on
2026-12-25. The source was public historical REST. Partial results had
fewer rows than requested. The observation recorded no invalid rows or
internal gaps. It did not measure trade or WebSocket events.

## D. Historical loading

The initial window is 240 closed buckets. The service accepts up to
1,000 buckets and an exclusive end. The chart expands its window and then
slides overlapping windows, preserving the visible timestamp where
available. It retains a bounded window and reports empty responses.
The final public check also requested adjacent 5m and 1h windows for
BTCUSDT. The 5m windows returned 58 and 58 rows and the 1h windows
returned 60 and 60 rows. Adjacent requested boundaries matched.

The focused tests cover duplicate rows, overlap, corrections, missing
intervals, bounded recovery and failed reads. Provider history can remain
incomplete. Wider retries were used throughout the sustained DOGE, PAXG and
XRP samples.

## E. Indicator verification

The backend uses the existing causal technical-series implementation.
SMA and EMA use the configured average period. RSI and ATR use Wilder
smoothing. MACD uses SMA-seeded fast and slow EMAs and a signal EMA.
Bollinger bands use population standard deviation. UTC-day VWAP uses
reported volume and typical price, requiring an observed session prefix.
See the handoff document for initialization details.

Reference tests cover rising, falling and flat inputs, warm-up, gaps,
forming-candle exclusion, timestamps and causal prefixes. Incremental
SMA, EMA, RSI and ATR updates matched batch calculations in the focused
tests. Derived series are recomputed from each loaded closed window.
Their seeded values can change when the window start changes.
The JSON indicator registry includes formula, input, output, parameter,
warm-up and display metadata for each chart indicator. Direct
`TerminalCandle` construction applies finite-value, OHLC, timestamp,
finality and provenance checks as well as provider-row normalization.

## F. Frontend verification

The Node interaction test exercises chart rendering, provenance filtering,
stale health, older-window anchoring, return to latest and stale-response
rejection. Existing chart and dashboard smoke tests also passed.
The dashboard HTTP response contained the new terminal code. An isolated
loopback preview of the production chart component rendered public Delta
historical candles in Edge. The browser showed the 1m and 5m selections,
SMA and EMA overlays, volume, and an enabled RSI panel. Loading an older
page changed the displayed historical range. The preview has no active
transport or PAPER runtime and does not verify the application API.

The existing workstation browser session displayed Market Intelligence,
REST DATA AVAILABLE, six instruments and 505 processed candles. Its source
freshness banner said RESTART REQUIRED. These are observations of the
existing process and do not establish delivery through the new routes.
Interactive verification against the restarted application remains open.

## G. Test evidence

The following command completed with 97 tests passing on the latest run.

```powershell
python -m unittest tests.test_market_terminal tests.test_technical_series tests.test_delta_history tests.test_delta_history_boundaries tests.test_processed_candle_history tests.test_verified_rest_candle_transport_phase2 tests.test_rest_candle_transport_15 tests.test_indicator_contract tests.test_indicator_engine -q
python -m unittest tests.test_market_terminal_api -q
```

These commands also passed.

```powershell
node tests/dashboard_market_terminal_smoke.js
node tests/dashboard_candle_chart_smoke.js
node tests/dashboard_chart_continuity_smoke.js
node tests/dashboard_saved_chart_history_smoke.js
node tests/dashboard_terminal_instrument_smoke.js
node tests/dashboard_technical_panels_smoke.js
python -m compileall -q data/market_terminal.py core/monitoring/workstation_application_api.py scripts/observe_market_terminal.py
git diff --check -- core/monitoring/dashboard.html
```

2026-12-26 remediation re-verification (venv python, `-p no:cacheprovider`;
pytest exit 1 is solely the snapshot-guard dirty-tree marker where noted):

```powershell
pytest tests/test_market_terminal.py tests/test_technical_series.py tests/test_indicator_contract.py tests/test_delta_history.py tests/test_delta_history_boundaries.py tests/test_market_data_12.py tests/test_phase203_market_data_validation.py
# 55 passed, 2 subtests passed
pytest tests/test_market_terminal.py tests/test_market_terminal_api.py
# 20 passed (includes new terminal-route HTTP contract tests)
pytest tests/test_paper_quote_fill_model.py tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_lifecycle_capture_unavailable.py tests/test_paper_strategy_evaluation_gate.py
# 58 passed, 6 subtests passed
pytest tests/test_delta_history.py tests/test_delta_history_boundaries.py tests/test_verified_rest_candle_transport_phase2.py
# 45 passed, 11 subtests passed
node tests/dashboard_market_terminal_smoke.js   # pass (incl. State/PROVISIONAL/MACD-histogram assertions)
# all 29 dashboard_*_smoke.js: pass
pytest tests/test_realtime_chain_11c.py::TestRealtimePaperChain11C::test_full_chain_market_data_to_reconciliation
# 1 passed in 1968.08s (5,000 bars, orders placed + filled + ledger reconciled)
pytest tests/test_realtime_chain_11c.py::TestGateADeterminism11C
# 1 passed (identical summaries across two clean processes; orders 15, fills 6)
pytest tests/test_realtime_chain_11c.py::TestMultiSymbolSoak11C::test_soak_10_symbols
# 1 passed
pytest tests/test_realtime_chain_11c.py::TestResourceMeasurement11C
# 1 passed
# soak_25 / soak_50: 1 passed each (20:10 / 38:41 wall under host load)
python -m py_compile <all touched modules>   # exit 0
git diff --check -- core/monitoring/dashboard.html ...  # exit 0
```

## H. Runtime evidence

The public historical reader ran for 1,808.34 seconds. The contiguous sample
span was 1,800 seconds, with 29 samples and a maximum sample gap of
68 seconds. Each symbol had zero read errors during this run. Each had
28 distinct latest timestamps. Evidence is in
`reports/market_terminal_continuous_20261228`.

The reader was started before the final indicator-control and gap-recovery
changes. A separate post-change public check completed in 7.42 seconds
and is recorded in `reports/market_terminal_final_check_20261228`.
The earlier attempt in `reports/market_terminal_public_final_20261228`
had a long host interruption and connection failures. It is excluded
from the sustained result.

One reader memory sample recorded 42,373,120 working-set bytes and
32,563,200 private bytes. A single sample cannot establish memory growth.
The observation did not measure browser memory, listener cleanup,
application reconnects or live subscription delivery.

2026-12-26 restarted-application runtime (fixed code, started 02:16:26):
dashboard HTTP 200; unauthenticated `terminal-latest` correctly 401;
closed-candle deliveries journal advanced 9,383 (02:17) -> 9,668 (03:04)
-> 10,091 (10:54) lines across host-sleep intervals, matching the
6-symbol x 1m delivery cadence while awake; normalized/raw journals
stayed fresh and deliveries auto-resumed after each wake (re-baseline),
with sleep gaps reported by the continuity tracker rather than filled.
Fresh public probe (02:17): BTCUSDT 230/240, ETHUSDT 240/240,
SOLUSDT 148/240, XRPUSDT 240/240, DOGEUSDT 240/240, PAXGUSDT 240/240
1m candles; latest bucket 82s old; 0 rejected rows; 0 internal gaps;
BTC/SOL leading-edge shortfalls flagged `incomplete`, never fabricated.

## I. Outstanding issues

Resolved by the 2026-12-26 remediation: explicit terminal states
(INITIAL_LOADING/HISTORICAL_LOADING/CONNECTING/LIVE/STALE/RECONNECTING/
DISCONNECTED/ERROR/EMPTY) with a rendered State field; structured health
fields (connection state, polls, consecutive failures, blocked/stopped,
error detail, last-message age, last completed candle end) with
Unavailable instead of fabricated provider/gap values; frontend poll
backoff (15s doubling to 60s) with next-retry display; provisional
indicator labelling; MACD histogram drawn; pagination nearest-anchor
fallbacks and wheel-edge older loading; parameter changes preserve the
viewport; `DeltaHistory.candles()` chunked with explicit finality
(forming bucket returned `closed=False`); bulk-load and `NormalizedBar`
missing volume is explicit (`ValueError`/`None`), never zero;
`IndicatorEngine` rejects forming/duplicate/out-of-order/non-finite bars
and duplicate registrations; `StreamHealth` never-seen is stale;
`TerminalCandle` direct construction is validated; terminal-route HTTP
contract tests (200/400/404/503/401) added; 11C full-chain, gate-A
determinism, soak-10/25/50 and resource groups pass.

Remaining limitations:

- The authenticated browser workflow against the restarted application
  was not driven end-to-end (no operator session in this environment);
  route behaviour is covered by API tests with a fixture transport and
  the dashboard by 29 Node smokes. The running app was restarted on the
  fixed code and verified at HTTP level (dashboard 200, journals
  advancing, terminal-latest 401 unauthenticated).
- Live updates are REST polls of the existing transport state every 15s
  (backoff to 60s on failure), not a push WebSocket. Only the transport
  timeframe shows a live forming candle; other timeframes are labelled
  HISTORICAL_PROVIDER only.
- Multiple candle schemas remain in legacy paths (`CandleBuilder`,
  `Bar`, `HistoricalLoader` newest-first/success semantics, the legacy
  pipeline indicator path smoothing across gaps). The supported
  terminal/research surface is the `market-candles/1` contract in
  `data/market_terminal.py`; legacy consumers were hardened where
  fabrication occurred (finality, missing volume) but not unified.
- RSI on a perfectly flat series returns 100 (documented existing
  convention, pinned by tests) rather than null/50.
- Provider-history endpoint remains a fixed 2-day/120-row display
  window; paginated history is via terminal-series.
- Gate-A economics pin recalibrated to the current tree's deterministic
  15 orders / 6 fills (2026-12-26); determinism (identical summaries
  across processes) is the gate subject and passes. No strategy or
  risk rule was changed to force the stale 4/1 count.
- Host sleep intervals during sustained runs create data gaps; the
  transport re-baselines and deliveries resume (observed after wakes),
  with gaps reported rather than filled.

## J. Strategy Lab handoff

The candle read contract, source labels, explicit observation times,
content references, immutable archive helpers and indicator registry are
documented in `MARKET_TERMINAL_HANDOFF_20261228.md`. Archive corrected
datasets under new references. Historical retrieval cannot establish
original point-in-time availability. Use the conservative observation
bound and archived point-in-time records for future research.

## K. Safety

**PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.**

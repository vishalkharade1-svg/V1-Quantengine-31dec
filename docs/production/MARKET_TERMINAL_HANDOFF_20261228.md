# Market Terminal and research read contract

## Scope and architecture

The Market Intelligence workspace contains the Market Terminal. Its chart
reads public Delta history through the workstation application API and reads
the selected REST transport's existing in-memory state for active updates.
The chart does not subscribe to the exchange independently, route candles
into PAPER, or create orders. The existing processed-candle charts remain
available below the terminal.

The repository's active ingestion path uses
`VerifiedRestCandleTransport`, `DeltaHistory`, `DeltaPublicEventStream`,
`MarketStateStore`, `CandleFinalityTracker` and the existing PAPER
dispatch path. The repository also contains `DeltaSubscriptionStream`,
`CandleRouter` and `RealTimeEngine` implementations. The selected local
profile determines the active path. The terminal leaves that selection
unchanged. No strategy, risk or execution gate is changed here.

The public historical reader uses the selected transport's history client.
The active read endpoint returns the latest normalized candle and actual
transport counters. The dashboard polls that read endpoint every 15 seconds
while the workspace is visible. It requests history again when the active
watermark crosses the selected timeframe boundary. Only the active transport
timeframe can show an observed forming candle. Other timeframes use native
historical responses and refresh after the corresponding boundary.
The UI does not infer a live quote from an old candle or a connected API.

## Provider and time semantics

Delta documents `GET /v2/history/candles`, Unix-second start and end
parameters and a maximum of 2,000 candles per response. The repository's
history client splits longer requests into bounded windows. The terminal
offers the intersection of documented and locally supported resolutions
from 1m through 1d. Documentation of a resolution does not establish
availability for every product. A bounded wider-window retry is used for
empty responses and only rows in the requested window are retained.

The provider's volume is displayed as reported. This interface does not
assert a universal volume unit. See the
[Delta API documentation](https://docs.delta.exchange/#get-historical-ohlc-candles).
The selected provider endpoint is displayed with the history.

All candle timestamps are UTC epoch seconds at the bucket start.
`close_time` is the exclusive end. Historical rows are considered
time-closed when their bucket has ended before the request cutoff. The REST
response does not carry a finality flag. The active transport's finality
tracker separately requires a later bucket before delivering a closed
candle to PAPER. An observed forming candle is never used for indicators.
Provider corrections may change a closed row on a later read.

## Candle contract

`data.market_terminal.TerminalCandle` serializes symbol, timeframe,
timestamp, open_time, close_time, OHLC, volume, closed, source, provider,
received_at and validation_status. Prices must be finite and positive,
volume must be finite and nonnegative when reported, and OHLC geometry and
bucket alignment must be valid. Missing volume remains null. Explicit
timestamp units can be converted with `epoch_seconds`.

Sources distinguish LIVE_PROVIDER, HISTORICAL_PROVIDER, PERSISTED_PROVIDER
and CACHE_PROVIDER. SYNTHETIC_TEST is reserved for isolated fixtures and is
rejected by the provider dataset and archive interfaces. The absence of a
valid row is represented by unavailable data. REST history never becomes
live solely because it is recent. A missing interval remains missing.

`merge_candles` orders by start timestamp and resolves duplicates
deterministically, prioritizing closed rows, source, receipt time and a
stable content tie-break. Different instruments, timeframes and providers
cannot be merged. Synthetic and provider data cannot be mixed.
`missing_ranges` reports internal gaps. The requested range and
`incomplete` flag also reveal missing leading or trailing buckets.
The legacy `DeltaHistory.candles()` mapper path applies the same
finality rule: the still-forming final bucket is returned with
`closed=False`, ranges are fetched in bounded chunks, and malformed or
conflicting-duplicate rows raise `ValueError`. Bulk `load_history`
requires explicit volume (missing volume fails the load) and
deterministically sorts/deduplicates the loaded series.
The history reader attempts up to three provider-backed internal gap
recoveries per request. Original gaps and recovery errors are retained in
the response. There is no interpolation.

## Read endpoints

The existing workstation API exposes these read-only routes under
`/api/workstation/v1`.

* `/market-data/terminal-series/{symbol}/{timeframe}/{end}/{count}/{period}`
  returns a bounded historical window and aligned indicator values.
  End is exclusive, or zero for the most recent completed boundary.
  Count is 1–1000. Period is 2–200.
* An optional final segment `{fast}-{slow}-{signal}-{width10}` sets
  MACD periods and Bollinger width in tenths. Defaults are 12, 26, 9 and 20.
  Fast must be smaller than slow. Width is 0.5–5.0. Optional trailing
  `-{rsi}-{atr}-{bands}` sets the remaining periods. Without that suffix
  RSI and ATR use 14 and bands use the average period.
* `/market-data/terminal-latest/{symbol}` returns current transport health,
  the most recently observed normalized candle, provider identity and
  counters. Freshness requires a recent admitted delivery, a valid candle,
  an acceptable candle age and no current transport error. It also returns
  `connection_state` (LIVE/STALE/CONNECTING/RECONNECTING/DISCONNECTED),
  `polls`, `failures`, `blocked`, `stopped` and `last_error_detail` so the
  terminal can distinguish connecting/reconnecting/disconnected/stale
  without inferring them from a binary fresh flag.

Only symbols in the selected REST transport are accepted. The historical
response includes requested_start, requested_end, older_end, earliest,
latest, gaps, rejected_rows, duplicate_rows, wider_window_retry, and
fallback_attempts. Errors and empty windows are surfaced. A returned
older_end is a time cursor, not a guarantee that older data exists.
The existing chart-history and provider-history routes remain unchanged.

## Chart lifecycle

The initial window requests 240 closed buckets. Selecting a symbol or
timeframe invalidates outstanding responses from the previous selection.
The chart can zoom, pan, fit the loaded window, return to latest, and load
older or newer windows. Older windows expand up to 1,000 candles, then
slide with overlap to keep the visible edge stable. The browser retains a
bounded window. An amber marker shows an internal gap. The cursor exposes
OHLCV, source, finality and enabled indicator values.

Indicator controls and parameters are saved per symbol and timeframe in
browser local storage when available. The chart falls back to defaults if
storage is unavailable. Forming candles are visually subdued and excluded
from indicator calculations. A conflicting live closed candle suppresses
affected historical indicator values until the history is refreshed.
The active feed status remains separate from the selected historical window.

## Indicator definitions

`core.indicators.technical_series` supplies the causal calculations.
`indicator_registry` records version `technical-series/1`, parameters,
warm-up and alignment. Every output is aligned to the candle start.

| Indicator | Definition and initialization |
| --- | --- |
| SMA | Arithmetic mean of the last N closes, first available at N bars. |
| EMA | SMA-seeded EMA with alpha 2/(N+1), first available at N bars. |
| RSI | Wilder averages of positive and negative close changes, first available after N changes. The existing implementation returns 100 when average loss is zero, including a flat series. |
| ATR | Wilder average of true range, seeded with N ranges. The first range is high minus low. |
| MACD | Fast EMA minus slow EMA. The signal is an SMA-seeded EMA of available MACD values. Histogram is MACD minus signal. |
| Bollinger | SMA of closes plus or minus the configured multiple of population standard deviation. |
| VWAP | UTC-day cumulative typical price (H+L+C)/3 weighted by reported volume. A complete observed prefix from midnight is required. Missing volume or a gap makes the session value unavailable. |

Defaults are N=20 for SMA, EMA and Bollinger, RSI and ATR 14, MACD 12/26/9,
and band width 2. The average period control changes SMA and EMA together.
RSI, ATR, Bollinger and MACD have separate period controls.
Null values indicate warm-up or unavailable input. A missing bucket restarts
the contiguous calculation. Indicators are calculated over the loaded
window, so changing the history start can change seeded values. The
dataset reference and parameters must accompany any research result.

## Strategy Lab handoff

Use `load_history_page` with the configured public history client and a
bounded exclusive end and count. Convert returned rows with
`normalize_candle`, then use `indicator_dataset` for aligned calculations.
These functions have no dependency on frontend state. The full
`dataset_reference` hashes the versioned candle content and observation
times. `content_reference` omits receipt time to identify identical price
content across observations. Indicator parameters and implementation version
are returned separately.

`write_dataset_archive` explicitly exports a nonempty closed provider
dataset to an immutable content-addressed JSON file. `read_dataset_archive`
validates the reference and returns the original ordered candles. A corrected
row produces a new reference while the old archive remains readable.
Archives are created only by an explicit caller. The dashboard does not
write research datasets.

Each indicator value includes bar_close_time and available_at. The latter
is the maximum local observation time of the input prefix and the bucket
close time. Historical retrieval today cannot establish the original
publication time of an old or corrected candle. A future backtest must use
archived point-in-time observations where that distinction matters and
must never use a value before its available_at. Historical provider data
alone is not proof of point-in-time availability.

## Operation and limitations

Start the normal local PAPER application from the repository with
` .\start_quantengine.ps1 ` in PowerShell. A running application must
restart to load Python route changes. Use the project's supported stop and
start scripts when it is safe to stop the current PAPER runtime. The
dashboard is at `http://127.0.0.1:8788/dashboard`.

The historical endpoint may return empty, partial or corrected windows.
The selected REST transport exposes candle updates, which have lower
frequency than a trade or quote stream. The chart does not create a new
WebSocket subscription. Browser interaction against a newly restarted
authenticated application requires an operator session. The read-only
provider observer does not establish that the browser or application API
was exercised for the same duration.

Run the focused checks with
`python -m unittest tests.test_market_terminal tests.test_technical_series -q`
and `node tests/dashboard_market_terminal_smoke.js`. A public-only
observation can be run with
`python -m scripts.observe_market_terminal --seconds 1800 --interval 60 --output reports/market_terminal_observation_new`.
The output directory must be new. The observer records gaps between
samples and never starts PAPER execution.

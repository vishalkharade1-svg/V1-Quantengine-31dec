# PAPER Verified REST Candle Transport — Phase 2

## Scope

This increment adds an explicitly selected, read-only Delta public-history REST
transport to the existing `RealTimeEngine` PAPER subscription seam. It does not
change strategy rules, risk policy, order routing, or the default feed. The
transport is disabled unless `QE_PAPER_VERIFIED_REST_TRANSPORT` is explicitly
enabled in the launching process. Do not enable both this flag and
`QE_PAPER_VERIFIED_TRANSPORT`.

The public history adapter calls `GET /v2/history/candles` without credentials.
No API key is required or read for this route. This implementation performs no
exchange order writes. The first observed row is stored as a forming baseline;
the runtime receives a candle only after the next bucket start arrives. The
transport uses the normalized event stream, closed-candle bridge, and existing
runtime subscription worker. Immediately before strategy callback delivery,
the closed candle also passes through `VerifiedStrategyDispatcher` using the
authoritative market-state snapshot. Missing volume, unknown/broken continuity,
or an instrument mismatch therefore blocks delivery. The transport requests a
snapshot without an age threshold, so age-based staleness remains unknown at
this boundary and is not established as blocked. Startup history is not
replayed to strategies.

## Local startup profile

The local workstation dashboard's **Data Centre → Local PAPER startup
market-data source** panel stores a non-secret profile for the next launcher
start. It defaults to `DISABLED`. To choose public REST candles, an authenticated
local administrator selects `Delta public REST candles`, enters an explicit
finite, non-negative maximum candle age, and confirms the save. The API returns
the saved profile; only after that confirmation should the dashboard report it
as saved. The running engine is not changed. Restart the local PAPER launcher
for the profile to take effect.

The file is `%LOCALAPPDATA%\QuantEngine\local-platform\market-data-profile.json`.
The launcher treats it as authoritative and removes inherited feed-selection
environment variables before applying it. An absent profile means disabled;
an invalid saved profile stops startup with a diagnostic. This profile changes
data-source selection only and does not arm a strategy or authorize an entry.
There is no default candle-age tolerance. The runtime checks the closed candle
against the operator-selected value before strategy processing. Because candle
timestamps identify the bucket start, elapsed age includes the candle interval
and delivery delay.

Market-data journals are kept beneath
`%LOCALAPPDATA%\QuantEngine\paper-lifecycle\market-data` when REST is enabled.
The raw REST row journal and normalized event journal are append-only local
JSONL files. Back them up with the PAPER lifecycle directory; do not edit them
manually. Selecting `Disabled` and restarting clears local REST opt-in.

## Failure boundaries and limitations

- A missed interval is not backfilled into strategy execution. The transport
  blocks that symbol and signals the existing worker's feed-down path.
- A downstream callback exception is treated as an uncertain delivery and
  blocks that transport instance from automatic redelivery.
- A refusal by the authoritative strategy dispatcher blocks the symbol and
  records its reason in transport statistics; this is not a recoverable feed
  retry.
- Transport state restores candle finality and continuity from the normalized
  journal; it does not replay historical bars into the PAPER strategy.
- Raw provider rows are evidence, not proof of provider authenticity or
  completeness. The public REST route has not been exercised against Delta in
  this implementation turn.
- REST history does not provide a candle-close event here. Finality is inferred
  causally from observing a later bucket start, not from a local clock.
- There is no gap backfill/reconciliation, exchange-session gate, or durable
  callback acknowledgment in this adapter. These remain limitations; this
  transport does not establish crash-safe strategy delivery.
- This does not prove instrument metadata correctness, strategy eligibility,
  OOS independence, profitability, or a trading edge.

## Offline verification

The Phase 2 REST transport tests use fake history clients and temporary
directories. They verify row validation, raw-journal recovery, restart
watermark restoration, later-bucket finality, gap refusal, and callback
uncertainty blocking, plus authoritative-dispatch acceptance and refusal. They
make no network request and do not start the PAPER application.

Project status remains **PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE
ESTABLISHED**.

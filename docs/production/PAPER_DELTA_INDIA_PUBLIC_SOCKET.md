# Delta India public candles for local PAPER

The Data Centre startup profile can select **Delta India public candle socket**.
The default remains disabled. The choice applies after a full PAPER process
restart. Select India only when it is the intended market region. Public data
does not establish the account's region or verify contract economics.

## Prepare evidence

The adapter currently supports one-minute candles. Each selected symbol needs
its own completed public capture in
`%LOCALAPPDATA%\QuantEngine\local-platform\delta-india-public-evidence\SYMBOL.json`.
The capture must contain the matching candle and trade subscription echo,
trades, repeated candle updates and a consecutive rollover. For example, from
the repository root in PowerShell

```powershell
$evidence = Join-Path $env:LOCALAPPDATA "QuantEngine\local-platform\delta-india-public-evidence"
python scripts/capture_delta_public_frames.py --endpoint wss://public-socket.india.delta.exchange --symbol BTCUSD --channels candlestick_1m,trades --include-control-frames --timeout 85 --max-frames 100000 --output (Join-Path $evidence "BTCUSD.json") > $null
python scripts/replay_india_public_candles.py (Join-Path $evidence "BTCUSD.json") --symbol BTCUSD
```

The capture can be incomplete if the frame limit is reached or the required
events are absent. Review the replay result before selecting the symbol.
Content identity detects changes to the captured frame content. It does not
authenticate the venue or establish future feed quality.

## Configure and observe

Select the India source, choose live perpetual symbols from the India catalog,
and enter an explicit maximum candle age. The PAPER age gate measures from the
**start** of the candle, so a one-minute candle normally needs at least 60
seconds plus delivery delay. Save the profile and restart the PAPER process.
The Data Centre displays socket status, observed continuity and closed-candle
delivery counts. Each connection requires a fresh subscription echo and a
continuous rollover before closed candles can reach the PAPER callback.

Accepted candle revisions are journaled under
`%LOCALAPPDATA%\QuantEngine\paper-lifecycle\market-data\delta-india`.
The adapter restores candle continuity on restart without replaying historical
candles to the strategy. An observed gap prevents further delivery, including
after restart. Automated gap repair is not implemented for this transport.
The adapter does not establish contract sizing, enable entries or
place exchange orders. The Global evidence requirement remains separate.

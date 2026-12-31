# Public options and saved chart history

## Option Chain

Open **Option Chain** or use **Open Option Chain** from Market Intelligence.
Choose Delta Global or Delta India, then a listed underlying and expiry.
The workspace requests the regional public product catalog and ticker data.
Quotes refresh every 15 seconds while the workspace is visible. The contract
inspector shows the provider's timestamp and available contract terms.

The catalog is cached for five minutes. The table preserves missing values
as unavailable. A ticker match requires both the product ID and symbol.
The workspace does not establish contract economics for PAPER sizing or
submit orders. Public quote availability can change by region and product.

The provider reference is the [Delta API documentation](https://docs.delta.exchange/).

## Chart history

Trading Terminal and Market Intelligence show recent successfully processed
PAPER candles by default. **Load history** reads up to 7,200 saved candles for
the selected active instrument. Use the history slider to pan through the
loaded data. The cache is populated as PAPER processes closed candles after
this feature is installed. Existing raw journals are not automatically
converted into processed history.

The local display cache is stored as
`processed-chart-history.sqlite3` beside the configured PAPER lifecycle
directory. It is separate from the lifecycle database and is currently
excluded from the offline backup utility. It is a display cache and does not
supply strategy input or establish complete market-data coverage. Runtime
write failures leave PAPER processing unchanged and are shown when history
is loaded. A conflicting saved candle is preserved and the write is reported.

The 5m, 15m and 1h views aggregate complete, UTC-aligned 1m processed candles.
Missing, duplicate or forming source minutes prevent the affected bucket
from being drawn. Unlabelled source intervals cannot be aggregated.
Indicators are calculated over the selected display series. Gaps in that
series can affect indicator interpretation.

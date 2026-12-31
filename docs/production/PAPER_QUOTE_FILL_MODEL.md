# PAPER quote fill model

The local PAPER runtime models an immediate, full-size limit fill only when a
public Delta L2 snapshot shows sufficient opposite-side liquidity at the limit
or better. It records the modeled price at the limit, the observed opposite
price and size, the region, symbol and timestamps in the order's SQLite reason
field. The model cannot establish queue position, hidden liquidity or an actual
exchange execution. It does not model partial fills.

Entry books must have a provider update timestamp after the local decision.
Position books must be newer than the position's opening time. Both must be
within five seconds of observation. Missing, crossed, stale or future books,
unavailable endpoints and insufficient displayed size reject an entry or leave
an existing position open. A candle's high, low or last price cannot establish a
fill. The realtime engine polls open PAPER positions every two seconds, with
up to four concurrent public requests. Actual cycle times can be longer when
requests are slow or many positions are open. Standalone runtimes without the
external monitor sample when processing closed candles.
Stops use the observed executable quote, including adverse gaps. Targets use
the target limit when the quote covers the full position. Exit evidence is
recorded in the lifecycle event ledger. Trailing updates use the sampled
executable price. Polling can miss price moves between observations and delay
or miss a modeled exit. Quote-driven changes are committed against the last
real candle checkpoint. The event records the quote's observation time and
the account ledger identifies the prior candle as its checkpoint anchor.

The current linear PAPER ledger uses base quantity. The model converts it to
contracts using the verified multiplier and checks the verified contract step
and minimum. Inverse products and options are excluded from this model. Delta
documents derivative book sizes as contracts in its
[L2 order book schema](https://docs.delta.exchange/#l2orderbook).

Public catalog discovery leaves quantity rules unverified unless a matching
local declaration exists. The runtime reads
`config/paper_contract_terms.json` from the repository root. The file is
a JSON list of declarations. Each declaration needs the following fields

| Field | Meaning |
| --- | --- |
| `region`, `product_id`, `symbol` | Exact regional catalog identity |
| `kind` | `LINEAR` for the supported model |
| `multiplier`, `tick_size` | Decimal strings matching the current public product |
| `quantity_step`, `minimum_quantity` | Positive whole contract counts, verified for this product |
| `underlying_currency`, `quote_currency`, `settlement_currency` | Exact catalog currencies, with quote and settlement equal |
| `source`, `verified_at` | Venue evidence reference and ISO date `YYYY-MM-DD` |

The declaration is an operator attestation. Verify the quantity step and
minimum for the specific regional product using current venue contract details.
The [Delta minimum-size help article](https://www.delta.exchange/support/solutions?articleId=80001177912)
warns that minimums can vary by contract. A general example is insufficient
for other products. The adapter also checks the live product type, currency,
multiplier and tick size. Duplicate or mismatched declarations are rejected.
Missing or invalid files leave products ineligible. Restart the PAPER runtime
after updating the declarations so its captured contract specification is
refreshed. No default declarations are installed.

An optional `paper_costs` object in a contract declaration selects a profile
with `name`, `fee_basis` set to `PUBLIC_TAKER_BOTH_SIDES`, and
`additional_slippage_bps` as a nonnegative number. The adapter reads the
current public product's `taker_commission_rate` and models both sides as
taker. The round-trip rate is twice the published rate, applied to entry
notional. Additional slippage is charged on both sides. This is an estimate
and excludes account-specific fee tiers, taxes, funding and changes in exit
notional. The observed book already reflects the spread. The extra slippage
parameter represents an additional modeled cost.

Without `paper_costs`, the runtime uses the existing PAPER cost settings.
Their default is an explicit zero-cost profile. Review the configured profile
before interpreting PAPER profitability. Profile names and source details
are recorded in the candle decision context.

The checked-in declaration covers only Delta India BTCUSD product 27. The
Delta public catalog returned contract value `0.001 BTC`, tick `0.5`, taker
rate `0.0005`, USD quote and settlement, and a live operational state on
2026-12-21. Delta's minimum-size guidance gives BTC contracts a `0.001 BTC`
minimum and says other contracts may differ. Delta's documented integer order
and order-book sizes support a one-contract quantity step. The declaration
models `1` as the minimum and step because the BTC contract is `0.001 BTC` per
contract. The configured extra `2 bps` slippage is a local assumption, not a
published venue rate. The runtime compares the declaration with the current
catalog each discovery refresh. Other instruments remain unverified.

PAPER reserves modeled initial margin as entry notional divided by the
validated order's leverage. An order exceeding the account's available
margin is refused. This is a simulation assumption and does not reproduce
venue margin tiers or liquidation. A restored position without a recorded
margin reservation is labelled `LEGACY_MARGIN_UNAVAILABLE`.

Open positions are marked at the executable bid for longs and ask for shorts.
Unrealized P&L is gross of closing costs. Equity and drawdown checkpoints
are persisted when the mark changes, and realized P&L includes recorded costs
on close. The dashboard shows a bounded window of observed equity checkpoints.

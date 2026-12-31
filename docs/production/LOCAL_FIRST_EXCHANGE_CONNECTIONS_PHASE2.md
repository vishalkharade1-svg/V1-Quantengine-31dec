# Local Exchange Connections — Phase 2

**Classification: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

## Scope

The local workstation provides an authenticated, administrator-only Delta
credential profile for local development. It stores credentials in a Windows
DPAPI-protected encrypted SQLite vault beneath the current user's
`%LOCALAPPDATA%\QuantEngine\exchange-credentials` directory. Directory and
database ACL checks use the current Windows process identity and fail closed
when the expected owner-only ACL cannot be established or verified.

The credential API is enabled only by the local development workstation
profile. Other authenticated workstation roles cannot save, read metadata for,
or delete credentials. The browser receives environment/configuration metadata
only; secret values are cleared from the form after a save and are never
returned by the API or written to its audit details. Deleting a local record
does not revoke the provider key.

## What the controls do

- **Save credential** stores a local Delta profile in the selected
  `PRODUCTION` or `SANDBOX` environment. The operator must confirm that the
  key is intended to be read-only. This is an operator attestation; the
  application cannot inspect the provider's permission settings.
- **Public API test** requests one public product-catalog page using the
  repository's existing Delta client without loading or sending saved
  credentials. It reports public endpoint reachability only.
- **Credential status** reports whether a local record exists. It does not
  prove that the key is valid, active, or authorized.
- **Test saved key · read-only** sends one signed
  `GET /v2/users/trading_preferences` request to the selected Global production
  or Demo REST endpoint after an explicit browser confirmation. The API
  discards the returned preferences and reports
  only a bounded authentication result, endpoint host, HTTP status, and safe
  error classification. Retries are disabled. It does not request wallet,
  position, order, fill, or other economic data.
- **Delete credential** removes only the local encrypted record. It does not
  revoke or rotate the key at Delta.

The profile check confirms only whether the saved key can make this one signed
profile request at that moment. It does not inspect the key's configured
permissions, establish that it is read-only, provide a broker route, set up a
feed subscription, or activate a strategy. `provider_permissions` therefore
remains `NOT_VERIFIED` even when the request succeeds. The existing PAPER
runtime does not consume these saved values. Do not enter the previously
exposed credential; provider-side revocation and account-activity review
remain independent security requirements.

The environment selector represents only the endpoint mapping currently
supported by the repository. Delta India-specific account routing is not
selectable here. Do not use a profile until its region and supported endpoint
have been verified independently.

The next-launch product catalog also displays a bounded set of provider-
reported fields for selected Delta Global perpetuals: contract value and
precision, minimum order size, tick size, contract unit currency, notional
type, and quanto flag. These values are passed through as safe scalar display
metadata only. They remain explicitly `NOT VERIFIED` for QuantEngine sizing.
In particular, the application does not infer that `contract_value` is a
quantity increment or settlement multiplier from the catalog response. The
PAPER contract gate remains unchanged and continues to block entry unless a
separate verified contract specification is available.

## Provider-term display verification — 2026-12-11

The authenticated product-catalog response now exposes only the bounded
provider-reported scalar fields listed above. Non-finite numbers, strings
containing control characters, overlong strings, and nested objects are
omitted. The Market Data selector displays selected product terms with an
explicit `NOT VERIFIED for local sizing` label. This is inspection metadata;
it does not change instrument construction, contract math, PAPER entry gates,
or the saved market-data profile.

In the disposable validation copy
`C:\Users\Admin\Projects\quantengine-symbol-profile-validation-20261211`,
`python -B -m pytest tests/test_workstation_application_api_phase1.py
tests/test_exchange_workstation_phase2.py -q` passed 28 tests. The session
guard reported a pristine start, zero restores, and zero test-added files. The
dashboard local market-profile smoke test passed. Tests used injected public
catalog data and made no request to Delta; live product terms and contract
economics remain unverified.

## Validation evidence and limits

The implementation was validated in the disposable local-platform checkout
with synthetic credentials only. The focused API tests verify local-admin
authorization, rejection for a read-only role, response/audit secret
redaction, credential metadata, and separation between public reachability
and credential authentication. The Windows vault tests exercise DPAPI and
owner ACL behavior using temporary test data. No real exchange credential was
loaded or tested, and no provider request was sent during implementation.

This feature does not establish provider authentication, permission scope,
regional endpoint compatibility, market-data freshness, market-data
correctness, profitability, or live safety.

## Global private-auth endpoint review — 2026-12-02

Delta's [Global API documentation](https://docs-global.delta.exchange/)
lists `wss://socket.delta.exchange` as its production private-channel endpoint
and `wss://testnet-socket.delta.exchange` as its Demo private-channel
endpoint. The same Global page documents the legacy `auth` WebSocket message.
Delta's [India API documentation](https://docs.delta.exchange/) documents the
newer `key-auth` message, but its listed private endpoints are India-specific.

The repository's supported profile is Global (`api.delta.exchange` and
`testnet-api.delta.exchange`). The Global WebSocket authentication
documentation does not establish that its private channel accepts the current
`key-auth` protocol or explain a supported replacement for the documented
`auth` frame. Phase 2 does not send saved credentials to a private WebSocket.
That review's `/v2/profile` statement is historical and superseded. The current
operator-triggered check uses the documented signed
`GET /v2/users/trading_preferences` endpoint. Delta's Global API documentation
describes this GET separately from the `PUT` update operation. The adapter
discards the response and does not call the update operation. A successful
request confirms only that this endpoint accepted the key; it does not prove
the key lacks Trading permission. See the [Delta Global API documentation](https://docs-global.delta.exchange/).

The read-only profile check is not run automatically. No credential was loaded
and no provider request was sent during implementation or validation. No
endpoint map, WebSocket authentication, or live execution behavior was
changed.

## Public candle availability diagnostic — 2026-12-02

The Market Data workspace now offers an explicit local-admin action that requests one
bounded, unauthenticated Global `1m` candle-history response for the entered
symbol through the existing `DeltaHistory.candle_rows` client. Its REST client
is configured for zero automatic retries, so one browser confirmation produces
at most one provider request. The diagnostic
returns only row counts, basic OHLC-shape counts, ordering/duplicate flags,
and a provider timestamp summary; it does not retain or return the candle
rows. It does not load the local credential vault, modify the saved startup
profile, start or reconfigure a running feed, or authorize strategy
evaluation.

The result is `DIAGNOSTIC_ONLY`. A successful public request demonstrates
only that this one endpoint returned rows with the reported shape. It does not
prove candle finality, interval completeness, source authenticity beyond the
configured provider endpoint, freshness against the saved runtime tolerance,
read-only key permissions, or PAPER strategy eligibility. The operator must
confirm the outbound public request in the browser. Automated tests inject a
fake candle tester and send no request to Delta.

## Offline integration re-verification — 2026-12-10

In the disposable validation copy
`C:\Users\Admin\Projects\quantengine-paper-capital-validation-20261210-r5`,
Python 3.12.10 ran:

```text
python -B -m unittest tests.test_local_exchange_credential_vault_phase2 tests.test_exchange_workstation_phase2 tests.test_verified_rest_candle_transport_phase2 -v
```

The run passed 34 tests in 27.621 seconds. Coverage included local vault
encryption/redaction and Windows DPAPI/ACL behavior, authenticated workstation
credential routes, explicit REST opt-in, malformed/gapped history refusal,
restart watermark restoration, and the closed-candle route through the PAPER
freshness gate. The first run exposed a stale `PaperRuntime.__new__` test setup
that omitted the explicit starting-capital state; that test-only fixture was
corrected, backed up at
`C:\Users\Admin\Projects\quantengine-paper-account-seed-preservation-20261211-011000\continuation-test-backup`,
and the affected test plus all 34 tests passed on rerun. No exchange request,
credential, broker route, or PAPER application was exercised. Provider
connectivity and data authenticity remain unverified.

## Official product-schema semantics cross-check — 2026-12-11

The [Delta Global API product schema](https://docs-global.delta.exchange/)
describes `contract_value` as the contract notional value (spot price times
contract amount), `contract_unit_currency` as the underlying or settling
asset unit, and `tick_size` as the minimum interval between successive
prices. The schema also exposes fields such as `notional_type`, `is_quanto`,
`position_size_limit`, and the underlying, quoting, and settling assets. These
descriptions are useful provider-reported facts, but they do not define the
complete QuantEngine quantity, settlement, margin, fee, or P&L conversion
contract for each supported product.

In particular, the documented Product schema does not define
`contract_value_precision` or `minimum_order_size` as fields with the
interpretation currently needed by QuantEngine's canonical instrument and
contract-specification model. A field observed in a provider response is not
by itself proof that it is a quantity step, quantity precision, minimum
executable size, or settlement multiplier. The product catalog remains
display-only for those values, and PAPER entry remains blocked unless an
independently verified contract specification is available. No mapper,
quantity rule, fee assumption, or entry gate was changed by this cross-check.

This documentation check used the public API schema page only. No Delta API
request, credential, account data, or broker route was used. Provider-specific
contract economics and the adapter's executable mapping remain unverified.

## Contract-certificate boundary reproduction — 2026-12-11

A no-write local reproduction exposed a conditional gap in the contract
certificate boundary. `data/delta/product_normalizer.py::DeltaProductNormalizer.normalize`
maps `contract_value` to `Instrument.quantity_step`,
`minimum_order_size` to `Instrument.minimum_quantity`, and
`contract_value_precision` to `metadata.quantity_precision`. The synthetic
product row used `contract_value=0.001`, `minimum_order_size=0.001`, and
`contract_value_precision=3`. After adding only
`verified_contract_kind=LINEAR`, `verified_contract_multiplier=0.001`, and
non-empty source/date provenance, `core/risk/contract_spec_factory.py::contract_spec_from_instrument`
returned a `ContractSpec` using those normalized quantity fields. The
reproduction printed `quantity_step=0.001`, `minimum_quantity=0.001`, and
`quantity_precision=3`.

The built-in normalizer does not itself set the `verified_contract_*` or
`verified_venue_*` metadata, so its ordinary product output remains refused
by the current factory. This does not establish that a live PAPER route is
currently admitted. It does establish that the factory's certificate
predicate does not independently require verified evidence for tick size,
quantity step, minimum quantity, or quantity precision before
`core/runtime/paper_runtime.py` passes `spec is not None` to the lifecycle
coordinator. A future caller that attaches only the currently required
verified kind/multiplier and generic provenance could therefore mark
inferred quantity fields as executable.

No production change was made because tightening this predicate changes the
risk/entry-admission contract and requires a separate focused remediation
with regression coverage. Until that boundary is reviewed, provider product
terms remain display-only and verified PAPER contract readiness must not be
claimed from kind/multiplier provenance alone. The reproduction used
synthetic local input only; it made no provider request and created no
account, order, or trade.

## Saved-key endpoint guide correction — 2026-12-15

The earlier Phase 2 description of `GET /v2/profile` was stale. The current
saved-key diagnostic sends one signed
`GET /v2/users/trading_preferences` request, discards the response, and does
not call the separate `PUT` update operation. This matches the current [Delta
Global API documentation](https://docs-global.delta.exchange/). Even a
successful GET confirms only endpoint authentication at that moment; it does
not establish that the API key lacks Trading permission. No provider request
was made for this correction.

On 2026-12-15, `python -B tests/test_exchange_workstation_phase2.py` passed 14
tests in 29.380 seconds, and
`python -B tests/test_local_exchange_credential_vault_phase2.py` passed 6 tests
in 3.804 seconds. These tests use injected credential and transport data; they
do not authenticate to Delta or establish a provider-side permission scope.

## Contract-certificate boundary correction — 2026-12-15

The contract-specification factory now requires explicit verification metadata
for contract kind, multiplier, tick size, quantity step, and minimum quantity.
It builds the `ContractSpec` from those verified values and refuses it if the
values differ from the canonical `Instrument` market rules consumed downstream.
Missing, invalid, non-finite, or mismatched market rules cannot be certified
merely because normalized precision fields are positive.

`DeltaProductNormalizer` remains unchanged and does not mark provider-reported
market fields as verified. Public product catalog values remain display-only,
and the normalizer alone still cannot make a PAPER contract executable. This
closes the reproduced predicate gap for callers that supplied only kind,
multiplier, and generic provenance. The metadata remains an application-level
assertion: the factory does not authenticate the evidence source or provide
cryptographic tamper resistance. No current product's values have been
independently certified by this change, and local PAPER entry remains blocked
where complete verified metadata is unavailable.

## Local catalog quantity-step guard — 2026-12-15

The local public-product PAPER universe now clears the normalized
`Instrument.quantity_step` for catalog rows because Delta's public
`/v2/products` response does not provide an explicit order quantity increment.
This prevents the legacy normalizer's `contract_value` fallback from appearing
to be usable quantity precision in this local runtime. The shared
`DeltaProductNormalizer` and all strategy/risk rules remain unchanged. Product
identity and closed-candle market-data inspection continue to work, but contract
math and new PAPER entry remain blocked until a complete, independently
verified contract and cost specification is available.

The live read-only BTCUSDT catalog response observed during the local
integration check included `contract_value=0.001` and `tick_size=0.5`, while
`minimum_order_size`, `contract_value_precision`, and `quantity_step` were
absent. The dashboard now labels absent provider contract fields, including
quantity step, value precision, and minimum order size, as
`NOT PROVIDED BY CATALOG` instead of presenting them as generic unknowns.
Provider metadata was not promoted to verified sizing values. The focused
`test_local_public_product_universe.py` unittest group passed 12 tests after
this correction; tests used injected catalog rows and made no exchange order
requests. This is a fail-closed local-runtime boundary, not evidence that any
product is executable.

Focused offline regression coverage uses synthetic values only; those test
fixtures are not venue verification records. No provider request or trade was
made for this correction.

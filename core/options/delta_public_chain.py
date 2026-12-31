"""Read-only Delta option catalog and quote adapter.

The caller supplies a public GET function bound to its explicitly selected
venue region. No endpoint is selected here. Contract economics that the
provider omits remain unavailable and are never inferred from symbol text.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


class OptionCatalogIncomplete(ValueError):
    """The requested catalog could not be fully enumerated."""


def _decimal(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return str(number) if number.is_finite() else None


def _expiry(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).isoformat()


def option_contracts(products, tickers=()):
    """Join a provider product page to tickers using both ID and symbol."""
    quotes = {}
    for ticker in tickers:
        if not isinstance(ticker, dict):
            continue
        key = (ticker.get("product_id"), ticker.get("symbol"))
        if key in quotes:
            raise ValueError("duplicate option ticker identity")
        quotes[key] = ticker
    result, seen = [], set()
    for product in products:
        if not isinstance(product, dict) or product.get("contract_type") not in (
                "call_options", "put_options") or product.get("state") != "live":
            continue
        symbol, product_id = product.get("symbol"), product.get("id")
        underlying = product.get("underlying_asset")
        quote_asset = product.get("quoting_asset")
        underlying = underlying.get("symbol") if isinstance(underlying, dict) else None
        quote_asset = quote_asset.get("symbol") if isinstance(quote_asset, dict) else None
        expiry, strike = _expiry(product.get("settlement_time")), _decimal(product.get("strike_price"))
        if (not isinstance(symbol, str) or not symbol or isinstance(product_id, bool)
                or not isinstance(product_id, int) or product_id <= 0
                or not isinstance(underlying, str) or not underlying
                or not isinstance(quote_asset, str) or not quote_asset
                or expiry is None or strike is None or Decimal(strike) <= 0):
            continue
        if symbol in seen:
            raise ValueError("duplicate option product symbol")
        seen.add(symbol)
        ticker = quotes.get((product_id, symbol)) or {}
        quote = ticker.get("quotes")
        quote = quote if isinstance(quote, dict) else {}
        stamp = ticker.get("timestamp")
        result.append({
            "product_id": product_id, "symbol": symbol,
            "underlying": underlying, "quote_asset": quote_asset,
            "expiry_utc": expiry, "strike": strike,
            "right": "call" if product["contract_type"] == "call_options" else "put",
            "contract_value": _decimal(product.get("contract_value")),
            "tick_size": _decimal(product.get("tick_size")),
            "minimum_order_size": _decimal(product.get("minimum_order_size")),
            "bid": _decimal(quote.get("best_bid")), "ask": _decimal(quote.get("best_ask")),
            "last_price": _decimal(ticker.get("last_price")),
            "close": _decimal(ticker.get("close")),
            "volume": _decimal(ticker.get("volume")), "open_interest": _decimal(ticker.get("oi")),
            "bid_iv": _decimal(quote.get("bid_iv")), "ask_iv": _decimal(quote.get("ask_iv")),
            "change_24h": _decimal(ticker.get("ltp_change_24h")),
            "ticker_timestamp_us": stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else None,
            "quote_available": bool(ticker),
        })
    return tuple(result)


class DeltaPublicOptionCatalog:
    """Bounded public catalog reader with explicit pagination and identity joins."""

    def __init__(self, public_get, *, region):
        if not callable(public_get) or not isinstance(region, str) or not region.strip():
            raise ValueError("a public GET function and explicit region are required")
        self.public_get = public_get
        self.region = region

    def _result(self, path, params=None):
        response = self.public_get(path, params or {})
        if not isinstance(response, dict) or response.get("success") is not True:
            raise ValueError("Delta public response was unsuccessful")
        return response

    def contracts(self, *, max_pages=20, page_size=100):
        if (isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1
                or isinstance(page_size, bool) or not isinstance(page_size, int)
                or not 1 <= page_size <= 100):
            raise ValueError("invalid catalog pagination bounds")
        products, cursors, cursor = [], set(), None
        for _ in range(max_pages):
            params = {"contract_types": "call_options,put_options", "states": "live",
                      "page_size": page_size}
            if cursor:
                params["after"] = cursor
            response = self._result("/v2/products", params)
            page = response.get("result")
            if not isinstance(page, list):
                raise ValueError("Delta product page is malformed")
            products.extend(page)
            meta = response.get("meta")
            if not isinstance(meta, dict):
                raise OptionCatalogIncomplete("Delta product pagination metadata is missing")
            cursor = meta.get("after")
            if not cursor:
                return option_contracts(products)
            if not isinstance(cursor, str) or cursor in cursors:
                raise OptionCatalogIncomplete("Delta product cursor did not advance")
            cursors.add(cursor)
        raise OptionCatalogIncomplete("Delta product catalog exceeded the page limit")

    def chain(self, *, underlying, expiry_utc, max_pages=20):
        expiry = _expiry(expiry_utc)
        if not isinstance(underlying, str) or not underlying or expiry is None:
            raise ValueError("underlying and timezone-aware expiry are required")
        contracts = [c for c in self.contracts(max_pages=max_pages)
                     if c["underlying"] == underlying and c["expiry_utc"] == expiry]
        tickers = []
        for i in range(0, len(contracts), 10):
            symbols = ",".join(c["symbol"] for c in contracts[i:i + 10])
            response = self._result("/v2/tickers/" + symbols)
            rows = response.get("result")
            if isinstance(rows, dict):
                rows = [rows]
            if not isinstance(rows, list):
                raise ValueError("Delta ticker response is malformed")
            tickers.extend(rows)
        return assemble_public_chain(contracts, tickers, region=self.region,
                                     underlying=underlying, expiry_utc=expiry)


def assemble_public_chain(contracts, tickers, *, region, underlying, expiry_utc):
    """Join normalized catalog contracts to quotes by both provider identifiers."""
    expiry = _expiry(expiry_utc)
    if expiry is None or not isinstance(underlying, str) or not underlying:
        raise ValueError("underlying and timezone-aware expiry are required")
    by_key = {}
    for ticker in tickers:
        if not isinstance(ticker, dict):
            continue
        key = (ticker.get("product_id"), ticker.get("symbol"))
        if key in by_key:
            raise ValueError("duplicate option ticker identity")
        by_key[key] = ticker
    entries = {}
    for contract in contracts:
        if contract["underlying"] != underlying or contract["expiry_utc"] != expiry:
            continue
        joined = dict(contract)
        ticker = by_key.get((contract["product_id"], contract["symbol"]))
        if ticker:
            quotes = ticker.get("quotes") if isinstance(ticker.get("quotes"), dict) else {}
            for key, field in (("bid", "best_bid"), ("ask", "best_ask"),
                               ("bid_iv", "bid_iv"), ("ask_iv", "ask_iv")):
                joined[key] = _decimal(quotes.get(field))
            for key, field in (("last_price", "last_price"), ("close", "close"),
                               ("volume", "volume"), ("open_interest", "oi"),
                               ("change_24h", "ltp_change_24h")):
                joined[key] = _decimal(ticker.get(field))
            stamp = ticker.get("timestamp")
            joined["ticker_timestamp_us"] = stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else None
            joined["quote_available"] = True
        strike = Decimal(joined["strike"])
        legs = entries.setdefault(strike, {"strike": str(strike), "call": None, "put": None})
        if legs[joined["right"]] is not None:
            raise ValueError("duplicate option right at strike")
        legs[joined["right"]] = joined
    return {"region": region, "underlying": underlying, "expiry_utc": expiry,
            "entries": [entries[k] for k in sorted(entries)]}

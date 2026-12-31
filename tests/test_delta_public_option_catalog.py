import unittest

from core.options.delta_public_chain import (
    DeltaPublicOptionCatalog, OptionCatalogIncomplete, option_contracts,
)


def product(symbol, ident, right, strike="100"):
    return {"symbol": symbol, "id": ident, "state": "live",
            "contract_type": right + "_options", "strike_price": strike,
            "settlement_time": "2027-01-01T12:00:00Z",
            "underlying_asset": {"symbol": "BTC"}, "quoting_asset": {"symbol": "USD"},
            "contract_value": "0.001", "tick_size": "0.1", "minimum_order_size": None}


class DeltaPublicOptionCatalogTests(unittest.TestCase):
    def test_join_requires_exact_product_identity_and_preserves_missing_fields(self):
        products = [product("C", 1, "call"), product("P", 2, "put"),
                    {"contract_type": "perpetual_futures", "state": "live"}]
        rows = option_contracts(products, [
            {"symbol": "C", "product_id": 1, "quotes": {"best_bid": "12", "best_ask": "13"},
             "timestamp": 1800000000000000, "oi": "0"},
            {"symbol": "P", "product_id": 999, "quotes": {"best_bid": "99"}},
        ])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["bid"], "12")
        self.assertEqual(rows[0]["open_interest"], "0")
        self.assertIsNone(rows[0]["minimum_order_size"])
        self.assertIsNone(rows[0]["last_price"])
        self.assertFalse(rows[1]["quote_available"])
        self.assertIsNone(rows[1]["bid"])

    def test_paginated_chain_pairs_strikes_without_inventing_legs(self):
        calls = []
        def get(path, params):
            calls.append((path, params))
            if path == "/v2/products":
                if "after" not in params:
                    return {"success": True, "result": [product("C", 1, "call")],
                            "meta": {"after": "next"}}
                return {"success": True, "result": [product("P", 2, "put"),
                        product("C2", 3, "call", "110")], "meta": {"after": None}}
            return {"success": True, "result": [
                {"symbol": "C", "product_id": 1, "quotes": {"best_bid": "2"}},
                {"symbol": "P", "product_id": 2, "oi": "4"},
            ]}
        chain = DeltaPublicOptionCatalog(get, region="test").chain(
            underlying="BTC", expiry_utc="2027-01-01T12:00:00Z")
        self.assertEqual(len(chain["entries"]), 2)
        self.assertEqual(chain["entries"][0]["call"]["bid"], "2")
        self.assertEqual(chain["entries"][0]["put"]["open_interest"], "4")
        self.assertIsNone(chain["entries"][1]["put"])
        self.assertEqual(calls[1][1]["after"], "next")

    def test_incomplete_catalog_is_not_reported_as_complete(self):
        def get(_path, _params):
            return {"success": True, "result": [], "meta": {"after": "repeated"}}
        catalog = DeltaPublicOptionCatalog(get, region="test")
        with self.assertRaises(OptionCatalogIncomplete):
            catalog.contracts(max_pages=2)
        with self.assertRaises(OptionCatalogIncomplete):
            catalog.contracts(max_pages=1)

    def test_duplicate_strike_and_right_are_rejected(self):
        def get(path, _params):
            if path == "/v2/products":
                return {"success": True, "result": [product("C", 1, "call"),
                        product("C2", 2, "call")], "meta": {"after": None}}
            return {"success": True, "result": []}
        with self.assertRaisesRegex(ValueError, "duplicate option right"):
            DeltaPublicOptionCatalog(get, region="test").chain(
                underlying="BTC", expiry_utc="2027-01-01T12:00:00Z")


if __name__ == "__main__":
    unittest.main()

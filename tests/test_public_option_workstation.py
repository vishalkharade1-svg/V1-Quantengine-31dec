import unittest
from datetime import datetime, timezone

from core.options.public_workstation import PublicOptionWorkstation
from tests.test_delta_public_option_catalog import product


class FakeExchange:
    def __init__(self):
        self.calls = []
        self.closed = 0
        self.products = [product("C", 1, "call"), product("P", 2, "put")]
        self.tickers = [{"symbol": "C", "product_id": 1,
                         "quotes": {"best_bid": "0", "best_ask": "12"}}]
        self.success = True

    def client(self, url):
        exchange = self

        class Client:
            def close(self):
                exchange.closed += 1

        class Rest:
            client = Client()

            def get(self, path, params):
                exchange.calls.append((url, path, params))
                if path == "/v2/products":
                    return {"success": True, "result": exchange.products,
                            "meta": {"after": None}}
                return {"success": exchange.success, "result": exchange.tickers}

        return Rest()


class PublicOptionWorkstationTests(unittest.TestCase):
    def setUp(self):
        self.now = 1790000000
        self.exchange = FakeExchange()
        self.service = PublicOptionWorkstation(
            client_factory=self.exchange.client, clock=lambda: self.now, cache_seconds=60)
        self.expiry = int(datetime(2027, 1, 1, 12, tzinfo=timezone.utc).timestamp())

    def test_catalog_cache_is_regional_and_observation_time_is_preserved(self):
        first = self.service.catalog("global")
        self.now += 10
        second = self.service.catalog("global")
        india = self.service.catalog("india")
        self.assertEqual(first["observed_at"], second["observed_at"])
        self.assertEqual(india["region"], "DELTA_INDIA")
        self.assertEqual(len(self.exchange.calls), 2)
        self.now += 60
        self.assertEqual(self.service.catalog("global")["observed_at"], self.now)
        self.assertEqual(self.exchange.closed, 3)

    def test_chain_requests_selected_expiry_and_keeps_missing_quotes(self):
        chain = self.service.chain("india", "BTC", self.expiry)
        url, path, params = self.exchange.calls[-1]
        self.assertEqual(url, "https://api.india.delta.exchange")
        self.assertEqual(path, "/v2/tickers")
        self.assertEqual(params["expiry_date"], "01-01-2027")
        self.assertEqual(chain["entries"][0]["call"]["bid"], "0")
        self.assertFalse(chain["entries"][0]["put"]["quote_available"])
        self.assertIsNone(chain["entries"][0]["put"]["ask"])
        self.assertEqual(self.exchange.closed, 2)

    def test_expired_and_unknown_selections_are_not_quoted(self):
        self.now = self.expiry
        self.assertEqual(self.service.catalog("global")["underlyings"], [])
        for underlying, expiry in [("BTC", self.expiry), ("ETH", self.expiry)]:
            with self.assertRaises(ValueError):
                self.service.chain("global", underlying, expiry)
        self.assertTrue(all(path == "/v2/products" for _, path, _ in self.exchange.calls))

    def test_bad_response_and_duplicate_identity_close_client(self):
        self.exchange.success = False
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.service.chain("global", "BTC", self.expiry)
        self.exchange.success = True
        self.exchange.tickers *= 2
        with self.assertRaisesRegex(ValueError, "duplicate option ticker"):
            self.service.chain("global", "BTC", self.expiry)
        self.assertEqual(self.exchange.closed, 3)

    def test_different_quote_assets_cannot_be_paired(self):
        self.exchange.products[1]["quoting_asset"] = {"symbol": "USDT"}
        with self.assertRaisesRegex(ValueError, "multiple quote assets"):
            self.service.chain("global", "BTC", self.expiry)
        self.assertEqual(len(self.exchange.calls), 1)

    def test_mismatched_ticker_does_not_populate_a_leg(self):
        self.exchange.tickers = [{"symbol": "C", "product_id": 999,
                                   "quotes": {"best_bid": "999"}}]
        chain = self.service.chain("global", "BTC", self.expiry)
        self.assertIsNone(chain["entries"][0]["call"]["bid"])


if __name__ == "__main__":
    unittest.main()

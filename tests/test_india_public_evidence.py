import copy
import unittest

from data.delta.india_public_evidence import verify_india_public_session
from data.delta.india_fixture_harness import INDIA_PUBLIC_SOCKET
from scripts.capture_delta_public_frames import _content_identity


def bundle():
    candle = {"type": "candlestick_1m", "res": "1m", "sy": "BTCUSD", "o": 10, "h": 12,
              "l": 9, "c": 11, "v": 1, "cst": 1700000040000000,
              "ts": 1700000050000000}
    frames = [
        {"type": "subscriptions", "channels": [
            {"name": "candlestick_1m", "symbols": ["BTCUSD"]},
            {"name": "trades", "symbols": ["BTCUSD"]}]},
        {"type": "trades", "sy": "BTCUSD"},
        candle, dict(candle, c=12),
        dict(candle, cst=1700000100000000, ts=1700000101000000),
    ]
    result = {"schema": "quantengine.delta-public-capture.v1",
              "endpoint": INDIA_PUBLIC_SOCKET, "symbol": "BTCUSD",
              "requested_channels": ["candlestick_1m", "trades"],
              "include_control_frames": True, "capture_complete": True,
              "frames": [{"receipt_ordinal": i, "frame": frame,
                          "classification": "control_or_unrequested" if i == 1
                          else "requested_public_data"}
                         for i, frame in enumerate(frames, 1)]}
    result["content_identity"] = _content_identity(result)
    return result


class IndiaPublicEvidenceTests(unittest.TestCase):
    def test_complete_session_passes(self):
        self.assertTrue(verify_india_public_session(bundle(), symbol="BTCUSD").passed)

    def test_wrong_region_or_tampered_content_fails(self):
        data = bundle()
        data["endpoint"] = "wss://public-socket.delta.exchange"
        self.assertFalse(verify_india_public_session(data, symbol="BTCUSD").passed)
        data["content_identity"] = _content_identity(data)
        self.assertFalse(verify_india_public_session(data, symbol="BTCUSD").passed)

    def test_missing_trade_ack_or_rollover_fails(self):
        for change in ("ack", "rollover"):
            data = copy.deepcopy(bundle())
            if change == "ack":
                data["frames"][0]["frame"]["channels"].pop()
            else:
                data["frames"][-1]["frame"]["cst"] = 120000000
            data["content_identity"] = _content_identity(data)
            self.assertFalse(verify_india_public_session(data, symbol="BTCUSD").passed)

    def test_other_instrument_rollover_cannot_satisfy_requested_symbol(self):
        data = bundle()
        data["frames"][-1]["frame"]["sy"] = "ETHUSD"
        data["content_identity"] = _content_identity(data)
        verdict = verify_india_public_session(data, symbol="BTCUSD")
        self.assertFalse(verdict.passed)
        self.assertFalse(next(c for c in verdict.checks if c.name == "candle_rollover").passed)


if __name__ == "__main__":
    unittest.main()

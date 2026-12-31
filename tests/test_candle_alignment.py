import unittest

from data.candle_alignment import candle_alignment


def bar(symbol, stamp, **changes):
    return {"symbol": symbol, "timestamp": stamp, "timeframe": "1m", "closed": True, **changes}


class CandleAlignmentTests(unittest.TestCase):
    def test_requires_all_feeds_and_same_closed_bucket(self):
        transport = {"resolution": "1m", "symbols": [
            {"symbol": s, "status": "LAST_POLL_OK", "stale_after_seconds": 90}
            for s in ("A", "B")]}
        processed = {"A": [bar("A", 120)], "B": [bar("B", 120)]}
        self.assertEqual(candle_alignment(processed, transport, 185)["status"], "ALIGNED")
        processed["B"] = [bar("B", 60)]
        result = candle_alignment(processed, transport, 185)
        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["symbols"][1]["status"], "LAGGING")
        self.assertEqual(result["symbols"][1]["lag_buckets"], 1)
        processed["B"] = [bar("B", 180, closed=False)]
        self.assertEqual(candle_alignment(processed, transport, 185)["symbols"][1]["status"], "MISSING")

    def test_stale_and_failed_feed_cannot_be_aligned(self):
        transport = {"resolution": "1m", "symbols": [
            {"symbol": "A", "status": "LAST_POLL_OK", "stale_after_seconds": 90}]}
        processed = {"A": [bar("A", 120)]}
        self.assertEqual(candle_alignment(processed, transport, 300)["symbols"][0]["status"], "STALE")
        transport["symbols"][0]["status"] = "LAST_POLL_FAILED"
        self.assertEqual(candle_alignment(processed, transport, 185)["symbols"][0]["status"], "FEED_DEGRADED")
        transport["symbols"][0].update(status="LAST_POLL_OK", continuity_observation="UNREPAIRED_GAPS_OBSERVED")
        self.assertEqual(candle_alignment(processed, transport, 185)["symbols"][0]["status"], "INTEGRITY_GAP")

    def test_unreported_required_symbol_prevents_alignment(self):
        transport = {"resolution": "1m", "symbols": [
            {"symbol": "A", "status": "LAST_POLL_OK", "stale_after_seconds": 90}]}
        result = candle_alignment({"A": [bar("A", 120)]}, transport, 185,
                                  required_symbols=("A", "B"))
        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["symbols"][1]["symbol"], "B")
        self.assertEqual(result["symbols"][1]["status"], "MISSING")

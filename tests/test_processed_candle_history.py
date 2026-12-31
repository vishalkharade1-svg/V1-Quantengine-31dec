from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from core.monitoring.processed_candle_history import ProcessedCandleHistory


def candle(timestamp=60):
    return {"timestamp": timestamp, "open": 10, "high": 12, "low": 9,
            "close": 11, "volume": 0, "closed": True,
            "freshness_gate_enabled": True, "timeframe": "1m",
            "exchange": "DELTA", "instrument_id": "BTCUSD"}


class ProcessedCandleHistoryTests(unittest.TestCase):
    def test_restart_order_identity_and_bounded_read(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            store = ProcessedCandleHistory(path)
            self.assertEqual(store.read("DELTA", "BTCUSD", "1m"), [])
            self.assertFalse(path.exists())
            for stamp in (180, 60, 120):
                store.record("DELTA", "BTCUSD", "1m", candle(stamp))
            store.record("OTHER", "BTCUSD", "1m", candle(240))
            restarted = ProcessedCandleHistory(path)
            rows = restarted.read("DELTA", "BTCUSD", "1m", limit=2)
            self.assertEqual([r["timestamp"] for r in rows], [120, 180])
            self.assertEqual(restarted.read("DELTA", "ETHUSD", "1m"), [])
            self.assertEqual(restarted.read("DELTA", "BTCUSD", "5m"), [])

    def test_duplicate_is_idempotent_and_conflict_preserves_original(self):
        with TemporaryDirectory() as directory:
            store = ProcessedCandleHistory(Path(directory) / "history.sqlite3")
            store.record("DELTA", "BTCUSD", "1m", candle())
            store.record("DELTA", "BTCUSD", "1m", candle())
            with self.assertRaisesRegex(ValueError, "conflicting"):
                store.record("DELTA", "BTCUSD", "1m", {**candle(), "close": 10})
            self.assertEqual(store.read("DELTA", "BTCUSD", "1m"), [candle()])

    def test_invalid_or_forming_candles_are_never_saved(self):
        with TemporaryDirectory() as directory:
            store = ProcessedCandleHistory(Path(directory) / "history.sqlite3")
            for row in ({**candle(), "closed": False}, {**candle(), "high": 8},
                        {**candle(), "open": float("nan")},
                        {**candle(), "low": 0}, {**candle(), "volume": -1},
                        {**candle(), "volume": float("inf")},
                        {**candle(), "volume": None}, {**candle(), "volume": True}):
                with self.assertRaises(ValueError):
                    store.record("DELTA", "BTCUSD", "1m", row)
            with self.assertRaises(ValueError):
                store.record("", "BTCUSD", "1m", candle())
            with self.assertRaises(ValueError):
                store.read("DELTA", "BTCUSD", "1m", limit=7201)

    def test_concurrent_duplicate_writes_are_idempotent(self):
        from concurrent.futures import ThreadPoolExecutor

        with TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"

            def write(_):
                ProcessedCandleHistory(path).record("DELTA", "BTCUSD", "1m", candle())

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(write, range(12)))
            self.assertEqual(ProcessedCandleHistory(path).read("DELTA", "BTCUSD", "1m"),
                             [candle()])


if __name__ == "__main__":
    unittest.main()

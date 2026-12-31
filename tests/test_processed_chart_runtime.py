from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
import unittest

from core.monitoring.processed_candle_history import ProcessedCandleHistory
from core.runtime.paper_runtime import PaperRuntime


class ProcessedChartRuntimeTests(unittest.TestCase):
    def runtime(self, history):
        runtime = PaperRuntime.__new__(PaperRuntime)
        instrument = SimpleNamespace(exchange="DELTA", instrument_id="BTCUSD", symbol="BTCUSD")
        market = SimpleNamespace(exchange="DELTA", instrument_id="BTCUSD", timeframe="1m")
        runtime.instrument = instrument
        runtime._pipeline = SimpleNamespace(context=SimpleNamespace(market=market))
        runtime._engine = SimpleNamespace(run_candle=lambda candle: None)
        runtime.retired = False
        runtime.market_data_max_age_seconds = None
        runtime.local_starting_capital_required = False
        runtime._processed_closed_candles = deque(maxlen=120)
        runtime._processed_closed_candles_lock = Lock()
        runtime.chart_history = history
        runtime.chart_history_error = None
        runtime.journal = None
        return runtime

    def test_successfully_processed_closed_candle_is_saved(self):
        with TemporaryDirectory() as directory:
            history = ProcessedCandleHistory(Path(directory) / "history.sqlite3")
            runtime = self.runtime(history)
            candle = SimpleNamespace(timestamp=60, open=10, high=12, low=9,
                                     close=11, volume=5, closed=True)
            runtime._process_closed_candle(candle)
            rows = history.read("DELTA", "BTCUSD", "1m")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["close"], 11)
            self.assertFalse(rows[0]["freshness_gate_enabled"])
            self.assertIsNone(runtime.chart_history_error)

    def test_display_write_failure_does_not_change_processing(self):
        class FailingHistory:
            def record(self, *args):
                raise OSError("disk unavailable")
        runtime = self.runtime(FailingHistory())
        calls = []
        runtime._engine.run_candle = calls.append
        candle = SimpleNamespace(timestamp=60, open=10, high=12, low=9,
                                 close=11, volume=5, closed=True)
        runtime._process_closed_candle(candle)
        self.assertEqual(calls, [candle])
        self.assertEqual(runtime.chart_history_error, "OSError")
        self.assertEqual(len(runtime._processed_closed_candles), 1)


if __name__ == "__main__":
    unittest.main()

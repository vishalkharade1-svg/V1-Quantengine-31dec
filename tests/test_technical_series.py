import math
from types import SimpleNamespace
import unittest

from core.history.candle import Candle
from core.indicators.technical_series import TechnicalPeriods, technical_at, technical_series
from core.research.features.feature_analyzer import FeatureAnalyzer


def candle(t, close, volume=2):
    return Candle(t, close, close + 1, close - 1, close, volume, symbol="TEST")


PERIODS = TechnicalPeriods(
    average=3, rsi=2, atr=2, adx=2, macd_fast=2, macd_slow=3,
    macd_signal=2, bollinger=3, volume_average=3,
)


class TechnicalSeriesTests(unittest.TestCase):
    def test_known_rising_series_and_warmup(self):
        rows = technical_series([candle(60 * i, i + 9) for i in range(1, 7)], PERIODS)
        self.assertIsNone(rows[0]["sma"])
        self.assertIsNone(rows[1]["macd"])
        self.assertIsNone(rows[2]["macd_signal"])
        self.assertIsNone(rows[2]["adx"])
        self.assertEqual(rows[2]["sma"], 11)
        self.assertEqual(rows[2]["ema"], 11)
        self.assertEqual(rows[2]["rsi"], 100)
        self.assertEqual(rows[2]["atr"], 2)
        self.assertAlmostEqual(rows[2]["macd"], 0.5)
        self.assertAlmostEqual(rows[3]["macd_signal"], 0.5)
        self.assertAlmostEqual(rows[3]["macd_histogram"], 0)
        self.assertAlmostEqual(rows[3]["adx"], 100)
        self.assertAlmostEqual(rows[2]["bollinger_upper"], 11 + 2 * math.sqrt(2 / 3))
        self.assertEqual(rows[2]["volume_average"], 2)
        self.assertIsNotNone(rows[1]["supertrend"])
        self.assertIsNone(rows[-1]["vwap"])

    def test_causal_prefix_and_research_snapshot(self):
        bars = [candle(60 * i, i + 9) for i in range(1, 9)]
        full = technical_series(bars, PERIODS)
        for n in range(1, len(bars) + 1):
            self.assertEqual(technical_series(bars[:n], PERIODS), full[:n])
            self.assertEqual(technical_at(bars, n, PERIODS), full[n - 1])
        self.assertEqual(FeatureAnalyzer().technical_snapshot(bars, 4, PERIODS), full[3])
        self.assertIsNone(technical_at(bars, 0, PERIODS))
        bars[4].closed = False
        self.assertEqual(technical_at(bars, 4, PERIODS), full[3])
        with self.assertRaises(ValueError):
            technical_at(bars, 5, PERIODS)

    def test_complete_utc_day_and_missing_volume(self):
        bars = [candle(86400, 10, 1), candle(129600, 20, 3),
                candle(172800, 30, None), candle(216000, 40, 2)]
        rows = technical_series(bars, PERIODS, utc_day_interval_seconds=43200)
        self.assertEqual(rows[0]["vwap"], 10)
        self.assertEqual(rows[1]["vwap"], 17.5)
        self.assertEqual(rows[1]["session_high"], 21)
        self.assertEqual(rows[2]["previous_day_high"], 21)
        self.assertEqual(rows[2]["previous_day_low"], 9)
        self.assertIsNone(rows[2]["vwap"])
        self.assertIsNone(rows[3]["vwap"])
        self.assertIsNone(rows[3]["volume_average"])
        gap = technical_series([bars[0], bars[2]], PERIODS, utc_day_interval_seconds=43200)
        self.assertIsNone(gap[1]["previous_day_high"])
        partial = technical_series([bars[1]], PERIODS, utc_day_interval_seconds=43200)
        self.assertIsNone(partial[0]["session_high"])

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            TechnicalPeriods(average=0)
        with self.assertRaises(ValueError):
            TechnicalPeriods(macd_fast=26, macd_slow=12)
        with self.assertRaises(ValueError):
            technical_series([candle(60, 10), candle(60, 11)])
        with self.assertRaises(ValueError):
            technical_series([candle(61, 10)], utc_day_interval_seconds=60)
        with self.assertRaises(ValueError):
            technical_series([candle(60, float("nan"))])
        with self.assertRaises(ValueError):
            technical_at([], -1)

    def test_continuity_resets_warmup_after_gap(self):
        bars = [candle(t, 10 + i) for i, t in enumerate((60, 120, 180, 300, 360, 420))]
        rows = technical_series(bars, PERIODS, continuous_interval_seconds=60)
        self.assertIsNotNone(rows[2]["sma"])
        self.assertIsNone(rows[3]["sma"])
        self.assertIsNone(rows[4]["ema"])
        self.assertEqual(rows[5]["sma"], 14)
        self.assertEqual(rows[3:], technical_series(bars[3:], PERIODS))
        with self.assertRaises(ValueError):
            technical_series(bars, PERIODS, continuous_interval_seconds=0)
        with self.assertRaises(ValueError):
            technical_series([candle(61, 10)], PERIODS, continuous_interval_seconds=60)

    def test_workstation_snapshot_uses_processed_candles_and_identity(self):
        from core.monitoring.paper_workstation import _technical_series_snapshot

        rows = [dict(timestamp=60 * i, open=10 + i, high=12 + i, low=9 + i,
                     close=11 + i, volume=2, closed=True, symbol="TEST")
                for i in range(1, 5)]
        runtime = SimpleNamespace(symbol="TEST", processed_closed_candles=rows,
                                  _pipeline=SimpleNamespace(context=SimpleNamespace(
                                      market=SimpleNamespace(timeframe="1m"))))
        result = _technical_series_snapshot(SimpleNamespace(_runtimes={"test": runtime}))
        self.assertEqual(result["TEST"]["status"], "AVAILABLE")
        self.assertEqual(result["TEST"]["timeframe"], "1m")
        self.assertEqual(len(result["TEST"]["values"]), 4)
        rows[-1]["timestamp"] += 60
        result = _technical_series_snapshot(SimpleNamespace(_runtimes={"test": runtime}))
        self.assertEqual(result["TEST"]["gap_count"], 1)
        self.assertEqual(result["TEST"]["latest_contiguous_candles"], 1)
        self.assertEqual(result["TEST"]["latest_indicator_readiness"]["sma"], "NOT_READY")
        rows[0]["symbol"] = "OTHER"
        result = _technical_series_snapshot(SimpleNamespace(_runtimes={"test": runtime}))
        self.assertEqual(result["TEST"]["status"], "UNAVAILABLE")

    def test_new_indicators_reference_and_edges(self):
        periods = TechnicalPeriods(
            average=3, rsi=2, atr=2, adx=2, macd_fast=2, macd_slow=3,
            macd_signal=2, bollinger=3, volume_average=3,
            donchian=3, stochastic=3, roc=2)
        bars = [candle(60 * (i + 1), close, volume)
                for i, (close, volume) in enumerate(
                    ((10.0, 5.0), (11.0, 7.0), (10.0, 3.0), (12.0, 2.0)))]
        rows = technical_series(bars, periods)
        self.assertEqual([r["obv"] for r in rows], [5.0, 12.0, 9.0, 11.0])
        self.assertIsNone(rows[1]["roc"])
        self.assertAlmostEqual(rows[2]["roc"], 0.0)
        self.assertAlmostEqual(rows[3]["roc"], (12.0 / 11.0 - 1.0) * 100.0)
        self.assertIsNone(rows[1]["donchian_upper"])
        self.assertEqual(rows[2]["donchian_upper"], 12.0)
        self.assertEqual(rows[2]["donchian_lower"], 9.0)
        self.assertAlmostEqual(rows[2]["stochastic_k"], 100.0 / 3.0)
        # Flat bars (high=low=close): stochastic is None (zero range),
        # OBV unchanged on equal closes.
        flat = [Candle(timestamp=60 * (i + 1), open=10.0, high=10.0,
                       low=10.0, close=10.0, volume=4.0, symbol="TEST")
                for i in range(4)]
        flat_rows = technical_series(flat, periods)
        self.assertIsNone(flat_rows[3]["stochastic_k"])
        self.assertEqual(flat_rows[3]["obv"], 4.0)
        # Missing volume: OBV unavailable from that bar onward.
        missing = [candle(60, 10.0, 5.0), candle(120, 11.0, None),
                   candle(180, 12.0, 3.0)]
        missing_rows = technical_series(missing, periods)
        self.assertEqual(missing_rows[0]["obv"], 5.0)
        self.assertIsNone(missing_rows[1]["obv"])
        self.assertIsNone(missing_rows[2]["obv"])
        # Zero volume is a real observation (close direction still moves OBV by 0).
        zero = [candle(60, 10.0, 0.0), candle(120, 11.0, 0.0)]
        self.assertEqual(technical_series(zero, periods)[1]["obv"], 0.0)


if __name__ == "__main__":
    unittest.main()

"""Isolated synthetic fixtures for the read-only Market Terminal contract."""
import unittest

from core.indicators.technical_series import TechnicalPeriods, technical_series
from data.market_terminal import (
    dataset_reference, epoch_seconds, indicator_dataset, load_history_page,
    merge_candles, missing_ranges, normalize_candle,
)


def row(t, close=10):
    return {"time": t, "open": close, "high": close + 1, "low": close - 1,
            "close": close, "volume": 2}


def candle(t, close=10, source="HISTORICAL_PROVIDER", closed=True, received=100000):
    return normalize_candle(row(t, close), symbol="TEST", timeframe="1m", source=source,
                            provider="DELTA", received_at=received, closed=closed)


class History:
    def __init__(self, rows, empty_first=False, error=None):
        self.rows, self.calls, self.empty_first, self.error = rows, [], empty_first, error

    def candle_rows(self, symbol, *, resolution, start, end):
        self.calls.append((symbol, resolution, start, end))
        if self.error:
            raise self.error
        if self.empty_first and len(self.calls) == 1:
            return ()
        return [r for r in self.rows if start <= r["time"] <= end]


class MarketTerminalTests(unittest.TestCase):
    def test_direct_candle_construction_enforces_canonical_validation(self):
        from data.market_terminal import TerminalCandle
        valid = TerminalCandle("TEST", "1m", 120, 10.0, 12.0, 9.0, 11.0,
                               2.0, True, "HISTORICAL_PROVIDER", "DELTA", 180)
        self.assertEqual(valid.serialize()["close_time"], 180)
        invalid_rows = [
            {"timestamp": 121},
            {"high": 8.0},
            {"low": 11.0},
            {"close": float("nan")},
            {"volume": -1.0},
            {"source": "UNAVAILABLE"},
            {"received_at": 150},
        ]
        for change in invalid_rows:
            values = {"symbol": "TEST", "timeframe": "1m", "timestamp": 120,
                      "open": 10.0, "high": 12.0, "low": 9.0, "close": 11.0,
                      "volume": 2.0, "closed": True, "source": "HISTORICAL_PROVIDER",
                      "provider": "DELTA", "received_at": 180}
            values.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                TerminalCandle(**values)

    def test_registry_describes_calculated_outputs_and_parameters(self):
        import json
        from data.market_terminal import indicator_registry
        periods = TechnicalPeriods(average=3, rsi=2, atr=2, macd_fast=2,
                                   macd_slow=3, macd_signal=2, bollinger=3)
        registry = indicator_registry(periods)
        json.dumps(registry, allow_nan=False)
        definitions = registry["definitions"]
        self.assertEqual(set(definitions), {"sma", "ema", "rsi", "macd", "bollinger", "atr", "vwap", "obv", "roc", "donchian", "stochastic"})
        bars = [candle(86400 + 60 * i, 10 + i) for i in range(6)]
        values = indicator_dataset(bars, "1m", periods)["values"]
        for definition in definitions.values():
            self.assertTrue(definition["closed_only"])
            self.assertEqual(set(definition["parameters"]), set(definition["parameter_schema"]))
            self.assertTrue(set(definition["outputs"]).issubset(values[-1]))
        self.assertEqual(definitions["macd"]["output_warmup_bars"]["macd_signal"], 4)
        self.assertEqual(definitions["bollinger"]["parameter_schema"]["bollinger_width"]["minimum"], .5)

    def test_timestamp_and_validation(self):
        self.assertEqual(epoch_seconds(120000, "ms"), 120)
        self.assertEqual(epoch_seconds(120000000, "us"), 120)
        for value, unit in [(True, "s"), (120001, "ms"), ("NaN", "s"), (1, "bad")]:
            with self.assertRaises(ValueError):
                epoch_seconds(value, unit)
        for change in ({"high": 9}, {"low": 11}, {"volume": -1},
                       {"close": float("nan")}, {"open": float("inf")},
                       {"time": 121}, {"symbol": "OTHER"}, {"timeframe": "5m"}):
            with self.assertRaises(ValueError):
                normalize_candle({**row(120), **change}, symbol="TEST", timeframe="1m",
                                 source="HISTORICAL_PROVIDER", provider="DELTA",
                                 received_at=600, closed=True)
        with self.assertRaises(ValueError):
            candle(120, received=150)
        self.assertFalse(candle(120, received=150, closed=False).closed)

    def test_merge_is_order_independent_and_tracks_corrections(self):
        old = candle(120)
        live = candle(120, 11, "LIVE_PROVIDER")
        forming = candle(120, 12, "LIVE_PROVIDER", False)
        self.assertEqual(merge_candles([old, forming], [live]), (live,))
        self.assertEqual(merge_candles([live], [forming, old]), (live,))
        self.assertNotEqual(dataset_reference([old]), dataset_reference([live]))
        self.assertNotEqual(dataset_reference([old]), dataset_reference([candle(120, received=99999)]))
        self.assertEqual(dataset_reference([old], content_only=True),
                         dataset_reference([candle(120, received=99999)], content_only=True))
        with self.assertRaises(ValueError):
            merge_candles([old, candle(180, source="SYNTHETIC_TEST")])
        with self.assertRaises(ValueError):
            indicator_dataset([candle(120, source="SYNTHETIC_TEST")], "1m")

    def test_pages_fallback_duplicates_gaps_and_errors(self):
        history = History([row(t) for t in (60, 120, 180, 300, 360, 420, 480)], True)
        page = load_history_page(history, symbol="TEST", timeframe="1m",
                                 end=480, count=4, now=600, period=3)
        self.assertTrue(page["wider_window_retry"])
        self.assertEqual([r["timestamp"] for r in page["candles"]], [300, 360, 420])
        self.assertTrue(page["incomplete"])
        older = load_history_page(history, symbol="TEST", timeframe="1m",
                                  end=page["older_end"], count=4, now=600, period=3)
        self.assertEqual(older["requested_end"], page["requested_start"])
        self.assertEqual(missing_ranges([candle(120), candle(240)], "1m")[0]["missing"], 1)
        duplicate = History([row(120), row(120, 11), row(180)])
        result = load_history_page(duplicate, symbol="TEST", timeframe="1m",
                                   end=240, count=2, now=600)
        self.assertEqual(result["duplicate_rows"], 1)
        empty = load_history_page(History([]), symbol="TEST", timeframe="1m",
                                  end=240, count=2, now=600)
        self.assertEqual(empty["candles"], [])
        with self.assertRaises(RuntimeError):
            load_history_page(History([], error=RuntimeError()), symbol="TEST",
                              timeframe="1m", end=0, count=2, now=600)
        for tf, count, period in [("12h", 2, 20), ("1m", 1001, 20), ("1m", 2, 0)]:
            with self.assertRaises(ValueError):
                load_history_page(history, symbol="TEST", timeframe=tf, end=0,
                                  count=count, now=600, period=period)
        configured = load_history_page(history, symbol="TEST", timeframe="1m", end=240,
                                       count=2, now=600, period=3, rsi_period=4,
                                       atr_period=5, band_period=6, macd=(2, 4, 3),
                                       band_width=2.5)
        parameters = configured["indicators"]["registry"]["parameters"]
        self.assertEqual((parameters["average"], parameters["rsi"], parameters["atr"],
                          parameters["bollinger"], parameters["bollinger_width"]),
                         (3, 4, 5, 6, 2.5))
        with self.assertRaises(ValueError):
            load_history_page(history, symbol="TEST", timeframe="1m", end=240,
                              count=2, now=600, macd=(26, 12, 9))

    def test_reference_values_causality_and_gap_reset(self):
        bars = [candle(t * 60, 9 + t) for t in range(1, 9)]
        p = TechnicalPeriods(average=3, rsi=2, atr=2, macd_fast=2,
                             macd_slow=3, macd_signal=2, bollinger=3)
        result = indicator_dataset(bars, "1m", p)
        values = result["values"]
        self.assertIsNone(values[1]["sma"])
        self.assertEqual(values[2]["sma"], 11)
        self.assertEqual(values[2]["ema"], 11)
        self.assertEqual(values[2]["rsi"], 100)
        self.assertEqual(values[1]["atr"], 2)
        self.assertAlmostEqual(values[2]["macd"], .5)
        self.assertAlmostEqual(values[3]["macd_signal"], .5)
        self.assertAlmostEqual(values[2]["bollinger_upper"], 11 + 2 * (2 / 3) ** .5)
        self.assertEqual(values[2]["bar_close_time"], 240)
        self.assertEqual(values[2]["available_at"], 100000)
        for n in range(1, len(bars) + 1):
            self.assertEqual(indicator_dataset(bars[:n], "1m", p)["values"], values[:n])
        gap = indicator_dataset(bars[:3] + bars[4:], "1m", p)["values"]
        self.assertIsNone(gap[3]["sma"])
        self.assertIsNone(gap[3]["atr"])
        self.assertEqual(gap[5]["sma"], 15)
        with self.assertRaises(ValueError):
            indicator_dataset(bars, "5m", p)

    def test_backfill_uses_only_provider_rows_and_preserves_gap_evidence(self):
        class GapHistory(History):
            def candle_rows(self, symbol, *, resolution, start, end):
                if start == 180 and end == 239:
                    return [row(180)]
                return super().candle_rows(symbol, resolution=resolution, start=start, end=end)
        page = load_history_page(GapHistory([row(120), row(240)]), symbol="TEST",
                                 timeframe="1m", end=300, count=3, now=600)
        self.assertEqual(page["original_gaps"][0]["missing"], 1)
        self.assertEqual(page["backfill"]["status"], "RECOVERED")
        self.assertEqual(page["backfill"]["recovered"], 1)
        self.assertEqual(page["gaps"], [])
        self.assertEqual([c["timestamp"] for c in page["candles"]], [120, 180, 240])
        incomplete = load_history_page(History([row(120), row(240)]), symbol="TEST",
                                       timeframe="1m", end=300, count=3, now=600)
        self.assertEqual(incomplete["backfill"]["status"], "INCOMPLETE")
        self.assertTrue(incomplete["gaps"])

    def test_flat_and_forming_excluded(self):
        bars = [candle(t * 60) for t in range(1, 7)]
        p = TechnicalPeriods(average=3, rsi=2, atr=2, macd_fast=2,
                             macd_slow=3, macd_signal=2, bollinger=3)
        values = indicator_dataset(bars + [candle(420, 99, closed=False)], "1m", p)["values"]
        self.assertEqual(len(values), 6)
        self.assertEqual(values[-1]["sma"], 10)
        self.assertEqual(values[-1]["macd"], 0)
        self.assertEqual(values[-1]["bollinger_upper"], 10)
        self.assertEqual(values[-1]["atr"], 2)
        # The existing Wilder implementation defines a zero-loss RSI as 100.
        self.assertEqual(values[-1]["rsi"], 100)

    def test_incremental_base_indicators_match_batch(self):
        from types import SimpleNamespace
        from core.indicators.sma import SMA
        from core.indicators.ema import EMA
        from core.indicators.rsi import RSI
        from core.indicators.atr import ATR
        bars = [SimpleNamespace(**candle(60 * i, 20 + (i % 7)).serialize())
                for i in range(1, 45)]
        for indicator in (SMA(3), EMA(3), RSI(3), ATR(3)):
            indicator.calculate(bars[:1])
            for n in range(2, len(bars) + 1):
                actual = indicator.update(bars[:n])
                expected = type(indicator)(3).calculate(bars[:n])
                self.assertEqual(actual, expected, (type(indicator).__name__, n))

    def test_utc_vwap_reference(self):
        bars = [candle(86400, 10), candle(86460, 20), candle(86520, 30)]
        values = indicator_dataset(bars, "1m")["values"]
        self.assertEqual(values[0]["vwap"], 10)
        self.assertEqual(values[1]["vwap"], 15)
        self.assertEqual(values[2]["vwap"], 20)
        partial = indicator_dataset(bars[1:], "1m")["values"]
        self.assertIsNone(partial[0]["vwap"])

    def test_nontrivial_indicator_reference(self):
        bars = [candle(86400 + 60 * i, close) for i, close in enumerate((10, 12, 11, 14, 13))]
        p = TechnicalPeriods(average=3, rsi=2, atr=2, macd_fast=2,
                             macd_slow=3, macd_signal=2, bollinger=3)
        values = indicator_dataset(bars, "1m", p)["values"]
        self.assertAlmostEqual(values[2]["sma"], 11)
        self.assertAlmostEqual(values[4]["ema"], 12.75)
        self.assertAlmostEqual(values[2]["rsi"], 100 - 100 / 3)
        self.assertAlmostEqual(values[3]["rsi"], 100 - 100 / 9)
        self.assertAlmostEqual(values[4]["atr"], 2.5625)
        self.assertAlmostEqual(values[3]["macd"], .5)
        self.assertAlmostEqual(values[3]["macd_signal"], .25)
        self.assertAlmostEqual(values[4]["macd_histogram"], 0)
        self.assertAlmostEqual(values[2]["bollinger_upper"], 11 + 2 * (2 / 3) ** .5)
        self.assertAlmostEqual(values[4]["vwap"], 12)

    def test_active_transport_health_requires_recent_valid_data(self):
        from types import SimpleNamespace as NS
        from data.market_terminal import terminal_latest_snapshot
        current = NS(candle_start_timestamp=120, open=10, high=12, low=9,
                     close=11, volume=2, closed=False,
                     provenance=NS(receipt_timestamp=150))
        stats = {"last_market_data": 150, "last_ok": 150, "watermark": 120}
        transport = NS(resolution="1m", expected_delivery_idle_seconds=90,
                       max_candle_age_seconds=598, stats=lambda symbol: {symbol: stats},
                       stream=NS(store=NS(snapshot=lambda venue, symbol:
                                          NS(candles={"1m": current}))))
        snapshot = terminal_latest_snapshot(transport, "TEST", 155)
        self.assertTrue(snapshot["fresh"])
        self.assertEqual(snapshot["connection_state"], "LIVE")
        self.assertFalse(snapshot["candle"]["closed"])
        self.assertEqual(snapshot["candle"]["source"], "LIVE_PROVIDER")
        stats["last_error"] = "provider_error"
        self.assertFalse(terminal_latest_snapshot(transport, "TEST", 155)["fresh"])
        stats.pop("last_error")
        stale = terminal_latest_snapshot(transport, "TEST", 500)
        self.assertFalse(stale["fresh"])
        self.assertEqual(stale["connection_state"], "STALE")
        current.close = float("nan")
        self.assertIsNone(terminal_latest_snapshot(transport, "TEST", 155)["candle"])

    def test_snapshot_connection_states(self):
        from types import SimpleNamespace as NS
        from data.market_terminal import terminal_latest_snapshot

        def snap(stats, now=1000, **transport_kwargs):
            transport = NS(
                resolution="1m", expected_delivery_idle_seconds=90,
                max_candle_age_seconds=598,
                stats=lambda symbol: {symbol: stats},
                stream=NS(store=NS(snapshot=lambda venue, symbol: None)),
                **transport_kwargs,
            )
            return terminal_latest_snapshot(transport, "TEST", now)

        # Never polled successfully and no failures yet: CONNECTING.
        self.assertEqual(snap({})["connection_state"], "CONNECTING")
        # Failures recorded but poller still running: RECONNECTING.
        failing = snap({"failures": 2, "last_ok": 900,
                        "last_error": "RuntimeError",
                        "last_error_detail": "boom"})
        self.assertEqual(failing["connection_state"], "RECONNECTING")
        self.assertEqual(failing["failures"], 2)
        self.assertEqual(failing["last_error_detail"], "boom")
        # Stopped poller / blocked symbol / closed transport: DISCONNECTED.
        self.assertEqual(
            snap({"last_ok": 900}, _stopped={"TEST": True})["connection_state"],
            "DISCONNECTED")
        self.assertEqual(
            snap({"last_ok": 900}, _blocked_symbols={"TEST"})["connection_state"],
            "DISCONNECTED")
        self.assertEqual(
            snap({"last_ok": 900}, _closed=True)["connection_state"],
            "DISCONNECTED")
        self.assertTrue(
            snap({"last_ok": 900}, _blocked_symbols={"TEST"})["blocked"])

    def test_terminal_candle_direct_construction_is_validated(self):
        from dataclasses import replace
        from data.market_terminal import TerminalCandle
        base = candle(120)
        self.assertEqual(base.validation_status, "VALID")
        for changes in (
            {"volume": -1.0},
            {"timestamp": 121},
            {"closed": True, "received_at": 150},
            {"validation_status": "BOGUS"},
            {"source": "UNAVAILABLE"},
            {"open": float("nan")},
        ):
            with self.assertRaises(ValueError, msg=str(changes)):
                replace(base, **changes)

    def test_research_archive_round_trip_and_corrections(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from data.market_terminal import read_dataset_archive, write_dataset_archive
        with TemporaryDirectory() as directory:
            bars = (candle(120), candle(180))
            ref = write_dataset_archive(directory, bars)
            self.assertEqual(read_dataset_archive(directory, ref), bars)
            self.assertEqual(write_dataset_archive(directory, bars), ref)
            corrected = write_dataset_archive(directory, (candle(120, 12), candle(180)))
            self.assertNotEqual(ref, corrected)
            self.assertEqual(read_dataset_archive(directory, ref), bars)
            path = Path(directory) / (ref.split(":")[1] + ".json")
            path.write_text('{"contract_version":"invalid"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_dataset_archive(directory, ref)
            with self.assertRaises(ValueError):
                write_dataset_archive(directory, [candle(120, source="SYNTHETIC_TEST")])

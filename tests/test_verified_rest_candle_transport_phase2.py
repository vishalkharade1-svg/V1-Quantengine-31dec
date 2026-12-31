"""Offline characterization of the opt-in verified REST candle path."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from core.exchanges.delta.delta_history import DeltaHistory
from data.delta.closed_candle_delivery_journal import (
    ClosedCandleDeliveryJournal,
    DeliveryJournalCorruption,
)
from data.delta.raw_candle_journal import (
    RawCandleJournal,
    RawCandleJournalCorruption,
)
from data.realtime.verified_rest_candle_transport import (
    CandleDeliveryUncertain,
    RestTransportIntegrityError,
    StaleProviderCandleError,
    VerifiedRestCandleTransport,
)
from data.realtime.stream_worker import SubscriptionWorker
from core.research.accumulation import SessionStore


def row(timestamp, close=101.0):
    return {
        "time": timestamp,
        "open": 100.0,
        "high": max(102.0, close),
        "low": min(99.0, close),
        "close": close,
        "volume": 12.0,
    }


class FakeHistory:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = []

    def candle_rows(self, symbol, resolution, *, days):
        self.calls.append((symbol, resolution, days))
        return tuple(self.rows)


class EmptyThenAvailableHistory(FakeHistory):
    def candle_rows(self, symbol, resolution, *, days):
        self.calls.append((symbol, resolution, days))
        return tuple(self.rows) if days > 1 else ()


class StaleThenAvailableHistory(FakeHistory):
    def candle_rows(self, symbol, resolution, *, days):
        self.calls.append((symbol, resolution, days))
        return tuple(self.rows[1] if days > 1 else self.rows[0])


class FakeRest:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, endpoint, *, params, headers=None):
        self.calls.append((endpoint, dict(params)))
        return self.response


class VerifiedRestCandleTransportPhase2Tests(unittest.TestCase):
    def test_rest_subscription_persists_and_interrupts_symbol_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store_path = Path(temp_dir) / "research" / "backtests" / "sessions.json"
            transport = VerifiedRestCandleTransport(
                data_dir=Path(temp_dir) / "market-data",
                accumulation_store_path=store_path,
                history=FakeHistory([row(60), row(120)]),
                clock=lambda: 180,
                poll_interval_seconds=30,
            )
            transport.subscribe("BTCUSDT", lambda _candle: None, lambda: None)
            status = SessionStore(store_path).list_sessions()
            self.assertEqual(len(status), 1)
            session_id, session = next(iter(status.items()))
            self.assertEqual(session["status"], "RUNNING")
            self.assertEqual(session["instruments"], ["BTCUSDT"])
            self.assertEqual(session["timeframe"], "1m")
            self.assertEqual(session["market_type"], "UNKNOWN_NOT_VERIFIED")
            self.assertEqual(
                transport.stats("BTCUSDT")["BTCUSDT"]["accumulation_session_id"],
                session_id,
            )
            self.assertEqual(
                transport._consume_new_rows("BTCUSDT", [row(180)],
                                            lambda _candle: True),
                1,
            )
            from core.research.accumulation import AccumulationIndex
            progress = AccumulationIndex(
                store_path.with_name("accumulation-index.sqlite3"),
                create=False,
            ).snapshot(session_id)
            self.assertEqual(progress[0]["unique_successful_candles"], 1)
            delivery_records = list(transport.delivery_journal.records())
            self.assertEqual(len(delivery_records), 1)
            self.assertEqual(delivery_records[0].session_id, session_id)
            transport.unsubscribe("BTCUSDT")
            interrupted = SessionStore(store_path).get(session_id)
            self.assertEqual(interrupted["status"], "INTERRUPTED")
            self.assertFalse(interrupted["reconciled"])
            transport.close()

    def test_stale_provider_candle_is_counted_and_blocked_before_dispatch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 100_000,
                max_candle_age_seconds=598,
            )
            delivered = []
            with self.assertRaisesRegex(StaleProviderCandleError, "stale provider candle"):
                transport._consume_new_rows("SOLUSDT", [row(90_000)], delivered.append)
            stats = transport.stats("SOLUSDT")["SOLUSDT"]
            self.assertEqual(delivered, [])
            self.assertEqual(stats["provider_rows_received"], 1)
            self.assertEqual(stats["provider_rows_rejected"], 1)
            self.assertGreater(stats["last_stale_candle_age_seconds"], 598)
            self.assertNotIn("SOLUSDT", transport._blocked_symbols)
            transport.close()

    def test_paper_main_rest_transport_is_explicit_opt_in_and_deferred(self):
        from core.runtime.paper_main import build_paper_engine

        class EmptyUniverse:
            def refresh_discovery(self, client=None, normalizer=None):
                return {"explicit": True, "instruments": 0}

            def build_universe(self, timeframe="1m"):
                from core.universe.market_universe import MarketUniverse
                from core.universe.universe_policy import UniversePolicy
                return MarketUniverse(
                    policy=UniversePolicy(), instruments=[],
                    timeframe=timeframe or "1m", captured_at=0,
                )

        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.dict("os.environ", {
                "QE_PAPER_VERIFIED_REST_TRANSPORT": "true",
                "QE_PAPER_VERIFIED_TRANSPORT": "",
                "PAPER_MARKET_DATA_DIR": "",
                "QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS": "75",
            }, clear=False):
                engine, _manager = build_paper_engine(
                    universe_manager=EmptyUniverse(),
                    lifecycle_store_dir=temp_dir,
                )
                self.assertEqual(engine.market_data_max_age_seconds, 75.0)
                self.assertTrue(engine.market_data_gate_required)
                self.assertIsNotNone(engine.market_data_now_provider)
                engine.subscriptions._ensure_transport()
                transport = engine.subscriptions.transport
                self.assertIsInstance(transport, VerifiedRestCandleTransport)
                self.assertEqual(
                    transport.data_dir, Path(temp_dir) / "market-data",
                )
                self.assertEqual(
                    transport._accumulation_store.path,
                    Path(temp_dir) / "research" / "backtests"
                    / "accumulation-sessions.json",
                )
                self.assertEqual(transport.stats(), {})
                engine.stop()

    def test_verified_rest_transport_requires_explicit_valid_age_gate(self):
        from core.runtime.paper_main import build_paper_engine

        class EmptyUniverse:
            def refresh_discovery(self, client=None, normalizer=None):
                return {"explicit": True, "instruments": 0}

            def build_universe(self, timeframe="1m"):
                from core.universe.market_universe import MarketUniverse
                from core.universe.universe_policy import UniversePolicy
                return MarketUniverse(
                    policy=UniversePolicy(), instruments=[],
                    timeframe=timeframe or "1m", captured_at=0,
                )

        with tempfile.TemporaryDirectory() as temp_dir:
            for value in (None, "NaN", "Infinity", "-1", "invalid"):
                with self.subTest(value=value):
                    environment = {
                        "QE_PAPER_VERIFIED_REST_TRANSPORT": "true",
                        "QE_PAPER_VERIFIED_TRANSPORT": "",
                        "PAPER_MARKET_DATA_DIR": "",
                    }
                    if value is not None:
                        environment["QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS"] = value
                    with mock.patch.dict("os.environ", environment, clear=False):
                        if value is None:
                            import os
                            os.environ.pop("QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS", None)
                        with self.assertRaisesRegex(
                            ValueError, "requires an explicit, finite",
                        ):
                            build_paper_engine(
                                universe_manager=EmptyUniverse(),
                                lifecycle_store_dir=temp_dir,
                            )

    def test_paper_main_refuses_two_verified_transport_opt_ins(self):
        from core.runtime.paper_main import build_paper_engine

        class EmptyUniverse:
            def refresh_discovery(self, client=None, normalizer=None):
                return {"explicit": True, "instruments": 0}

            def build_universe(self, timeframe="1m"):
                from core.universe.market_universe import MarketUniverse
                from core.universe.universe_policy import UniversePolicy
                return MarketUniverse(
                    policy=UniversePolicy(), instruments=[],
                    timeframe=timeframe or "1m", captured_at=0,
                )

        with mock.patch.dict("os.environ", {
            "QE_PAPER_VERIFIED_REST_TRANSPORT": "1",
            "QE_PAPER_VERIFIED_TRANSPORT": "1",
        }, clear=False):
            with self.assertRaisesRegex(ValueError, "select only one"):
                build_paper_engine(universe_manager=EmptyUniverse())

    def test_history_returns_raw_public_rows_without_mapping(self):
        original = row(60)
        rest = FakeRest({"result": [original]})
        history = DeltaHistory(rest=rest)

        result = history.candle_rows("BTCUSDT", "1m", start=60, end=120)

        self.assertEqual(result, (original,))
        self.assertEqual(rest.calls[0][0], "/v2/history/candles")
        self.assertEqual(rest.calls[0][1]["symbol"], "BTCUSDT")
        self.assertNotIn("Authorization", rest.calls[0][1])

    def test_history_chunks_long_ranges_under_provider_limit(self):
        class WindowRest:
            def __init__(self):
                self.calls = []

            def get(self, endpoint, *, params, headers=None):
                self.calls.append((endpoint, dict(params)))
                start, end = params["start"], params["end"]
                first = ((start + 59) // 60) * 60
                return {"result": [row(stamp) for stamp in range(first, end + 1, 60)]}

        rest = WindowRest()
        result = DeltaHistory(rest=rest).candle_rows(
            "BTCUSDT", "1m", start=60, end=60 + 60 * 3599,
        )
        self.assertEqual(len(rest.calls), 2)
        self.assertEqual(len(result), 3600)
        self.assertEqual(result[0]["time"], 60)
        self.assertEqual(result[-1]["time"], 60 + 60 * 3599)
        self.assertLessEqual(max(call[1]["end"] - call[1]["start"] for call in rest.calls), 60 * 1800)

    def test_history_recovers_empty_recent_chunk_with_bounded_overlap(self):
        class EmptyRecentChunkRest:
            def __init__(self):
                self.calls = []

            def get(self, _endpoint, *, params, headers=None):
                self.calls.append(dict(params))
                start, end = params["start"], params["end"]
                # Simulate Delta's behavior: the later adjacent chunk is
                # empty, but a request overlapping the earlier range returns
                # real candles from both ranges.
                if start == 60 * 1800 + 60:
                    return {"result": []}
                first = ((start + 59) // 60) * 60
                return {"result": [row(stamp) for stamp in range(first, end + 1, 60)]}

        rest = EmptyRecentChunkRest()
        result = DeltaHistory(rest=rest).candle_rows(
            "SOLUSDT", "1m", start=60, end=60 + 60 * 3599,
        )
        self.assertEqual(len(rest.calls), 3)
        self.assertEqual(len(result), 3600)
        self.assertEqual(result[0]["time"], 60)
        self.assertEqual(result[-1]["time"], 60 + 60 * 3599)
        self.assertEqual(len({item["time"] for item in result}), 3600)

    def test_history_full_range_retry_recovers_rows_after_empty_middle_chunk(self):
        start = 60
        end = start + 60 * 5399
        second_start = start + 60 * 1800
        third_start = start + 60 * 3600

        class ProviderRangeQuirkRest:
            def __init__(self):
                self.calls = []

            def get(self, _endpoint, *, params, headers=None):
                self.calls.append(dict(params))
                request_start, request_end = params["start"], params["end"]
                if request_start == start and request_end < end:
                    return {"result": [row(start)]}
                if request_start == second_start and request_end < end:
                    return {"result": []}
                if request_start == start and request_end == end:
                    return {"result": [
                        row(start), row(second_start), row(third_start), row(end),
                    ]}
                return {"result": []}

        rest = ProviderRangeQuirkRest()
        result = DeltaHistory(rest=rest).candle_rows(
            "SOLUSDT", "1m", start=start, end=end,
        )
        self.assertEqual([item["time"] for item in result], [
            start, second_start, third_start, end,
        ])
        self.assertEqual(len(rest.calls), 3)
        self.assertEqual(rest.calls[-1]["start"], start)
        self.assertEqual(rest.calls[-1]["end"], end)

    def test_history_rejects_duplicate_timestamp_across_time_chunks(self):
        class DuplicateRest:
            def __init__(self):
                self.calls = 0

            def get(self, _endpoint, *, params, headers=None):
                self.calls += 1
                return {"result": [row(60)] if self.calls == 1 else [row(60)]}

        with self.assertRaisesRegex(ValueError, "duplicate timestamps"):
            DeltaHistory(rest=DuplicateRest()).candle_rows(
                "BTCUSDT", "1m", start=60, end=60 + 60 * 3599,
            )

    def test_history_rejects_fractional_ranges_and_malformed_response(self):
        history = DeltaHistory(rest=FakeRest({"result": []}))
        with self.assertRaises(ValueError):
            history.candle_rows("BTCUSDT", start=60.5, end=120)
        with self.assertRaises(ValueError):
            history.candle_rows("BTCUSDT", start=60, end=120.25)
        with self.assertRaises(ValueError):
            history.candle_rows("BTCUSDT", days=1.5)

        history.rest.response = {"result": [None]}
        with self.assertRaises(ValueError):
            history.candle_rows("BTCUSDT", start=60, end=120)

    def test_raw_journal_round_trip_and_partial_record_refusal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "raw.jsonl"
            journal = RawCandleJournal(path)
            journal.append(
                venue="DELTA", symbol="BTCUSDT", resolution="1m",
                retrieved_at=120, row=row(60),
            )
            restored = list(RawCandleJournal(path).records())
            self.assertEqual(len(restored), 1)
            self.assertEqual(restored[0].row, row(60))

            with path.open("a", encoding="utf-8") as handle:
                handle.write('{"partial":')
            with self.assertRaises(RawCandleJournalCorruption):
                list(RawCandleJournal(path).records())

    def test_only_later_bucket_start_delivers_previous_closed_candle(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            history = FakeHistory([row(60)])
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 120,
            )
            delivered = []

            # Initial subscription establishes a baseline only.
            transport._consume_new_rows("BTCUSDT", [row(60)], delivered.append)
            self.assertEqual(delivered, [])

            # Observing bucket 120 closes bucket 60; only the closed candle
            # crosses into the legacy runtime candle contract.
            count = transport._consume_new_rows(
                "BTCUSDT", [row(60), row(120, close=103.0)], delivered.append,
            )
            self.assertEqual(count, 1)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0].timestamp, 60)
            self.assertTrue(delivered[0].closed)
            self.assertEqual(delivered[0].volume, 12.0)
            self.assertEqual(
                transport.stats("BTCUSDT")["BTCUSDT"]["last_dispatch_reason"],
                "MARKET_DATA_ACCEPTED",
            )
            records = list(transport.delivery_journal.records())
            self.assertEqual(len(records), 1)
            self.assertTrue(records[0].dispatch_allowed)
            self.assertEqual(records[0].callback_result, "NO_RETURN")
            self.assertEqual(records[0].candle_start_timestamp, 60)
            transport.close()

    def test_runtime_callback_false_is_observed_without_changing_admission(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            transport._consume_new_rows("BTCUSDT", [row(60)], lambda _candle: False)
            delivered = transport._consume_new_rows(
                "BTCUSDT", [row(60), row(120)], lambda _candle: False,
            )
            stats = transport.stats("BTCUSDT")["BTCUSDT"]
            self.assertEqual(delivered, 1)
            self.assertEqual(stats["delivered"], 0)
            self.assertEqual(stats["callback_return_false"], 1)
            self.assertEqual(stats["last_callback_result"], "FALSE")
            self.assertEqual(stats["dispatch_rejections"], 0)
            records = list(transport.delivery_journal.records())
            self.assertEqual(len(records), 1)
            self.assertTrue(records[0].dispatch_allowed)
            self.assertEqual(records[0].callback_result, "FALSE")
            transport.close()

    def test_subscription_worker_returns_runtime_processing_result(self):
        from core.history.candle import Candle

        worker = SubscriptionWorker(
            "BTCUSDT", object(),
            on_closed_candle=lambda _candle: True,
        )
        accepted = worker._on_candle(Candle(
            timestamp=60, open=1.0, high=1.0, low=1.0, close=1.0,
            volume=0.0, closed=True, symbol="BTCUSDT",
        ))
        self.assertTrue(accepted)

        worker.on_closed_candle = lambda _candle: False
        refused = worker._on_candle(Candle(
            timestamp=120, open=1.0, high=1.0, low=1.0, close=1.0,
            volume=0.0, closed=True, symbol="BTCUSDT",
        ))
        self.assertFalse(refused)

    def test_delivery_journal_refuses_partial_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "closed-candle-deliveries.jsonl"
            journal = ClosedCandleDeliveryJournal(path)
            journal.append(
                observed_at=180, symbol="BTCUSDT", resolution="1m",
                candle_start_timestamp=60, dispatch_allowed=True,
                dispatch_reason="MARKET_DATA_ACCEPTED", callback_result="TRUE",
            )
            with path.open("a", encoding="utf-8") as handle:
                handle.write('{"partial":')
            with self.assertRaises(DeliveryJournalCorruption):
                list(ClosedCandleDeliveryJournal(path).records())

    def test_empty_recent_rest_window_retries_one_wider_window(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            history = EmptyThenAvailableHistory([row(60)])
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 120,
            )
            delivered = []
            transport.subscribe("SOLUSDT", delivered.append, lambda: None)
            self.assertEqual(history.calls, [
                ("SOLUSDT", "1m", 1), ("SOLUSDT", "1m", 2),
            ])
            self.assertEqual(delivered, [])
            self.assertEqual(transport._watermarks["SOLUSDT"], 60)
            stats = transport.stats()["SOLUSDT"]
            self.assertGreaterEqual(stats["empty_primary_windows"], 1)
            self.assertEqual(stats["fallback_windows_used"], stats["empty_primary_windows"])
            self.assertEqual(stats["last_fallback_days"], 2)
            transport.close()

    def test_empty_two_day_window_escalates_to_three_day_window(self):
        class EmptyUntilThreeDaysHistory(FakeHistory):
            def candle_rows(self, symbol, resolution, *, days):
                self.calls.append((symbol, resolution, days))
                return (row(120),) if days >= 3 else ()

        with tempfile.TemporaryDirectory() as temp_dir:
            history = EmptyUntilThreeDaysHistory()
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 200,
            )
            delivered = []
            transport.subscribe("SOLUSDT", delivered.append, lambda: None)
            self.assertEqual(history.calls, [
                ("SOLUSDT", "1m", 1),
                ("SOLUSDT", "1m", 2),
                ("SOLUSDT", "1m", 3),
            ])
            self.assertEqual(transport._watermarks["SOLUSDT"], 120)
            stats = transport.stats("SOLUSDT")["SOLUSDT"]
            self.assertEqual(stats["fallback_windows_used"], 2)
            self.assertEqual(stats["last_fallback_days"], 3)
            self.assertEqual(stats["last_error"], None)
            self.assertEqual(delivered, [])
            transport.close()

    def test_stale_nonempty_primary_window_retries_wider_window(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            history = StaleThenAvailableHistory([[row(3600)], [row(5940)]])
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 6000,
                max_candle_age_seconds=598,
            )
            selected = transport._fetch("SOLUSDT")
            self.assertEqual(selected, (row(5940),))
            self.assertEqual(history.calls, [
                ("SOLUSDT", "1m", 1), ("SOLUSDT", "1m", 2),
            ])
            stats = transport.stats("SOLUSDT")["SOLUSDT"]
            self.assertEqual(stats["stale_primary_windows"], 1)
            self.assertEqual(stats.get("empty_primary_windows", 0), 0)
            self.assertEqual(stats["fallback_windows_used"], 1)
            transport.close()

    def test_forming_revisions_are_used_at_rollover_and_restored(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            now = [100]
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: now[0],
            )
            delivered = []
            transport._consume_new_rows("BTCUSDT", [row(60, close=101)], delivered.append)
            now[0] = 110
            transport._consume_new_rows("BTCUSDT", [row(60, close=103)], delivered.append)
            self.assertEqual(delivered, [])
            transport.close()

            now[0] = 125
            restored = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: now[0],
            )
            count = restored._consume_new_rows(
                "BTCUSDT", [row(60, close=105), row(120)], delivered.append,
            )
            self.assertEqual(count, 1)
            self.assertEqual([(c.timestamp, c.close) for c in delivered], [(60, 105)])
            restored.close()

    def test_authoritative_dispatcher_refusal_blocks_rest_delivery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            delivered = []
            transport._consume_new_rows("BTCUSDT", [row(60)], delivered.append)

            # The second candle establishes continuity but has no volume, so
            # the authoritative strategy gate must refuse the closed first bar.
            no_volume = row(120)
            no_volume.pop("volume")
            with self.assertRaisesRegex(
                RestTransportIntegrityError, "MARKET_DATA_VOLUME_UNAVAILABLE",
            ):
                transport._consume_new_rows(
                    "BTCUSDT", [row(60), no_volume], delivered.append,
                )

            self.assertEqual(delivered, [])
            self.assertIn("BTCUSDT", transport._blocked_symbols)
            stats = transport.stats("BTCUSDT")["BTCUSDT"]
            self.assertEqual(stats["dispatch_rejections"], 1)
            self.assertEqual(
                stats["last_dispatch_reason"], "MARKET_DATA_VOLUME_UNAVAILABLE",
            )
            self.assertEqual(
                stats["dispatch_rejections_by_reason"],
                {"MARKET_DATA_VOLUME_UNAVAILABLE": 1},
            )
            records = list(transport.delivery_journal.records())
            self.assertEqual(len(records), 1)
            self.assertFalse(records[0].dispatch_allowed)
            self.assertEqual(records[0].dispatch_reason, "MARKET_DATA_VOLUME_UNAVAILABLE")
            self.assertEqual(records[0].callback_result, "NOT_CALLED")
            stats["dispatch_rejections_by_reason"]["MUTATED"] = 99
            self.assertNotIn(
                "MUTATED",
                transport.stats("BTCUSDT")["BTCUSDT"]["dispatch_rejections_by_reason"],
            )
            transport.close()

    def test_restart_restores_watermark_without_replaying_old_candle(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            first._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            first._consume_new_rows(
                "BTCUSDT", [row(60), row(120)], lambda _c: None,
            )

            second = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 240,
            )
            delivered = []
            count = second._consume_new_rows(
                "BTCUSDT", [row(120), row(180)], delivered.append,
            )
            self.assertEqual(count, 1)
            self.assertEqual([c.timestamp for c in delivered], [120])
            first.close()
            second.close()

    def test_missed_intervals_rebaseline_without_dispatching_backfill(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 300,
            )
            delivered = []
            transport._consume_new_rows("BTCUSDT", [row(60)], delivered.append)
            count = transport._consume_new_rows(
                "BTCUSDT", [row(60), row(120), row(180)], delivered.append,
            )
            self.assertEqual(count, 0)
            self.assertEqual(delivered, [])
            self.assertEqual(transport._watermarks["BTCUSDT"], 180)
            stats = transport.stats("BTCUSDT")["BTCUSDT"]
            self.assertEqual(stats["rebaselines"], 1)
            self.assertEqual(stats["rebaseline_rows_admitted"], 2)
            self.assertEqual(stats["skipped_closed_candidates"], 2)
            self.assertEqual(stats["last_rebaseline"]["missing_intervals_in_response"], 0)
            self.assertIn("missed intervals", stats["last_error_detail"])
            count = transport._consume_new_rows(
                "BTCUSDT", [row(60), row(120), row(180), row(240)],
                delivered.append,
            )
            self.assertEqual(count, 1)
            self.assertEqual([c.timestamp for c in delivered], [180])
            transport.close()

    def test_historical_gap_does_not_reject_a_proven_adjacent_live_edge(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 300,
            )
            delivered = []
            transport._ingest_row("BTCUSDT", row(60))
            transport._ingest_row("BTCUSDT", row(180))
            transport._watermarks["BTCUSDT"] = 180
            self.assertEqual(
                transport.stream.continuity.status("DELTA", "BTCUSDT", "1m")["status"],
                "DATA_GAP_UNREPAIRED",
            )

            count = transport._consume_new_rows(
                "BTCUSDT", [row(180), row(240)], delivered.append,
            )

            self.assertEqual(count, 1)
            self.assertEqual([candle.timestamp for candle in delivered], [180])
            self.assertEqual(
                transport.stream.continuity.status("DELTA", "BTCUSDT", "1m")["status"],
                "DATA_GAP_UNREPAIRED",
            )
            transport.close()

    def test_restart_gap_rebaselines_without_dispatching(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            first._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            first.close()

            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir,
                history=FakeHistory([row(60), row(120), row(180)]),
                clock=lambda: 300,
            )
            delivered = []
            transport.subscribe("BTCUSDT", delivered.append, lambda: None)

            self.assertEqual(delivered, [])
            self.assertEqual(transport._watermarks["BTCUSDT"], 180)
            stats = transport.stats("BTCUSDT")["BTCUSDT"]
            self.assertEqual(stats["rebaselines"], 1)
            self.assertIn("missed intervals", stats["last_error_detail"])
            transport.close()

    def test_restart_historical_gap_repaired_by_fetched_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            first._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            # Live candle after downtime: journal now contains a genuine
            # continuity gap (120..840 missing) and dispatch is refused.
            with self.assertRaises(RestTransportIntegrityError):
                first._consume_new_rows(
                    "BTCUSDT", [row(60), row(900)], lambda _c: None,
                )
            first.close()

            full_history = [row(stamp) for stamp in range(60, 1020, 60)]
            second = VerifiedRestCandleTransport(
                data_dir=temp_dir,
                history=FakeHistory(full_history),
                clock=lambda: 1020,
            )
            delivered = []
            second.subscribe("BTCUSDT", delivered.append, lambda: None)
            self.assertEqual([c.timestamp for c in delivered], [900])
            status = second.stream.continuity.status("DELTA", "BTCUSDT", "1m")
            self.assertEqual(status["status"], "CONTINUOUS")
            second.close()

    def test_historical_gap_beyond_window_repaired_by_wide_fetch(self):
        class WideHistory(FakeHistory):
            def candle_rows(self, symbol, resolution, *, days):
                self.calls.append((symbol, resolution, days))
                if days >= 7:
                    return tuple(row(s) for s in range(60, 1020, 60))
                return tuple(row(s) for s in (900, 960))

        with tempfile.TemporaryDirectory() as temp_dir:
            first = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            first._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            with self.assertRaises(RestTransportIntegrityError):
                first._consume_new_rows(
                    "BTCUSDT", [row(60), row(900)], lambda _c: None,
                )
            first.close()

            history = WideHistory()
            second = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 1020,
            )
            delivered = []
            second.subscribe("BTCUSDT", delivered.append, lambda: None)
            self.assertEqual([c.timestamp for c in delivered], [900])
            self.assertTrue(
                any(days == 7 for _s, _r, days in history.calls))
            status = second.stream.continuity.status("DELTA", "BTCUSDT", "1m")
            self.assertEqual(status["status"], "CONTINUOUS")
            second.close()

    def test_pre_window_historical_gap_superseded_for_live_dispatch(self):
        class WindowedHistory(FakeHistory):
            def candle_rows(self, symbol, resolution, *, days):
                self.calls.append((symbol, resolution, days))
                if days >= 7:
                    return tuple(row(s) for s in range(600, 1020, 60))
                return tuple(row(s) for s in range(240, 1020, 60))

        with tempfile.TemporaryDirectory() as temp_dir:
            first = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            first._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            with self.assertRaises(RestTransportIntegrityError):
                first._consume_new_rows(
                    "BTCUSDT", [row(60), row(180)], lambda _c: None,
                )
            first.close()

            second = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=WindowedHistory(), clock=lambda: 1020,
            )
            delivered = []
            second.subscribe("BTCUSDT", delivered.append, lambda: None)
            self.assertEqual(delivered, [])
            # Tracker still records the historical gap for audit...
            tracker_status = second.stream.continuity.status(
                "DELTA", "BTCUSDT", "1m")["status"]
            self.assertEqual(tracker_status, "DATA_GAP_UNREPAIRED")
            # ...but live dispatch continuity is superseded-clean.
            snapshot = second.stream.store.snapshot("DELTA", "BTCUSDT")
            self.assertEqual(snapshot.data_quality.gap_status, "CONTINUOUS")
            second.close()

    def test_straddling_historical_gap_superseded_when_window_covers_live_side(self):
        class StraddleHistory(FakeHistory):
            def candle_rows(self, symbol, resolution, *, days):
                self.calls.append((symbol, resolution, days))
                if days >= 7:
                    return tuple(row(s) for s in range(600, 1020, 60))
                return tuple(row(s) for s in (900, 960))

        with tempfile.TemporaryDirectory() as temp_dir:
            first = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            first._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            with self.assertRaises(RestTransportIntegrityError):
                first._consume_new_rows(
                    "BTCUSDT", [row(60), row(900)], lambda _c: None,
                )
            first.close()

            second = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=StraddleHistory(), clock=lambda: 1020,
            )
            delivered = []
            second.subscribe("BTCUSDT", delivered.append, lambda: None)
            self.assertEqual([c.timestamp for c in delivered], [900])
            second.close()

    def test_poll_thread_stop_clears_route_so_resubscribe_recovers(self):
        import time as _time

        class FlakyHistory(FakeHistory):
            def __init__(self):
                super().__init__([row(60)])
                self.fail_next = 0

            def candle_rows(self, symbol, resolution, *, days):
                self.calls.append((symbol, resolution, days))
                if self.fail_next > 0:
                    self.fail_next -= 1
                    raise ConnectionError("flaky connect")
                return tuple(self.rows)

        with tempfile.TemporaryDirectory() as temp_dir:
            history = FlakyHistory()
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 600,
                poll_interval_seconds=5.0, max_failures=2,
            )
            delivered = []
            transport.subscribe("BTCUSDT", delivered.append, lambda: None)
            thread = transport._threads["BTCUSDT"]
            history.fail_next = 10
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive())
            self.assertNotIn("BTCUSDT", transport._routes)

            history.rows = [row(60), row(120), row(180)]
            history.fail_next = 0
            transport.subscribe("BTCUSDT", delivered.append, lambda: None)
            self.assertIn("BTCUSDT", transport._routes)
            self.assertEqual(delivered, [])
            transport.close()

    def test_one_temporary_provider_error_recovers_without_duplicate_delivery(self):
        import threading
        import time as _time

        class OneFailureHistory(FakeHistory):
            def __init__(self):
                super().__init__([row(60)])
                self.calls = 0

            def candle_rows(self, symbol, resolution, *, days):
                self.calls += 1
                if self.calls == 2:
                    raise ConnectionError("temporary public REST failure")
                if self.calls >= 3:
                    return (row(60), row(120))
                return (row(60),)

        with tempfile.TemporaryDirectory() as temp_dir:
            history = OneFailureHistory()
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 180,
                poll_interval_seconds=5.0, max_failures=3,
            )
            transport.poll_interval = 0.01
            delivered = []
            delivered_event = threading.Event()

            def on_candle(candle):
                delivered.append(candle)
                delivered_event.set()

            down = []
            transport.subscribe("BTCUSDT", on_candle, lambda: down.append(True))
            self.assertTrue(delivered_event.wait(2), "poller did not recover and deliver the next closed candle")
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0].timestamp, 60)
            self.assertEqual(down, [])
            stats = transport.stats()["BTCUSDT"]
            self.assertEqual(stats["polls"], 3)
            self.assertEqual(stats["failures"], 0)
            self.assertIsNone(stats["last_error"])
            self.assertEqual(stats["delivered"], 1)
            transport.close()

    def test_poll_loop_never_overlaps_requests_for_one_symbol(self):
        import threading
        import time as _time

        class MeasuredHistory(FakeHistory):
            def __init__(self):
                super().__init__([row(60)])
                self.lock = threading.Lock()
                self.active = 0
                self.maximum_active = 0
                self.call_count = 0
                self.enough_calls = threading.Event()

            def candle_rows(self, symbol, resolution, *, days):
                with self.lock:
                    self.active += 1
                    self.maximum_active = max(self.maximum_active, self.active)
                    self.call_count += 1
                    if self.call_count >= 3:
                        self.enough_calls.set()
                _time.sleep(0.02)
                with self.lock:
                    self.active -= 1
                return tuple(self.rows)

        with tempfile.TemporaryDirectory() as temp_dir:
            history = MeasuredHistory()
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 180,
                poll_interval_seconds=5.0,
            )
            transport.poll_interval = 0.01
            transport.subscribe("BTCUSDT", lambda _c: None, lambda: None)
            self.assertTrue(history.enough_calls.wait(2), "poll loop did not continue")
            self.assertEqual(history.maximum_active, 1)
            self.assertGreaterEqual(transport.stats()["BTCUSDT"]["polls"], 3)
            transport.close()

    def test_downstream_exception_blocks_symbol_without_automatic_redelivery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            transport._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)

            def uncertain(_candle):
                raise RuntimeError("injected consumer failure")

            with self.assertRaises(CandleDeliveryUncertain):
                transport._consume_new_rows(
                    "BTCUSDT", [row(60), row(120)], uncertain,
                )
            self.assertIn("BTCUSDT", transport._blocked_symbols)
            with self.assertRaises(RestTransportIntegrityError):
                transport.subscribe("BTCUSDT", lambda _c: None, lambda: None)
            transport.close()

    def test_close_discards_result_from_inflight_poll(self):
        import threading

        entered_fetch = threading.Event()
        release_fetch = threading.Event()

        class BlockingHistory:
            def __init__(self):
                self.calls = 0

            def candle_rows(self, _symbol, _resolution, *, days):
                self.calls += 1
                if self.calls == 1:
                    return (row(60),)
                entered_fetch.set()
                if not release_fetch.wait(5):
                    raise TimeoutError("test did not release blocked fetch")
                return (row(60), row(120, close=103.0))

        with tempfile.TemporaryDirectory() as temp_dir:
            history = BlockingHistory()
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=history, clock=lambda: 180,
            )
            transport.poll_interval = 0.01
            delivered = []
            transport.subscribe("BTCUSDT", delivered.append, lambda: None)
            self.assertTrue(entered_fetch.wait(2), "poll did not enter blocked fetch")

            # close deliberately has a bounded join, so the transport is marked
            # closed while the provider call is still blocked.
            transport.close()
            release_fetch.set()
            thread = transport._threads["BTCUSDT"]
            thread.join(timeout=2)

            self.assertFalse(thread.is_alive(), "poll thread did not terminate")
            self.assertEqual(delivered, [])

    def test_close_during_initial_subscription_fetch_does_not_publish_route(self):
        import threading

        entered_fetch = threading.Event()
        release_fetch = threading.Event()
        subscription_errors = []

        class BlockingHistory:
            def candle_rows(self, _symbol, _resolution, *, days):
                entered_fetch.set()
                if not release_fetch.wait(5):
                    raise TimeoutError("test did not release blocked initial fetch")
                return (row(60),)

        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=BlockingHistory(), clock=lambda: 120,
            )

            def subscribe():
                try:
                    transport.subscribe("BTCUSDT", lambda _c: None, lambda: None)
                except Exception as error:
                    subscription_errors.append(error)

            thread = threading.Thread(target=subscribe)
            thread.start()
            self.assertTrue(entered_fetch.wait(2), "initial fetch did not start")
            transport.close()
            release_fetch.set()
            thread.join(timeout=2)

            self.assertFalse(thread.is_alive(), "subscribe call did not terminate")
            self.assertEqual(len(subscription_errors), 1)
            self.assertIsInstance(subscription_errors[0], RuntimeError)
            self.assertNotIn("BTCUSDT", transport._routes)
            self.assertNotIn("BTCUSDT", transport._threads)
            self.assertIsNone(transport._state_watermark("BTCUSDT"))

    def test_normalized_journal_failure_blocks_partially_mutated_stream_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )

            def fail_append(_event):
                raise OSError("injected normalized journal failure")

            transport.stream.event_store.append = fail_append
            with self.assertRaises(RestTransportIntegrityError):
                transport._consume_new_rows("BTCUSDT", [row(60)], lambda _c: None)
            self.assertIn("BTCUSDT", transport._blocked_symbols)
            self.assertIsNotNone(transport._state_watermark("BTCUSDT"))
            with self.assertRaises(RestTransportIntegrityError):
                transport.subscribe("BTCUSDT", lambda _c: None, lambda: None)
            transport.close()

    def test_duplicate_misaligned_or_malformed_rows_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            with self.assertRaises(ValueError):
                transport._ordered_rows([row(60), row(60)])
            with self.assertRaises(ValueError):
                transport._ordered_rows([row(61)])
            self.assertEqual(transport._ordered_rows([row("60.0")])[0][0], 60)
            for invalid_timestamp in (True, "60.5", "NaN", float("inf")):
                with self.subTest(timestamp=repr(invalid_timestamp)):
                    with self.assertRaises(ValueError):
                        transport._ordered_rows([row(invalid_timestamp)])
            with self.assertRaises(RestTransportIntegrityError):
                transport._consume_new_rows(
                    "BTCUSDT", [{"time": 60}], lambda _c: None,
                )
            stats = transport.stats()["BTCUSDT"]
            self.assertEqual(stats["provider_rows_received"], 1)
            self.assertEqual(stats["provider_rows_rejected"], 1)
            transport.close()

    def test_provider_timestamp_order_is_normalized_before_processing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir, history=FakeHistory(), clock=lambda: 180,
            )
            ordered = transport._ordered_rows([row(120), row(60)])
            self.assertEqual([timestamp for timestamp, _ in ordered], [60, 120])
            transport.close()

    def test_rest_closed_candle_routes_through_realtime_engine_into_paper_gate(self):
        """Exercise the offline transport -> router -> PAPER intake boundary."""
        from collections import deque
        from datetime import datetime, timezone
        import threading
        import time
        from types import SimpleNamespace

        from core.runtime.paper_runtime import PaperRuntime
        from core.runtime.realtime_engine import RealTimeEngine
        from core.runtime.pipeline_registry import instrument_identity_key

        now_epoch = int(time.time() // 60) * 60
        baseline = now_epoch - 120
        next_start = now_epoch - 60

        class PaperEngineSpy:
            def __init__(self):
                self.candles = []

            def run_candle(self, candle):
                self.candles.append(candle)

        instrument = SimpleNamespace(
            symbol="BTCUSDT", exchange="DELTA", instrument_id="BTC-TEST-1",
        )
        paper_runtime = PaperRuntime.__new__(PaperRuntime)
        paper_runtime.instrument = instrument
        paper_runtime.retired = False
        paper_runtime.market_data_max_age_seconds = 180.0
        paper_runtime.market_data_now_provider = lambda: datetime.fromtimestamp(
            now_epoch, timezone.utc,
        )
        paper_runtime.market_data_gate_decisions = []
        paper_runtime.rejected_market_data_candles = 0
        # This integration case exercises admitted candle delivery for an
        # already seeded local PAPER account. The runtime now blocks strategy
        # processing until the local starting-capital profile is explicit.
        paper_runtime.local_starting_capital_required = True
        paper_runtime.starting_balance_explicit = True
        paper_runtime._engine = PaperEngineSpy()
        paper_runtime._pipeline = SimpleNamespace(context=SimpleNamespace(
            market=SimpleNamespace(exchange="DELTA", instrument_id="BTC-TEST-1",
                                   timeframe="1m"),
        ))
        paper_runtime.chart_history = None
        paper_runtime._processed_closed_candles = deque(maxlen=120)
        paper_runtime._processed_closed_candles_lock = threading.Lock()
        paper_runtime._account_checkpoint_lock = threading.RLock()
        paper_runtime.journal = None

        realtime = RealTimeEngine.__new__(RealTimeEngine)
        realtime._instruments = {instrument.symbol: instrument}
        realtime._runtimes = {
            instrument_identity_key(instrument.exchange, instrument.instrument_id):
                paper_runtime,
        }
        realtime.routed = 0
        realtime.unrouted = 0
        realtime.route_errors = 0
        realtime.last_route_error = ""

        with tempfile.TemporaryDirectory() as temp_dir:
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir,
                history=FakeHistory(),
                clock=lambda: now_epoch,
            )
            try:
                # The first observation establishes a baseline and must not
                # replay historical candles into the running strategy.
                self.assertEqual(
                    transport._consume_new_rows(
                        "BTCUSDT", [row(baseline)], realtime._on_closed_candle,
                    ),
                    0,
                )
                self.assertEqual(realtime.routed, 0)

                # A later bucket closes exactly one prior candle. It passes
                # the verified dispatcher, canonical instrument router, and
                # the configured PaperRuntime freshness gate.
                self.assertEqual(
                    transport._consume_new_rows(
                        "BTCUSDT", [row(baseline), row(next_start, close=103.0)],
                        realtime._on_closed_candle,
                    ),
                    1,
                )

                self.assertEqual(realtime.routed, 1)
                self.assertEqual(realtime.unrouted, 0)
                self.assertEqual(realtime.route_errors, 0, realtime.last_route_error)
                self.assertEqual(len(paper_runtime._engine.candles), 1)
                self.assertEqual(paper_runtime._engine.candles[0].timestamp, baseline)
                self.assertTrue(paper_runtime._engine.candles[0].closed)
                self.assertEqual(
                    paper_runtime.market_data_gate_decisions[-1].reason_codes,
                    ("PAPER_DATA_ACCEPTED",),
                )
                self.assertEqual(
                    paper_runtime.processed_closed_candles[0]["timestamp"], baseline,
                )
                self.assertEqual(
                    transport.stats("BTCUSDT")["BTCUSDT"]["last_dispatch_reason"],
                    "MARKET_DATA_ACCEPTED",
                )

                # A downstream PAPER freshness gate remains authoritative:
                # a candle can pass feed-level continuity and still be
                # refused before the strategy engine if it is too old.
                paper_runtime.market_data_max_age_seconds = 30.0
                self.assertEqual(
                    transport._consume_new_rows(
                        "BTCUSDT",
                        [row(baseline), row(next_start, close=103.0),
                         row(now_epoch, close=104.0)],
                        realtime._on_closed_candle,
                    ),
                    1,
                )
                self.assertEqual(len(paper_runtime._engine.candles), 1)
                self.assertEqual(paper_runtime.rejected_market_data_candles, 1)
                self.assertEqual(
                    paper_runtime.market_data_gate_decisions[-1].reason_codes,
                    ("MARKET_DATA_STALE",),
                )
            finally:
                transport.close()


    def test_blocked_symbol_recovers_via_rebaseline_on_resubscribe(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            now = 100_020
            transport = VerifiedRestCandleTransport(
                data_dir=temp_dir,
                history=FakeHistory([row(now - 120), row(now - 60, close=102.0)]),
                clock=lambda: now,
                poll_interval_seconds=60,
                max_candle_age_seconds=598,
            )
            delivered = []
            down = []
            # Simulate a prior integrity block (e.g. a transient
            # dispatcher refusal): resubscribe must recover via
            # re-baseline instead of wedging the symbol until restart.
            with transport._lock:
                transport._blocked_symbols.add("SOLUSDT")
                transport._blocked_reasons["SOLUSDT"] = "dispatcher_refused"
                transport._stats["SOLUSDT"] = {
                    "last_error_detail": "previous integrity failure",
                }
            transport.subscribe("SOLUSDT", delivered.append, lambda: down.append(1))
            try:
                self.assertNotIn("SOLUSDT", transport._blocked_symbols)
                self.assertIn("SOLUSDT", transport._routes)
            finally:
                transport.close()


if __name__ == "__main__":
    unittest.main()

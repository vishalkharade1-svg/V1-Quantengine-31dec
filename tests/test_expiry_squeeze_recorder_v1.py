"""V1 recorder + untouched-governance tests.

All market events here are mocked unit fixtures. They verify recorder
mechanics only and are NOT genuine-data verification.
"""
import unittest

from core.research.expiry_squeeze.session_manager import (
    ExpirySessionManager,
    select_option_universe,
)
from core.research.expiry_squeeze.synchronizer import synchronize_observations
from core.research.expiry_squeeze.provider_capabilities import capability_report
from core.research.expiry_squeeze.replay import iter_verified_journal_events
from core.research.untouched import (
    classify_window,
    evaluate_admission,
    measure_rows,
)


def _contracts():
    rows = []
    for strike in (71200, 71300, 71400, 71500, 71600):
        for right in ("CE", "PE"):
            rows.append({"instrument_id": f"SENSEX-{strike}-{right}",
                         "strike": strike, "right": right, "expiry": "2026-12-31"})
    return rows


class UniverseSelectionTests(unittest.TestCase):
    def test_atm_window_and_premium_bands(self):
        premiums = {"SENSEX-71400-PE": 8.9, "SENSEX-71300-CE": 25.0}
        out = select_option_universe(
            _contracts(), 71420, strikes_each_side=1, premiums=premiums)
        self.assertEqual(out["atm_strike"], 71400.0)
        ids = [c["instrument_id"] for c in out["selected"]]
        self.assertEqual(ids, ["SENSEX-71300-CE", "SENSEX-71300-PE",
                               "SENSEX-71400-CE", "SENSEX-71400-PE",
                               "SENSEX-71500-CE", "SENSEX-71500-PE"])
        by_id = {c["instrument_id"]: c for c in out["selected"]}
        self.assertEqual(by_id["SENSEX-71400-PE"]["premium_eligibility"],
                         "PREMIUM_ELIGIBLE")  # the 8.90 anchor band
        self.assertEqual(by_id["SENSEX-71300-CE"]["premium_eligibility"],
                         "PREMIUM_OUT_OF_BAND")
        self.assertEqual(by_id["SENSEX-71400-CE"]["premium_eligibility"],
                         "PREMIUM_UNKNOWN")
        # Deterministic.
        again = select_option_universe(
            _contracts(), 71420, strikes_each_side=1, premiums=premiums)
        self.assertEqual(again, out)


class SessionManagerTests(unittest.TestCase):
    def test_lifecycle_stale_resume_finalize_and_recovery(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "SENSEX-TEST-1.jsonl"
            mgr = ExpirySessionManager(path, "SENSEX-TEST-1", "2026-12-31")
            self.assertEqual(mgr.state, "CREATED")
            mgr.start("2026-12-31T09:15:00+05:30")
            self.assertEqual(mgr.state, "RECORDING")
            inst = {"underlying": "SENSEX", "instrument_id": "SENSEX-71400-PE"}
            mgr.record("OPTION_CANDLE_1M", "2026-12-31T09:16:00+05:30", inst,
                       {"close": 8.9})
            degraded = mgr.mark_stale("2026-12-31T09:30:00+05:30",
                                      stale_after_seconds=180)
            self.assertIsNotNone(degraded)
            self.assertEqual(mgr.state, "DEGRADED")
            mgr.resume("2026-12-31T09:31:00+05:30")
            self.assertEqual(mgr.state, "RECORDING")

            # Restart recovery: new manager over the same journal sees
            # an interrupted (non-terminal) session.
            mgr2 = ExpirySessionManager(path, "SENSEX-TEST-1", "2026-12-31")
            self.assertEqual(mgr2.state, "RECOVERING")
            mgr2.start("2026-12-31T09:35:00+05:30")
            summary = mgr2.finalize("2026-12-31T15:30:00+05:30")
            self.assertEqual(mgr2.state, "COMPLETED")
            self.assertGreaterEqual(summary["event_count"], 5)
            self.assertTrue(summary["journal_verified"])
            events = list(iter_verified_journal_events(path, "SENSEX-TEST-1"))
            markers = [e["payload"].get("session_state") for e in events
                       if e["event_type"] == "SESSION_MARKER"]
            self.assertIn("COMPLETED", markers)
            recovered = [e for e in events if (e.get("payload") or {}).get("recovered_from_interruption")]
            self.assertTrue(recovered)

    def test_record_before_start_fails_closed(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            mgr = ExpirySessionManager(Path(tmp) / "S2.jsonl", "S2", "2026-12-31")
            with self.assertRaises(Exception):
                mgr.record("OPTION_CANDLE_1M", "2026-12-31T09:16:00+05:30",
                           {"underlying": "SENSEX"}, {"close": 1.0})


class SynchronizerTests(unittest.TestCase):
    def test_as_of_join_never_uses_future_index(self):
        index = [
            {"exchange_timestamp_utc": "2026-12-31T09:15:00+05:30", "close": 71400},
            {"exchange_timestamp_utc": "2026-12-31T09:16:00+05:30", "close": 71500},
            {"exchange_timestamp_utc": "2026-12-31T09:20:00+05:30", "close": 72000},
        ]
        options = [
            {"exchange_timestamp_utc": "2026-12-31T09:16:30+05:30", "close": 8.9},
            {"exchange_timestamp_utc": "2026-12-31T09:14:00+05:30", "close": 7.0},
        ]
        out = synchronize_observations(options, index, max_skew_seconds=120)
        self.assertEqual(out["counts"], {"SYNCED": 1, "STALE_INDEX": 0, "MISSING_INDEX": 1})
        pair = out["pairs"][0]
        self.assertEqual(pair["index_event"]["close"], 71500)  # not future 72000
        self.assertEqual(pair["skew_seconds"], 30.0)
        self.assertEqual(pair["status"], "SYNCED")

    def test_stale_and_duplicate_index_rejected(self):
        index = [{"exchange_timestamp_utc": "2026-12-31T09:15:00+05:30", "close": 71400}]
        options = [{"exchange_timestamp_utc": "2026-12-31T09:25:00+05:30", "close": 8.9}]
        out = synchronize_observations(options, index, max_skew_seconds=60)
        self.assertEqual(out["pairs"][0]["status"], "STALE_INDEX")
        dup = index + index
        with self.assertRaises(ValueError):
            synchronize_observations(options, dup)


class CapabilityTests(unittest.TestCase):
    def test_no_live_recording_claimed(self):
        report = capability_report()
        self.assertFalse(report["live_recording_possible"])
        fields = {c["field"]: c["classification"] for c in report["capabilities"]}
        self.assertEqual(fields["sensex_option_chain_live"], "UNAVAILABLE")
        self.assertEqual(fields["verified_journal_replay"], "AVAILABLE_HISTORICAL")


class UntouchedGovernanceTests(unittest.TestCase):
    def test_overlap_and_contamination_classes(self):
        contaminated = classify_window(
            "BTCUSDT", "1m", 1799000000, 1799100000,
            bars=5000,
            dataset_sha256="42d62f3f4401f0dabb1a4b7fdf5a1b2c6718931a129722b0a8cd14acd5d216ee")
        self.assertEqual(contaminated["classification"], "CONTAMINATED_FOR_OOS")
        consumed = classify_window(
            "BTCUSDT", "1m", 1789289160, 1789856880, bars=9393,
            dataset_sha256="42d62f3f4401f0dabb1a4b7fdf5a1b2c6718931a129722b0a8cd14acd5d216ee")
        self.assertEqual(consumed["classification"], "CONTAMINATED_FOR_OOS")
        fresh = classify_window("SOLUSDT", "1m", 1799000000, 1799107200,
                                bars=5000, dataset_sha256="f" * 64)
        self.assertEqual(fresh["classification"], "NEW_UNTOUCHED")
        partial = classify_window("BTCUSDT", "1m", 1790400000, 1790500000,
                                  bars=5000, dataset_sha256="a" * 64)
        self.assertIn(partial["classification"],
                      ("OVERLAPPING_EXISTING", "PREVIOUSLY_CONSUMED"))
        short = classify_window("SOLUSDT", "1m", 1799000000, 1799003600,
                                bars=50, dataset_sha256="f" * 64)
        self.assertEqual(short["classification"], "INSUFFICIENT_HISTORY")

    def test_measure_and_admission(self):
        rows = []
        ts = 1799000000
        for i in range(6000):
            rows.append({"time": ts + i * 60, "open": 100.0, "high": 101.0,
                         "low": 99.0, "close": 100.5, "volume": 10.0})
        m = measure_rows(rows, 60)
        self.assertEqual(m["duplicate_timestamps"], 0)
        self.assertEqual(m["invalid_ohlc"], 0)
        self.assertEqual(evaluate_admission(m)["decision"], "ADMITTED")
        degenerate = [dict(r, volume=0.0) for r in rows]
        dm = measure_rows(degenerate, 60)
        decision = evaluate_admission(dm)
        self.assertEqual(decision["decision"], "REJECTED")
        self.assertTrue(any("ZERO_VOLUME" in r for r in decision["reasons"]))


if __name__ == "__main__":
    unittest.main()

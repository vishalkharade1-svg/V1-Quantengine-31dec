import unittest

from core.exchanges.delta.delta_history import DeltaHistory
from data.candle_history_coverage import closed_history_coverage


class RecordingRest:
    def __init__(self, rows=()):
        self.rows = rows
        self.requests = []

    def get(self, path, *, params):
        self.requests.append((path, dict(params)))
        return {"result": list(self.rows)}


class DeltaHistoryBoundaryTests(unittest.TestCase):
    def test_days_are_relative_to_explicit_end(self):
        rest = RecordingRest()
        DeltaHistory(rest=rest).candle_rows("BTCUSDT", end=172800, days=1)
        self.assertEqual(rest.requests[0][1]["start"], 86400)
        self.assertEqual(rest.requests[0][1]["end"], 172800)

    def test_rejects_rows_outside_requested_window(self):
        for stamp in (60, 180):
            with self.subTest(stamp=stamp):
                rest = RecordingRest([{"time": stamp}])
                with self.assertRaisesRegex(ValueError, "outside the requested window"):
                    DeltaHistory(rest=rest).candle_rows("BTCUSDT", start=120, end=150)

    def test_inclusive_bounds_are_accepted(self):
        rest = RecordingRest([{"time": 180}, {"time": 120}])
        result = DeltaHistory(rest=rest).candle_rows("BTCUSDT", start=120, end=180)
        self.assertEqual([row["time"] for row in result], [120, 180])

    def test_coverage_counts_missing_edges_and_excludes_open_bucket(self):
        coverage = closed_history_coverage([120, 180, 180, 300], 60, 330, 60)
        self.assertEqual(coverage, {"expected_closed_buckets": 4,
                                    "present_closed_buckets": 2,
                                    "missing_closed_buckets": 2})

    def test_coverage_handles_window_without_closed_buckets(self):
        self.assertEqual(closed_history_coverage([], 121, 150, 60)["expected_closed_buckets"], 0)

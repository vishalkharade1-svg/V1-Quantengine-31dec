"""Synthetic characterization of current walk-forward fold overlap."""

import unittest
from types import SimpleNamespace

from core.validation.walk_forward import WalkForwardTester


def run_synthetic(n_bars, *, train=4, test=3, step=3):
    tester = WalkForwardTester(
        runner=lambda bars, config=None: (None, list(bars)),
        history=list(range(n_bars)), train_size=train,
        test_size=test, step=step,
    )
    tester._train = lambda _bars: (None, 0.0, None)
    tester._test = lambda bars, _config: (
        SimpleNamespace(
            net_profit=float(sum(bars)),
            total_trades=len(bars),
            sharpe=0.0,
        ), 0, True
    )
    return tester.run()


def _entries_and_horizons(result, horizon):
    exposures = []
    cross_end = 0
    for fold in result.folds:
        start, end = fold.test_range
        for entry in range(start, end):
            exposures.append((fold.index, entry, entry + horizon))
            if entry + horizon >= end:
                cross_end += 1
    repeated_entries = len(exposures) - len({entry for _, entry, _ in exposures})
    return len(exposures), repeated_entries, cross_end


class TestWalkForwardOverlapM4(unittest.TestCase):
    def test_equal_step_is_non_overlapping_and_exact_boundary(self):
        result = run_synthetic(13, step=3)
        self.assertEqual([f.test_range for f in result.folds],
                         [(4, 7), (7, 10), (10, 13)])
        self.assertIsNone(result.total_trades)
        self.assertIsNone(result.net_profit)
        self.assertEqual(result.exposure_sum_trades, 9)
        self.assertEqual(result.exposure_sum_net_profit, sum(range(4, 13)))
        self.assertEqual(result.aggregate_semantics,
                         "DISJOINT_RANGES_STATE_INDEPENDENCE_UNVERIFIED")

    def test_smaller_step_repeats_timestamps_and_summed_metrics(self):
        result = run_synthetic(14, step=2)
        self.assertEqual([f.test_range for f in result.folds],
                         [(4, 7), (6, 9), (8, 11), (10, 13)])
        self.assertIsNone(result.total_trades)
        self.assertIsNone(result.net_profit)
        self.assertEqual(result.exposure_sum_trades, 12)
        self.assertEqual(result.exposure_sum_net_profit, 96.0)
        self.assertEqual(result.aggregate_semantics,
                         "OVERLAPPING_FOLD_EXPOSURE_SUM")
        self.assertEqual(_entries_and_horizons(result, 1), (12, 3, 4))
        self.assertEqual(_entries_and_horizons(result, 3), (12, 3, 12))
        self.assertEqual(_entries_and_horizons(result, 5), (12, 3, 12))

    def test_larger_step_leaves_gaps_and_does_not_repeat(self):
        result = run_synthetic(14, step=4)
        self.assertEqual([f.test_range for f in result.folds],
                         [(4, 7), (8, 11)])
        self.assertIsNone(result.total_trades)
        self.assertIsNone(result.net_profit)
        self.assertEqual(result.exposure_sum_trades, 6)
        self.assertEqual(result.exposure_sum_net_profit, 42.0)
        self.assertEqual(_entries_and_horizons(result, 1), (6, 0, 2))
        self.assertEqual(_entries_and_horizons(result, 3), (6, 0, 6))
        self.assertEqual(_entries_and_horizons(result, 5), (6, 0, 6))

    def test_non_divisible_tail_is_not_tested(self):
        result = run_synthetic(14, step=3)
        self.assertEqual([f.test_range for f in result.folds],
                         [(4, 7), (7, 10), (10, 13)])
        evaluated = {bar for fold in result.folds
                     for bar in range(*fold.test_range)}
        self.assertNotIn(13, evaluated)
        self.assertEqual(result.exposure_sum_trades, 9)

    def test_duplicate_source_timestamps_are_reported_without_deduping(self):
        bars = [SimpleNamespace(timestamp=i) for i in range(14)]
        bars[8].timestamp = bars[4].timestamp
        tester = WalkForwardTester(
            runner=lambda *_: (None, []), history=bars,
            train_size=4, test_size=3, step=4,
        )
        tester._train = lambda _bars: (None, 0.0, None)
        tester._test = lambda _bars, _config: (
            SimpleNamespace(net_profit=0.0, total_trades=0, sharpe=0.0),
            0, True,
        )
        result = tester.run()
        self.assertEqual(result.repeated_test_indices, ())
        self.assertEqual(result.repeated_test_timestamps, (4,))


if __name__ == "__main__":
    unittest.main()

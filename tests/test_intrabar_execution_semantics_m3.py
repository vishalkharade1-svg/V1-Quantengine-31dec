"""Focused characterization tests for existing OHLC execution semantics.

These tests document current simulation behavior. They do not select or
authorize a different fill or intrabar policy.
"""

import unittest
from types import SimpleNamespace

from core.backtesting.trade_simulator import TradeSimulator
from core.history.candle import Candle
from core.setup.setup_candidate import SetupCandidate


def candle(ts, open_, high, low, close):
    return Candle(timestamp=ts, open=open_, high=high, low=low,
                  close=close, volume=1.0)


def setup(*, exit_mode="FIXED_TARGET", target=140.0):
    return SetupCandidate(
        direction="BULLISH", entry=110.0, stop_loss=100.0,
        take_profit=target, score=90.0, confidence=90.0,
        exit_mode=exit_mode,
        trailing_activation_r=2.0 if exit_mode == "TRAILING_STOP" else 0.0,
        trailing_distance_r=1.0 if exit_mode == "TRAILING_STOP" else 0.0,
        trailing_enabled=exit_mode == "TRAILING_STOP",
    )


class TestIntrabarExecutionSemanticsM3(unittest.TestCase):
    def test_neither_level_touched_keeps_trade_open(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(), timestamp=100)
        simulator.update(candle(101, 110, 120, 105, 115))
        self.assertIsNotNone(simulator.current_trade)
        self.assertEqual(simulator.current_trade.bars_held, 1)

    def test_gap_through_stop_fills_at_adverse_open(self):
        simulator = TradeSimulator(gap_fill_mode="CONSERVATIVE")
        simulator.open_trade(setup(), timestamp=100)
        simulator.update(candle(101, 95, 99, 90, 96))
        trade = simulator.registry.all()[0]
        self.assertEqual(trade.exit_price, 95.0)
        self.assertEqual(trade.exit_reason, "INITIAL_STOP")

    def test_gap_above_target_still_fills_at_target_price(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(target=130.0), timestamp=100)
        simulator.update(candle(101, 140, 145, 135, 142))
        trade = simulator.registry.all()[0]
        self.assertEqual(trade.exit_price, 130.0)
        self.assertEqual(trade.exit_reason, "TAKE_PROFIT")

    def test_fill_candle_stop_touch_can_close_new_trade(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(), timestamp=101)
        simulator.update(candle(101, 110, 120, 99, 105))
        trade = simulator.registry.all()[0]
        self.assertEqual(trade.exit_time, 101)
        self.assertEqual(trade.exit_price, 100.0)
        self.assertFalse(trade.ambiguous)

    def test_fill_candle_target_touch_can_close_new_trade(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(), timestamp=101)
        simulator.update(candle(101, 110, 142, 105, 135))
        trade = simulator.registry.all()[0]
        self.assertEqual(trade.exit_time, 101)
        self.assertEqual(trade.exit_price, 140.0)
        self.assertFalse(trade.ambiguous)

    def test_fill_candle_both_level_touches_close_new_trade_ambiguous(self):
        # Canonical Backtester fills before calling simulator.update on the
        # same candle. Trade's initial last_update_timestamp is zero, so the
        # equal fill/update timestamp is accepted by the simulator.
        simulator = TradeSimulator()
        simulator.open_trade(setup(), timestamp=101)
        simulator.update(candle(101, 110, 142, 99, 120))
        trade = simulator.registry.all()[0]
        self.assertEqual(trade.exit_time, 101)
        self.assertEqual(trade.exit_price, 100.0)
        self.assertTrue(trade.ambiguous)

    def test_trailing_stop_moved_on_bar_is_first_checked_next_bar(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(exit_mode="TRAILING_STOP", target=0.0),
                             timestamp=100)
        simulator.update(candle(101, 110, 145, 105, 140))
        self.assertIsNotNone(simulator.current_trade)
        self.assertEqual(simulator.current_trade.stop_loss, 130.0)
        simulator.update(candle(102, 132, 135, 125, 128))
        trade = simulator.registry.all()[0]
        self.assertEqual(trade.exit_price, 130.0)
        self.assertEqual(trade.exit_reason, "TRAILING_STOP")

    def test_invalid_range_does_not_close_or_advance_trade(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(), timestamp=100)
        simulator.update(candle(101, 110, 105, 106, 110))
        self.assertIsNotNone(simulator.current_trade)
        self.assertEqual(simulator.current_trade.bars_held, 0)
        self.assertEqual(simulator.current_trade.stale_update_count, 1)

    def test_missing_range_does_not_close_or_advance_trade(self):
        simulator = TradeSimulator()
        simulator.open_trade(setup(), timestamp=100)
        simulator.update(SimpleNamespace(timestamp=101, low=99.0, close=100.0))
        self.assertIsNotNone(simulator.current_trade)
        self.assertEqual(simulator.current_trade.bars_held, 0)
        self.assertEqual(simulator.current_trade.stale_update_count, 1)


if __name__ == "__main__":
    unittest.main()

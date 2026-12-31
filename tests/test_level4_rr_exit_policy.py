import unittest


class TestLevel4RRPolicy(unittest.TestCase):
    def test_active_policy_accepts_selected_two_to_one_without_six_floor(self):
        from core.backtesting.accounting import risk_reward_allowed
        from core.risk.trading_policy import TradingPolicy
        self.assertTrue(risk_reward_allowed(2.0, policy=TradingPolicy(rr_denominator=1)))

    def test_active_policy_accepts_selected_six_to_one(self):
        from core.backtesting.accounting import risk_reward_allowed
        from core.risk.trading_policy import TradingPolicy
        self.assertTrue(risk_reward_allowed(6.0, policy=TradingPolicy(rr_denominator=3)))

    def test_active_policy_default_is_forty_to_one(self):
        from core.backtesting.accounting import risk_reward_allowed
        from core.risk.trading_policy import TradingPolicy
        self.assertTrue(risk_reward_allowed(40.0, policy=TradingPolicy()))

    def test_wrong_selected_target_is_rejected(self):
        from core.backtesting.accounting import risk_reward_allowed
        from core.risk.trading_policy import TradingPolicy
        self.assertFalse(risk_reward_allowed(5.999999, policy=TradingPolicy(rr_denominator=3)))

    def test_trailing_mode_is_not_admitted_by_fixed_rr_gate(self):
        from core.backtesting.accounting import risk_reward_allowed
        self.assertFalse(risk_reward_allowed(10.0, "TRAILING_STOP"))

    def test_post_cost_max_boundary(self):
        from core.risk.costs import post_cost_rr
        from core.risk.trading_policy import TradingPolicy
        selected = TradingPolicy(rr_denominator=10)
        self.assertTrue(post_cost_rr(
            direction="BULLISH", entry=100.0, stop=90.0, target=300.0,
            quantity=1.0, commission=0.0, slippage=0.0, policy=selected,
        ).allowed)
        self.assertFalse(post_cost_rr(
            direction="BULLISH", entry=100.0, stop=90.0, target=301.0,
            quantity=1.0, commission=0.0, slippage=0.0, policy=selected,
        ).allowed)

    def test_post_cost_trailing_requires_initial_stop_survival(self):
        from core.risk.costs import post_cost_trailing
        from core.risk.trading_policy import TradingPolicy
        selected = TradingPolicy(rr_denominator=3)
        ok = post_cost_trailing(direction="BULLISH", entry=100.0, stop=95.0,
                                target=130.0, quantity=1.0, commission=0.0,
                                slippage=0.0, symbol="TEST", policy=selected)
        self.assertTrue(ok.allowed)
        still_valid = post_cost_trailing(direction="BULLISH", entry=100.0, stop=90.0,
                                         target=160.0, quantity=100.0, commission=0.0,
                                         slippage=0.0, symbol="TEST", policy=selected)
        self.assertTrue(still_valid.allowed)
        self.assertGreater(still_valid.risk, ok.risk)

    def test_costed_targetless_trailing_fails_closed(self):
        from core.risk.costs import post_cost_trailing
        verdict = post_cost_trailing(direction="BULLISH", entry=100.0, stop=95.0,
                                     quantity=1.0, commission=2.0, slippage=0.0)
        self.assertFalse(verdict.allowed)
        self.assertIn("cannot be certified", verdict.reason)

    def test_costed_trailing_plan_must_keep_post_cost_target_rr(self):
        from core.risk.costs import post_cost_trailing
        from core.risk.trading_policy import TradingPolicy
        selected = TradingPolicy(rr_denominator=3)
        # A trailing exit cannot bypass the selected target qualification.
        # A trailing exit must not bypass planned-target qualification.
        verdict = post_cost_trailing(
            direction="BULLISH", entry=100.0, stop=90.0, target=110.0,
            quantity=1.0, commission=2.0, slippage=0.0, symbol="TEST",
            policy=selected,
        )
        self.assertFalse(verdict.allowed)
        self.assertIn("trailing plan qualification failed", verdict.reason)
        # A viable costed plan reports planned-target R:R, not a fabricated 0R.
        accepted = post_cost_trailing(
            direction="BULLISH", entry=100.0, stop=90.0, target=240.0,
            quantity=2.0, commission=0.0, slippage=0.0, symbol="TEST",
            policy=TradingPolicy(rr_denominator=7),
        )
        self.assertTrue(accepted.allowed)
        self.assertEqual(accepted.rr, 14.0)
        self.assertIn("realized trailing R is not guaranteed", accepted.reason)

    def test_trailing_geometry_allows_no_target_but_requires_stop(self):
        from core.backtesting.accounting import directional_geometry_ok
        self.assertTrue(directional_geometry_ok("BULLISH", 100, 95, 0, "TRAILING_STOP"))
        self.assertTrue(directional_geometry_ok("BEARISH", 100, 105, 0, "TRAILING_STOP"))
        self.assertFalse(directional_geometry_ok("BULLISH", 100, 105, 0, "TRAILING_STOP"))


if __name__ == "__main__":
    unittest.main()

class TestLevel4TrailingSimulation(unittest.TestCase):
    def test_trailing_stop_moves_only_in_favorable_direction_and_closes(self):
        from types import SimpleNamespace
        from config import risk_settings
        from core.backtesting.trade_simulator import TradeSimulator
        old = risk_settings.TRAILING_STOP_ENABLED
        risk_settings.TRAILING_STOP_ENABLED = True
        try:
            setup = SimpleNamespace(
                direction="BULLISH", entry=100.0, stop_loss=95.0,
                take_profit=0.0, quantity=1.0, risk_amount=5.0,
                exit_mode="TRAILING_STOP", trailing_activation_r=1.0,
                trailing_distance_r=0.5, score=80.0, confidence=80.0,
                symbol="TEST", setup_id="L4-TRAIL", order_id="",
                entry_mode="", canonical_id="",
            )
            sim = TradeSimulator()
            trade = sim.open_trade(setup, 1)
            self.assertIsNotNone(trade)
            # Close 106 activates the trail: 106 - 2.5 = 103.5.
            sim.update(SimpleNamespace(timestamp=2, open=100, high=108, low=99, close=106))
            self.assertEqual(trade.stop_loss, 103.5)
            # A later favorable close raises the stop; it never loosens.
            sim.update(SimpleNamespace(timestamp=3, open=106, high=110, low=104, close=109))
            self.assertEqual(trade.stop_loss, 106.5)
            # Next candle breaches the active stop.
            sim.update(SimpleNamespace(timestamp=4, open=109, high=110, low=106, close=106.5))
            self.assertEqual(trade.status, "CLOSED")
            self.assertEqual(trade.exit_price, 106.5)
        finally:
            risk_settings.TRAILING_STOP_ENABLED = old

class TestTrailingTargetAndSignalExit(unittest.TestCase):
    def test_trailing_trade_can_book_target(self):
        from types import SimpleNamespace
        from core.backtesting.trade_simulator import TradeSimulator
        setup = SimpleNamespace(
            direction="BULLISH", entry=100.0, stop_loss=95.0,
            take_profit=110.0, quantity=1.0, risk_amount=5.0,
            exit_mode="TRAILING_STOP", trailing_enabled=True,
            trailing_activation_r=1.0, trailing_distance_r=0.5,
            score=80.0, confidence=80.0, symbol="TEST",
            setup_id="TRAIL-TP", order_id="", entry_mode="", canonical_id="",
        )
        sim = TradeSimulator()
        trade = sim.open_trade(setup, 1)
        self.assertIsNotNone(trade)
        sim.update(SimpleNamespace(timestamp=2, open=100, high=111, low=99, close=108))
        self.assertEqual(trade.status, "CLOSED")
        self.assertEqual(trade.exit_price, 110.0)
        self.assertEqual(trade.result, "WIN")

    def test_explicit_signal_exit_books_observed_close(self):
        from types import SimpleNamespace
        from core.backtesting.trade_simulator import TradeSimulator
        setup = SimpleNamespace(
            direction="BULLISH", entry=100.0, stop_loss=95.0,
            take_profit=120.0, quantity=1.0, risk_amount=5.0,
            exit_mode="TRAILING_STOP", trailing_enabled=True,
            trailing_activation_r=1.0, trailing_distance_r=0.5,
            score=80.0, confidence=80.0, symbol="TEST",
            setup_id="TRAIL-EXIT", order_id="", entry_mode="", canonical_id="",
        )
        sim = TradeSimulator()
        trade = sim.open_trade(setup, 1)
        self.assertTrue(sim.request_exit(2, 107.0, "BOOK_PROFIT"))
        self.assertEqual(trade.status, "CLOSED")
        self.assertEqual(trade.exit_price, 107.0)
        self.assertEqual(trade.exit_reason, "BOOK_PROFIT")

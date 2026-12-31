"""Regression coverage for transactional actual-entry sizing (M6)."""

import unittest
from dataclasses import asdict
from decimal import Decimal
from types import MethodType, SimpleNamespace
from unittest import mock

import numpy as np

from backtesting.backtester import Backtester
from config import risk_settings
from core.backtesting.trade_simulator import TradeSimulator
from core.execution.entry_model import EXECUTION_NEXT_BAR_OPEN
from core.execution.order_registry import PENDING, REJECTED, OrderRegistry
from core.history.candle import Candle
from core.risk.account import Account
from core.risk.costs import CostSpec
from core.risk.order_intent import OrderIntent
from core.risk.position_manager import PositionManager


class _CostSpec:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def compute(self, position_value):
        self.calls.append(position_value)
        if self.error is not None:
            raise self.error
        return self.result(position_value) if callable(self.result) else self.result


def _order(*, quantity=6.0, entry=100.0, stop=90.0, risk=120.0,
           commission=0.0, slippage=0.0, setup_id="m6-cost"):
    return OrderIntent(
        direction="BULLISH", entry=entry, stop_loss=stop,
        take_profit=300.0, risk_reward=20.0, quantity=quantity,
        risk_amount=risk, risk_percent=0.12, actual_risk_percent=0.12,
        expected_loss=risk, expected_profit=1200.0,
        position_value=quantity * entry, commission=commission,
        slippage=slippage, valid=True, symbol="SYNTH", setup_id=setup_id,
        entry_mode="BREAKOUT_CONTINUATION",
        entry_execution=EXECUTION_NEXT_BAR_OPEN,
    )


def _backtester(spec, *, simulator=None, account=None):
    account = account or Account(starting_balance=1000.0)
    simulator = simulator or TradeSimulator(
        position_manager=PositionManager(
            max_allocation=500.0, min_quantity=0.000001
        )
    )
    fake = SimpleNamespace(
        account=account, simulator=simulator, portfolio_gate=None,
        cost_spec=spec, _fill_halted_reason=None,
    )
    for name in (
        "_process_pending_orders", "_resize_for_actual_entry",
        "_reject_pre_fill_order", "_mark_unresolved_and_halt",
        "_simulator_proves_no_fill", "_candle_touches_entry",
        "_log_order_filled",
    ):
        setattr(fake, name, MethodType(getattr(Backtester, name), fake))
    for name in ("_stable_error", "_publish_candidate",
                 "_trade_matches_candidate", "_next_bar_open_price"):
        setattr(fake, name, getattr(Backtester, name))
    return fake


def _triggered_order(registry, setup_id="m6-cost"):
    order = _order(setup_id=setup_id)
    registry.create(order, bar=0, timestamp=100)
    order.breakout_triggered = True
    order.breakout_trigger_bar = 0
    order.breakout_trigger_close = 101.0
    return order


def _fill(fake, registry, order, *, candle=None, bar=1):
    candle = candle or Candle(
        timestamp=101, open=115.0, high=118.0, low=112.0,
        close=116.0, volume=1.0,
    )
    with mock.patch.object(risk_settings, "ACTIVE_ENTRY_MODES",
                           ("BREAKOUT_CONTINUATION",)):
        return fake._process_pending_orders(candle, registry, bar)


class TestTransactionalActualEntryResize(unittest.TestCase):
    def test_actual_entry_final_cap_precedes_cost_and_simulator_does_not_reduce_again(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        spec = CostSpec(rate=0.01)
        fake = _backtester(spec)

        self.assertTrue(_fill(fake, registry, order))
        trade = fake.simulator.current_trade
        self.assertAlmostEqual(order.entry, 115.0)
        self.assertAlmostEqual(order.quantity, 4.34782608)
        self.assertLessEqual(order.position_value, 500.0)
        self.assertAlmostEqual(order.risk_amount,
                               order.quantity * abs(order.entry - order.stop_loss))
        self.assertAlmostEqual(order.commission,
                               spec.compute(order.position_value)[0])
        self.assertAlmostEqual(trade.quantity, order.quantity)
        self.assertAlmostEqual(trade.entry, order.entry)
        self.assertAlmostEqual(trade.commission, order.commission)
        self.assertAlmostEqual(trade.slippage, order.slippage)
        self.assertEqual(order.status, "FILLED")
        self.assertAlmostEqual(trade.risk_amount,
                               trade.quantity * abs(trade.entry - trade.stop_loss))

    def test_uncapped_actual_entry_uses_actual_stop_distance(self):
        order = _order(quantity=6.0, risk=120.0)
        fake = _backtester(_CostSpec(lambda n: (n * 0.01, 0.0)), simulator=TradeSimulator(
            position_manager=PositionManager(max_allocation=10000.0,
                                             min_quantity=0.000001)))
        before = asdict(order)
        candidate = fake._resize_for_actual_entry(order, 110.0)
        self.assertEqual(asdict(order), before)
        self.assertAlmostEqual(candidate.quantity, 6.0)
        self.assertAlmostEqual(candidate.position_value, 660.0)
        self.assertAlmostEqual(candidate.commission,
                               candidate.position_value * 0.01)
        self.assertAlmostEqual(candidate.entry, 110.0)

    def test_no_cap_quantity_change_keeps_exact_cost_basis(self):
        order = _order(quantity=12.0, risk=200.0)
        fake = _backtester(_CostSpec(lambda n: (n * 0.01, n * 0.002)), simulator=TradeSimulator(
            position_manager=PositionManager(max_allocation=10000.0,
                                             min_quantity=0.000001)))
        candidate = fake._resize_for_actual_entry(order, 110.0)
        self.assertAlmostEqual(candidate.quantity, 10.0)
        self.assertAlmostEqual(candidate.position_value, 1100.0)
        self.assertEqual((candidate.commission, candidate.slippage),
                         (candidate.position_value * 0.01,
                          candidate.position_value * 0.002))

    def test_candidate_failure_does_not_mutate_registered_order(self):
        order = _order(quantity=5.0, commission=4.0, slippage=2.0)
        before = asdict(order)
        fake = _backtester(_CostSpec(error=RuntimeError("synthetic calculator failure")))
        with self.assertRaisesRegex(RuntimeError, "synthetic calculator failure"):
            fake._resize_for_actual_entry(order, 110.0)
        self.assertEqual(asdict(order), before)

    def test_cost_calculator_exception_terminalizes_proven_pre_fill_refusal(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        fake = _backtester(_CostSpec(error=RuntimeError("synthetic calculator failure")))
        self.assertFalse(_fill(fake, registry, order))
        self.assertEqual(order.status, REJECTED)
        self.assertIn("ACTUAL_ENTRY_SIZING_OR_COST_FAILURE", order.reason)
        self.assertIsNone(fake.simulator.current_trade)
        self.assertEqual(fake.simulator.registry.count(), 0)
        self.assertEqual(registry.pending(), [])

    def test_calculator_result_contract_rejects_malformed_values(self):
        malformed = [
            None, (1.0,), (1.0, 2.0, 3.0), "1,2", b"1,2",
            (True, 0.0), ("1", 0.0), (b"1", 0.0), (1 + 1j, 0.0),
            (-1.0, 0.0), (float("nan"), 0.0),
            (float("inf"), 0.0), (0.0, float("-inf")),
        ]
        fake = _backtester(None)
        for result in malformed:
            with self.subTest(result=result):
                with self.assertRaises((TypeError, ValueError)):
                    Backtester._validated_cost_pair(_CostSpec(result=result), 500.0)

    def test_decimal_and_numpy_real_scalars_are_supported(self):
        fake = _backtester(None)
        pair = Backtester._validated_cost_pair(
            _CostSpec(result=(Decimal("1.25"), np.float64(0.5))), 500.0
        )
        self.assertEqual(pair, (1.25, 0.5))
        pair = Backtester._validated_cost_pair(
            _CostSpec(result=(np.int64(2), np.float32(0.25))), 500.0
        )
        self.assertEqual(pair, (2.0, 0.25))
        with self.assertRaises(TypeError):
            Backtester._validated_cost_pair(
                _CostSpec(result=(np.bool_(True), 0.0)), 500.0
            )

    def test_conversion_failure_is_rejected(self):
        class BadReal(float):
            def __float__(self):
                raise OverflowError("no conversion")
        fake = _backtester(None)
        with self.assertRaisesRegex(ValueError, "conversion failed"):
            Backtester._validated_cost_pair(_CostSpec(result=(BadReal(1.0), 0.0)), 1.0)

    def test_audit_failure_preserves_original_order(self):
        class FailingAudit(PositionManager):
            def audit(self, order, equity=None):
                raise OSError("audit failed before publication")
        order = _order()
        before = asdict(order)
        fake = _backtester(CostSpec(rate=0.01), simulator=TradeSimulator(
            position_manager=FailingAudit(max_allocation=500.0,
                                          min_quantity=0.000001)))
        with self.assertRaisesRegex(OSError, "audit failed"):
            fake._resize_for_actual_entry(order, 115.0)
        self.assertEqual(asdict(order), before)

    def test_repeated_candidate_builds_do_not_compound(self):
        spec = _CostSpec(lambda n: (n * 0.01, 0.0))
        fake = _backtester(spec)
        order = _order()
        first = fake._resize_for_actual_entry(order, 115.0)
        second = fake._resize_for_actual_entry(order, 115.0)
        self.assertEqual(first.quantity, second.quantity)
        self.assertEqual(first.commission, second.commission)
        self.assertEqual(order.entry, 100.0)
        self.assertEqual(order.quantity, 6.0)

    def test_nonzero_cost_without_calculator_fails_closed(self):
        order = _order(commission=4.0, slippage=2.0)
        before = asdict(order)
        fake = _backtester(None)
        with self.assertRaisesRegex(ValueError, "calculator unavailable"):
            fake._resize_for_actual_entry(order, 110.0)
        self.assertEqual(asdict(order), before)

    def test_dust_after_actual_entry_rounding_is_terminally_rejected(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        order.risk_amount = 0.000001
        fake = _backtester(CostSpec(rate=0.01))
        self.assertFalse(_fill(fake, registry, order))
        self.assertEqual(order.status, REJECTED)
        self.assertIsNone(fake.simulator.current_trade)
        self.assertEqual(fake.simulator.registry.count(), 0)

    def test_simulator_rejection_before_mutation_is_registry_rejected(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        fake = _backtester(_CostSpec(lambda _n: (10000.0, 0.0)))
        self.assertFalse(_fill(fake, registry, order))
        self.assertEqual(order.status, REJECTED)
        self.assertEqual(order.entry, 100.0)
        self.assertEqual(order.quantity, 6.0)
        self.assertEqual(order.commission, 0.0)
        self.assertIsNone(fake.simulator.current_trade)

    def test_exception_after_trade_mutation_becomes_unresolved_and_halts(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        fake = _backtester(CostSpec(rate=0.01))
        marker = object()
        def mutate_then_raise(*args, **kwargs):
            fake.simulator.current_trade = marker
            raise OSError("persistence failed after mutation")
        fake.simulator.open_trade = mutate_then_raise
        self.assertFalse(_fill(fake, registry, order))
        self.assertEqual(order.status, "UNRESOLVED")
        self.assertIn("AMBIGUOUS_AFTER_MUTATION", order.reason)
        self.assertIs(fake.simulator.current_trade, marker)
        self.assertIsNotNone(fake._fill_halted_reason)
        self.assertFalse(_fill(fake, registry, order, bar=2))

    def test_partial_registry_fill_transition_becomes_unresolved_not_filled(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        fake = _backtester(CostSpec(rate=0.01))

        def mutate_registry_then_raise(registered, trade):
            registered.trade_id = "partially-published-trade-link"
            registered.status = "FILLED"
            trade.order_id = registered.order_id
            raise OSError("injected linkage failure")

        registry.mark_filled = mutate_registry_then_raise
        self.assertFalse(_fill(fake, registry, order))
        self.assertIs(registry.get(order.order_id), order)
        self.assertEqual(order.status, "UNRESOLVED")
        self.assertEqual(order.trade_id, "partially-published-trade-link")
        self.assertIsNotNone(fake.simulator.current_trade)
        self.assertIsNotNone(fake._fill_halted_reason)
        self.assertFalse(_fill(fake, registry, order, bar=2))

    def test_registry_rejection_failure_blocks_retry(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        fake = _backtester(_CostSpec(error=RuntimeError("calculator failed")))
        registry.mark_rejected = lambda *args, **kwargs: False
        self.assertFalse(_fill(fake, registry, order))
        self.assertEqual(order.status, "UNRESOLVED")
        self.assertIsNotNone(fake._fill_halted_reason)
        self.assertFalse(_fill(fake, registry, order, bar=2))

    def test_simulator_validated_sizing_rejects_second_cap_change(self):
        order = _order(entry=110.0, quantity=10.0, risk=200.0)
        order.position_value = 1100.0
        sim = TradeSimulator(position_manager=PositionManager(
            max_allocation=500.0, min_quantity=0.000001))
        trade = sim.open_trade(order, timestamp=10, quantity=10.0,
                               commission=11.0, slippage=0.0,
                               validated_sizing=True)
        self.assertIsNone(trade)
        self.assertIsNone(sim.current_trade)

    def test_validated_trade_books_exact_candidate_economics(self):
        fake = _backtester(CostSpec(rate=0.01))
        order = fake._resize_for_actual_entry(_order(), 115.0)
        sim = fake.simulator
        trade = sim.open_trade(order, timestamp=10, quantity=order.quantity,
                               commission=order.commission,
                               slippage=order.slippage,
                               validated_sizing=True)
        self.assertIsNotNone(trade)
        for name in ("quantity", "entry", "commission", "slippage"):
            self.assertEqual(getattr(trade, name), getattr(order, name))
        sim.request_exit(11, 130.0)
        closed = sim.registry.all()[0]
        self.assertAlmostEqual(closed.pnl,
                               (130.0 - 115.0) * order.quantity
                               - order.commission)

    def test_positive_decimal_cost_underflow_is_rejected_before_order_publication(self):
        registry = OrderRegistry(max_wait_bars=2)
        order = _triggered_order(registry)
        before = asdict(order)
        fake = _backtester(_CostSpec(result=(Decimal("1e-1000"), 0)))
        self.assertFalse(_fill(fake, registry, order))
        self.assertEqual(order.status, REJECTED)
        self.assertEqual(order.quantity, before["quantity"])
        self.assertEqual(order.entry, before["entry"])
        self.assertEqual(order.commission, before["commission"])
        self.assertIsNone(fake.simulator.current_trade)


if __name__ == "__main__":
    unittest.main()

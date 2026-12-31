from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import sqlite3
import json
from decimal import Decimal
import pytest
from unittest.mock import patch

from core.backtesting.trade_simulator import TradeSimulator
from core.backtesting.trade import Trade
from core.backtesting.trade_registry import TradeRegistry
from core.market_state import MarketState
from core.registry.instrument import Instrument
from core.pipeline.pipeline_context import PipelineContext
from core.runtime.paper_runtime import PaperRuntime as ProductionPaperRuntime
from tests.paper_quote_fixture import FixturePaperBook
from core.risk.account import Account
from core.paper_trading.paper_lifecycle_store import LifecycleConflict
from core.risk.order_intent import OrderIntent
from core.risk.costs import CostSpec
from core.risk.trading_policy import CapturedTradingPolicy, TradingPolicy
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
from core.execution.order_registry import OrderRegistry, FILLED, REJECTED
from core.setup.setup_candidate import SetupCandidate


class PaperRuntime(ProductionPaperRuntime):
    """Exercise lifecycle behavior with explicitly synthetic book evidence."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("paper_fill_evidence", FixturePaperBook())
        super().__init__(*args, **kwargs)


class Candle:
    def __init__(self, timestamp, *, high=101.0, low=99.0, close=100.0):
        self.timestamp = timestamp
        self.high = high
        self.low = low
        self.close = close
        self.symbol = "BTC-USDT"
        self.timeframe = "1m"


class World:
    def __init__(self, context, orders=(), signals=(), on_pipeline=None):
        self.context = context
        self.orders = list(orders)
        self.signals = list(signals)
        self.on_pipeline = on_pipeline
        self.index = 0

    def on_candle(self, event):
        self.context.add_candle(event.candle)
        if self.index < len(self.orders) and self.orders[self.index] is not None:
            order = self.orders[self.index]
            self.context.order_registry.create(order)
            self.context.order = order
        if self.index < len(self.signals):
            self.context.execution_signal = self.signals[self.index]
        if self.on_pipeline is not None:
            self.on_pipeline()
        self.index += 1


class Pipeline:
    def __init__(self, order=None, signals=(), on_pipeline=None):
        self.context = PipelineContext()
        self.context.market = MarketState(
            symbol="BTC-USDT", timeframe="1m", exchange="DELTA", instrument_id="BTC"
        )
        self.context.order_registry = OrderRegistry()
        self.simulator = TradeSimulator(tick_size=0.0)
        self.instrument = Instrument(
            exchange="DELTA", instrument_id="BTC", symbol="BTC-USDT",
            product_type="LINEAR_PERPETUAL", tick_size=0.5,
            quantity_step=1.0, minimum_quantity=1.0, trading_enabled=True,
            metadata={
                "verified_contract_kind": "LINEAR",
                "verified_contract_multiplier": "0.001",
                "verified_contract_tick_size": "0.5",
                "verified_contract_quantity_step": "1.0",
                "verified_contract_minimum_quantity": "1.0",
                "verified_venue_source": "test fixture",
                "verified_venue_verified_at": "2026-12-09",
            },
        )
        self.event_bus = None
        self.world = World(self.context, [order] if order is not None else [], signals,
                           on_pipeline=on_pipeline)


class Manager:
    def __init__(self, auto_exit=True):
        self.policy = TradingPolicy(rr_denominator=3,
                                    auto_exit_on_opposite_signal=auto_exit).validate()
        self.sequence = 0

    def capture(self, strategy_id, symbol, timeframe=None):
        self.sequence += 1
        return CapturedTradingPolicy("capture-%s" % self.sequence, strategy_id,
                                     symbol, self.policy, "test-v1", 1, 1)


def test_paper_runtime_reporting_properties_return_detached_snapshots():
    trade = Trade(
        trade_id="paper-trade-snapshot-test",
        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        strategy_version="definition-v1",
        policy_capture_id="capture-v1",
        direction="BULLISH",
        entry=100.0,
        stop_loss=90.0,
        take_profit=130.0,
        trailing_history=[{"stop_loss": 90.0}],
    )
    registry = TradeRegistry()
    registry.add(trade)
    account = Account(starting_balance=2000.0)
    runtime = PaperRuntime.__new__(PaperRuntime)
    simulator = SimpleNamespace(current_trade=trade, registry=registry)
    runtime._engine = SimpleNamespace(
        _registry=registry,
        _simulator=simulator,
        current_trade=trade,
        account=account,
        placed=[],
        processed_bars=0,
        dry_run=True,
    )

    ledger_snapshot = runtime.ledger
    ledger_snapshot.all()[0].stop_loss = 99.0
    ledger_snapshot.all()[0].trailing_history[0]["stop_loss"] = 99.0
    ledger_snapshot.clear()

    trade_snapshot = runtime.current_trade
    trade_snapshot.strategy_id = "strat_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    trade_snapshot.trailing_history[0]["stop_loss"] = 98.0

    account_snapshot = runtime.account
    account_snapshot.state.balance = 1.0
    account_snapshot.state.kill_switch = True

    assert registry.count() == 1
    assert trade.stop_loss == 90.0
    assert trade.strategy_id == INSTITUTIONAL_PIPELINE_STRATEGY_ID
    assert trade.trailing_history == [{"stop_loss": 90.0}]
    assert account.balance == 2000.0
    assert account.state.kill_switch is False


def test_broker_engine_paper_simulator_and_registry_views_are_detached():
    from core.backtesting.trade_simulator import TradeSimulator
    from core.live.broker_engine import BrokerEngine
    from core.paper_trading.paper_read_views import (
        PaperSimulatorReadView, trade_registry_snapshot,
    )

    original = Trade(
        trade_id="paper-view-trade", symbol="BTC-USDT", direction="BULLISH",
        entry=100.0, stop_loss=90.0, take_profit=160.0, quantity=1.0,
        status="OPEN", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        trailing_history=[{"stop_loss": 90.0}],
    )
    simulator = TradeSimulator(tick_size=0.0)
    simulator.current_trade = original
    simulator.registry.add(original)

    engine = BrokerEngine.__new__(BrokerEngine)
    engine._paper_lifecycle = object()
    engine._simulator = simulator
    engine._registry = trade_registry_snapshot(simulator.registry)
    engine.dry_run = True
    engine._live_trade = None

    simulator_view = engine.simulator
    registry_view = engine.registry
    assert isinstance(simulator_view, PaperSimulatorReadView)
    assert not hasattr(simulator_view, "open_trade")
    simulator_view.current_trade.stop_loss = 50.0
    simulator_view.registry.all()[0].trailing_history[0]["stop_loss"] = 50.0
    registry_view.all()[0].stop_loss = 40.0
    registry_view.add(Trade(
        trade_id="detached", symbol="BTC-USDT", direction="BULLISH",
        entry=100.0, stop_loss=90.0, take_profit=160.0, quantity=1.0,
    ))

    assert simulator.current_trade.stop_loss == 90.0
    assert simulator.current_trade.trailing_history == [{"stop_loss": 90.0}]
    assert simulator.registry.count() == 1
    assert engine._registry.count() == 1


def test_standalone_paper_broker_requires_fenced_lifecycle_owner():
    from core.live.broker_engine import BrokerEngine

    with pytest.raises(ValueError, match="fenced lifecycle coordinator"):
        BrokerEngine(object(), None, executor=object(), dry_run=True)


def make_order(target=160.0):
    canonical_id = "DELTA:BTC:1m:BULLISH:LIMIT_RETEST:H3-SETUP"
    setup = SetupCandidate(direction="BULLISH", entry=100.0, stop_loss=90.0,
                           take_profit=target,
                           strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                           canonical_id=canonical_id)
    setup.setup_id = "H3-SETUP"
    order = OrderIntent(direction="BULLISH", entry=100.0, stop_loss=90.0,
                        take_profit=target, quantity=1.0, symbol="BTC-USDT",
                        valid=True, setup=setup, setup_id="H3-SETUP",
                        order_id="H3-ORDER",
                        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                        canonical_id=canonical_id,
                        strategy_version="test-v1", policy_version=1,
                        metadata_version=1)
    return order


def read_only_sqlite_row(path, query, parameters=()):
    """Read lifecycle assertions without exposing a runtime-owned DB handle."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        return connection.execute(query, parameters).fetchone()
    finally:
        connection.close()


class TestPaperRuntimeH3Lifecycle(unittest.TestCase):
    def test_quote_mark_updates_equity_and_restores_without_realizing_pnl(self):
        import time
        from core.paper_trading.quote_fill_model import FillEvidence

        class MarkBook(FixturePaperBook):
            def evaluate_exit(self, _trade, _candle=None, *, requested_exit_reason=""):
                return FillEvidence(False, "PAPER_EXIT_NOT_TRIGGERED", {
                    "observed_us": time.time_ns() // 1000 - 10_000, "observed_price": "110",
                })

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order())
            runtime = ProductionPaperRuntime(pipeline.instrument, pipeline, lifecycle_store_path=path,
                                             paper_fill_evidence=MarkBook(), position_monitor_external=True)
            try:
                with patch("core.risk.trading_policy.trading_policy_manager", return_value=Manager()):
                    runtime.process_closed_candle(Candle(1000))
                runtime.poll_position_quote()
                self.assertEqual(runtime.account.state.unrealized_pnl, 10)
                self.assertEqual(runtime.account.state.equity, 2010)
                self.assertEqual(runtime.account.state.balance, 2000)
                self.assertEqual(runtime.account.state.used_margin, 100)
                self.assertEqual(runtime.account.state.free_margin, 1910)
                self.assertEqual(runtime.paper_lifecycle.account_ledger_snapshot()["entry_count"], 1)
            finally:
                runtime.retire()
            restored_pipeline = Pipeline()
            restored = ProductionPaperRuntime(restored_pipeline.instrument, restored_pipeline,
                                               lifecycle_store_path=path, paper_fill_evidence=MarkBook())
            try:
                self.assertEqual(restored.account.state.unrealized_pnl, 10)
                self.assertEqual(restored.account.state.equity, 2010)
                self.assertIsNotNone(restored.current_trade)
            finally:
                restored.retire()

    def test_quote_monitor_close_commits_without_a_new_candle_and_restores(self):
        import time
        from core.paper_trading.quote_fill_model import DeltaPublicPaperBook

        class QuoteBook(FixturePaperBook):
            def evaluate_exit(self, trade, _candle=None, *, requested_exit_reason=""):
                stamp = time.time_ns() // 1000 - 10_000
                snapshot = {"symbol": "FIXTURE", "last_updated_at": stamp + 1,
                            "buy": [{"price": "85", "size": 100}],
                            "sell": [{"price": "86", "size": 100}]}
                return DeltaPublicPaperBook(
                    symbol="FIXTURE", region="INDIA", quantity_unit="CONTRACTS",
                    fetch=lambda *_: snapshot, clock_us=iter([stamp, stamp + 2]).__next__,
                ).evaluate_exit(trade, requested_exit_reason=requested_exit_reason)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order())
            runtime = ProductionPaperRuntime(pipeline.instrument, pipeline, lifecycle_store_path=path,
                                             paper_fill_evidence=QuoteBook(),
                                             position_monitor_external=True)
            try:
                with patch("core.risk.trading_policy.trading_policy_manager", return_value=Manager()):
                    runtime.process_closed_candle(Candle(1000))
                    runtime.process_closed_candle(Candle(1060, high=170, low=80))
                self.assertIsNotNone(runtime.current_trade)
                self.assertEqual(runtime.poll_position_quote(), "INITIAL_STOP")
                self.assertIsNone(runtime.current_trade)
                self.assertEqual(runtime.processed_bars, 2)
                event = read_only_sqlite_row(path, "SELECT payload_json FROM lifecycle_events "
                                             "WHERE event_type='PAPER_EXIT_BOOK_EVIDENCE'")
                self.assertEqual(json.loads(event[0])["modeled_exit_price"], "85")
                ledger = runtime.paper_lifecycle.account_ledger_snapshot()
                self.assertEqual(ledger["entry_count"], 2)
                balance = runtime.account.state.balance
            finally:
                runtime.retire()
            restarted_pipeline = Pipeline()
            restarted = ProductionPaperRuntime(restarted_pipeline.instrument, restarted_pipeline,
                                               lifecycle_store_path=path, paper_fill_evidence=QuoteBook())
            try:
                self.assertIsNone(restarted.current_trade)
                self.assertEqual(restarted.account.state.balance, balance)
                self.assertEqual(restarted.processed_bars, 2)
            finally:
                restarted.retire()

    def test_production_book_wiring_converts_linear_quantity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order())
            pipeline.instrument.product_type = "PERPETUAL"
            pipeline.instrument.metadata.update({"provider_catalog": "DELTA_PUBLIC_V2_PRODUCTS",
                                                 "provider_region": "INDIA",
                                                 "contract_terms_verified": True,
                                                 "paper_cost_profile": {
                                                     "name": "fixture-taker", "per_trade": 0.0,
                                                     "rate": 0.001, "slippage_bps": 2.0,
                                                     "venue_source": "fixture public rate",
                                                 }})
            book = {"symbol": "BTC-USDT", "last_updated_at": 999_999_999,
                    "buy": [{"price": "99.5", "size": 1000}],
                    "sell": [{"price": "100", "size": 1000}]}
            clock = iter([999_999_998_000, 1_000_000_000_000]).__next__
            with patch("core.paper_trading.quote_fill_model.time", SimpleNamespace(time_ns=clock)), patch(
                "core.paper_trading.quote_fill_model.DeltaPublicPaperBook._fetch", return_value=book
            ) as fetch, patch("core.risk.trading_policy.trading_policy_manager", return_value=Manager()):
                runtime = ProductionPaperRuntime(pipeline.instrument, pipeline, lifecycle_store_path=path)
                try:
                    runtime.process_closed_candle(Candle(1000))
                    self.assertIsNotNone(runtime.current_trade)
                    self.assertAlmostEqual(runtime.current_trade.commission, 0.1)
                    self.assertAlmostEqual(runtime.current_trade.slippage, 0.04)
                    row = read_only_sqlite_row(path, "SELECT reason FROM orders")
                    self.assertEqual(Decimal(json.loads(row[0])["quantity_contracts"]), 1000)
                    fetch.assert_called_once_with("INDIA", "BTC-USDT")
                finally:
                    runtime.retire()

    def test_account_checkpoint_comparison_reports_match_and_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline()
            runtime = PaperRuntime(
                pipeline.instrument, pipeline, starting_balance=2500.0,
                lifecycle_store_path=path,
            )
            try:
                before = runtime.account_persistence_snapshot()
                self.assertEqual(before["status"], "NOT_PERSISTED")

                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=Manager(auto_exit=False)):
                    runtime.process_closed_candle(Candle(1000))
                matched = runtime.account_persistence_snapshot()
                self.assertEqual(matched["status"], "MATCH")
                self.assertEqual(matched["total_bars"], 1)
                self.assertEqual(matched["mismatched_fields"], [])
                self.assertEqual(matched["comparison_scope"],
                                 "PER_INSTRUMENT_LAST_COMMITTED_LIFECYCLE_CHECKPOINT")
                with self.assertRaisesRegex(RuntimeError, "reset is unavailable"):
                    runtime._engine.reset()
                self.assertEqual(runtime._engine.total_bars, 1)
                self.assertEqual(runtime.paper_lifecycle.load_state()["total_bars"], 1)
                trade_checkpoint = runtime.trade_persistence_snapshot()
                self.assertEqual(trade_checkpoint["status"], "MATCH")
                self.assertEqual(trade_checkpoint["trade_state"], "NO_OPEN_TRADE")
                from core.monitoring.paper_workstation import (
                    _trade_persistence_checkpoints,
                )
                trade_rows = _trade_persistence_checkpoints(
                    SimpleNamespace(_runtimes={"BTCUSDT": runtime})
                )
                self.assertEqual(trade_rows[0]["status"], "MATCH")
                self.assertEqual(trade_rows[0]["instrument"], "BTC-USDT")

                runtime._engine._account.state.balance += 1.0
                mismatch = runtime.account_persistence_snapshot()
                self.assertEqual(mismatch["status"], "MISMATCH")
                self.assertEqual(mismatch["mismatched_fields"], ["balance"])
                from core.monitoring.paper_workstation import (
                    _account_persistence_checkpoints,
                )
                rows = _account_persistence_checkpoints(
                    SimpleNamespace(_runtimes={"BTCUSDT": runtime})
                )
                self.assertEqual(rows[0]["status"], "MISMATCH")
                self.assertEqual(rows[0]["instrument_id"], "BTC")
                from core.monitoring.paper_workstation import _account_ledger_snapshots
                ledgers = _account_ledger_snapshots(
                    SimpleNamespace(_runtimes={"BTCUSDT": runtime})
                )
                self.assertEqual(ledgers[0]["availability"], "AVAILABLE")
                self.assertEqual(ledgers[0]["coverage_status"],
                                 "COMPLETE_FROM_INITIAL_CAPITAL")
                self.assertTrue(ledgers[0]["balance_reconciled"])
            finally:
                runtime.retire()

    def test_armed_entry_gate_still_rejects_synthetic_contract_metadata(self):
        from core.runtime.paper_entry_gate import PaperEntryGate

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order())
            pipeline.instrument.metadata = {"synthetic_fallback": True}
            gate = PaperEntryGate()
            gate.arm(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
            runtime = PaperRuntime(
                pipeline.instrument, pipeline, lifecycle_store_path=path,
                paper_entry_gate=gate,
            )
            try:
                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=Manager(auto_exit=False)):
                    runtime.process_closed_candle(Candle(1000))
                intent = pipeline.context.order_registry.get("H3-ORDER")
                self.assertEqual(intent.status, REJECTED)
                self.assertIsNone(runtime.current_trade)
                row = read_only_sqlite_row(
                    path,
                    "SELECT d.status,o.status,o.reason FROM decisions d "
                    "JOIN orders o USING(decision_id) WHERE o.order_id='H3-ORDER'",
                )
                self.assertEqual(tuple(row), (
                    REJECTED, REJECTED, "PAPER_VERIFIED_CONTRACT_UNAVAILABLE"))
            finally:
                runtime.retire()

    def test_disarmed_entry_gate_terminalizes_pending_order_and_keeps_position_path(self):
        from core.runtime.paper_entry_gate import PaperEntryGate

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order())
            gate = PaperEntryGate()
            runtime = PaperRuntime(
                pipeline.instrument, pipeline, lifecycle_store_path=path,
                paper_entry_gate=gate,
            )
            try:
                manager = Manager(auto_exit=False)
                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=manager):
                    runtime.process_closed_candle(Candle(1000))

                intent = pipeline.context.order_registry.get("H3-ORDER")
                self.assertEqual(intent.status, REJECTED)
                self.assertIsNone(runtime.current_trade)
                row = read_only_sqlite_row(
                    path,
                    "SELECT d.status,o.status,o.reason FROM decisions d "
                    "JOIN orders o USING(decision_id) WHERE o.order_id='H3-ORDER'",
                )
                self.assertEqual(tuple(row), (REJECTED, REJECTED, "PAPER_ENTRIES_DISARMED"))
                self.assertEqual(runtime.processed_bars, 1)
                self.assertFalse(gate.is_armed(INSTITUTIONAL_PIPELINE_STRATEGY_ID))
            finally:
                runtime.retire()

    def test_stopped_strategy_evaluation_is_forwarded_to_pipeline_context(self):
        from core.runtime.paper_entry_gate import PaperEntryGate
        from core.runtime.paper_entry_gate import PaperStrategyEvaluationGate

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Pipeline(make_order())
            evaluation_gate = PaperStrategyEvaluationGate()
            entry_gate = PaperEntryGate()
            runtime = PaperRuntime(
                pipeline.instrument, pipeline,
                lifecycle_store_path=Path(tmp) / "paper.sqlite3",
                paper_entry_gate=entry_gate,
                paper_evaluation_gate=evaluation_gate,
            )
            try:
                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=Manager(auto_exit=False)):
                    runtime.process_closed_candle(Candle(1000))
                self.assertFalse(pipeline.context.strategy_evaluation_enabled)
                self.assertIsNone(runtime.current_trade)
                self.assertFalse(evaluation_gate.is_running(
                    INSTITUTIONAL_PIPELINE_STRATEGY_ID))
            finally:
                runtime.retire()

    def test_disarmed_entry_gate_does_not_interrupt_open_trade_management(self):
        from core.runtime.paper_entry_gate import PaperEntryGate
        from core.runtime.paper_entry_gate import PaperStrategyEvaluationGate

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order(target=160.0))
            gate = PaperEntryGate()
            evaluation_gate = PaperStrategyEvaluationGate()
            evaluation_gate.start(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
            gate.arm(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
            runtime = PaperRuntime(
                pipeline.instrument, pipeline, lifecycle_store_path=path,
                paper_entry_gate=gate,
                paper_evaluation_gate=evaluation_gate,
            )
            try:
                manager = Manager(auto_exit=False)
                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=manager):
                    runtime.process_closed_candle(Candle(1000))
                    self.assertIsNotNone(runtime.current_trade)
                    gate.disarm(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
                    evaluation_gate.stop(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
                    runtime.process_closed_candle(
                        Candle(1060, high=161.0, low=100.0, close=160.0)
                    )
                self.assertIsNone(runtime.current_trade)
                self.assertTrue(pipeline.context.strategy_evaluation_enabled)
                self.assertEqual(runtime.ledger.all()[0].status, "CLOSED")
                self.assertGreater(runtime.account.state.realized_pnl, 0.0)
            finally:
                runtime.retire()

    def test_persisted_simulator_state_requires_lifecycle_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            persisted = Pipeline()
            persisted.simulator.state_path = Path(tmp) / "trade-state.json"
            with self.assertRaisesRegex(ValueError, "authoritative fenced lifecycle store"):
                PaperRuntime(persisted.instrument, persisted)

    def test_preloaded_trade_requires_lifecycle_authority(self):
        with tempfile.TemporaryDirectory():
            preloaded = Pipeline()
            preloaded.simulator.current_trade = object()
            with self.assertRaisesRegex(ValueError, "authoritative fenced lifecycle store"):
                PaperRuntime(preloaded.instrument, preloaded)

    def test_fill_is_captured_and_restored_from_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "paper.sqlite3"
            manager = Manager(auto_exit=True)
            pipeline = Pipeline(make_order())
            runtime = PaperRuntime(pipeline.instrument, pipeline,
                                   lifecycle_store_path=store_path)
            self.addCleanup(runtime.retire)
            self.assertEqual(runtime.trade_persistence_snapshot()["status"], "NOT_PERSISTED")
            self.assertFalse(hasattr(runtime.paper_lifecycle, "store"))
            self.assertFalse(hasattr(runtime.paper_lifecycle, "begin_order"))
            self.assertFalse(hasattr(runtime.engine.simulator, "open_trade"))
            self.assertFalse(hasattr(runtime.engine.simulator, "restore_trade_state"))
            self.assertFalse(hasattr(runtime.engine, "run_candle"))
            self.assertFalse(hasattr(runtime.pipeline, "world"))
            with patch("core.risk.trading_policy.trading_policy_manager",
                       return_value=manager), \
                 patch("httpx.Client.send", side_effect=AssertionError(
                     "PAPER fill must not send an HTTP request")) as http_send:
                runtime.process_closed_candle(Candle(1000))
            http_send.assert_not_called()
            trade = runtime.current_trade
            self.assertIsNotNone(trade)
            matched_trade = runtime.trade_persistence_snapshot()
            self.assertEqual(matched_trade["status"], "MATCH")
            self.assertEqual(matched_trade["current_trade_id"], trade.trade_id)
            self.assertEqual(matched_trade["persisted_trade_id"], trade.trade_id)
            self.assertEqual(matched_trade["current_strategy_id"], trade.strategy_id)
            self.assertEqual(matched_trade["persisted_strategy_id"], trade.strategy_id)
            self.assertEqual(matched_trade["mismatched_fields"], [])
            engine_snapshot = runtime.engine
            engine_snapshot.current_trade.stop_loss = 1.0
            self.assertEqual(runtime.current_trade.stop_loss, trade.stop_loss)
            self.assertEqual(trade.policy_capture_id, "capture-1")
            self.assertEqual(pipeline.context.order_registry.get("H3-ORDER").status, FILLED)
            filled = read_only_sqlite_row(
                store_path, "SELECT reason FROM orders WHERE order_id='H3-ORDER'"
            )
            evidence = json.loads(filled[0])
            self.assertEqual(evidence["model"], "PAPER_TOP_OF_BOOK_LIMIT_V1")
            self.assertGreater(evidence["book_updated_us"], evidence["decision_us"])
            self.assertEqual(runtime.processed_bars, 1)
            runtime.retire()

            restarted_pipeline = Pipeline()
            restarted = PaperRuntime(restarted_pipeline.instrument, restarted_pipeline,
                                     lifecycle_store_path=store_path)
            self.addCleanup(restarted.retire)
            self.assertEqual(restarted.current_trade.trade_id, trade.trade_id)
            self.assertEqual(restarted.trade_persistence_snapshot()["status"], "MATCH")
            self.assertEqual(restarted.processed_bars, 1)
            restarted._engine._simulator.current_trade.stop_loss -= 0.01
            mismatch = restarted.trade_persistence_snapshot()
            self.assertEqual(mismatch["status"], "MISMATCH")
            self.assertIn("stop_loss", mismatch["mismatched_fields"])
            restarted.retire()
            with self.assertRaisesRegex(LifecycleConflict, "portfolio reservation"):
                PaperRuntime(
                    Pipeline().instrument,
                    Pipeline(),
                    portfolio_release=lambda _trade: None,
                    lifecycle_store_path=store_path,
                )

    def test_restart_with_changed_pipeline_identity_preserves_owner_and_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "paper.sqlite3"
            manager = Manager(auto_exit=False)
            original = Pipeline(make_order())
            runtime = PaperRuntime(
                original.instrument, original,
                lifecycle_store_path=store_path,
            )
            self.addCleanup(runtime.retire)
            with patch("core.risk.trading_policy.trading_policy_manager",
                       return_value=manager):
                runtime.process_closed_candle(Candle(1000))
            self.assertIsNotNone(runtime.current_trade)
            owner_id = runtime.current_trade.strategy_id
            runtime.retire()

            changed = Pipeline()
            changed.context.strategy_id = "strat_22222222222222222222222222222222"
            restarted = PaperRuntime(
                changed.instrument, changed,
                lifecycle_store_path=store_path,
            )
            self.addCleanup(restarted.retire)
            self.assertEqual(restarted.current_trade.strategy_id, owner_id)
            self.assertEqual(
                restarted._paper_lifecycle._halted,
                "RESTORED_TRADE_STRATEGY_IDENTITY_MISMATCH",
            )
            with self.assertRaisesRegex(RuntimeError, "operator resolution"):
                restarted.process_closed_candle(Candle(1060))
            self.assertEqual(restarted.current_trade.strategy_id, owner_id)
            restarted.retire()

    def test_book_fill_does_not_use_pre_fill_candle_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Pipeline(make_order())
            path = Path(tmp) / "paper.sqlite3"
            runtime = PaperRuntime(pipeline.instrument, pipeline,
                                   lifecycle_store_path=path)
            try:
                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=Manager()):
                    runtime.process_closed_candle(Candle(1000, high=170, low=80))
                    self.assertIsNotNone(runtime.current_trade)
                    self.assertEqual(runtime.current_trade.entry_time, 1000)
                    runtime.process_closed_candle(Candle(1060, high=161, low=99))
                    self.assertIsNone(runtime.current_trade)
                    row = read_only_sqlite_row(
                        path, "SELECT payload_json FROM lifecycle_events "
                        "WHERE event_type='PAPER_EXIT_BOOK_EVIDENCE'"
                    )
                    self.assertEqual(json.loads(row[0])["exit_reason"], "TAKE_PROFIT")
            finally:
                runtime.retire()

    def test_book_failure_terminalizes_without_opening_trade(self):
        class UnavailableBook:
            def evaluate(self, _order):
                raise TimeoutError("fixture")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "paper.sqlite3"
            pipeline = Pipeline(make_order())
            runtime = PaperRuntime(pipeline.instrument, pipeline, lifecycle_store_path=path,
                                   paper_fill_evidence=UnavailableBook())
            try:
                with patch("core.risk.trading_policy.trading_policy_manager",
                           return_value=Manager()):
                    runtime.process_closed_candle(Candle(1000))
                self.assertIsNone(runtime.current_trade)
                self.assertEqual(pipeline.context.order_registry.get("H3-ORDER").status, REJECTED)
                row = read_only_sqlite_row(path, "SELECT status,reason FROM orders")
                self.assertEqual(tuple(row), (REJECTED, "PAPER_BOOK_UNAVAILABLE"))
            finally:
                runtime.retire()

    def test_normal_refusal_terminalizes_registered_order_and_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Pipeline(make_order())
            store_path = Path(tmp) / "paper.sqlite3"
            runtime = PaperRuntime(pipeline.instrument, pipeline,
                                   portfolio_gate=lambda _order: False,
                                   lifecycle_store_path=store_path)
            manager = Manager()
            self.addCleanup(runtime.retire)
            with patch("core.risk.trading_policy.trading_policy_manager",
                       return_value=manager):
                runtime.process_closed_candle(Candle(1000))
                order = pipeline.context.order_registry.get("H3-ORDER")
                self.assertEqual(order.status, REJECTED)
                runtime.process_closed_candle(Candle(1060))
            self.assertIsNone(runtime.current_trade)
            state = runtime.paper_lifecycle.load_state()
            self.assertEqual(state["total_bars"], 2)
            decision = read_only_sqlite_row(
                store_path,
                "SELECT d.status,o.status FROM decisions d JOIN orders o USING(decision_id)",
            )
            self.assertEqual(tuple(decision), (REJECTED, REJECTED))
            runtime.retire()

    def test_opposite_signal_does_not_exit_canonical_paper_trade(self):
        class Signal:
            direction = "BEARISH"
            metadata = {}

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = Pipeline(make_order(), signals=(None, Signal()))
            runtime = PaperRuntime(pipeline.instrument, pipeline,
                                   lifecycle_store_path=Path(tmp) / "paper.sqlite3")
            manager = Manager(auto_exit=True)
            self.addCleanup(runtime.retire)
            with patch("core.risk.trading_policy.trading_policy_manager",
                       return_value=manager):
                runtime.process_closed_candle(Candle(1000))
                original_id = runtime.current_trade.trade_id
                runtime.process_closed_candle(Candle(1060))
            self.assertEqual(runtime.current_trade.trade_id, original_id)
            runtime.retire()

    def test_policy_and_cost_capture_survive_updates_during_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = Manager(auto_exit=False)
            manager.policy = TradingPolicy(rr_denominator=4,
                                           trailing_enabled=False,
                                           auto_exit_on_opposite_signal=False).validate()
            order = make_order()
            order.take_profit = 180.0
            order.setup.take_profit = 180.0
            costs = CostSpec(per_trade=1.0, rate=0.0, slippage_bps=0.0)

            def replace_policy_during_pipeline():
                manager.policy = TradingPolicy(rr_denominator=5,
                                               trailing_enabled=False,
                                               auto_exit_on_opposite_signal=False).validate()

            pipeline = Pipeline(order, on_pipeline=replace_policy_during_pipeline)
            runtime = PaperRuntime(pipeline.instrument, pipeline,
                                   lifecycle_store_path=Path(tmp) / "paper.sqlite3")
            self.addCleanup(runtime.retire)
            with patch("core.risk.trading_policy.trading_policy_manager",
                       return_value=manager), patch(
                           "core.risk.costs.paper_cost_profile", return_value=costs
                       ):
                runtime.process_closed_candle(Candle(1000))
            self.assertIsNotNone(runtime.current_trade)
            self.assertEqual(runtime.current_trade.commission, 1.0)
            self.assertEqual(runtime.current_trade.policy_capture_id, "capture-1")
            runtime.retire()

    def test_realtime_store_paths_separate_instrument_and_timeframe(self):
        from core.runtime.realtime_engine import RealTimeEngine

        engine = RealTimeEngine(universe_manager=object(), timeframe="1m",
                                lifecycle_store_dir=Path("temp-lifecycle"))
        btc = SimpleNamespace(exchange="DELTA", instrument_id="BTC", symbol="BTC-USDT")
        eth = SimpleNamespace(exchange="DELTA", instrument_id="ETH", symbol="ETH-USDT")
        btc_path = engine._lifecycle_store_path(btc)
        self.assertNotEqual(btc_path, engine._lifecycle_store_path(eth))
        engine.timeframe = "5m"
        self.assertNotEqual(btc_path, engine._lifecycle_store_path(btc))

    def test_route_refusal_branches_terminalize_registry_and_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            cases = ("kill_switch", "geometry", "gross_rr", "post_cost",
                     "invalid_trade", "simulator_refusal")
            for case in cases:
                with self.subTest(case=case):
                    order = make_order(target=90.0 if case == "geometry" else 160.0)
                    manager = Manager(auto_exit=False)
                    manager.policy = TradingPolicy(
                        rr_denominator=4 if case == "gross_rr" else 3,
                        trailing_enabled=False,
                        auto_exit_on_opposite_signal=False,
                    ).validate()
                    if case == "invalid_trade":
                        order.exit_mode = "TRAILING_STOP"
                        order.trailing_enabled = False
                    costs = CostSpec(per_trade=300.0 if case == "post_cost" else 0.0)
                    pipeline = Pipeline(order)
                    runtime = PaperRuntime(
                        pipeline.instrument, pipeline,
                        lifecycle_store_path=Path(tmp) / (case + ".sqlite3"),
                    )
                    if case == "kill_switch":
                        # Reporting properties are detached snapshots; this
                        # test deliberately configures internal risk state.
                        runtime._engine._account.state.kill_switch = True
                    try:
                        with patch("core.risk.trading_policy.trading_policy_manager",
                                   return_value=manager), patch(
                                       "core.risk.costs.paper_cost_profile",
                                       return_value=costs,
                                   ):
                            if case == "simulator_refusal":
                                with patch.object(runtime._engine._simulator, "open_trade",
                                                  return_value=None):
                                    runtime.process_closed_candle(Candle(1000))
                            else:
                                runtime.process_closed_candle(Candle(1000))
                        registered = pipeline.context.order_registry.get("H3-ORDER")
                        self.assertEqual(registered.status, REJECTED)
                        row = read_only_sqlite_row(
                            Path(tmp) / (case + ".sqlite3"),
                            "SELECT d.status,o.status FROM decisions d "
                            "JOIN orders o USING(decision_id) WHERE o.order_id='H3-ORDER'"
                        )
                        self.assertEqual(tuple(row), (REJECTED, REJECTED))
                        self.assertIsNone(runtime.current_trade)
                    finally:
                        runtime.retire()


if __name__ == "__main__":
    unittest.main()


def test_phase1c_strategy_a_trade_survives_b_restart_and_b_cannot_manage(tmp_path):
    from dataclasses import asdict
    import json
    from core.risk.trading_policy import TradingPolicyManager

    strategy_a = "strat_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    strategy_b = "strat_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    store_path = tmp_path / "phase1c-paper.sqlite3"
    policy_path = tmp_path / "phase1c-policy.json"
    manager = TradingPolicyManager(policy_path)
    policy_manager_ref = [manager]

    def register(strategy_id, name, version, denominator):
        definition = manager.register_definition(
            strategy_id=strategy_id, name=name, strategy_version=version,
            symbols=["BTC-USDT"], timeframes=["1m"],
            status="CONFIGURATION_REQUIRED", denominator=denominator,
        )
        definition = manager.transition_status(
            strategy_id, "REGISTERED",
            expected_metadata_version=definition.metadata_version,
        )
        return manager.transition_status(
            strategy_id, "PAPER_READY",
            expected_metadata_version=definition.metadata_version,
        )

    definition_a = register(strategy_a, "Strategy A", "1.0.0", 2)
    register(strategy_b, "Strategy B", "2.0.0", 4)
    # Give A a distinct historical policy version. Its selected 0.5:3
    # geometry is 6R: entry 100, initial stop 90, target 160.
    manager.set_strategy(strategy_a, 3, expected_policy_version=1)
    definition_a = manager.definition_for(strategy_a)

    order = make_order(target=160.0)
    order.strategy_id = strategy_a
    order.strategy_version = definition_a.strategy_version
    order.policy_version = definition_a.policy_version
    order.metadata_version = definition_a.metadata_version
    order.setup.strategy_id = strategy_a
    pipeline_a = Pipeline(order)
    pipeline_a.context.strategy_id = strategy_a

    with patch("core.risk.trading_policy.trading_policy_manager",
               side_effect=lambda: policy_manager_ref[0]):
        runtime_a = PaperRuntime(
            pipeline_a.instrument, pipeline_a, lifecycle_store_path=store_path,
        )
        runtime_a.process_closed_candle(Candle(1000))
        original = asdict(runtime_a.current_trade)
        assert original["strategy_id"] == strategy_a
        assert original["strategy_version"] == "1.0.0"
        assert original["policy_version"] == 2
        assert original["metadata_version"] == definition_a.metadata_version
        assert original["policy_capture_id"]
        assert original["trade_id"]
        assert original["symbol"] == "BTC-USDT"
        assert original["direction"] == "BULLISH"
        assert original["entry_time"] == 1000
        assert original["initial_stop_loss"] == 90.0
        assert original["take_profit"] == 160.0
        capture_row = read_only_sqlite_row(
            store_path,
            "SELECT cr.payload_json FROM positions p JOIN context_records cr "
            "ON cr.record_id=p.policy_record_id WHERE p.trade_id=?",
            (original["trade_id"],),
        )
        original_capture = json.loads(capture_row[0])
        assert original_capture["values"]["rr_denominator"] == 3
        assert original_capture["policy_version"] == 2
        runtime_a.retire()

        # Upgrade both policy and definition after the trade is persisted.
        manager.set_strategy(strategy_a, 4, expected_policy_version=2)
        definition_a = manager.definition_for(strategy_a)
        definition_a = manager.update_definition(
            strategy_a, expected_metadata_version=definition_a.metadata_version,
            strategy_version="1.1.0",
        )
        definition_a = manager.transition_status(
            strategy_a, "REGISTERED",
            expected_metadata_version=definition_a.metadata_version,
        )
        manager.transition_status(
            strategy_a, "PAPER_READY",
            expected_metadata_version=definition_a.metadata_version,
        )
        # A new manager instance models registry/policy reload after restart.
        policy_manager_ref[0] = TradingPolicyManager(policy_path)
        reloaded_a = policy_manager_ref[0].capture(strategy_a, "BTC-USDT", "1m")
        assert reloaded_a.strategy_version == "1.1.0"
        assert reloaded_a.policy_version == 3
        assert reloaded_a.policy.rr_denominator == 4
        assert any(v["definition"]["strategy_version"] == "1.0.0"
                   for v in policy_manager_ref[0].definition_versions(strategy_a))

        # A Strategy B restart restores A's record as A and blocks B before
        # pipeline processing or simulator stop/target management.
        pipeline_b = Pipeline()
        pipeline_b.context.strategy_id = strategy_b
        runtime_b = PaperRuntime(
            pipeline_b.instrument, pipeline_b, lifecycle_store_path=store_path,
        )
        assert asdict(runtime_b.current_trade) == original
        assert runtime_b._paper_lifecycle._halted == "RESTORED_TRADE_STRATEGY_IDENTITY_MISMATCH"
        with pytest.raises(RuntimeError, match="operator resolution"):
            runtime_b.process_closed_candle(
                Candle(1060, high=200.0, low=80.0, close=150.0)
            )
        assert asdict(runtime_b.current_trade) == original
        runtime_b.retire()

        # Reopen under A, invoke restore a second time, and close by the
        # persisted target. Current A versions must not rewrite old trade refs.
        pipeline_a2 = Pipeline()
        pipeline_a2.context.strategy_id = strategy_a
        runtime_a2 = PaperRuntime(
            pipeline_a2.instrument, pipeline_a2, lifecycle_store_path=store_path,
        )
        assert asdict(runtime_a2.current_trade) == original
        runtime_a2._paper_lifecycle.restore(runtime_a2._engine)
        assert asdict(runtime_a2.current_trade) == original
        runtime_a2.process_closed_candle(
            Candle(1060, high=161.0, low=159.0, close=160.0)
        )
        assert runtime_a2.current_trade is None
        closed = runtime_a2.ledger.all()[-1]
        assert closed.strategy_id == strategy_a
        assert closed.strategy_version == "1.0.0"
        assert closed.policy_version == 2
        assert closed.metadata_version == original["metadata_version"]
        assert closed.policy_capture_id == original["policy_capture_id"]
        assert runtime_a2.engine.registry.count() == 1
        runtime_a2._paper_lifecycle.restore(runtime_a2._engine)
        assert runtime_a2.engine.registry.count() == 1
        assert runtime_a2.engine.simulator.registry.count() == 1
        runtime_a2.retire()


def test_phase1c_restore_rejects_same_symbol_different_instrument_identity(tmp_path):
    from core.paper_trading.paper_lifecycle_store import PaperLifecycleStore

    store_path = tmp_path / "instrument-scope.sqlite3"
    manager = Manager(auto_exit=False)
    order = make_order(target=160.0)
    order.canonical_id = "DELTA:BTC:1m:BULLISH:LIMIT_RETEST:H3-SETUP"
    order.setup.canonical_id = order.canonical_id
    pipeline = Pipeline(order)
    pipeline.context.market.exchange = "DELTA"
    pipeline.context.market.instrument_id = "BTC"
    runtime = PaperRuntime(
        pipeline.instrument, pipeline, lifecycle_store_path=store_path,
    )
    with patch("core.risk.trading_policy.trading_policy_manager", return_value=manager):
        runtime.process_closed_candle(Candle(1000))
    original_trade = runtime.current_trade.trade_id
    runtime.retire()

    # Same display symbol and strategy, but a different durable contract ID.
    other_pipeline = Pipeline()
    other_pipeline.instrument.instrument_id = "BTC-OTHER-CONTRACT"
    other_pipeline.context.market.exchange = "DELTA"
    other_pipeline.context.market.instrument_id = "BTC-OTHER-CONTRACT"
    with pytest.raises(LifecycleConflict, match="instrument identity"):
        PaperRuntime(
            other_pipeline.instrument, other_pipeline,
            lifecycle_store_path=store_path,
        )

    store = PaperLifecycleStore(store_path)
    try:
        assert store.load_state()["trade"]["trade_id"] == original_trade
    finally:
        store.close()

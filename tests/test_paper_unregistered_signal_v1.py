"""Regression tests for the genuine-replay finding (2026-12-30):

Feeding genuine BTCUSDT 1m candles through PaperTradingEngine halted at
candle 743 with ORDER_STATUS_NOT_FILL_ELIGIBLE. Cause: the first
RiskEngine-rejected setup candidate reaches the engine as an
unregistered execution_signal (no order_id, no order status). That is a
normal refusal outcome -- it must neither fill nor halt the lifecycle.
A registered-order reference that cannot be found must still fail
closed.
"""
import sqlite3
from types import SimpleNamespace

import pytest

from core.market_state import MarketState
from core.paper_trading.paper_trading_engine import PaperTradingEngine
from core.pipeline.pipeline_context import PipelineContext
from core.risk.order_intent import OrderIntent
from core.risk.trading_policy import TradingPolicyManager
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

STRATEGY_ID = INSTITUTIONAL_PIPELINE_STRATEGY_ID


def _manager(monkeypatch, tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    manager.register_definition(
        strategy_id=STRATEGY_ID, name="unregistered-signal test",
        strategy_version="test-v1", symbols=["TEST"], timeframes=["1m"],
        status="CONFIGURATION_REQUIRED", denominator=3,
    )
    definition = manager.definition_for(STRATEGY_ID)
    definition = manager.transition_status(
        STRATEGY_ID, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(
        STRATEGY_ID, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.trading_policy_manager",
        lambda: manager,
    )
    return manager


class _Candle:
    def __init__(self, timestamp):
        self.high, self.low, self.close = 105.0, 99.0, 102.0
        self.timestamp = timestamp
        self.symbol = "TEST"
        self.timeframe = "1m"


class _CandidatePipeline:
    """Scripts one unregistered candidate at candle index 1."""

    def __init__(self):
        self.context = PipelineContext(strategy_id=STRATEGY_ID)
        self.context.market = MarketState(symbol="TEST", timeframe="1m")
        self._idx = 0

    def reset(self):
        pass

    def on_candle(self, event):
        self.context.add_candle(event.candle)
        self.context.market.timestamp = event.candle.timestamp
        self.context.order = None
        if self._idx == 1:
            self.context.execution_signal = SimpleNamespace(
                setup_id="setup-risk-rejected", direction="BULLISH",
                entry=100.0, stop_loss=98.5, take_profit=110.0,
                lifecycle="ACCEPTED",
            )
        else:
            self.context.execution_signal = None
        self._idx += 1


def test_unregistered_candidate_neither_halts_nor_fills(tmp_path, monkeypatch):
    _manager(monkeypatch, tmp_path)
    store_path = tmp_path / "paper.sqlite3"
    engine = PaperTradingEngine(
        _CandidatePipeline(), event_bus=None,
        lifecycle_store_path=store_path,
    )
    for ts in (1, 2, 3):
        engine.run_candle(_Candle(ts))
    assert engine.processed_bars == 3
    assert engine.completed_trades == ()
    assert engine.current_trade is None
    engine.close()

    db = sqlite3.connect(str(store_path))
    try:
        assert db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0
        statuses = [r[0] for r in db.execute(
            "SELECT status FROM candles ORDER BY rowid").fetchall()]
        assert statuses == ["COMPLETED"] * 3
    finally:
        db.close()


def test_registered_reference_missing_still_fails_closed(tmp_path, monkeypatch):
    _manager(monkeypatch, tmp_path)

    class _ScriptedPipeline(_CandidatePipeline):
        def on_candle(self, event):
            super().on_candle(event)
            if self._idx == 2:  # second candle (idx already incremented)
                intent = OrderIntent(
                    direction="BULLISH", entry=100.0, stop_loss=98.5,
                    take_profit=110.0, quantity=1.0, confidence=85.0,
                    score=85.0, symbol="TEST", valid=True,
                )
                intent.order_id = "missing-order-1"
                intent.setup_id = "setup-missing-ref"
                intent.status = "PENDING"
                self.context.order = intent
                self.context.execution_signal = None

    engine = PaperTradingEngine(
        _ScriptedPipeline(), event_bus=None,
        lifecycle_store_path=tmp_path / "paper.sqlite3",
    )
    engine.run_candle(_Candle(1))
    with pytest.raises(RuntimeError, match="operator resolution"):
        engine.run_candle(_Candle(2))
    engine.close()


def test_coordinator_unregistered_candidate_is_no_route_not_unresolved():
    from core.runtime.paper_lifecycle_coordinator import PaperRuntimeLifecycle

    coordinator = object.__new__(PaperRuntimeLifecycle)
    coordinator._had_position = False
    coordinator._capture_unavailable = False

    context = SimpleNamespace(
        order=None,
        execution_signal=SimpleNamespace(
            setup_id="setup-risk-rejected", order_id=""),
        order_registry=None,
    )
    engine = SimpleNamespace(_pipeline=SimpleNamespace(context=context))

    assert coordinator.before_route(engine) is False
    assert getattr(coordinator, "_halted", None) is None

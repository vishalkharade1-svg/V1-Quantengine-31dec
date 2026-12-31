"""Unconfigured entry policy must not halt candle processing.

When no strategy definition is PAPER_READY, capture fails per candle:
entries stay fail-closed (no persistence begins, routing blocked) but
charts/indicators keep flowing, and processing recovers automatically
once the operator configures the strategy. No live-trading surface is
involved; this is PAPER lifecycle coordination only.
"""

from dataclasses import dataclass
from threading import RLock
from types import SimpleNamespace

import pytest

from core.history.candle import Candle
from core.paper_trading.paper_trading_engine import PaperTradingEngine

from core.runtime.paper_lifecycle_coordinator import (
    PaperRuntimeLifecycle,
    StrategyNotConfiguredError,
)


@dataclass
class _FakePolicy:
    min_rr: float = 1.5


@dataclass
class _FakeCapture:
    capture_id: str = "cap-1"
    strategy_id: str = "built-in"
    strategy_version: str = "1"
    policy_version: int = 1
    metadata_version: int = 1
    symbol: str = "ETHUSDT"
    policy: _FakePolicy = None

    def __post_init__(self):
        if self.policy is None:
            self.policy = _FakePolicy()


class _Registry:
    def __init__(self):
        self.rejected = []

    def count(self):
        return 0

    def all(self):
        return []


class _OrderRegistry:
    def __init__(self, order):
        self._order = order

    def get(self, order_id):
        return self._order if order_id == self._order.order_id else None

    def mark_rejected(self, order, reason):
        order.status = "REJECTED"
        order.reject_reason = reason
        return True


def _engine(context):
    return SimpleNamespace(
        _pipeline=SimpleNamespace(context=context),
        current_trade=None,
        _registry=_Registry(),
        _account=SimpleNamespace(state=SimpleNamespace()),
        _simulator=SimpleNamespace(export_trade_state=lambda: None),
        total_bars=0,
    )


def _context(**overrides):
    base = dict(
        strategy_id="",
        market=SimpleNamespace(symbol="ETHUSDT", timeframe="1m"),
        policy_capture="unset",
        paper_cost_capture=None,
        order=None,
        execution_signal=None,
        order_registry=None,
        strategy_evaluation_enabled=True,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _patch_costs(monkeypatch):
    costs = SimpleNamespace(
        per_trade=0.0, rate=0.0, slippage_bps=0.0, known=True, venue_source="test"
    )
    monkeypatch.setattr("core.risk.costs.paper_cost_profile", lambda: costs)
    monkeypatch.setattr("core.risk.costs.paper_profile_name", lambda: "test")
    monkeypatch.setattr("core.risk.costs.require_known", lambda profile: profile)


def _coordinator(tmp_path):
    return PaperRuntimeLifecycle(
        store_path=str(tmp_path / "lifecycle.sqlite3"),
        symbol="ETHUSDT",
        timeframe="1m",
    )


def test_missing_definition_skips_persistence_without_halting(tmp_path, monkeypatch):
    _patch_costs(monkeypatch)

    def _capture(*_args):
        raise ValueError("explicit strategy definition is required")

    monkeypatch.setattr(
        "core.risk.trading_policy.trading_policy_manager",
        lambda: SimpleNamespace(capture=_capture),
    )
    coordinator = _coordinator(tmp_path)
    context = _context()
    engine = _engine(context)
    candle = SimpleNamespace(symbol="ETHUSDT", timeframe="1m", timestamp="1")

    coordinator.before_pipeline(engine, candle)  # must not raise

    assert context.policy_capture is None
    assert coordinator._candle_id is None
    assert coordinator._capture_unavailable is True
    assert coordinator._halted is None
    coordinator.after_candle(engine)  # no-op, nothing begun
    coordinator.close()


def test_stray_order_blocked_and_terminalized_without_halt(tmp_path, monkeypatch):
    _patch_costs(monkeypatch)

    def _capture(*_args):
        raise ValueError("explicit strategy definition is required")

    monkeypatch.setattr(
        "core.risk.trading_policy.trading_policy_manager",
        lambda: SimpleNamespace(capture=_capture),
    )
    coordinator = _coordinator(tmp_path)
    order = SimpleNamespace(
        order_id="o-1", status="NEW", setup=SimpleNamespace(lifecycle="NEW")
    )
    context = _context(order=order, order_registry=_OrderRegistry(order))
    engine = _engine(context)
    candle = SimpleNamespace(symbol="ETHUSDT", timeframe="1m", timestamp="1")
    coordinator.before_pipeline(engine, candle)

    assert coordinator.before_route(engine) is False
    assert order.status == "REJECTED"
    assert order.reject_reason == "PAPER_POLICY_UNAVAILABLE"
    assert order.setup.lifecycle == "REJECTED"
    assert context.order is None
    assert coordinator._halted is None
    coordinator.close()


def test_processing_recovers_once_policy_configured(tmp_path, monkeypatch):
    _patch_costs(monkeypatch)
    coordinator = _coordinator(tmp_path)
    candle = SimpleNamespace(symbol="ETHUSDT", timeframe="1m", timestamp="1")

    def _missing(*_args):
        raise ValueError("strategy is not PAPER_READY")

    monkeypatch.setattr(
        "core.risk.trading_policy.trading_policy_manager",
        lambda: SimpleNamespace(capture=_missing),
    )
    context = _context()
    engine = _engine(context)
    coordinator.before_pipeline(engine, candle)
    assert coordinator._capture_unavailable is True

    monkeypatch.setattr(
        "core.risk.trading_policy.trading_policy_manager",
        lambda: SimpleNamespace(capture=lambda *_a: _FakeCapture()),
    )
    coordinator.before_pipeline(engine, candle)

    assert coordinator._capture_unavailable is False
    assert context.policy_capture is not None
    assert coordinator._candle_id is not None
    assert coordinator._halted is None
    coordinator.close()


def test_strategy_not_configured_error_does_not_latch_halt(tmp_path):
    coordinator = _coordinator(tmp_path)
    context = _context()
    engine = _engine(context)
    coordinator.on_error(engine, StrategyNotConfiguredError("not configured"))
    assert coordinator._halted is None
    coordinator.close()


# ---------------------------------------------------------------
# Legacy PaperTradingEngine parity (same fail-closed semantics)
# ---------------------------------------------------------------


def _legacy_candle():
    return Candle(
        timestamp=1797696000, open=100, high=102, low=99, close=101,
        volume=1, closed=True, symbol="BTCUSDT",
    )


def _legacy_engine(context):
    engine = PaperTradingEngine.__new__(PaperTradingEngine)
    engine._pipeline = SimpleNamespace(
        context=context, on_candle=lambda event: None
    )
    engine._simulator = SimpleNamespace(
        current_trade=None,
        registry=SimpleNamespace(count=lambda: 0),
        update=lambda candle: None,
        export_trade_state=lambda: None,
    )
    engine._account = SimpleNamespace(state=SimpleNamespace())
    engine._lifecycle_store = None
    engine._active_candle_id = None
    engine._active_decision_id = None
    engine._halted_reason = None
    engine._capture_unavailable = False
    engine._closed = False
    engine._run_lock = RLock()
    engine.total_bars = 0
    engine.fill_slippage_bps = 0.0
    engine.mark_to_market = True
    engine._mark_to_market = lambda candle: None
    engine._book_closed_trades = lambda before: []
    engine._persist_state = lambda: None
    return engine


def _legacy_context(**overrides):
    base = dict(
        strategy_id="",
        market=SimpleNamespace(symbol="BTCUSDT", timeframe="1m"),
        policy_capture="unset",
        paper_cost_capture=None,
        order=None,
        execution_signal=None,
        order_registry=None,
        account=None,
        reset_cycle=lambda: None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _patch_legacy_costs(monkeypatch):
    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.paper_cost_profile",
        lambda: SimpleNamespace(per_trade=0.0, rate=0.0, slippage_bps=0.0),
    )


def test_legacy_engine_missing_definition_processes_candle_without_halt(monkeypatch):
    _patch_legacy_costs(monkeypatch)

    def _capture(*_args):
        raise ValueError("explicit strategy definition is required")

    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.trading_policy_manager",
        lambda: SimpleNamespace(capture=_capture),
    )
    context = _legacy_context()
    engine = _legacy_engine(context)

    engine.run_candle(_legacy_candle())  # must not raise

    assert engine.total_bars == 1
    assert context.policy_capture is None
    assert engine._capture_unavailable is True
    assert engine._halted_reason is None


def test_legacy_engine_recovers_once_policy_configured(monkeypatch):
    _patch_legacy_costs(monkeypatch)

    def _missing(*_args):
        raise ValueError("strategy is not PAPER_READY")

    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.trading_policy_manager",
        lambda: SimpleNamespace(capture=_missing),
    )
    context = _legacy_context()
    engine = _legacy_engine(context)
    engine.run_candle(_legacy_candle())
    assert engine._capture_unavailable is True

    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.trading_policy_manager",
        lambda: SimpleNamespace(
            capture=lambda *_a: SimpleNamespace(capture_id="cap-legacy")
        ),
    )
    engine.run_candle(_legacy_candle())

    assert engine.total_bars == 2
    assert engine._capture_unavailable is False
    assert engine._halted_reason is None


def test_legacy_engine_stray_order_rejected_without_halt(monkeypatch):
    context = _legacy_context()
    engine = _legacy_engine(context)
    engine._capture_unavailable = True
    context.policy_capture = None
    order = SimpleNamespace(
        order_id="", status="NEW", setup=SimpleNamespace(lifecycle="NEW")
    )
    context.order = order

    engine._execute_signal(_legacy_candle())

    assert str(order.status).upper() == "REJECTED"
    assert order.setup.lifecycle == "REJECTED"
    assert engine._halted_reason is None

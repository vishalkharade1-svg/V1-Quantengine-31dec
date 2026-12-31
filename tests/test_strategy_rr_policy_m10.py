import json
from unittest.mock import patch

import pytest

from core.backtesting.accounting import order_rr, risk_reward_allowed, selected_target_price
from core.risk.trading_policy import TradingPolicy, TradingPolicyManager


def sid(char):
    return "strat_" + char * 32


def register(manager, strategy_id, denominator=None):
    definition = manager.register_definition(
        strategy_id=strategy_id, name="Test strategy", strategy_version="1.0.0",
        symbols=["BTCUSDT"], timeframes=["1m"], status="CONFIGURATION_REQUIRED",
        denominator=denominator,
    )
    # Test helper chooses and persists an explicit target, then uses the
    # explicit two-step PAPER readiness transition. Production registration
    # itself never activates a strategy.
    if denominator is None:
        manager.set_strategy(strategy_id, 20)
    definition = manager.transition_status(strategy_id, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(strategy_id, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    return manager.definition_for(strategy_id)


def test_strategy_identity_resolution_rejects_missing_malformed_and_conflicting_ids():
    from core.setup.strategy_key import resolve_strategy_id

    assert resolve_strategy_id(sid("a"), sid("a")) == sid("a")
    assert resolve_strategy_id(None, sid("a")) == sid("a")
    assert resolve_strategy_id(sid("a"), None) == sid("a")
    for candidate, context in (
        (None, None),
        ("LIMIT_RETEST", sid("a")),
        (sid("A"), sid("A")),
        (sid("a"), sid("b")),
    ):
        with pytest.raises(ValueError):
            resolve_strategy_id(candidate, context)


def test_decision_engine_rejects_candidate_identity_conflicting_with_context(tmp_path):
    from types import SimpleNamespace
    from core.market_state import MarketState
    from core.pipeline.pipeline_context import PipelineContext
    from core.setup.decision_engine import DecisionEngine
    from core.setup.setup_candidate import SetupCandidate

    manager = TradingPolicyManager(tmp_path / "policy.json")
    candidate_id = sid("b")
    register(manager, candidate_id)
    candidate = SetupCandidate(
        direction="BULLISH", entry=100, stop_loss=90, take_profit=500,
        risk_reward=40, confidence=100, score=100,
        trend=SimpleNamespace(direction="BULLISH"),
        regime=SimpleNamespace(score=100), strategy_id=candidate_id,
    )
    candidate.setup_id = "identity-conflict"
    context = PipelineContext(strategy_id=sid("a"))
    context.market = MarketState(symbol="BTCUSDT", timeframe="1m")
    context.trade_setups = [candidate]

    with patch("core.risk.trading_policy.trading_policy_manager", return_value=manager):
        engine = DecisionEngine()
        engine.analyze(context)
    assert context.decision.count() == 0
    assert "Strategy R:R Policy Unavailable" in engine.rejected[0].reasons


@pytest.mark.parametrize("denominator", range(1, 21))
def test_active_policy_supports_each_approved_0_5_n_value(denominator):
    policy = TradingPolicy(rr_denominator=denominator).validate()
    target = selected_target_price("BULLISH", 100, 90, policy)
    assert order_rr(100, 90, target) == pytest.approx(2 * denominator)
    assert risk_reward_allowed(2 * denominator, policy=policy)
    assert not risk_reward_allowed(2 * denominator - 0.01, policy=policy)


@pytest.mark.parametrize("kwargs", [
    {"rr_denominator": 0}, {"rr_denominator": 21},
    {"rr_denominator": 1.5}, {"rr_denominator": True},
    {"rr_numerator": 1.0}, {"rr_numerator": float("nan")},
])
def test_active_policy_rejects_invalid_ratio_components(kwargs):
    with pytest.raises(ValueError):
        TradingPolicy(**kwargs).validate()


def test_strategy_override_is_isolated_and_reset_returns_to_default(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    first, second = sid("a"), sid("b")
    register(manager, first)
    register(manager, second)
    assert manager.get(first).rr_denominator == 20
    assert manager.get(second).rr_denominator == 20
    manager.set_strategy(first, 4)
    assert manager.get(first).rr_denominator == 4
    assert manager.get(second).rr_denominator == 20
    manager.reset_strategy(first)
    assert manager.definition_for(first).status == "PAPER_READY"
    assert manager.get(first).rr_denominator == 20


def test_invalid_or_missing_strategy_id_fails_closed(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    register(manager, sid("c"))
    for invalid in (None, "", "LIMIT_RETEST", sid("A")):
        with pytest.raises(ValueError):
            manager.get(invalid)


def test_legacy_range_is_preserved_without_target_inference(tmp_path):
    from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
    path = tmp_path / "legacy.json"
    original = b'{"global":{"min_rr":1.0,"max_rr":20.0},"instruments":{}}\n'
    path.write_bytes(original)
    manager = TradingPolicyManager(path)
    definition = manager.register_definition(
        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID, name="Built-in",
        strategy_version="1.0.0", symbols=["BTCUSDT"], timeframes=["1m"],
        status="CONFIGURATION_REQUIRED")
    assert definition.status == "CONFIGURATION_REQUIRED"
    with pytest.raises(ValueError, match="explicit strategy R:R"):
        manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
    manager.set_strategy(INSTITUTIONAL_PIPELINE_STRATEGY_ID, 7)
    definition = manager.definition_for(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
    definition = manager.transition_status(INSTITUTIONAL_PIPELINE_STRATEGY_ID, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(INSTITUTIONAL_PIPELINE_STRATEGY_ID, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["schema_version"] == 5
    assert stored["strategies"][INSTITUTIONAL_PIPELINE_STRATEGY_ID]["rr_denominator"] == 7
    assert stored["global_default"]["rr_denominator"] == 20
    assert stored["legacy_evidence"]["original_bytes_base64"]
    assert manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID).rr_denominator == 7


def test_new_strategy_registration_uses_approved_default_even_with_legacy_evidence(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"global": {"min_rr": 6, "max_rr": 20},
                                "instruments": {}}), encoding="utf-8")
    manager = TradingPolicyManager(path)
    definition = manager.register_definition(
        strategy_id=sid("d"), name="New strategy", strategy_version="1.0.0",
        symbols=["BTCUSDT"], timeframes=["1m"], status="CONFIGURATION_REQUIRED")
    assert definition.policy_version == 1
    assert manager.get(sid("d")).rr_denominator == 20
    snapshot = manager.snapshot()
    assert snapshot["definitions"][sid("d")]["policy_source"] == "GLOBAL_DEFAULT"
    assert sid("d") not in snapshot["strategies"]
    definition = manager.transition_status(sid("d"), "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(sid("d"), "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    assert manager.capture(sid("d"), "BTCUSDT", "1m").policy.rr_denominator == 20
    manager.set_strategy(sid("d"), 8)
    assert manager.get(sid("d")).rr_denominator == 8
    manager.reset_strategy(sid("d"))
    assert manager.get(sid("d")).rr_denominator == 20


def test_global_default_eligibility_persists_but_schema_four_is_not_inferred(tmp_path):
    path = tmp_path / "policy.json"
    manager = TradingPolicyManager(path)
    manager.register_definition(
        strategy_id=sid("a"), name="Default eligible", strategy_version="1.0.0",
        symbols=["BTCUSDT"], timeframes=["1m"], status="CONFIGURATION_REQUIRED")
    assert TradingPolicyManager(path).get(sid("a")).rr_denominator == 20

    legacy_schema = json.loads(path.read_text(encoding="utf-8"))
    legacy_schema["schema_version"] = 4
    legacy_schema.pop("global_default_strategy_ids", None)
    path.write_text(json.dumps(legacy_schema), encoding="utf-8")
    reloaded = TradingPolicyManager(path)
    with pytest.raises(ValueError, match="explicit strategy R:R"):
        reloaded.get(sid("a"))


def test_strategy_id_selection_does_not_discard_legacy_global_management_terms(tmp_path):
    path = tmp_path / "legacy.json"
    legacy = {"global": {"min_rr": 6, "max_rr": 20,
                         "trailing_enabled": False,
                         "trailing_activation_r": 2.0,
                         "trailing_distance_r": 0.75,
                         "auto_exit_on_opposite_signal": False},
              "instruments": {}}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    manager = TradingPolicyManager(path)
    register(manager, sid("e"))
    manager.set_strategy(sid("e"), 3)
    active = manager.get(sid("e"))
    assert (active.rr_denominator, active.trailing_enabled,
            active.trailing_activation_r, active.trailing_distance_r,
            active.auto_exit_on_opposite_signal) == (3, False, 2.0, 0.75, False)


def test_legacy_instrument_management_requires_explicit_strategy_scoped_values(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"global": {}, "instruments": {
        "BTCUSD": {"trailing_enabled": False, "trailing_activation_r": 2.0,
                   "trailing_distance_r": 0.75,
                   "auto_exit_on_opposite_signal": False},
    }}), encoding="utf-8")
    manager = TradingPolicyManager(path)
    strategy_id = sid("f")
    definition = manager.register_definition(
        strategy_id=strategy_id, name="Test strategy", strategy_version="1.0.0",
        symbols=["BTCUSDT"], timeframes=["1m"], status="CONFIGURATION_REQUIRED",
        policy=TradingPolicy(rr_denominator=20, trailing_enabled=False,
            trailing_activation_r=2.0, trailing_distance_r=0.75,
            auto_exit_on_opposite_signal=False))
    definition = manager.transition_status(strategy_id, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(strategy_id, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    with pytest.raises(ValueError, match="explicit strategy-scoped values"):
        manager.set_strategy(sid("f"), 3)


def test_target_geometry_is_symmetric_and_uses_initial_stop_distance():
    policy = TradingPolicy(rr_denominator=5)
    assert selected_target_price("BULLISH", 100, 90, policy) == 200
    assert selected_target_price("BEARISH", 200, 210, policy) == 100


def test_risk_engine_uses_strategy_capture_for_target_and_order(tmp_path):
    from types import SimpleNamespace
    from core.market_state import MarketState
    from core.pipeline.pipeline_context import PipelineContext
    from core.risk.account_state import AccountState
    from core.risk.risk_engine import RiskEngine
    from core.setup.setup_candidate import SetupCandidate
    from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

    manager = TradingPolicyManager(tmp_path / "policy.json")
    strategy_id = INSTITUTIONAL_PIPELINE_STRATEGY_ID
    register(manager, strategy_id, denominator=5)
    context = PipelineContext()
    context.policy_capture = manager.capture(strategy_id, "BTCUSDT")
    context.market = MarketState(symbol="BTCUSDT", timeframe="1m")
    context.account = AccountState(starting_balance=10_000, balance=10_000,
                                   equity=10_000, peak_equity=10_000)
    context.execution_signal = SetupCandidate(
        direction="BULLISH", entry=100, stop_loss=90, take_profit=160,
        risk_reward=6, confidence=95, score=95,
        trend=SimpleNamespace(direction="BULLISH"),
        regime=SimpleNamespace(score=95), strategy_id=strategy_id,
    )

    with patch("core.risk.trading_policy._manager", manager):
        RiskEngine().analyze(context)
    assert context.order is not None
    assert context.order.strategy_id == strategy_id
    assert context.order.take_profit == 200
    assert context.order.risk_reward == pytest.approx(10)


def test_risk_engine_rejects_candidate_identity_conflicting_with_context(tmp_path):
    from types import SimpleNamespace
    from core.market_state import MarketState
    from core.pipeline.pipeline_context import PipelineContext
    from core.risk.account_state import AccountState
    from core.risk.risk_engine import RiskEngine
    from core.setup.setup_candidate import SetupCandidate

    manager = TradingPolicyManager(tmp_path / "policy.json")
    candidate_id = sid("b")
    register(manager, candidate_id)
    context = PipelineContext(strategy_id=sid("a"))
    context.market = MarketState(symbol="BTCUSDT", timeframe="1m")
    context.account = AccountState(starting_balance=10_000, balance=10_000,
                                   equity=10_000, peak_equity=10_000)
    context.execution_signal = SetupCandidate(
        direction="BULLISH", entry=100, stop_loss=90, take_profit=500,
        risk_reward=40, confidence=95, score=95,
        trend=SimpleNamespace(direction="BULLISH"),
        regime=SimpleNamespace(score=95), strategy_id=candidate_id,
    )

    with patch("core.risk.trading_policy.trading_policy_manager", return_value=manager):
        RiskEngine().analyze(context)
    assert context.order is None


def test_backtester_actual_entry_recalculates_target_and_costs_after_final_cap(tmp_path):
    from unittest.mock import patch
    from core.backtesting.trade_simulator import TradeSimulator
    from core.risk.account import Account
    from core.risk.order_intent import OrderIntent
    from core.risk.position_manager import PositionManager
    from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
    from backtesting.backtester import Backtester

    manager = TradingPolicyManager(tmp_path / "policy.json")
    register(manager, INSTITUTIONAL_PIPELINE_STRATEGY_ID, denominator=5)
    calls = []

    class Costs:
        def compute(self, position_value):
            calls.append(position_value)
            return (position_value / 100, position_value / 500)

    simulator = TradeSimulator(position_manager=PositionManager(
        max_allocation=1000, quantity_precision=2, min_quantity=0.01
    ))
    backtester = Backtester(None, None, simulator,
                            account=Account(starting_balance=10_000),
                            cost_spec=Costs())
    order = OrderIntent(
        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        direction="BULLISH", entry=100, stop_loss=90, take_profit=150,
        quantity=2, risk_amount=200, commission=4, slippage=2,
        valid=True, position_value=200,
    )

    with patch("core.risk.trading_policy._manager", manager):
        candidate = backtester._resize_for_actual_entry(order, 110)

    assert candidate.take_profit == 310
    assert candidate.quantity == pytest.approx(9.09)
    assert candidate.position_value == pytest.approx(999.9)
    assert calls == [pytest.approx(999.9)]
    assert candidate.commission == pytest.approx(9.999)
    assert candidate.slippage == pytest.approx(1.9998)
    assert order.entry == 100 and order.quantity == 2
    assert order.commission == 4 and order.slippage == 2

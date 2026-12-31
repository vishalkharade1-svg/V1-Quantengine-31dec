from unittest.mock import patch

import pytest

from config import risk_settings
from core.risk.paper_rr_floor import paper_reward_risk_floor_allowed
from core.risk.trading_policy import TradingPolicy
from tests import test_execution_lifecycle as lifecycle_fixtures
from tests import test_paper_runtime_h3_lifecycle as paper_fixtures
from core.pipeline.institutional_pipeline import InstitutionalPipeline
from core.pipeline.stage_observations import StageObservations


@pytest.mark.parametrize("rr,allowed", [
    (4.0, False), (5.99, False), (6.0, True), (8.0, True),
    (None, False), (float("nan"), False), (float("inf"), False),
])
def test_configured_paper_floor(rr, allowed):
    with patch.object(risk_settings, "TRADING_MIN_RISK_REWARD", 6.0):
        assert paper_reward_risk_floor_allowed(rr) is allowed


def test_invalid_configured_floor_fails_closed():
    with patch.object(risk_settings, "TRADING_MIN_RISK_REWARD", float("nan")):
        assert not paper_reward_risk_floor_allowed(10.0)


def test_risk_sizing_rejects_selected_paper_target_below_floor(caplog):
    pipeline, context = lifecycle_fixtures.TestEngineIdempotency()._world_once()
    context.add_candle(lifecycle_fixtures.touch_candle(1))
    pipeline.builder.analyze(context)
    pipeline.decision.analyze(context)
    pipeline.execution.analyze(context)
    assert context.execution_signal is not None
    context.paper_cost_capture = object()
    with patch.object(risk_settings, "TRADING_MIN_RISK_REWARD", 6.0), patch(
        "core.risk.trading_policy.policy_for_context",
        return_value=TradingPolicy(rr_denominator=2).validate(),
    ), caplog.at_level("INFO"):
        pipeline.risk.analyze(context)
    assert context.order is None
    assert pipeline.risk.last_rejection_reasons == ["CONFIGURED_PAPER_RR_FLOOR"]
    assert "ORDER_SKIPPED_CONFIGURED_RR_FLOOR" in caplog.text
    observer = InstitutionalPipeline.__new__(InstitutionalPipeline)
    observer.context = context
    observer.stage_observations = StageObservations()
    observer._observe_stage_completion(pipeline.risk, 1)
    assert observer.stage_observations.snapshot()[pipeline.risk.name]["reasons"] == {
        "CONFIGURED_PAPER_RR_FLOOR": 1
    }


def test_paper_runtime_refuses_below_floor_before_fill(tmp_path, caplog):
    manager = paper_fixtures.Manager()
    manager.policy = TradingPolicy(rr_denominator=2, trailing_enabled=False).validate()
    pipeline = paper_fixtures.Pipeline(paper_fixtures.make_order(target=140.0))
    runtime = paper_fixtures.PaperRuntime(
        pipeline.instrument, pipeline, lifecycle_store_path=tmp_path / "paper.sqlite3"
    )
    try:
        with patch.object(risk_settings, "TRADING_MIN_RISK_REWARD", 6.0), patch(
            "core.risk.trading_policy.trading_policy_manager", return_value=manager
        ), caplog.at_level("ERROR"):
            runtime.process_closed_candle(paper_fixtures.Candle(1000))
        assert runtime.current_trade is None
        assert pipeline.context.order_registry.get("H3-ORDER").status == paper_fixtures.REJECTED
        assert "ROUTE_BLOCKED_CONFIGURED_RR_FLOOR" in caplog.text
    finally:
        runtime.retire()

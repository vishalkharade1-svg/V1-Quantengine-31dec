"""Unit tests for the preregistered long-only/short-only pipeline-variant
direction filter (mechanism only -- no evidence claims).

The filter is absent by default: existing variant normalization output
(name + sorted keep_engines incl. core union) is byte-identical to the
pre-change shape, so scheduler fingerprints/dedup are unaffected.
"""
import pytest
from types import SimpleNamespace

from core.monitoring.research_backtest_service import (
    BacktestRequestError,
    ResearchBacktestService,
)
from core.pipeline.institutional_pipeline import InstitutionalPipeline
from core.pipeline.pipeline_context import PipelineContext
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
from core.setup.trade_setup_registry import TradeSetupRegistry


def _all_engines():
    return sorted(ResearchBacktestService._KNOWN_PIPELINE_ENGINES)


def test_normalize_without_direction_unchanged_shape():
    normalized = ResearchBacktestService._normalize_pipeline_variant(
        {"name": "base_full", "keep_engines": ["TrendEngine"]})
    assert set(normalized) == {"name", "keep_engines"}
    assert normalized["name"] == "base_full"
    for core in ResearchBacktestService._CORE_PIPELINE_ENGINES:
        assert core in normalized["keep_engines"]
    assert normalized["keep_engines"] == sorted(normalized["keep_engines"])


def test_normalize_with_direction_preserved():
    normalized = ResearchBacktestService._normalize_pipeline_variant(
        {"name": "base_full_long", "keep_engines": ["TrendEngine"],
         "direction": "BULLISH_ONLY"})
    assert normalized["direction"] == "BULLISH_ONLY"


def test_normalize_rejects_invalid_direction_and_extra_keys():
    with pytest.raises(BacktestRequestError):
        ResearchBacktestService._normalize_pipeline_variant(
            {"name": "x", "keep_engines": [], "direction": "SIDEWAYS"})
    with pytest.raises(BacktestRequestError):
        ResearchBacktestService._normalize_pipeline_variant(
            {"name": "x", "keep_engines": [], "bogus": 1})


def _pipeline_with_stub_decision():
    context = PipelineContext(strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID)
    pipeline = InstitutionalPipeline(context)
    decision = next(e for e in pipeline.engines if e.name == "DecisionEngine")

    def fake_analyze(ctx):
        registry = TradeSetupRegistry()
        registry.add(SimpleNamespace(direction="BULLISH", setup_id="bull-1"))
        registry.add(SimpleNamespace(direction="BEARISH", setup_id="bear-1"))
        decision.accepted = registry
        ctx.decision = registry

    decision.analyze = fake_analyze
    return pipeline, context, decision


def test_long_only_filter_keeps_bullish_and_records_rejection():
    pipeline, context, decision = _pipeline_with_stub_decision()
    ResearchBacktestService._apply_pipeline_variant(
        pipeline,
        {"name": "base_full_long", "keep_engines": _all_engines(),
         "direction": "BULLISH_ONLY"})
    decision.analyze(context)
    remaining = [s.direction for s in context.decision.all()]
    assert remaining == ["BULLISH"]
    reasons = [r for rej in decision.rejected for r in rej.reasons]
    assert "DIRECTION_FILTER" in reasons


def test_no_direction_leaves_decision_output_unchanged():
    pipeline, context, decision = _pipeline_with_stub_decision()
    ResearchBacktestService._apply_pipeline_variant(
        pipeline,
        {"name": "base_full", "keep_engines": _all_engines()})
    decision.analyze(context)
    remaining = sorted(s.direction for s in context.decision.all())
    assert remaining == ["BEARISH", "BULLISH"]
    assert decision.rejected == []

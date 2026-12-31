import unittest
from unittest.mock import patch

from core.events.candle_event import CandleEvent
from core.history.candle import Candle
from core.pipeline.institutional_pipeline import InstitutionalPipeline
from core.pipeline.pipeline_context import PipelineContext
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
from core.setup.trade_setup_builder import TradeSetupBuilder
from core.setup.decision_engine import DecisionEngine
from core.execution.execution_engine import ExecutionEngine
from core.risk.risk_engine import RiskEngine
from core.runtime.paper_entry_gate import PaperStrategyEvaluationGate


class TestPaperStrategyEvaluationGate(unittest.TestCase):
    def test_gate_is_process_local_and_strategy_scoped(self):
        gate = PaperStrategyEvaluationGate()
        strategy_a = INSTITUTIONAL_PIPELINE_STRATEGY_ID
        strategy_b = "quantengine.test.strategy-b"
        self.assertFalse(gate.is_running(strategy_a))
        self.assertFalse(gate.is_running(strategy_b))
        self.assertTrue(gate.start(strategy_a))
        self.assertTrue(gate.is_running(strategy_a))
        self.assertFalse(gate.is_running(strategy_b))
        self.assertFalse(gate.stop(strategy_a))
        self.assertFalse(gate.is_running(strategy_a))

    def test_stopped_pipeline_updates_features_but_skips_decision_stages(self):
        context = PipelineContext()
        context.strategy_evaluation_enabled = False
        pipeline = InstitutionalPipeline(context)
        strategy_stages = (TradeSetupBuilder, DecisionEngine, ExecutionEngine, RiskEngine)
        candle = Candle(timestamp=1, open=100, high=101, low=99, close=100, volume=1)

        with patch.object(pipeline.indicators, "update",
                          wraps=pipeline.indicators.update) as indicator_update:
            patched = []
            processors = []
            for stage in strategy_stages:
                validator = patch.object(stage, "validate", return_value=True)
                processor = patch.object(stage, "process")
                patched.append(validator)
                validator.start()
                patched.append(processor)
                processors.append(processor.start())
            try:
                pipeline.on_candle(CandleEvent(
                    candle=candle, symbol="BTCUSDT", timeframe="1m"))
                self.assertEqual(context.candle_count, 1)
                self.assertEqual(context.latest_candle, candle)
                indicator_update.assert_called_once()
                for processor in processors:
                    processor.assert_not_called()
                paused = pipeline.stage_observations.snapshot()
                for stage in strategy_stages:
                    self.assertEqual(paused[stage.__name__]["paused"], 1)
                    self.assertEqual(paused[stage.__name__]["completed"], 0)

                context.strategy_evaluation_enabled = True
                next_candle = Candle(
                    timestamp=2, open=100, high=102, low=99, close=101, volume=1)
                pipeline.on_candle(CandleEvent(
                    candle=next_candle, symbol="BTCUSDT", timeframe="1m"))
                for processor in processors:
                    processor.assert_called_once()
                observed = pipeline.stage_observations.snapshot()
                for stage in strategy_stages:
                    self.assertEqual(observed[stage.__name__]["completed"], 1)
                    self.assertEqual(observed[stage.__name__]["last_candle_timestamp"], 2)
            finally:
                for item in reversed(patched):
                    item.stop()


if __name__ == "__main__":
    unittest.main()

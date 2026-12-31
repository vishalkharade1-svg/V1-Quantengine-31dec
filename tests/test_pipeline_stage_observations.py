import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.events.candle_event import CandleEvent
from core.history.candle import Candle
from core.pipeline.institutional_pipeline import InstitutionalPipeline
from core.pipeline.pipeline_context import PipelineContext
from core.setup.decision_engine import DecisionEngine
from core.setup.setup_rejection import SetupRejection
from core.risk.risk_engine import RiskEngine
from core.runtime.execution_port import PaperExecutionAdapter


class PipelineStageObservationTests(unittest.TestCase):
    def test_completed_decision_and_risk_outputs_are_counted_per_call(self):
        context = PipelineContext()
        pipeline = InstitutionalPipeline(context)
        decision, risk = DecisionEngine(), RiskEngine()
        pipeline.engines = [decision, risk]

        def decide(_context):
            decision.accepted.add(object())
            decision.rejected.append(SetupRejection(reasons=["example rejection"]))

        def size(ctx):
            ctx.orders = [object()]

        candle = Candle(timestamp=60, open=100, high=101, low=99, close=100, volume=1)
        with patch.object(decision, "validate", return_value=True), \
             patch.object(risk, "validate", return_value=True), \
             patch.object(decision, "process", side_effect=decide), \
             patch.object(risk, "process", side_effect=size):
            pipeline.on_candle(CandleEvent(candle=candle, symbol="TEST", timeframe="1m"))
        rows = pipeline.stage_observations.snapshot()
        self.assertEqual(rows["DecisionEngine"]["accepted_candidates"], 1)
        self.assertEqual(rows["DecisionEngine"]["rejected_candidates"], 1)
        self.assertEqual(rows["DecisionEngine"]["reasons"], {"example rejection": 1})
        self.assertEqual(rows["RiskEngine"]["risk_intents"], 1)

    def test_stage_exception_is_recorded_and_propagated(self):
        pipeline = InstitutionalPipeline(PipelineContext())
        stage = DecisionEngine()
        pipeline.engines = [stage]
        candle = Candle(timestamp=60, open=100, high=101, low=99, close=100, volume=1)
        with patch.object(stage, "validate", return_value=True), \
             patch.object(stage, "process", side_effect=ValueError("stage failed")):
            with self.assertRaisesRegex(ValueError, "stage failed"):
                pipeline.on_candle(CandleEvent(candle=candle, symbol="TEST", timeframe="1m"))
        self.assertEqual(pipeline.stage_observations.snapshot()["DecisionEngine"]["failed"], 1)

    def test_workstation_distinguishes_adapter_calls_and_simulator_state(self):
        from core.monitoring.paper_workstation import _paper_stage_observations
        pipeline = InstitutionalPipeline(PipelineContext())
        port = PaperExecutionAdapter()
        broker = SimpleNamespace(dry_run=True, executor=port, _pipeline=pipeline,
            _simulator=SimpleNamespace(current_trade=object(), registry=SimpleNamespace(count=lambda: 2)))
        engine = SimpleNamespace(_runtimes={"test": SimpleNamespace(symbol="TEST", _engine=broker)})
        row = _paper_stage_observations(engine)[0]
        self.assertEqual(row["paper_adapter_calls"], 0)
        self.assertTrue(row["simulator_open_position"])
        self.assertEqual(row["simulator_closed_trades"], 2)
        broker.dry_run = False
        self.assertIsNone(_paper_stage_observations(engine)[0]["simulator_closed_trades"])

    def test_workstation_reports_policy_floor_discrepancy_without_mutating_policy(self):
        from core.monitoring.paper_workstation import _paper_stage_observations
        from config import risk_settings
        pipeline = InstitutionalPipeline(PipelineContext())
        broker = SimpleNamespace(dry_run=True, executor=PaperExecutionAdapter(), _pipeline=pipeline)
        engine = SimpleNamespace(_runtimes={"test": SimpleNamespace(symbol="TEST", _engine=broker)})
        selected = SimpleNamespace(effective_reward_risk=4.0)
        with patch("core.risk.trading_policy.trading_policy", return_value=selected), \
             patch.object(risk_settings, "TRADING_MIN_RISK_REWARD", 6.0):
            row = _paper_stage_observations(engine)[0]
        self.assertEqual(row["rr_floor_status"], "BELOW_CONFIGURED_FLOOR")
        self.assertEqual(selected.effective_reward_risk, 4.0)

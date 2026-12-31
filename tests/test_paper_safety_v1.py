"""Paper-trading safety invariants (static + runtime checks).

Verifies the structural guarantees the V1 mandate requires: live
execution defaults off, the paper package contains no exchange
order-submission path, and RiskEngine/DecisionEngine remain in the
canonical pipeline. These are unit tests — not genuine-data evidence.
"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class PaperSafetyTests(unittest.TestCase):
    def test_live_defaults_fail_closed(self):
        from config.settings import settings

        self.assertFalse(settings.LIVE_MODE)
        self.assertFalse(settings.ALLOW_LIVE)
        self.assertFalse(settings.LIVE_EXECUTE)
        self.assertTrue(str(settings.EXECUTION_MODE or "PAPER").upper() in ("PAPER", ""))

    def test_paper_package_has_no_order_submission_path(self):
        forbidden = ("place_order", "submit_order", "create_order", "/v2/orders")
        root = REPO / "core" / "paper_trading"
        for path in sorted(root.glob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            for token in forbidden:
                self.assertNotIn(
                    token, text,
                    f"{path.name} contains order-submission token {token!r}")

    def test_risk_and_decision_engines_present(self):
        from core.pipeline.institutional_pipeline import InstitutionalPipeline
        from core.pipeline.pipeline_context import PipelineContext

        pipeline = InstitutionalPipeline(PipelineContext())
        names = {engine.name for engine in pipeline.engines}
        self.assertIn("RiskEngine", names)
        self.assertIn("DecisionEngine", names)
        self.assertIn("ExecutionEngine", names)
        self.assertIn("TradeSetupBuilder", names)

    def test_paper_engine_is_paper_only_by_construction(self):
        from core.paper_trading.paper_trading_engine import PaperTradingEngine

        engine = PaperTradingEngine.__init__.__code__
        # The engine constructor must not require exchange credentials:
        # DELTA_API_KEY/SECRET are not constructor parameters.
        self.assertNotIn("api_key", engine.co_varnames)
        self.assertNotIn("api_secret", engine.co_varnames)


if __name__ == "__main__":
    unittest.main()

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from config import risk_settings
from core.monitoring.research_backtest_service import BacktestRequestError, ResearchBacktestService
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
from tests.test_local_diagnostic_backtest_service import _PolicyManager, _dataset


class ResearchReplayProvenanceTests(unittest.TestCase):
    def test_descending_source_is_replayed_chronologically_without_rewriting(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            data.mkdir()
            _dataset(data)
            path = data / "sample.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["raw"].reverse()
            original = json.dumps(payload).encode("utf-8")
            path.write_bytes(original)
            digest = hashlib.sha256(original).hexdigest()
            seen = []

            def runner(dataset, start, end):
                seen.extend(row["time"] for row in dataset["payload"]["raw"])
                return {"metrics": {"processed_bars": len(seen)}, "trades": [],
                        "equity_curve": [], "detail_available": True}

            service = ResearchBacktestService(state_root=root / "state", data_root=data,
                                             policy_manager=_PolicyManager(), runner=runner)
            try:
                job = service.submit(strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=digest, start_timestamp=1700000000, end_timestamp=1700000180)
                deadline = time.monotonic() + 5
                while service.get(job["job_id"])["status"] in ("PENDING", "RUNNING"):
                    if time.monotonic() > deadline:
                        self.fail("replay did not finish")
                    time.sleep(.01)
                report = service.get_results(job["job_id"])
                self.assertEqual(seen, sorted(seen))
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(report["configuration_binding"], "ARTIFACT_AND_JOB")
                self.assertEqual(report["run_configuration"]["dataset_source_order"], "DESCENDING")
                self.assertEqual(report["run_configuration"]["execution_model"], "INJECTED_RUNNER")
                service._jobs[job["job_id"]]["execution_assumptions"]["starting_balance"] += 1
                self.assertIsNone(service.get_results(job["job_id"]))
            finally:
                service.shutdown()

    def test_mixed_order_is_rejected(self):
        payload = {"schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT", "timeframe": "1m",
                   "raw": [{"time": t} for t in (1700000000, 1700000120, 1700000060)]}
        with self.assertRaisesRegex(BacktestRequestError, "consistent order"):
            ResearchBacktestService._parse_dataset_content(Path("test.json"),
                json.dumps(payload).encode(), "a" * 64, 100)

    def test_replay_components_use_captured_costs_and_balance(self):
        with patch.object(risk_settings, "COMMISSION_PER_TRADE", 2.0), \
             patch.object(risk_settings, "COMMISSION_RATE", .001), \
             patch.object(risk_settings, "SLIPPAGE_BPS", 3.0), \
             patch.object(risk_settings, "STARTING_BALANCE", 12345.0):
            assumptions = ResearchBacktestService.execution_assumptions()
        simulator, account, costs = ResearchBacktestService._replay_components(assumptions)
        self.assertEqual(account.state.starting_balance, 12345)
        self.assertEqual(costs.compute(1000), (3.0, 0.6))
        self.assertEqual(simulator.tick_size, assumptions["tick_size"])
        self.assertEqual(assumptions["cost_provenance"], "CONFIGURED_SIMULATION")


if __name__ == "__main__":
    unittest.main()

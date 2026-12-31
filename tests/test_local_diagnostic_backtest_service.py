"""Isolated contract tests for the local diagnostic backtest service."""

import hashlib
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from core.monitoring.research_backtest_service import (
    BacktestPolicyUnavailable,
    BacktestRequestError,
    ResearchBacktestService,
)
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


class _PolicyManager:
    def __init__(self, *, available=True):
        self._lock = threading.RLock()
        self.available = available
        self.definition = SimpleNamespace(
            policy_version=4, strategy_version="1.0.0", status="PAPER_READY",
            symbols=("BTCUSDT",), timeframes=("1m",),
        )
        from core.risk.trading_policy import TradingPolicy
        self.policy = TradingPolicy(rr_denominator=20)

    def get(self, _strategy_id):
        if not self.available:
            raise ValueError("no explicit policy")
        return self.policy

    def definition_for(self, _strategy_id):
        if not self.available:
            raise ValueError("no strategy definition")
        return self.definition


def _dataset(root):
    rows = [
        {"time": stamp, "open": 100 + n, "high": 102 + n,
         "low": 99 + n, "close": 101 + n, "volume": 1}
        for n, stamp in enumerate((1_700_000_000, 1_700_000_060, 1_700_000_120))
    ]
    payload = {"schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
               "timeframe": "1m", "raw": rows}
    path = root / "sample.json"
    content = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


class TestResearchBacktestService(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.data = root / "data"
        self.data.mkdir()
        self.state = root / "state"
        self.digest = _dataset(self.data)
        self.manager = _PolicyManager()
        self.runs = []

        def runner(dataset, start, end):
            self.runs.append((dataset["sha256"], start, end,
                              dataset["payload"]["raw"]))
            return {"processed_bars": 3, "net_profit": 0.0}

        self.service = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=runner,
        )

    def tearDown(self):
        self.service.shutdown()
        self.temp.cleanup()

    def _wait(self, job_id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = self.service.get(job_id)
            if job["status"] not in {"PENDING", "RUNNING"}:
                return job
            time.sleep(0.01)
        self.fail("diagnostic job did not reach a terminal state")

    def test_holdout_training_pair_is_resolved_for_candidate_timeframe(self):
        candidate = {"timeframe": "5m", "dataset_sha256": "a" * 64}
        campaign = {"generation_config": {"dataset_validation": {
            "dataset_sha256": "b" * 64,
            "opportunity_sha256": "c" * 64,
            "timeframe_sources": {
                "1m": {"dataset_sha256": "b" * 64,
                       "opportunity_sha256": "c" * 64},
                "5m": {"dataset_sha256": "a" * 64,
                       "opportunity_sha256": "d" * 64},
            },
        }}}
        self.assertEqual(
            self.service._candidate_training_source_pair(candidate, campaign),
            ("a" * 64, "d" * 64),
        )
        candidate["dataset_sha256"] = "e" * 64
        with self.assertRaisesRegex(BacktestRequestError, "does not match"):
            self.service._candidate_training_source_pair(candidate, campaign)

    def test_hash_bound_job_completes_and_persists_diagnostic_label(self):
        job = self.service.submit(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        completed = self._wait(job["job_id"])
        self.assertEqual(completed["status"], "COMPLETED")
        self.assertEqual(completed["classification"],
                         "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE")
        self.assertEqual(completed["selected_rr"], "0.5:20")
        self.assertEqual(completed["metrics"]["processed_bars"], 3)
        self.assertEqual(len(self.runs), 1)
        restored = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: {},
        )
        try:
            self.assertEqual(restored.get(job["job_id"])["status"], "COMPLETED")
            self.assertIsNone(restored.get_results(job["job_id"]))
        finally:
            restored.shutdown()

    def test_synchronous_runtime_dataset_gate_requires_active_admission(self):
        dataset = {
            "sha256": self.digest,
            "symbol": "BTCUSDT",
            "timeframe": "1m",
            "timestamps": [1_700_000_000, 1_700_000_060, 1_700_000_120],
            "timing_provenance": {
                "source": "LIVE_PROVIDER",
                "provider": "DELTA_PUBLIC_REST",
                "publication_evidence": True,
                "archive_reference": "sha256:" + "a" * 64,
                "runtime_admission_id": "missing-admission",
            },
        }
        with self.assertRaisesRegex(
                BacktestRequestError,
                "runtime-derived research dataset requires a matching active admission"):
            self.service._require_runtime_dataset_admission(dataset)

    def test_dataset_catalogue_reports_runtime_admission_as_currently_blocked(self):
        path = self.data / "sample.provenance.json"
        path.write_text(json.dumps({
            "source": "LIVE_PROVIDER",
            "provider": "DELTA_PUBLIC_REST",
            "publication_evidence": True,
            "timing_class": "CLASS_A_POINT_IN_TIME_VERIFIED",
            "archive_reference": "sha256:" + "a" * 64,
            "runtime_admission_id": "missing-admission",
        }), encoding="utf-8")
        row = next(item for item in self.service.list_datasets()
                   if item["sha256"] == self.digest)
        self.assertEqual(row["data_timing_class"], "CLASS_A_POINT_IN_TIME_VERIFIED")
        self.assertEqual(row["runtime_admission_status"], "BLOCKED")
        self.assertIn("unknown", row["runtime_admission_reason"])

    def test_ranking_retains_failed_and_metric_only_jobs(self):
        completed = self.service.submit(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        self._wait(completed["job_id"])
        failed_id = str(uuid4())
        with self.service._lock:
            self.service._jobs[failed_id] = {
                "job_id": failed_id, "status": "FAILED",
                "failure_code": "diagnostic_worker_start_failed",
                "created_at": "9999-01-01T00:00:00+00:00",
                "dataset_sha256": self.digest,
                "dataset_status": "UNVERIFIED_LOCAL_CACHE",
            }
        ranking = self.service.research_ranking()
        self.assertEqual(ranking["candidate_count"], 2)
        failed = next(item for item in ranking["candidates"]
                      if item["candidate_id"] == failed_id)
        report = next(item for item in ranking["candidates"]
                      if item["candidate_id"] == completed["job_id"])
        self.assertEqual(failed["execution_status"], "FAILED")
        self.assertEqual(failed["failure_code"], "diagnostic_worker_start_failed")
        self.assertIsNone(failed["rank"])
        self.assertEqual(report["execution_status"], "COMPLETED")
        self.assertEqual(report["metrics"]["processed_bars"], 3)
        self.assertEqual(report["source_result_sha256"],
                         self.service.get(completed["job_id"])["result_sha256"])
        self.assertEqual(
            self.service._provenance_label("UNVERIFIED_LOCAL_CACHE"), "UNVERIFIED")
        self.assertEqual(self.service._provenance_label(None), "MISSING")
        self.assertIsNone(report["trade_detail_sha256"])
        self.assertTrue(any("closed-trade detail is unavailable" in reason
                            for reason in report["rejection_reasons"]))

    def test_ranking_evidence_producer_maps_suite_diagnostics_honestly(self):
        suite = {
            "periods": [
                {"holdout_dataset_sha256": "d" * 64,
                 "candidate_metrics": {"net_profit": 10.0},
                 "descriptive_regime_summary": {"groups": [
                     {"label": "UP_TREND_TRAILING_20_BAR_MOVE_GE_1_ATR",
                      "candidate_metrics": {"total_R": 3.0}}]},
                 "hypothetical_cost_sensitivity": {"scenarios": [
                     {"round_trip_cost_burden_R_per_settled_fill": 0.0,
                      "candidate": {"net_total_R": 5.0}},
                     {"round_trip_cost_burden_R_per_settled_fill": 0.25,
                      "candidate": {"net_total_R": 4.0}}]}},
                {"holdout_dataset_sha256": "e" * 64,
                 "candidate_metrics": {"net_profit": 20.0},
                 "descriptive_regime_summary": {"groups": [
                     {"label": "RANGE_OR_WEAK_TREND_TRAILING_20_BAR_MOVE_WITHIN_1_ATR",
                      "candidate_metrics": {"total_R": 1.0}}]},
                 "hypothetical_cost_sensitivity": {"scenarios": [
                     {"round_trip_cost_burden_R_per_settled_fill": 0.0,
                      "candidate": {"net_total_R": 7.0}},
                     {"round_trip_cost_burden_R_per_settled_fill": 0.25,
                      "candidate": {"net_total_R": 6.0}}]}},
            ],
            "parameter_neighbourhood": {"neighbours": [
                {"variation_id": "VSEL", "role": "SELECTED",
                 "periods": [{"metrics": {"total_R": 99.0}}]},
                {"variation_id": "VN1", "role": "rr",
                 "periods": [{"metrics": {"total_R": 1.5}},
                             {"metrics": {"total_R": 2.5}}]},
            ]},
        }
        original = self.service.read_research_report
        self.service.read_research_report = lambda sha: suite
        try:
            evidence = self.service._robustness_evidence_from_validation(
                {"dataset_sha256": "a" * 64},
                {"metrics": {"validation_report_sha256": "c" * 64,
                             "outcome_independence": "NOT_CERTIFIED"}},
            )
        finally:
            self.service.read_research_report = original
        self.assertEqual(evidence["dataset_sha256"], "a" * 64)
        self.assertEqual(evidence["oos_net_returns"], [10.0, 20.0])
        self.assertEqual(evidence["oos_period_ids"], ["d" * 64, "e" * 64])
        self.assertEqual(evidence["parameter_neighbourhood_returns"], [4.0])
        self.assertEqual(evidence["parameter_neighbourhood_ids"], ["VN1"])
        self.assertEqual(evidence["regime_returns"], [3.0, 1.0])
        self.assertEqual(evidence["cost_sensitivity_returns"], [6.0, 5.0])
        self.assertEqual(evidence["outcome_independence"], "NOT_CERTIFIED")
        self.assertIs(evidence["confirmatory_independence"], False)

    def test_research_cost_assumptions_are_captured_without_changing_policy(self):
        job = self.service.submit(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
            execution_cost_overrides={"commission_rate": 0.001,
                                      "slippage_bps": 5.0},
        )
        self._wait(job["job_id"])
        completed = self.service.get(job["job_id"])
        self.assertEqual(completed["execution_assumptions"]["commission_rate"], 0.001)
        self.assertEqual(completed["execution_assumptions"]["slippage_bps"], 5.0)
        self.assertEqual(completed["execution_assumptions"]["cost_provenance"],
                         "USER_ASSUMED_NOT_VENUE_VERIFIED")
        self.assertEqual(completed["execution_assumptions"]["cost_application"],
                         "NOTIONAL_COST_SPEC")
        artifact = json.loads((self.service._results_root /
                               (job["job_id"] + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(artifact["run_configuration"]["execution_assumptions"],
                         completed["execution_assumptions"])
        self.assertEqual(self.manager.policy.rr_denominator, 20)

    def test_research_cost_assumptions_reject_invalid_or_unbounded_values(self):
        for costs in ({"commission_rate": True},
                      {"commission_rate": float("nan")},
                      {"commission_rate": 10 ** 10_000},
                      {"commission_rate": -0.1},
                      {"commission_rate": 1.1},
                      {"funding_rate": 0.01}):
            with self.subTest(costs=costs), self.assertRaises(BacktestRequestError):
                self.service.submit(
                    strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                    end_timestamp=1_700_000_180,
                    execution_cost_overrides=costs,
                )
        self.assertEqual(self.service.recent(), [])

    def test_backtest_opportunity_derivation_is_explicit_bound_and_not_market_provenance(self):
        job_id = str(uuid4())
        job = {
            "job_id": job_id, "status": "COMPLETED", "detail_available": True,
            "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
            "analysis_type": "SINGLE_REPLAY_DIAGNOSTIC",
            "execution_model": "CANONICAL_BACKTESTER",
            "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            "dataset_sha256": self.digest,
            "dataset_status": "UNVERIFIED_LOCAL_CACHE",
            "symbol": "BTCUSDT", "timeframe": "1m",
            "start_timestamp": 1_700_000_000,
            "end_timestamp_exclusive": 1_700_000_180,
            "execution_assumptions": self.service.execution_assumptions(),
            "software_environment": self.service._software_environment_identity(),
        }
        result_hash = self.service._save_result_artifact(
            job_id,
            {"analysis_type": "SINGLE_REPLAY_DIAGNOSTIC",
             "metrics": {"closed_trades": 1}, "trades": [{
                 "trade_id": "BT-TRADE-1", "symbol": "BTCUSDT",
                 "direction": "BULLISH", "entry_time": 1_700_000_060,
                 "entry": 101.0, "initial_stop_loss": 100.0,
                 "take_profit": 103.0, "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
             }], "equity_curve": [], "detail_available": True},
            run_configuration=self.service._run_configuration(job),
        )
        job["result_sha256"] = result_hash
        with self.service._lock:
            self.service._jobs[job_id] = job
        archive = self.service.derive_opportunity_archive_from_backtest(job_id)
        stored = self.service._opportunity_store.read(archive["sha256"])
        record = stored["records"][0]
        self.assertEqual(record.provenance, "BACKTEST")
        self.assertEqual(record.setup["bar"], 1)
        self.assertEqual(record.setup["risk_reward"], 2.0)
        self.assertEqual(record.trade["trade_id"], "BT-TRADE-1")
        self.assertEqual(stored["payload"]["events"], [])
        self.assertEqual(archive["derived_from"]["source_job_id"], job_id)
        self.assertEqual(archive["derived_from"]["source_result_sha256"], result_hash)
        self.assertEqual(archive["derived_from"]["classification"],
                         "BACKTEST_DERIVED_CONDITIONAL_POPULATION_NOT_MARKET_EVENTS")
        catalog_row = next(row for row in self.service.opportunity_archives()
                           if row["sha256"] == archive["sha256"])
        self.assertEqual(catalog_row["declared_derivation"]["source_job_id"], job_id)

    def test_corrupt_holdout_reservation_history_blocks_new_research_use(self):
        path = self.service._holdout_reservations_path
        path.write_bytes(b'{"schema":"partial"')
        with self.assertRaisesRegex(BacktestRequestError,
                                    "holdout reservation history is truncated"):
            self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        self.assertEqual(self.service.recent(), [])
        self.assertEqual(self.runs, [])

    def test_descriptive_regime_buckets_use_only_candles_through_decision_bar(self):
        closes = ([100.0 + index for index in range(21)]
                  + [120.0 - index for index in range(21)]
                  + [100.0] * 21)
        candles = [SimpleNamespace(open=value, high=value + 1.0,
                                   low=value - 1.0, close=value)
                   for value in closes]

        def outcome(decision_bar):
            return SimpleNamespace(
                decision_bar=decision_bar, result="WIN", pnl=1.0, r=1.0,
                exit_bar=decision_bar + 1, filled=True, bars_to_entry=1,
                bars_in_trade=1, mae=0.0, mfe=1.0,
            )

        candidate = [outcome(20), outcome(41), outcome(62)]
        baseline = [outcome(20), outcome(41), outcome(62)]
        summary = ResearchBacktestService._descriptive_regime_summary(
            candles, candidate, baseline,
        )
        labels = {item["label"]: item for item in summary["groups"]}
        self.assertEqual(summary["classified_outcome_count"], 6)
        self.assertEqual(summary["unclassified_outcome_count"], 0)
        self.assertEqual(labels[
            "UP_TREND_TRAILING_20_BAR_MOVE_GE_1_ATR"]["candidate_outcomes"], 1)
        self.assertEqual(labels[
            "DOWN_TREND_TRAILING_20_BAR_MOVE_LE_MINUS_1_ATR"]["candidate_outcomes"], 1)
        self.assertEqual(labels[
            "RANGE_OR_WEAK_TREND_TRAILING_20_BAR_MOVE_WITHIN_1_ATR"]["candidate_outcomes"], 1)
        altered_future = list(candles)
        altered_future[21:] = [SimpleNamespace(open=999.0, high=1000.0,
                                                low=998.0, close=999.0)
                               for _ in altered_future[21:]]
        up_only = ResearchBacktestService._descriptive_regime_summary(
            altered_future, [outcome(20)], [outcome(20)],
        )
        self.assertEqual(up_only["groups"][0]["label"],
                         "UP_TREND_TRAILING_20_BAR_MOVE_GE_1_ATR")

    def test_hypothetical_cost_stress_is_explicit_in_R_and_never_venue_economics(self):
        def outcome(result, value, index):
            return SimpleNamespace(
                filled=True, result=result, r=value, pnl=value,
                exit_bar=index + 1, decision_bar=index,
            )

        candidate = [outcome("WIN", 1.0, 0), outcome("LOSS", -0.2, 2)]
        baseline = [outcome("WIN", 0.5, 0), outcome("LOSS", -0.4, 2)]
        report = ResearchBacktestService._hypothetical_cost_sensitivity(
            candidate, baseline,
        )
        self.assertEqual(
            report["classification"],
            "HYPOTHETICAL_COST_BURDEN_STRESS_NOT_VENUE_ECONOMICS",
        )
        self.assertFalse(report["actual_venue_costs_applied"])
        self.assertFalse(report["performance_claim_allowed"])
        self.assertEqual(len(report["scenarios"]), 4)
        zero, stress = report["scenarios"][0], report["scenarios"][3]
        self.assertEqual(zero["candidate"]["net_expectancy_R"], 0.4)
        self.assertAlmostEqual(stress["candidate"]["net_expectancy_R"], 0.15)
        self.assertEqual(stress["candidate_minus_baseline_expectancy_R"], 0.35)
        self.assertIsNone(
            ResearchBacktestService._hypothetical_cost_sensitivity(
                [outcome("WIN", 1.0, 0)], [outcome("WIN", 0.5, 0)],
            )["scenarios"][0]["candidate"]["profit_factor"]
        )

    def test_replay_source_change_blocks_job_before_research_runner(self):
        # Hold the queued job so the declared source fingerprint can be
        # changed deterministically before the worker's execution guard runs.
        with patch.object(self.service, "_schedule_workers_locked"):
            job = self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        captured = job["software_environment"]["replay_source_sha256"]
        self.assertIsInstance(captured, str)
        with patch.object(
            self.service, "execution_environment_source_digest",
            return_value="0" * 64 if captured != "0" * 64 else "1" * 64,
        ):
            self.service._run_job(job["job_id"])
        blocked = self.service.get(job["job_id"])
        self.assertEqual(blocked["status"], "FAILED")
        self.assertEqual(blocked["failure_code"], "replay_source_changed")
        self.assertEqual(self.runs, [])

    def test_pending_job_resumes_after_service_restart(self):
        with patch.object(self.service, "_schedule_workers_locked"):
            queued = self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        resumed_runs = []
        restored = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager,
            runner=lambda dataset, start, end: resumed_runs.append(
                (dataset["sha256"], start, end)
            ) or {"processed_bars": 3, "net_profit": 0.0},
        )
        try:
            deadline = time.monotonic() + 3
            recovered = restored.get(queued["job_id"])
            while recovered["status"] in {"PENDING", "RUNNING"} and time.monotonic() < deadline:
                time.sleep(0.01)
                recovered = restored.get(queued["job_id"])
            self.assertEqual(recovered["status"], "COMPLETED")
            self.assertEqual(len(resumed_runs), 1)
            self.assertEqual(resumed_runs[0][0], self.digest)
        finally:
            restored.shutdown()

    def test_terminal_job_eviction_archives_metadata_and_keeps_result_artifact(self):
        import core.monitoring.research_backtest_service as service_module

        job_id = str(uuid4())
        job = {
            "job_id": job_id, "status": "COMPLETED", "detail_available": True,
            "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
            "analysis_type": "SINGLE_REPLAY_DIAGNOSTIC",
            "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            "dataset_sha256": self.digest, "start_timestamp": 1_700_000_000,
            "end_timestamp_exclusive": 1_700_000_180,
            "created_at": "2026-12-20T00:00:00+00:00",
            "execution_assumptions": {}, "software_environment": {},
            "metrics": {"processed_bars": 3},
        }
        result_digest = self.service._save_result_artifact(
            job_id, {"metrics": job["metrics"], "trades": [],
                    "equity_curve": [], "detail_available": True},
            run_configuration=self.service._run_configuration(job),
        )
        job["result_sha256"] = result_digest
        result_path = self.service._results_root / (job_id + ".json")
        with self.service._lock:
            self.service._jobs[job_id] = job
            with patch.object(service_module, "MAX_JOB_HISTORY", 1):
                self.service._make_job_history_room_locked()

        self.assertTrue(result_path.is_file())
        self.assertIsNone(self.service._jobs.get(job_id))
        self.assertEqual(self.service.get(job_id)["result_sha256"], result_digest)
        self.assertEqual(self.service.get_results(job_id)["job_id"], job_id)
        history = self.service.job_history(limit=10)
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["jobs"][0]["job_id"], job_id)
        self.assertEqual([row["job_id"] for row in self.service._all_job_history()],
                         [job_id])
        with patch("core.research.evaluation.rank_candidates",
                   side_effect=lambda rows, **_kwargs: {
                       "candidate_ids": [row["candidate_id"] for row in rows],
                   }):
            self.assertIn(job_id,
                          self.service.research_ranking()["candidate_ids"])
        self.service._save_state()
        restored = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_args: {},
        )
        try:
            self.assertEqual(restored.get(job_id)["result_sha256"], result_digest)
            self.assertEqual(restored.get_results(job_id)["job_id"], job_id)
            self.assertEqual(restored.job_history(limit=10)["total"], 1)
            self.assertEqual([row["job_id"] for row in restored._all_job_history()],
                             [job_id])
        finally:
            restored.shutdown()

    def test_restart_recovers_atomic_result_written_before_job_state_commit(self):
        with patch.object(self.service, "_schedule_workers_locked"):
            queued = self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        job_id = queued["job_id"]
        with self.service._lock:
            interrupted = self.service._jobs[job_id]
            interrupted["status"] = "RUNNING"
            interrupted["progress_state"] = "RUNNING_ISOLATED_REPLAY"
            self.service._save_state()
        self.service._save_result_artifact(
            job_id,
            {"metrics": {"processed_bars": 3, "net_profit": 0.0},
             "trades": [], "equity_curve": [], "detail_available": True},
            run_configuration=self.service._run_configuration(interrupted),
        )
        restored = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: {},
        )
        try:
            recovered = restored.get(job_id)
            self.assertEqual(recovered["status"], "COMPLETED")
            self.assertEqual(recovered["progress_state"], "RESULT_RECOVERED_AFTER_RESTART")
            self.assertEqual(recovered["metrics"]["processed_bars"], 3)
            self.assertEqual(restored.get_results(job_id)["configuration_binding"],
                             "ARTIFACT_AND_JOB")
        finally:
            restored.shutdown()

    def test_restart_does_not_recover_result_with_mismatched_run_configuration(self):
        with patch.object(self.service, "_schedule_workers_locked"):
            queued = self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        job_id = queued["job_id"]
        with self.service._lock:
            interrupted = self.service._jobs[job_id]
            interrupted["status"] = "RUNNING"
            self.service._save_state()
        self.service._save_result_artifact(
            job_id,
            {"metrics": {"processed_bars": 3}, "trades": [],
             "equity_curve": [], "detail_available": True},
            run_configuration={"dataset_sha256": "0" * 64},
        )
        restored = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: {},
        )
        try:
            recovered = restored.get(job_id)
            self.assertEqual(recovered["status"], "INTERRUPTED")
            self.assertEqual(recovered["failure_code"],
                             "process_restarted_before_completion")
            self.assertIsNone(restored.get_results(job_id))
        finally:
            restored.shutdown()

    def test_shutdown_waits_for_running_diagnostic_job_to_persist(self):
        started = threading.Event()
        release = threading.Event()

        def blocked_runner(_dataset, _start, _end):
            started.set()
            if not release.wait(timeout=5):
                raise RuntimeError("test runner release timed out")
            return {
                "metrics": {"processed_bars": 3, "net_profit": 0.0},
                "trades": [],
                "equity_curve": [],
                "detail_available": True,
            }

        service = ResearchBacktestService(
            state_root=self.state / "shutdown", data_root=self.data,
            policy_manager=self.manager, runner=blocked_runner,
        )
        job = service.submit(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        self.assertTrue(started.wait(timeout=3), "diagnostic runner did not start")
        shutdown_done = threading.Event()

        def stop_service():
            service.shutdown()
            shutdown_done.set()

        stopper = threading.Thread(target=stop_service)
        stopper.start()
        try:
            self.assertFalse(shutdown_done.wait(timeout=0.05))
        finally:
            release.set()
            stopper.join(timeout=3)
        self.assertFalse(stopper.is_alive(), "shutdown did not join its worker")
        self.assertTrue(shutdown_done.is_set())
        self.assertEqual(service.get(job["job_id"])["status"], "COMPLETED")
        self.assertIsNotNone(service.get_results(job["job_id"]))

    def test_bounded_worker_pool_runs_isolated_jobs_concurrently(self):
        started = threading.Event()
        release = threading.Event()
        state_lock = threading.Lock()
        active = 0
        max_active = 0
        calls = 0

        def parallel_runner(_dataset, _start, _end):
            nonlocal active, max_active, calls
            with state_lock:
                active += 1
                calls += 1
                max_active = max(max_active, active)
                if calls == 2:
                    started.set()
            if not release.wait(timeout=5):
                raise RuntimeError("parallel test was not released")
            with state_lock:
                active -= 1
            return {"metrics": {"processed_bars": 3, "net_profit": 0.0},
                    "trades": [], "equity_curve": [], "detail_available": True}

        from unittest.mock import patch
        with patch.object(ResearchBacktestService, "_available_memory_bytes",
                          return_value=4 * 1024 * 1024 * 1024):
            service = ResearchBacktestService(
                state_root=self.state / "parallel", data_root=self.data,
                policy_manager=self.manager, runner=parallel_runner, max_workers=2,
            )
        kwargs = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "dataset_sha256": self.digest,
                  "start_timestamp": 1_700_000_000,
                  "end_timestamp": 1_700_000_180}
        try:
            first = service.submit(**kwargs)
            second = service.submit(**kwargs)
            self.assertTrue(started.wait(timeout=3), "both bounded workers did not start")
            self.assertEqual(service.queue_status()["worker_limit"], service._max_workers)
            self.assertEqual(max_active, 2)
        finally:
            release.set()
            service.shutdown()
        self.assertEqual(service.get(first["job_id"])["status"], "COMPLETED")
        self.assertEqual(service.get(second["job_id"])["status"], "COMPLETED")
        queue = service.queue_status()
        self.assertEqual(queue["completed_jobs"], 2)
        self.assertEqual(queue["failed_jobs"], 0)
        self.assertEqual(queue["interrupted_jobs"], 0)
        self.assertEqual(queue["retained_job_count"], 2)

    def test_worker_admission_caps_concurrency_from_available_memory(self):
        from unittest.mock import patch

        available = 1280 * 1024 * 1024
        with patch.object(ResearchBacktestService, "_available_memory_bytes",
                          return_value=available):
            service = ResearchBacktestService(
                state_root=self.state / "memory-admission", data_root=self.data,
                policy_manager=self.manager, max_workers=4,
            )
        try:
            queue = service.queue_status()
            self.assertEqual(queue["available_memory_at_start_bytes"], available)
            self.assertEqual(queue["memory_admission"], "MEMORY_AWARE_CONCURRENCY_CAP")
            self.assertEqual(queue["worker_limit"], 1)
            self.assertTrue(queue["memory_pressure_fallback"])
            self.assertIn("NO_HARD_PER_JOB_MEMORY_LIMIT", queue["resource_policy"])
        finally:
            service.shutdown()

    def test_workstation_worker_limit_configuration_is_bounded_and_visible(self):
        from core.monitoring.research_backtest_service import configured_research_worker_limit
        self.assertEqual(configured_research_worker_limit(None), 2)
        self.assertEqual(configured_research_worker_limit("4"), 4)
        self.assertEqual(configured_research_worker_limit("invalid"), 1)
        self.assertEqual(configured_research_worker_limit("0"), 1)
        self.assertEqual(configured_research_worker_limit("99"), 1)
        service = ResearchBacktestService(
            state_root=self.state / "configured-worker-limit", data_root=self.data,
            policy_manager=self.manager, max_workers=3,
        )
        try:
            self.assertEqual(service.queue_status()["requested_worker_limit"], 3)
        finally:
            service.shutdown()

    def test_queued_job_cancellation_and_priority_order(self):
        first_started = threading.Event()
        release = threading.Event()
        second_started = threading.Event()
        release_second = threading.Event()
        started_order = []
        order_lock = threading.Lock()

        def ordered_runner(_dataset, _start, _end):
            with order_lock:
                started_order.append(threading.current_thread().name)
                position = len(started_order)
            first = position == 1
            second = position == 2
            if first:
                first_started.set()
                release.wait(timeout=5)
            elif second:
                second_started.set()
                release_second.wait(timeout=5)
            return {"metrics": {"processed_bars": 3}, "trades": [],
                    "equity_curve": [], "detail_available": True}

        service = ResearchBacktestService(
            state_root=self.state / "priority", data_root=self.data,
            policy_manager=self.manager, runner=ordered_runner, max_workers=1,
        )
        kwargs = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "dataset_sha256": self.digest,
                  "start_timestamp": 1_700_000_000,
                  "end_timestamp": 1_700_000_180}
        try:
            first = service.submit(**kwargs)
            self.assertTrue(first_started.wait(timeout=3))
            low = service.submit(**kwargs, priority=0)
            high = service.submit(**kwargs, priority=5)
            cancelled = service.submit(**kwargs, priority=-2)
            self.assertEqual(service.cancel_job(cancelled["job_id"])["status"], "CANCELLED")
            release.set()
            self.assertTrue(second_started.wait(timeout=3))
            self.assertEqual(service.get(high["job_id"])["status"], "RUNNING")
            self.assertEqual(service.get(low["job_id"])["status"], "PENDING")
            release_second.set()
            self.assertEqual(self._wait_service(service, high["job_id"])["status"], "COMPLETED")
            self.assertEqual(self._wait_service(service, low["job_id"])["status"], "COMPLETED")
            self.assertEqual(self._wait_service(service, cancelled["job_id"])["status"], "CANCELLED")
        finally:
            release.set()
            release_second.set()
            service.shutdown()

    def test_running_counterfactual_job_requests_cooperative_cancel(self):
        from uuid import uuid4

        service = ResearchBacktestService(
            state_root=self.state / "coop-cancel", data_root=self.data,
            policy_manager=self.manager, max_workers=1,
        )
        try:
            job_id = str(uuid4())
            with service._lock:
                service._jobs[job_id] = {
                    "job_id": job_id, "status": "RUNNING",
                    "job_kind": "COUNTERFACTUAL_CAMPAIGN_VARIATION",
                    "updated_at": "2026-12-24T00:00:00+00:00",
                }
                service._save_state()
            result = service.cancel_job(job_id)
            self.assertEqual(result["status"], "RUNNING")
            self.assertTrue(result["cancel_requested"])
            self.assertEqual(result["progress_state"], "CANCELLING")
            service._finish_cancelled(job_id)
            self.assertEqual(service.get(job_id)["status"], "CANCELLED")
        finally:
            service.shutdown()

    def test_running_canonical_and_walk_forward_jobs_request_cooperative_cancel(self):
        from uuid import uuid4

        service = ResearchBacktestService(
            state_root=self.state / "coop-cancel-canonical", data_root=self.data,
            policy_manager=self.manager, max_workers=1,
        )
        try:
            cases = (
                ("canonical", {}),
                ("walk-forward", {"analysis_type": "ROLLING_WALK_FORWARD_DIAGNOSTIC"}),
            )
            for label, extra in cases:
                job_id = str(uuid4())
                with self.subTest(label=label):
                    with service._lock:
                        service._jobs[job_id] = {
                            "job_id": job_id, "status": "RUNNING",
                            "updated_at": "2026-12-24T00:00:00+00:00", **extra,
                        }
                        service._save_state()
                    result = service.cancel_job(job_id)
                    self.assertEqual(result["status"], "RUNNING")
                    self.assertTrue(result["cancel_requested"])
                    self.assertEqual(result["progress_state"], "CANCELLING")
                    service._finish_cancelled(job_id)
                    self.assertEqual(service.get(job_id)["status"], "CANCELLED")
        finally:
            service.shutdown()

    def test_failed_isolated_job_can_be_retried_once_with_same_bound_configuration(self):
        calls = 0

        def flaky_runner(_dataset, _start, _end):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("one injected isolated failure")
            return {"metrics": {"processed_bars": 3}, "trades": [],
                    "equity_curve": [], "detail_available": True}

        service = ResearchBacktestService(
            state_root=self.state / "retry", data_root=self.data,
            policy_manager=self.manager, runner=flaky_runner,
        )
        try:
            original = service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest,
                start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
                execution_cost_overrides={"commission_rate": 0.001,
                                          "slippage_bps": 4.0},
            )
            failed = self._wait_service(service, original["job_id"])
            self.assertEqual(failed["failure_code"], "diagnostic_replay_failed")
            retried = service.retry_job(original["job_id"])
            self.assertEqual(retried["retry_of"], original["job_id"])
            self.assertEqual(retried["execution_assumptions"]["commission_rate"], 0.001)
            self.assertEqual(retried["execution_assumptions"]["slippage_bps"], 4.0)
            self.assertEqual(self._wait_service(service, retried["job_id"])["status"], "COMPLETED")
            self.assertEqual(service.get(original["job_id"])["retry_count"], 1)
            with self.assertRaisesRegex(BacktestRequestError, "retry limit"):
                service.retry_job(original["job_id"])
        finally:
            service.shutdown()

    def test_campaign_retry_preserves_variation_and_source_bindings(self):
        service = ResearchBacktestService(
            state_root=self.state / "campaign-retry", data_root=self.data,
            policy_manager=self.manager,
        )
        try:
            original = {
                "job_id": str(uuid4()), "status": "FAILED",
                "failure_code": "diagnostic_replay_failed",
                "job_kind": "COUNTERFACTUAL_CAMPAIGN_VARIATION",
                "campaign_id": "campaign-retry-fixture",
                "hypothesis_id": "hypothesis-retry-fixture",
                "variation_id": "variation-retry-fixture",
                "variation_fingerprint": "f" * 64,
                "experiment_configuration": {"entry_model": "SMA_BAND_REVERSAL"},
                "experiment_overrides": {"timeframe": "1m", "sma_period": 5},
                "job_fingerprint": "a" * 64,
                "classification": "COUNTERFACTUAL_ONLY_UNVERIFIED_INPUTS",
                "analysis_type": "COUNTERFACTUAL_CAMPAIGN_DIAGNOSTIC",
                "dataset_sha256": self.digest,
                "dataset_name": "sample.json",
                "dataset_status": "UNVERIFIED_LOCAL_CACHE",
                "dataset_source_order": "CHRONOLOGICAL",
                "opportunity_sha256": "b" * 64,
                "opportunity_count": 1,
                "symbol": "BTCUSDT", "timeframe": "1m",
                "start_timestamp": 1_700_000_000,
                "end_timestamp_exclusive": 1_700_000_180,
                "priority": 0,
                "software_environment": service._software_environment_identity(),
                "execution_model": "FROZEN_9C_COUNTERFACTUAL_RUNNER",
                "execution_assumptions": {"exchange_costs": "NOT_MODELED"},
                "metrics": None,
            }
            with service._lock:
                service._jobs[original["job_id"]] = original
                service._save_state()
            result = {"metrics": {"processed_bars": 3}, "trades": [],
                      "equity_curve": [], "detail_available": True,
                      "outcomes": []}
            with patch.object(service, "_run_counterfactual_campaign_variation",
                              return_value=result):
                retried = service.retry_job(original["job_id"], priority=2)
                completed = self._wait_service(service, retried["job_id"])
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(completed["job_kind"], "COUNTERFACTUAL_CAMPAIGN_VARIATION")
            self.assertEqual(completed["campaign_id"], original["campaign_id"])
            self.assertEqual(completed["experiment_configuration"],
                             original["experiment_configuration"])
            self.assertEqual(completed["experiment_overrides"],
                             original["experiment_overrides"])
            self.assertEqual(completed["dataset_sha256"], original["dataset_sha256"])
            self.assertEqual(completed["opportunity_sha256"], original["opportunity_sha256"])
            with self.assertRaisesRegex(BacktestRequestError, "retry limit"):
                service.retry_job(original["job_id"])
        finally:
            service.shutdown()

    def test_mean_reversion_campaign_executes_and_persists_signal_evidence(self):
        service = ResearchBacktestService(
            state_root=self.state / "mean-reversion-run", data_root=self.data,
            policy_manager=self.manager,
        )
        try:
            closes = [100.0 + (0.2 if i % 2 else -0.2) for i in range(10)]
            closes += [100.0] * 9 + [90.0]
            raw = []
            previous = closes[0]
            for index, close in enumerate(closes + [99.0, 100.0]):
                open_price = 90.0 if index == 20 else (92.0 if index == 21 else previous)
                raw.append({"time": 1_700_000_000 + index * 60,
                            "open": open_price,
                            "high": max(open_price, close) + 0.5,
                            "low": min(open_price, close) - 0.5,
                            "close": close, "volume": 10})
                previous = close
            candles = service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                "timeframe": "1m", "raw": raw,
            }))
            archive = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [{
                    "canonical_id": "O-BTC-MR-1", "provenance": "BACKTEST",
                    "exchange": "DELTA", "instrument_id": "BTCUSDT",
                    "timeframe": "1m", "direction": "BULLISH",
                    "strategy": "SMA_MEAN_REVERSION", "setup_id": "S-BTC-MR-1",
                    "terminal_outcome": "ORDER_NOT_CREATED",
                    "setup": {"bar": 19, "entry": 100.0, "stop_loss": 80.0,
                              "take_profit": 120.0, "risk_reward": 2.0, "atr": 2.0},
                    "order": {}, "trade": {},
                }],
            }))
            hypothesis = {
                "description": "Research a causal SMA displacement reversal threshold.",
                "market_scope": ["local-unverified"], "instruments": ["BTCUSDT"],
                "timeframes": ["1m"],
                "entry_conditions": {"model": "SMA_MEAN_REVERSION"},
                "exit_conditions": {"target_mode": "FIXED_RR"},
                "stop_definition": {"mode": "EXISTING_STOP"},
                "target_definition": {"mode": "FIXED_RR"}, "indicators": {},
                "regime_assumptions": [],
                "invalidating_conditions": ["local data is not authenticated"],
                "data_requirements": ["chronological OHLC candles"],
                "provenance": {"source": "focused unit fixture"},
                "parent_strategy_id": None, "lineage_type": "USER_HYPOTHESIS",
            }
            campaign = service.create_campaign(
                hypothesis=hypothesis,
                ranges={"mean_reversion_period": [10],
                        "mean_reversion_z_threshold": [2.0]},
                max_experiments=1,
                base_configuration={
                    "dataset_sha256": candles["sha256"],
                    "opportunity_sha256": archive["sha256"],
                    "strategy_parameters": {"entry_model": "SMA_MEAN_REVERSION",
                                             "stop_mode": "EXISTING_STOP",
                                             "target_mode": "FIXED_RR", "rr": 2.0},
                },
            )
            job = service.submit_campaign(campaign["campaign_id"])[0]
            completed = self._wait_service(service, job["job_id"])
            self.assertEqual(completed["status"], "COMPLETED")
            result = service.get_results(job["job_id"])
            self.assertEqual(result["run_configuration"]["experiment_configuration"]["entry_model"],
                             "SMA_MEAN_REVERSION")
            outcome = result["outcomes"][0]
            self.assertTrue(outcome["filled"], outcome)
            self.assertEqual(outcome["bars_to_entry"], 1)
            self.assertEqual(outcome["fill_price"], 90.0)
            self.assertLessEqual(outcome["decision_mean_reversion_z"], -2.0)
            reversal_hypothesis = dict(
                hypothesis,
                description="Research a causal SMA band reversal confirmation.",
                entry_conditions={"model": "SMA_BAND_REVERSAL"},
            )
            reversal_campaign = service.create_campaign(
                hypothesis=reversal_hypothesis,
                ranges={"mean_reversion_period": [10],
                        "mean_reversion_z_threshold": [1.5]},
                max_experiments=1,
                base_configuration={
                    "dataset_sha256": candles["sha256"],
                    "opportunity_sha256": archive["sha256"],
                    "strategy_parameters": {"entry_model": "SMA_BAND_REVERSAL",
                                             "stop_mode": "EXISTING_STOP",
                                             "target_mode": "FIXED_RR", "rr": 2.0},
                },
            )
            reversal_job = service.submit_campaign(reversal_campaign["campaign_id"])[0]
            self.assertEqual(self._wait_service(service, reversal_job["job_id"])["status"],
                             "COMPLETED")
            reversal_result = service.get_results(reversal_job["job_id"])
            reversal_outcome = reversal_result["outcomes"][0]
            self.assertTrue(reversal_outcome["filled"], reversal_outcome)
            self.assertEqual(reversal_outcome["bars_to_entry"], 2)
            self.assertEqual(reversal_outcome["fill_price"], 92.0)
            self.assertLessEqual(reversal_outcome["entry_signal_prior_z"], -1.5)
            self.assertGreater(reversal_outcome["entry_confirmation_z"], -1.5)
            recovered = ResearchBacktestService(
                state_root=self.state / "mean-reversion-run", data_root=self.data,
                policy_manager=self.manager,
            )
            try:
                restored = recovered.get_results(job["job_id"])
                self.assertEqual(restored["outcomes"][0]["fill_price"], 90.0)
                self.assertEqual(restored["outcomes"][0]["decision_mean_reversion_z"],
                                 outcome["decision_mean_reversion_z"])
                self.assertEqual(len(recovered.list_campaigns()), 2)
                self.assertEqual(recovered.get_results(reversal_job["job_id"])
                                 ["outcomes"][0]["fill_price"], 92.0)
            finally:
                recovered.shutdown()
        finally:
            service.shutdown()

    def test_timeframe_campaign_uses_the_bound_dataset_and_journal_per_job(self):
        service = ResearchBacktestService(
            state_root=self.state / "timeframe-campaign", data_root=self.data,
            policy_manager=self.manager,
        )
        try:
            dataset_refs = {}
            for timeframe, step in (("1m", 60), ("5m", 300)):
                imported = service.import_dataset(json.dumps({
                    "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                    "timeframe": timeframe, "raw": [
                        {"time": 1_700_000_000 + index * step,
                         "open": price, "high": high, "low": low,
                         "close": close, "volume": index + 1}
                        for index, (price, high, low, close) in enumerate((
                            (100.0, 101.0, 99.0, 100.0),
                            (100.0, 101.0, 99.0, 100.0),
                            (100.0, 105.0, 99.0, 104.0),
                            (104.0, 106.0, 102.0, 105.0),
                        ))
                    ],
                }))
                dataset_refs[timeframe] = imported["sha256"]
            archive = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [
                    {"canonical_id": "O-BTC-1M", "provenance": "BACKTEST",
                     "exchange": "DELTA", "instrument_id": "BTCUSDT",
                     "timeframe": "1m", "direction": "BULLISH",
                     "strategy": "BREAKOUT_CONTINUATION", "setup_id": "S-1M",
                     "terminal_outcome": "ORDER_NOT_CREATED",
                     "setup": {"bar": 1, "entry": 100.0, "stop_loss": 98.0,
                               "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                     "order": {}, "trade": {}},
                    {"canonical_id": "O-BTC-5M", "provenance": "BACKTEST",
                     "exchange": "DELTA", "instrument_id": "BTCUSDT",
                     "timeframe": "5m", "direction": "BULLISH",
                     "strategy": "BREAKOUT_CONTINUATION", "setup_id": "S-5M",
                     "terminal_outcome": "ORDER_NOT_CREATED",
                     "setup": {"bar": 1, "entry": 100.0, "stop_loss": 98.0,
                               "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                     "order": {}, "trade": {}},
                ],
            }))
            hypothesis = {
                "description": "Compare a fixed causal entry model across imported timeframes.",
                "market_scope": ["local-unverified"], "instruments": ["BTCUSDT"],
                "timeframes": ["1m", "5m"],
                "entry_conditions": {"model": "BREAKOUT_CONTINUATION"},
                "exit_conditions": {"target_mode": "FIXED_RR"},
                "stop_definition": {"mode": "EXISTING_STOP"},
                "target_definition": {"mode": "FIXED_RR"}, "indicators": {},
                "regime_assumptions": [],
                "invalidating_conditions": ["imports are not provider authenticated"],
                "data_requirements": ["matching candle and opportunity source per timeframe"],
                "provenance": {"source": "focused unit fixture"},
                "parent_strategy_id": None, "lineage_type": "USER_HYPOTHESIS",
            }
            campaign = service.create_campaign(
                hypothesis=hypothesis, ranges={"timeframe": ["1m", "5m"]},
                max_experiments=2,
                base_configuration={
                    "dataset_sha256": dataset_refs["1m"],
                    "opportunity_sha256": archive["sha256"],
                    "timeframe_sources": {
                        timeframe: {"dataset_sha256": digest,
                                    "opportunity_sha256": archive["sha256"]}
                        for timeframe, digest in dataset_refs.items()
                    },
                    "strategy_parameters": {"entry_model": "BREAKOUT_CONTINUATION",
                                             "stop_mode": "EXISTING_STOP",
                                             "target_mode": "FIXED_RR", "rr": 2.0},
                },
            )
            jobs = service.submit_campaign(campaign["campaign_id"])
            self.assertEqual(len(jobs), 2)
            completed = [self._wait_service(service, job["job_id"]) for job in jobs]
            self.assertTrue(all(job["status"] == "COMPLETED" for job in completed), completed)
            self.assertEqual({job["timeframe"] for job in completed}, {"1m", "5m"})
            self.assertEqual({job["dataset_sha256"] for job in completed},
                             set(dataset_refs.values()))
            for job in completed:
                report = service.get_results(job["job_id"])
                self.assertEqual(job["dataset_sha256"], dataset_refs[job["timeframe"]])
                self.assertEqual(report["outcomes"][0]["canonical_id"],
                                 "O-BTC-" + job["timeframe"].upper())
                self.assertEqual(report["run_configuration"]["experiment_configuration"]["timeframe"],
                                 job["timeframe"])
            evidence_report = service.campaign_evidence_report(campaign["campaign_id"])
            self.assertEqual(set(evidence_report["timeframe_sources"]), {"1m", "5m"})
            advisory = service.campaign_advisory_report(campaign["campaign_id"])
            self.assertEqual(set(advisory["researcher_report"]["timeframe_reports"]),
                             {"1m", "5m"})
            self.assertEqual(len(advisory["agent_role_views"]), 14)
            self.assertEqual({view["timeframe_scope"]
                              for view in advisory["agent_role_views"]}, {"1m", "5m"})
            for view in advisory["agent_role_views"]:
                scope = view["timeframe_scope"]
                if view["role"] in {"Market Analyst", "Regime Analyst"}:
                    self.assertIn("dataset:" + dataset_refs[scope], view["evidence_refs"])
                if view["role"] == "Pattern Researcher":
                    self.assertIn("opportunity_archive:" + archive["sha256"],
                                  view["evidence_refs"])
            performance_views = [view for view in advisory["agent_role_views"]
                                 if view["role"] == "Performance Analyst"]
            self.assertEqual(len(performance_views), 2)
            self.assertTrue(all(view["observations"]["job_count"] == 1
                                for view in performance_views))
            strategy_views = [view for view in advisory["agent_role_views"]
                              if view["role"] == "Strategy Designer"]
            self.assertEqual(len(strategy_views), 2)
            self.assertTrue(all(len(view["observations"]) == 1
                                for view in strategy_views))
        finally:
            service.shutdown()

    def test_campaign_variations_use_frozen_counterfactual_runner_and_persist_lineage(self):
        service = ResearchBacktestService(
            state_root=self.state / "campaign-run", data_root=self.data,
            policy_manager=self.manager,
        )
        hypothesis = {
            "description": "Compare bounded RR targets on recorded BTC opportunities.",
            "market_scope": ["DELTA_GLOBAL"], "instruments": ["BTCUSDT"],
            "timeframes": ["1m"], "entry_conditions": {"model": "BREAKOUT_CONTINUATION"},
            "exit_conditions": {"target_mode": "FIXED_RR"},
            "stop_definition": {"mode": "EXISTING_STOP"},
            "target_definition": {"mode": "FIXED_RR"}, "indicators": {},
            "regime_assumptions": [], "invalidating_conditions": ["insufficient source linkage"],
            "data_requirements": ["chronological OHLC candles", "9A opportunity records"],
            "provenance": {"source": "focused unit fixture"},
            "parent_strategy_id": None, "lineage_type": "USER_HYPOTHESIS",
        }
        journal = {"schema": "9A-journal-v1", "events": [], "records": [{
            "canonical_id": "O-BTC-1", "provenance": "BACKTEST",
            "exchange": "DELTA", "instrument_id": "BTCUSDT", "timeframe": "1m",
            "direction": "BULLISH", "strategy": "BREAKOUT_CONTINUATION",
            "setup_id": "S-BTC-1", "terminal_outcome": "ORDER_NOT_CREATED",
            "setup": {"bar": 1, "entry": 100.0, "stop_loss": 98.0,
                      "take_profit": 104.0, "risk_reward": 2.0, "atr": 7.0},
            "order": {}, "trade": {},
        }]}
        try:
            candle_digest = self.service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                "timeframe": "1m", "raw": [
                    {"time": 1_700_000_000, "open": 100, "high": 101,
                     "low": 99, "close": 100, "volume": 1},
                    {"time": 1_700_000_060, "open": 100, "high": 101,
                     "low": 99, "close": 101, "volume": 1},
                    {"time": 1_700_000_120, "open": 101, "high": 105,
                     "low": 100, "close": 104, "volume": 1},
                    {"time": 1_700_000_180, "open": 104, "high": 106,
                     "low": 102, "close": 105, "volume": 1},
                ]
            }))
            opportunity_digest = service.import_opportunity_archive(json.dumps(journal))
            atr_hypothesis = dict(hypothesis, stop_definition={"mode": "ATR"})
            campaign = service.create_campaign(
                hypothesis=atr_hypothesis, ranges={"rr": [1.5, 2.0], "atr_period": [1]},
                max_experiments=2,
                base_configuration={"dataset_sha256": candle_digest["sha256"],
                                    "opportunity_sha256": opportunity_digest["sha256"],
                                    "strategy_parameters": {"entry_model": "BREAKOUT_CONTINUATION",
                                                            "stop_mode": "ATR",
                                                            "target_mode": "FIXED_RR",
                                                            "rr": 2.0}},
            )
            self.assertEqual(campaign["hypothesis"]["description"], hypothesis["description"])
            self.assertTrue(campaign["generation_config"]["hypothesis_execution_binding"]["entry_model_match"])
            self.assertIn("indicators", campaign["generation_config"]["hypothesis_execution_binding"]["descriptive_only_fields"])
            mismatched = dict(hypothesis, entry_conditions={"model": "LIMIT_RETEST"})
            with self.assertRaisesRegex(ValueError, "must match the captured counterfactual"):
                service.create_campaign(
                    hypothesis=mismatched, ranges={"rr": [2.0]}, max_experiments=1,
                    base_configuration={"dataset_sha256": candle_digest["sha256"],
                    "opportunity_sha256": opportunity_digest["sha256"],
                    "strategy_parameters": {"entry_model": "BREAKOUT_CONTINUATION",
                                            "stop_mode": "ATR",
                                            "target_mode": "FIXED_RR",
                                            "rr": 2.0}},
                )
            unspecified = dict(hypothesis, entry_conditions={})
            with self.assertRaisesRegex(ValueError, "must name a supported executable"):
                service.create_campaign(
                    hypothesis=unspecified, ranges={"rr": [2.0]}, max_experiments=1,
                    base_configuration={"dataset_sha256": candle_digest["sha256"],
                    "opportunity_sha256": opportunity_digest["sha256"],
                    "strategy_parameters": {"entry_model": "BREAKOUT_CONTINUATION",
                                            "stop_mode": "ATR",
                                            "target_mode": "FIXED_RR",
                                            "rr": 2.0}},
                )
            queued = service.submit_campaign(campaign["campaign_id"])
            self.assertEqual(len(queued), 2)
            completed = [self._wait_service(service, item["job_id"]) for item in queued]
            self.assertTrue(all(item["status"] == "COMPLETED" for item in completed),
                            completed)
            archived_job_id = completed[0]["job_id"]
            with service._lock:
                service._archive_job(service._jobs[archived_job_id])
                service._jobs.pop(archived_job_id)
            for job in completed:
                report = service.get_results(job["job_id"])
                self.assertEqual(report["analysis_type"], "COUNTERFACTUAL_CAMPAIGN_DIAGNOSTIC")
                self.assertEqual(report["classification"], "COUNTERFACTUAL_ONLY_UNVERIFIED_INPUTS")
                self.assertEqual(report["economic_evidence"]["spread_commission_slippage_funding"],
                                 "NOT_MODELED")
                self.assertIsNone(report["metrics"]["net_after_costs"])
                self.assertFalse(report["metrics"]["performance_claim_allowed"])
                self.assertEqual(report["run_configuration"]["campaign_id"], campaign["campaign_id"])
                self.assertEqual(report["run_configuration"]["variation_fingerprint"],
                                 job["variation_fingerprint"])
                captured = report["run_configuration"]["experiment_configuration"]
                self.assertEqual(captured["entry_model"], "BREAKOUT_CONTINUATION")
                self.assertEqual(captured["stop_mode"], "ATR")
                self.assertEqual(captured["target_mode"], "FIXED_RR")
                self.assertEqual(captured["rr"], job["experiment_overrides"]["rr"])
                self.assertEqual(captured["atr_period"], 1)
                self.assertEqual(report["outcomes"][0]["experimental_stop"], 97.0)
                self.assertGreaterEqual(len(captured), 22)
                self.assertEqual(captured["volume_filter_min_ratio"], None)
                self.assertEqual(captured["regime_filter"], None)
                self.assertEqual(captured["commission_bps_per_side"], 0.0)
                self.assertEqual(len(report["outcomes"]), 1)
                self.assertIn(report["outcomes"][0]["category"], {
                    "FILLED", "REJECTED", "MISSED_CONTINUATION", "INVALIDATED",
                    "ENTRY_NOT_REACHED", "NON_EVALUABLE",
                })
                self.assertEqual(report["trades"], [])
                self.assertTrue(all(value is None or
                                    (not isinstance(value, float) or math.isfinite(value))
                                    for value in report["metrics"].values()))
            evidence = service.campaign_evidence_report(campaign["campaign_id"])
            self.assertEqual(evidence["state"], "COMPLETE_DIAGNOSTIC_SET")
            self.assertEqual(evidence["completed_jobs"], 2)
            self.assertEqual(len(evidence["variations"]), 2)
            self.assertIn(archived_job_id,
                          {item["job_id"] for item in evidence["variations"]})
            self.assertTrue(all(item["outcome_diagnostics"]["outcome_count"] == 1
                                for item in evidence["variations"]))
            self.assertTrue(all(item["outcome_categories"]
                                for item in evidence["variations"]))
            self.assertTrue(all(item["result_sha256"] and item["experiment_id"]
                                for item in evidence["variations"]))
            self.assertEqual(evidence["parameter_comparison"][0]["parameter"], "rr")
            self.assertEqual(len(evidence["parameter_comparison"][0]["tested_values"]), 2)
            self.assertEqual(evidence["parameter_comparison"][0]["interpretation"],
                             "DESCRIPTIVE_ONLY_NOT_PARAMETER_STABILITY_VALIDATION")
            self.assertTrue(any("not authenticated" in item
                                for item in evidence["evidence_gaps"]))
            cost_hypothesis = dict(
                hypothesis,
                entry_conditions={"model": "LIMIT_RETEST"},
            )
            cost_campaign = service.create_campaign(
                hypothesis=cost_hypothesis,
                ranges={"commission_bps_per_side": [5.0],
                        "slippage_bps_per_side": [3.0], "spread_bps_full": [4.0]},
                max_experiments=1,
                base_configuration={
                    "dataset_sha256": candle_digest["sha256"],
                    "opportunity_sha256": opportunity_digest["sha256"],
                    "strategy_parameters": {"entry_model": "LIMIT_RETEST",
                                             "stop_mode": "EXISTING_STOP",
                                             "target_mode": "FIXED_RR", "rr": 2.0,
                                             "sma_filter_relation": "ABOVE",
                                             "sma_filter_period": 2},
                },
            )
            cost_job = service.submit_campaign(cost_campaign["campaign_id"])[0]
            self.assertEqual(self._wait_service(service, cost_job["job_id"])["status"],
                             "COMPLETED")
            cost_report = service.get_results(cost_job["job_id"])
            self.assertEqual(cost_report["metrics"]["cost_basis"],
                             "USER_ASSUMED_BPS_NOT_VENUE_VERIFIED")
            self.assertEqual(
                cost_report["economic_evidence"]["spread_commission_slippage_funding"],
                "SPREAD_COMMISSION_SLIPPAGE_USER_ASSUMED_NOT_VENUE_VERIFIED; FUNDING_NOT_MODELED",
            )
            cost_outcome = cost_report["outcomes"][0]
            self.assertGreater(cost_outcome["gross_pnl"], cost_outcome["pnl"])
            self.assertAlmostEqual(
                cost_outcome["gross_pnl"] - cost_outcome["pnl"],
                cost_outcome["estimated_cost_per_unit"],
            )
            self.assertIsNotNone(cost_outcome["decision_sma_value"])
            self.assertFalse(cost_report["metrics"]["performance_claim_allowed"])
            self.assertEqual(service.get(cost_job["job_id"])["execution_assumptions"]["exchange_costs"],
                             "USER_ASSUMED_BPS_NOT_VENUE_VERIFIED")
            cost_evidence = service.campaign_evidence_report(cost_campaign["campaign_id"])
            self.assertEqual(cost_evidence["cost_scenario_status"],
                             "USER_ASSUMED_NOT_VENUE_VERIFIED")
            self.assertEqual(len(cost_evidence["cost_scenarios"]), 1)
            ranking = service.research_ranking()
            self.assertEqual(ranking["candidate_count"], 3)
            self.assertEqual(ranking["ranked_count"], 0)
            self.assertTrue(all(item["rank"] is None
                                and any("provenance" in reason
                                        for reason in item["rejection_reasons"])
                                for item in ranking["candidates"]))
            candidate = service.save_candidate_version(completed[0]["job_id"])
            self.assertEqual(candidate["status"], "RESEARCH_ONLY_NOT_REGISTERED")
            self.assertFalse(candidate["activation_allowed"])
            self.assertEqual(candidate["campaign_id"], campaign["campaign_id"])
            self.assertEqual(candidate["variation_fingerprint"],
                             completed[0]["variation_fingerprint"])
            self.assertEqual(candidate["configuration"]["rr"],
                             completed[0]["experiment_overrides"]["rr"])
            self.assertEqual(candidate["metrics"]["cost_basis"],
                             "GROSS_COUNTERFACTUAL_NO_COSTS_MODELED")
            self.assertFalse(candidate["metrics"]["performance_claim_allowed"])
            holdout_dataset = service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                "timeframe": "1m", "raw": [
                    {"time": 1_700_000_240, "open": 100, "high": 101,
                     "low": 99, "close": 100, "volume": 1},
                    {"time": 1_700_000_300, "open": 100, "high": 102,
                     "low": 99, "close": 101, "volume": 1},
                    {"time": 1_700_000_360, "open": 101, "high": 105,
                     "low": 100, "close": 104, "volume": 1},
                ]
            }))
            holdout_journal = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [{
                    "canonical_id": "O-BTC-HOLDOUT-1", "provenance": "BACKTEST",
                    "exchange": "DELTA", "instrument_id": "BTCUSDT", "timeframe": "1m",
                    "direction": "BULLISH", "strategy": "BREAKOUT_CONTINUATION",
                    "setup_id": "S-BTC-HOLDOUT-1", "terminal_outcome": "ORDER_NOT_CREATED",
                    "setup": {"bar": 0, "entry": 100.0, "stop_loss": 98.0,
                              "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                    "order": {}, "trade": {},
                }],
            }))
            holdout_report = service.run_candidate_holdout_diagnostic(
                candidate_version_id=candidate["candidate_version_id"],
                dataset_sha256=holdout_dataset["sha256"],
                opportunity_sha256=holdout_journal["sha256"],
                confirm_unseen_holdout=True,
            )
            self.assertEqual(holdout_report["outcome_independence"], "NOT_CERTIFIED")
            self.assertEqual(holdout_report["source_result_sha256"], candidate["result_sha256"])
            self.assertEqual(holdout_report["variation_fingerprint"],
                             candidate["variation_fingerprint"])
            self.assertEqual(holdout_report["training_end_timestamp"], 1_700_000_180)
            self.assertEqual(holdout_report["holdout_start_timestamp"], 1_700_000_240)
            self.assertFalse(holdout_report["metrics"]["performance_claim_allowed"])
            self.assertEqual(holdout_report["comparison"]["classification"],
                             "DESCRIPTIVE_GROSS_COMPARISON_UNVERIFIED_AND_UNCOSTED")
            self.assertEqual(holdout_report["comparison"]["candidate_population_count"], 1)
            self.assertEqual(holdout_report["comparison"]["baseline_population_count"], 1)
            self.assertTrue(holdout_report["comparison"]["same_holdout_population"])
            self.assertFalse(holdout_report["comparison"]["performance_claim_allowed"])
            self.assertEqual(holdout_report["comparison"]["baseline_outcome_summary"][
                "outcome_count"], 1)
            self.assertEqual(holdout_report["comparison"]["candidate_outcome_summary"][
                "outcome_count"], 1)
            self.assertEqual(
                holdout_report["descriptive_regime_summary"]["classification"],
                "DESCRIPTIVE_UNVERIFIED_CAUSAL_CANDLE_BUCKETS",
            )
            self.assertFalse(
                holdout_report["descriptive_regime_summary"]["labels_are_authenticated"]
            )
            self.assertEqual(
                holdout_report["hypothetical_cost_sensitivity"]["classification"],
                "HYPOTHETICAL_COST_BURDEN_STRESS_NOT_VENUE_ECONOMICS",
            )
            self.assertFalse(
                holdout_report["hypothetical_cost_sensitivity"]["actual_venue_costs_applied"]
            )
            self.assertEqual(
                holdout_report["descriptive_regime_summary"]["unclassified_outcome_count"], 2,
            )
            self.assertEqual(sum(holdout_report["comparison"]["candidate_outcome_summary"][
                "category_counts"].values()), 1)
            self.assertEqual(len(holdout_report["holdout_opportunity_ids_sha256"]), 64)
            self.assertEqual(holdout_report["baseline_metrics"]["cost_basis"],
                             "GROSS_COUNTERFACTUAL_NO_COSTS_MODELED")
            recovered_holdout = service.read_research_report(holdout_report["report_sha256"])
            self.assertEqual(recovered_holdout["report_sha256"], holdout_report["report_sha256"])
            self.assertEqual(recovered_holdout["candidate_version_id"],
                             candidate["candidate_version_id"])
            self.assertEqual(recovered_holdout["outcome_independence"], "NOT_CERTIFIED")
            self.assertEqual(len(recovered_holdout["holdout_reservation_sha256"]), 64)
            with self.assertRaisesRegex(ValueError, "reserved as an evaluated holdout"):
                service.create_campaign(
                    hypothesis=hypothesis, ranges={"rr": [2.0]}, max_experiments=1,
                    base_configuration={
                        "dataset_sha256": holdout_dataset["sha256"],
                        "opportunity_sha256": holdout_journal["sha256"],
                    },
                )
            with self.assertRaisesRegex(ValueError, "reserved as an evaluated holdout"):
                service.submit(
                    strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=holdout_dataset["sha256"],
                    start_timestamp=1_700_000_180,
                    end_timestamp=1_700_000_300,
                )
            second_dataset = service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                "timeframe": "1m", "raw": [
                    {"time": 1_700_000_360, "open": 100, "high": 101,
                     "low": 99, "close": 100, "volume": 1},
                    {"time": 1_700_000_420, "open": 100, "high": 102,
                     "low": 99, "close": 101, "volume": 1},
                    {"time": 1_700_000_480, "open": 101, "high": 105,
                     "low": 100, "close": 104, "volume": 1},
                ]
            }))
            second_journal = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [{
                    "canonical_id": "O-BTC-HOLDOUT-2", "provenance": "BACKTEST",
                    "exchange": "DELTA", "instrument_id": "BTCUSDT", "timeframe": "1m",
                    "direction": "BULLISH", "strategy": "BREAKOUT_CONTINUATION",
                    "setup_id": "S-BTC-HOLDOUT-2", "terminal_outcome": "ORDER_NOT_CREATED",
                    "setup": {"bar": 0, "entry": 100.0, "stop_loss": 98.0,
                              "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                    "order": {}, "trade": {},
                }],
            }))
            third_dataset = service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                "timeframe": "1m", "raw": [
                    {"time": 1_700_000_540, "open": 100, "high": 101,
                     "low": 99, "close": 100, "volume": 1},
                    {"time": 1_700_000_600, "open": 100, "high": 102,
                     "low": 99, "close": 101, "volume": 1},
                    {"time": 1_700_000_660, "open": 101, "high": 105,
                     "low": 100, "close": 104, "volume": 1},
                ]
            }))
            third_journal = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [{
                    "canonical_id": "O-BTC-HOLDOUT-3", "provenance": "BACKTEST",
                    "exchange": "DELTA", "instrument_id": "BTCUSDT", "timeframe": "1m",
                    "direction": "BULLISH", "strategy": "BREAKOUT_CONTINUATION",
                    "setup_id": "S-BTC-HOLDOUT-3", "terminal_outcome": "ORDER_NOT_CREATED",
                    "setup": {"bar": 0, "entry": 100.0, "stop_loss": 98.0,
                              "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                    "order": {}, "trade": {},
                }],
            }))
            fourth_dataset = service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                "timeframe": "1m", "raw": [
                    {"time": 1_700_000_720, "open": 100, "high": 101,
                     "low": 99, "close": 100, "volume": 1},
                    {"time": 1_700_000_780, "open": 100, "high": 102,
                     "low": 99, "close": 101, "volume": 1},
                    {"time": 1_700_000_840, "open": 101, "high": 105,
                     "low": 100, "close": 104, "volume": 1},
                ]
            }))
            fourth_journal = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [{
                    "canonical_id": "O-BTC-HOLDOUT-4", "provenance": "BACKTEST",
                    "exchange": "DELTA", "instrument_id": "BTCUSDT", "timeframe": "1m",
                    "direction": "BULLISH", "strategy": "BREAKOUT_CONTINUATION",
                    "setup_id": "S-BTC-HOLDOUT-4", "terminal_outcome": "ORDER_NOT_CREATED",
                    "setup": {"bar": 0, "entry": 100.0, "stop_loss": 98.0,
                              "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                    "order": {}, "trade": {},
                }],
            }))
            repeated_identity_journal = service.import_opportunity_archive(json.dumps({
                "schema": "9A-journal-v1", "events": [], "records": [{
                    "canonical_id": "O-BTC-HOLDOUT-2", "provenance": "BACKTEST",
                    "exchange": "DELTA", "instrument_id": "BTCUSDT", "timeframe": "1m",
                    "direction": "BULLISH", "strategy": "BREAKOUT_CONTINUATION",
                    "setup_id": "S-BTC-HOLDOUT-2-REUSED", "terminal_outcome": "ORDER_NOT_CREATED",
                    "setup": {"bar": 0, "entry": 100.0, "stop_loss": 98.0,
                              "take_profit": 104.0, "risk_reward": 2.0, "atr": 2.0},
                    "order": {}, "trade": {},
                }],
            }))
            report_count_before_reuse_check = len(service.research_reports())
            with self.assertRaisesRegex(ValueError, "reuse opportunity identities"):
                service.run_candidate_validation_suite(
                    candidate_version_id=candidate["candidate_version_id"],
                    periods=[
                        {"dataset_sha256": second_dataset["sha256"],
                         "opportunity_sha256": second_journal["sha256"]},
                        {"dataset_sha256": third_dataset["sha256"],
                         "opportunity_sha256": repeated_identity_journal["sha256"]},
                    ], confirm_unseen_holdouts=True,
                )
            self.assertEqual(len(service.research_reports()), report_count_before_reuse_check)
            suite = service.run_candidate_validation_suite(
                candidate_version_id=candidate["candidate_version_id"],
                periods=[
                    {"dataset_sha256": third_dataset["sha256"],
                     "opportunity_sha256": third_journal["sha256"]},
                    {"dataset_sha256": fourth_dataset["sha256"],
                     "opportunity_sha256": fourth_journal["sha256"]},
                ], confirm_unseen_holdouts=True,
            )
            self.assertEqual(suite["period_count"], 2)
            self.assertTrue(suite["ordered_periods"])
            self.assertEqual(suite["outcome_independence"], "NOT_CERTIFIED")
            self.assertEqual(
                suite["parameter_neighbourhood"]["classification"],
                "DESCRIPTIVE_REUSED_HOLDOUT_PARAMETER_SENSITIVITY",
            )
            self.assertEqual(suite["parameter_neighbourhood"]["tested_variation_count"], 2)
            self.assertFalse(suite["parameter_neighbourhood"]["performance_claim_allowed"])
            self.assertEqual(
                len(suite["parameter_neighbourhood"]["neighbours"][1]["periods"]), 2,
            )
            consistency = suite["parameter_neighbourhood"]["neighbours"][0][
                "period_consistency_vs_baseline"
            ]
            self.assertIn("expectancy", consistency)
            self.assertEqual(consistency["expectancy"]["observations"], 2)
            self.assertEqual(
                consistency["expectancy"]["positive_periods"]
                + consistency["expectancy"]["negative_periods"]
                + consistency["expectancy"]["zero_periods"], 2,
            )
            suite_summary = next(
                item for item in service.research_reports()
                if item["report_sha256"] == suite["report_sha256"]
            )
            self.assertEqual(
                suite_summary["parameter_neighbourhood_classification"],
                "DESCRIPTIVE_REUSED_HOLDOUT_PARAMETER_SENSITIVITY",
            )
            self.assertEqual(suite_summary["parameter_neighbourhood_variation_count"], 2)
            validation_version = service.save_validation_version(suite["report_sha256"])
            self.assertEqual(validation_version["lineage_type"], "VALIDATION_VERSION")
            self.assertEqual(
                validation_version["parent_candidate_version_id"],
                candidate["candidate_version_id"],
            )
            self.assertEqual(
                validation_version["metrics"]["validation_report_sha256"],
                suite["report_sha256"],
            )
            self.assertEqual(validation_version["metrics"]["outcome_independence"],
                             "NOT_CERTIFIED")
            self.assertFalse(validation_version["activation_allowed"])
            self.assertEqual(
                service.save_validation_version(suite["report_sha256"]),
                validation_version,
            )
            ranked_validation = next(
                item for item in service.research_ranking()["candidates"]
                if item["candidate_id"] == completed[0]["job_id"]
            )
            self.assertEqual(
                ranked_validation["validation_status"],
                "MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC",
            )
            self.assertEqual(
                ranked_validation["validation_report_sha256"], suite["report_sha256"],
            )
            self.assertEqual(ranked_validation["validation_outcome_independence"],
                             "NOT_CERTIFIED")
            self.assertIsNone(ranked_validation["rank"])
            suite_reservations = [
                item for item in service.holdout_reservations()
                if item["candidate_version_id"] == candidate["candidate_version_id"]
                and item["dataset_sha256"] in {
                    third_dataset["sha256"], fourth_dataset["sha256"]
                }
            ]
            self.assertEqual(len(suite_reservations), 2)
            self.assertEqual(
                [item["sequence"] for item in suite_reservations],
                list(range(suite_reservations[0]["sequence"],
                           suite_reservations[0]["sequence"] + 2)),
            )
            self.assertEqual(
                suite_reservations[1]["previous_reservation_sha256"],
                suite_reservations[0]["reservation_sha256"],
            )
            self.assertIn("expectancy", suite["candidate_minus_baseline_period_summary"])
            self.assertTrue(all(period["comparison"]["same_holdout_population"]
                                for period in suite["periods"]))
            self.assertTrue(all(
                period["descriptive_regime_summary"]["classification"]
                == "DESCRIPTIVE_UNVERIFIED_CAUSAL_CANDLE_BUCKETS"
                for period in suite["periods"]
            ))
            self.assertTrue(all(
                period["hypothetical_cost_sensitivity"]["classification"]
                == "HYPOTHETICAL_COST_BURDEN_STRESS_NOT_VENUE_ECONOMICS"
                for period in suite["periods"]
            ))
            with self.assertRaisesRegex(ValueError, "must be distinct"):
                service.run_candidate_holdout_diagnostic(
                    candidate_version_id=candidate["candidate_version_id"],
                    dataset_sha256=candle_digest["sha256"],
                    opportunity_sha256=holdout_journal["sha256"],
                    confirm_unseen_holdout=True,
                )
            with self.assertRaisesRegex(ValueError, "distinct from candidate training journal"):
                service.run_candidate_holdout_diagnostic(
                    candidate_version_id=candidate["candidate_version_id"],
                    dataset_sha256=holdout_dataset["sha256"],
                    opportunity_sha256=opportunity_digest["sha256"],
                    confirm_unseen_holdout=True,
                )
            overlapping_journal = dict(journal, records=[dict(
                journal["records"][0], setup_id="S-BTC-OVERLAP")])
            overlap_archive = service.import_opportunity_archive(
                json.dumps(overlapping_journal))
            with self.assertRaisesRegex(ValueError,
                                        "already used|reserved as an evaluated holdout|reuses candidate training opportunity identities"):
                service.run_candidate_holdout_diagnostic(
                    candidate_version_id=candidate["candidate_version_id"],
                    dataset_sha256=holdout_dataset["sha256"],
                    opportunity_sha256=overlap_archive["sha256"],
                    confirm_unseen_holdout=True,
                )
            self.assertEqual(service.save_candidate_version(completed[0]["job_id"]), candidate)
            improved_hypothesis = dict(hypothesis)
            improved_hypothesis.update({
                "description": "Refine the recorded breakout hypothesis after candidate review.",
                "lineage_type": "IMPROVED_VERSION",
                "parent_candidate_version_id": candidate["candidate_version_id"],
            })
            improved = service.create_campaign(
                hypothesis=improved_hypothesis, ranges={"rr": [2.0]},
                max_experiments=1,
                base_configuration={"dataset_sha256": candle_digest["sha256"],
                                    "opportunity_sha256": opportunity_digest["sha256"]},
            )
            self.assertEqual(improved["hypothesis"]["parent_candidate_version_id"],
                             candidate["candidate_version_id"])
            persisted = service.state_root / "research-reports" / (
                evidence["report_sha256"] + ".json"
            )
            self.assertTrue(persisted.is_file())
            advisory = service.campaign_advisory_report(campaign["campaign_id"])
            self.assertEqual(advisory["classification"],
                             "DETERMINISTIC_9H_ADVISORY_NOT_EXTERNAL_AI")
            self.assertEqual(advisory["researcher_report"]["phase"], "9H")
            self.assertFalse(advisory["researcher_report"]["production_ready"])
            self.assertEqual(advisory["dataset_sha256"], candle_digest["sha256"])
            self.assertEqual(advisory["opportunity_sha256"], opportunity_digest["sha256"])
            self.assertEqual(len(advisory["linked_variation_jobs"]), 2)
            roles = {item["role"]: item for item in advisory["agent_role_views"]}
            self.assertEqual(set(roles), {
                "Market Analyst", "Pattern Researcher", "Strategy Designer",
                "Performance Analyst", "Failure Analyst", "Regime Analyst",
                "Research Coordinator",
            })
            self.assertEqual(roles["Regime Analyst"]["status"],
                             "BLOCKED_MISSING_VERIFIED_REGIME_LABELS")
            self.assertEqual(roles["Market Analyst"]["observations"][0]["bar_count"], 4)
            self.assertTrue(all(ref for item in advisory["agent_role_views"]
                                for ref in item["evidence_refs"]))
            from core.research.researcher.providers import OpenAIProvider
            with patch.object(OpenAIProvider, "available", return_value=True), \
                    patch.object(OpenAIProvider, "interpret_evidence", return_value={
                        "observations": [{
                            "text": "The fixture has one persisted event outcome.",
                            "evidence_refs": ["experiment:" + str(
                                advisory["linked_variation_jobs"][0]["experiment_id"]
                            )],
                        }],
                        "open_questions": [], "evidence_gaps": [],
                    }) as mocked_interpret:
                external = service.campaign_advisory_report(
                    campaign["campaign_id"], provider_name="openai"
                )
            self.assertEqual(external["classification"],
                             "EXTERNAL_AI_ADVISORY_RESEARCH_ONLY")
            self.assertTrue(external["external_interpretation"][
                "explicit_external_transfer_confirmation"
            ])
            self.assertEqual(external["external_interpretation"][
                "interpretation"]["observations"][0]["evidence_refs"],
                ["experiment:" + str(advisory["linked_variation_jobs"][0]["experiment_id"])])
            self.assertEqual(mocked_interpret.call_count, 1)
            transferred_evidence = mocked_interpret.call_args.args[0]
            self.assertEqual(transferred_evidence["agent_role_views"],
                             external["agent_role_views"])
            allowed = set(external["external_interpretation"]["evidence_refs_allowed"])
            self.assertTrue(all(ref in allowed for item in external["agent_role_views"]
                                for ref in item["evidence_refs"]))
            reopened = ResearchBacktestService(
                state_root=service.state_root, data_root=service.data_root,
                policy_manager=self.manager,
            )
            try:
                self.assertEqual(len(reopened.list_campaigns()), 3)
                self.assertEqual(len(reopened.research_candidates()), 2)
                reopened_validation = next(
                    item for item in reopened.research_candidates()
                    if item["lineage_type"] == "VALIDATION_VERSION"
                )
                self.assertEqual(
                    reopened_validation["candidate_version_id"],
                    validation_version["candidate_version_id"],
                )
                self.assertEqual(
                    reopened_validation["parent_candidate_version_id"],
                    candidate["candidate_version_id"],
                )
                self.assertEqual(len(reopened.opportunity_archives()), 7)
                self.assertTrue(all(job["status"] == "COMPLETED"
                                    for job in reopened.recent()
                                    if job.get("campaign_id") == campaign["campaign_id"]))
                restored_cost = reopened.get_results(cost_job["job_id"])
                self.assertEqual(restored_cost["metrics"]["cost_basis"],
                                 "USER_ASSUMED_BPS_NOT_VENUE_VERIFIED")
                self.assertEqual(restored_cost["outcomes"][0]["gross_pnl"],
                                 cost_report["outcomes"][0]["gross_pnl"])
                self.assertEqual(restored_cost["outcomes"][0]["pnl"],
                                 cost_report["outcomes"][0]["pnl"])
                self.assertTrue((reopened.state_root / "holdout-reservations.jsonl").is_file())
                with self.assertRaisesRegex(ValueError,
                                            "reserved as an evaluated holdout"):
                    reopened.submit(
                        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                        dataset_sha256=holdout_dataset["sha256"],
                        start_timestamp=1_700_000_180,
                        end_timestamp=1_700_000_300,
                    )
                saved_reports = reopened.research_reports()
                self.assertEqual(len(saved_reports), 8)
                restored = reopened.read_research_report(external["report_sha256"])
                self.assertEqual(restored["classification"],
                                 "EXTERNAL_AI_ADVISORY_RESEARCH_ONLY")
                report_path = (reopened.state_root / "research-reports" /
                               (external["report_sha256"] + ".json"))
                tampered = json.loads(report_path.read_text(encoding="utf-8"))
                tampered["classification"] = "ALTERED"
                report_path.write_text(json.dumps(tampered), encoding="utf-8")
                with self.assertRaises(BacktestRequestError):
                    reopened.read_research_report(external["report_sha256"])
                self.assertNotIn(external["report_sha256"], {
                    item["report_sha256"] for item in reopened.research_reports()
                })
            finally:
                reopened.shutdown()
        finally:
            service.shutdown()

    def test_trade_level_result_artifact_is_bounded_persistent_and_job_linked(self):
        detail = {
            "metrics": {"processed_bars": 3, "net_profit": 2.0},
            "trades": [{"trade_id": "trade-a", "pnl": 2.0}],
            "equity_curve": [[1_700_000_120, 1002.0]],
            "detail_available": True,
        }
        service = ResearchBacktestService(
            state_root=self.state / "trade-detail", data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: detail,
        )
        try:
            job = service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
            completed = self._wait_service(service, job["job_id"])
            self.assertTrue(completed["detail_available"])
            result = service.get_results(job["job_id"])
            self.assertEqual(result["job_id"], job["job_id"])
            self.assertEqual(result["trades"], detail["trades"])
            self.assertEqual(result["equity_curve"], detail["equity_curve"])
            self.assertEqual(result["run_configuration"]["strategy_id"], job["strategy_id"])
            self.assertEqual(result["run_configuration"]["dataset_sha256"], self.digest)
            self.assertEqual(result["run_configuration"]["selected_rr"], "0.5:20")
            environment = job["software_environment"]
            self.assertEqual(environment["capture_status"], "DECLARED_INPUTS_ONLY")
            self.assertEqual(len(environment["replay_source_sha256"]), 64)
            self.assertIn(
                "core/research/counterfactual/opportunity_simulator.py",
                environment["replay_source_files"],
            )
            self.assertIn(
                "core/research/lab/experiment_config.py",
                environment["replay_source_files"],
            )
            self.assertEqual(len(environment["requirements_sha256"]), 64)
            self.assertEqual(len(environment["build_manifest_sha256"]), 64)
            self.assertEqual(
                result["run_configuration"]["environment_python_version"],
                environment["python_version"],
            )
            self.assertEqual(
                result["run_configuration"]["environment_build_manifest_sha256"],
                environment["build_manifest_sha256"],
            )
            self.assertEqual(
                result["run_configuration"]["end_timestamp_exclusive"],
                1_700_000_180,
            )
            self.assertEqual(
                result["reproducibility"]["status"],
                "PARTIAL_CONFIGURATION_DATASET_AND_DECLARED_ENVIRONMENT",
            )
            self.assertIn(
                "installed dependency versions and complete runtime environment pinning",
                result["reproducibility"]["not_established"],
            )
            restored = ResearchBacktestService(
                state_root=self.state / "trade-detail", data_root=self.data,
                policy_manager=self.manager, runner=lambda *_: {},
            )
            try:
                self.assertEqual(restored.get_results(job["job_id"]), result)
            finally:
                restored.shutdown()
            result_path = service._results_root / (job["job_id"] + ".json")
            result_path.write_text("{}\n", encoding="utf-8")
            self.assertIsNone(service.get_results(job["job_id"]))
        finally:
            service.shutdown()

    def test_closed_trade_detail_preserves_booked_cost_and_exit_fields(self):
        from types import SimpleNamespace

        row = ResearchBacktestService._trade_detail(SimpleNamespace(
            trade_id="trade-1", strategy_id="strategy-a", symbol="BTCUSDT",
            direction="BULLISH", entry_time=10, exit_time=20, entry=100.0,
            initial_stop_loss=90.0, stop_loss=95.0, take_profit=120.0,
            exit_price=120.0, quantity=2.0, pnl=37.0, commission=2.0,
            slippage=1.0, funding=0.0, exit_reason="TAKE_PROFIT",
            ambiguous=False, bars_held=3,
        ))
        self.assertEqual(row["pnl"], 37.0)
        self.assertEqual(row["commission"], 2.0)
        self.assertEqual(row["slippage"], 1.0)
        self.assertEqual(row["initial_stop_loss"], 90.0)
        self.assertEqual(row["take_profit"], 120.0)
        self.assertEqual(row["exit_reason"], "TAKE_PROFIT")

    def test_missing_explicit_strategy_policy_fails_before_creating_job(self):
        self.manager.available = False
        with self.assertRaises(BacktestPolicyUnavailable):
            self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        self.assertEqual(self.service.recent(), [])
        self.assertEqual(self.runs, [])

    def test_metadata_only_or_unknown_strategy_is_not_executable(self):
        with self.assertRaises(BacktestRequestError):
            self.service.submit(
                strategy_id="strat_00000000000000000000000000000099",
                dataset_sha256=self.digest,
                start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        self.assertEqual(self.service.recent(), [])
        self.assertEqual(self.runs, [])

    def test_executable_strategy_catalog_is_explicit_and_bounded(self):
        rows = ResearchBacktestService.available_strategies()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["strategy_id"],
                         INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        self.assertEqual(rows[0]["availability"], "EXECUTABLE_DIAGNOSTIC_ONLY")

    def test_changed_dataset_fingerprint_and_invalid_windows_are_rejected(self):
        with self.assertRaises(BacktestRequestError):
            self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256="0" * 64, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        with self.assertRaises(BacktestRequestError):
            self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest, start_timestamp=True,
                end_timestamp=1_700_000_180,
            )
        self.assertEqual(self.service.recent(), [])

    def test_walk_forward_rejects_a_request_with_fewer_than_two_test_folds(self):
        with self.assertRaises(BacktestRequestError):
            self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest,
                start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
                walk_forward={"train_bars": 2, "test_bars": 1,
                              "step_bars": 1},
            )
        self.assertEqual(self.service.recent(), [])
        self.assertEqual(self.runs, [])

    def test_saved_configuration_is_validated_persisted_and_reloaded(self):
        saved = self.service.save_configuration(
            name="morning replay", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        self.assertEqual(saved["selected_rr"], "0.5:20")
        self.assertEqual(saved["policy_version"], 4)
        self.assertEqual(saved["strategy_version"], "1.0.0")
        self.assertEqual(saved["dataset_sha256"], self.digest)
        self.assertEqual(self.runs, [], "saving a setup must not run a backtest")

        restored = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: {"processed_bars": 3},
        )
        try:
            self.assertEqual(restored.saved_configurations(), [saved])
            job = restored.submit_configuration(saved["configuration_id"])
            completed = self._wait_service(restored, job["job_id"])
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(completed["selected_rr"], "0.5:20")
            self.assertEqual(completed["policy_version"], 4)
        finally:
            restored.shutdown()

    def test_saved_configuration_rejects_ambiguous_names_and_bad_windows(self):
        kwargs = {
            "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            "dataset_sha256": self.digest,
            "start_timestamp": 1_700_000_000,
            "end_timestamp": 1_700_000_180,
        }
        self.service.save_configuration(name="Replay A", **kwargs)
        with self.assertRaisesRegex(BacktestRequestError, "already uses this name"):
            self.service.save_configuration(name=" replay a ", **kwargs)
        with self.assertRaisesRegex(BacktestRequestError, "at least two dataset candles"):
            self.service.save_configuration(
                name="one bar", start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_060,
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=self.digest,
            )
        self.assertEqual(len(self.service.saved_configurations()), 1)

    def test_saved_configuration_refuses_policy_or_strategy_version_drift(self):
        saved = self.service.save_configuration(
            name="versioned replay", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        self.manager.definition.policy_version += 1
        with self.assertRaisesRegex(BacktestPolicyUnavailable, "policy version changed"):
            self.service.submit_configuration(saved["configuration_id"])
        self.manager.definition.policy_version -= 1
        self.manager.definition.strategy_version = "2.0.0"
        with self.assertRaisesRegex(BacktestPolicyUnavailable,
                                    "strategy version changed"):
            self.service.submit_configuration(saved["configuration_id"])
        self.assertEqual(self.service.recent(), [])
        self.assertEqual(self.runs, [])

    def test_failed_saved_configuration_write_rolls_back_memory_and_temp_file(self):
        with patch("core.monitoring.research_backtest_service.os.replace",
                   side_effect=OSError("injected saved-config replace failure")):
            with self.assertRaisesRegex(BacktestRequestError, "could not be persisted"):
                self.service.save_configuration(
                    name="interrupted", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                    end_timestamp=1_700_000_180,
                )
        self.assertEqual(self.service.saved_configurations(), [])
        self.assertFalse(self.service._configurations_path.exists())
        self.assertEqual(list(self.state.glob("configurations-*.tmp")), [])

    def test_corrupt_saved_configuration_file_is_preserved_and_blocks_replacement(self):
        self.service.shutdown()
        raw = b'{"schema":"wrong","configurations":[]}'
        self.service._configurations_path.write_bytes(raw)
        reopened = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: {},
        )
        try:
            with self.assertRaisesRegex(BacktestRequestError, "unavailable"):
                reopened.saved_configurations()
            with self.assertRaisesRegex(BacktestRequestError, "unavailable"):
                reopened.save_configuration(
                    name="replacement", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=self.digest, start_timestamp=1_700_000_000,
                    end_timestamp=1_700_000_180,
                )
            self.assertEqual(reopened._configurations_path.read_bytes(), raw)
        finally:
            reopened.shutdown()

    def test_saved_configuration_rejects_malformed_target_without_rewriting_file(self):
        saved = self.service.save_configuration(
            name="valid before corruption",
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        payload = json.loads(self.service._configurations_path.read_text(encoding="utf-8"))
        payload["configurations"][0]["selected_rr"] = "1:6"
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.service._configurations_path.write_bytes(raw)
        self.service.shutdown()
        reopened = ResearchBacktestService(
            state_root=self.state, data_root=self.data,
            policy_manager=self.manager, runner=lambda *_: {},
        )
        try:
            with self.assertRaisesRegex(BacktestRequestError, "unavailable"):
                reopened.saved_configurations()
            with self.assertRaisesRegex(BacktestRequestError, "unavailable"):
                reopened.submit_configuration(saved["configuration_id"])
            self.assertEqual(reopened._configurations_path.read_bytes(), raw)
        finally:
            reopened.shutdown()

    def test_persisted_configuration_requires_stable_strategy_identity(self):
        saved = self.service.save_configuration(
            name="valid identity", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        invalid = dict(saved, strategy_id="BTCUSDT")
        self.assertFalse(ResearchBacktestService._valid_configuration_record(invalid))

    def test_saved_configuration_can_be_deleted_without_deleting_result_history(self):
        saved = self.service.save_configuration(
            name="remove setup only", strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=self.digest, start_timestamp=1_700_000_000,
            end_timestamp=1_700_000_180,
        )
        deleted = self.service.delete_configuration(saved["configuration_id"])
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.service.saved_configurations(), [])
        self.assertTrue(self.service._configurations_path.exists())

    def test_duplicate_timestamps_are_rejected(self):
        path = self.data / "sample.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["raw"][1]["time"] = payload["raw"][0]["time"]
        path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with self.assertRaises(BacktestRequestError):
            self.service.submit(
                strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                dataset_sha256=digest, start_timestamp=1_700_000_000,
                end_timestamp=1_700_000_180,
            )
        self.assertEqual(self.runs, [])

    def test_local_dataset_import_is_content_addressed_and_never_overwrites(self):
        source = self.data / "sample.json"
        payload = json.loads(source.read_text(encoding="utf-8"))
        raw_json = json.dumps(payload, indent=2)
        before = {path.name: path.read_bytes() for path in self.data.iterdir()}

        imported = self.service.import_dataset(raw_json)
        self.assertEqual(imported["status"], "UNVERIFIED_LOCAL_CACHE")
        self.assertEqual(imported["provenance_label"], "UNVERIFIED")
        self.assertFalse(imported["already_present"])
        stored = self.data / imported["name"]
        self.assertTrue(stored.name.startswith("dataset-" + imported["sha256"]))
        self.assertEqual(hashlib.sha256(stored.read_bytes()).hexdigest(),
                         imported["sha256"])
        self.assertEqual(stored.read_bytes(), raw_json.encode("utf-8"))
        self.assertEqual(source.read_bytes(), before["sample.json"])

        repeated = self.service.import_dataset(raw_json)
        self.assertTrue(repeated["already_present"])
        self.assertEqual(repeated["name"], imported["name"])
        self.assertEqual(source.read_bytes(), before["sample.json"])

    def test_local_dataset_import_rejects_invalid_schema_without_writing(self):
        before = {path.name for path in self.data.iterdir()}
        with self.assertRaises(BacktestRequestError):
            self.service.import_dataset(
                '{"schema_version":"unsupported","raw":[]}'
            )
        self.assertEqual({path.name for path in self.data.iterdir()}, before)

    def test_local_dataset_import_rejects_non_increasing_timestamps(self):
        source = self.data / "sample.json"
        payload = json.loads(source.read_text(encoding="utf-8"))
        payload["raw"][2]["time"] = payload["raw"][1]["time"]
        before = {path.name for path in self.data.iterdir()}
        with self.assertRaises(BacktestRequestError):
            self.service.import_dataset(json.dumps(payload))
        self.assertEqual({path.name for path in self.data.iterdir()}, before)

    def test_local_dataset_import_rejects_duplicate_json_keys_without_writing(self):
        before = {path.name for path in self.data.iterdir()}
        with self.assertRaises(BacktestRequestError):
            self.service.import_dataset(
                '{"schema_version":"gate-a-raw-v1","schema_version":"other",'
                '"symbol":"BTCUSDT","timeframe":"1m","raw":[]}'
            )
        self.assertEqual({path.name for path in self.data.iterdir()}, before)

    def test_local_dataset_import_creates_missing_fixed_cache_directory(self):
        root = self.data / "created-on-explicit-import"
        source = self.data / "sample.json"
        service = ResearchBacktestService(
            state_root=self.state / "new-cache", data_root=root,
            policy_manager=self.manager, runner=lambda *_: {},
        )
        try:
            imported = service.import_dataset(source.read_text(encoding="utf-8"))
            self.assertTrue(root.is_dir())
            self.assertEqual(imported["status"], "UNVERIFIED_LOCAL_CACHE")
            self.assertTrue((root / imported["name"]).is_file())
        finally:
            service.shutdown()

    def test_canonical_backtester_replay_uses_isolated_local_candles(self):
        import importlib
        trading_policy_module = importlib.import_module("core.risk.trading_policy")

        service = ResearchBacktestService(
            state_root=self.state / "canonical", data_root=self.data,
            policy_manager=self.manager,
        )
        try:
            with patch.object(trading_policy_module, "_manager", self.manager):
                job = service.submit(
                    strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=self.digest,
                    start_timestamp=1_700_000_000,
                    end_timestamp=1_700_000_180,
                    execution_cost_overrides={"commission_rate": 0.001,
                                              "slippage_bps": 5.0},
                )
                completed = self._wait_service(service, job["job_id"])
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(completed["metrics"]["processed_bars"], 3)
            self.assertEqual(completed["classification"],
                             "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE")
            result = service.get_results(job["job_id"])
            self.assertIsNotNone(result)
            self.assertEqual(len(result["trades"]),
                             completed["metrics"]["closed_trades"])
            self.assertIsInstance(result["equity_curve"], list)
            self.assertEqual(result["run_configuration"]["execution_assumptions"][
                "cost_provenance"], "USER_ASSUMED_NOT_VENUE_VERIFIED")
            self.assertEqual(result["run_configuration"]["execution_assumptions"][
                "commission_rate"], 0.001)
            self.assertEqual(result["run_configuration"]["execution_assumptions"][
                "slippage_bps"], 5.0)
        finally:
            service.shutdown()

    def test_canonical_walk_forward_keeps_overlapping_fold_economics_separate(self):
        import importlib
        trading_policy_module = importlib.import_module("core.risk.trading_policy")
        rows = []
        for index in range(12):
            base = 100 + (index % 4)
            rows.append({"time": 1_700_000_000 + index * 60,
                         "open": base, "high": base + 1,
                         "low": base - 1, "close": base + 0.25,
                         "volume": 1})
        payload = {"schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                   "timeframe": "1m", "raw": rows}
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        path = self.data / "walk-forward.json"
        path.write_bytes(encoded)
        digest = hashlib.sha256(encoded).hexdigest()
        service = ResearchBacktestService(
            state_root=self.state / "walk-forward", data_root=self.data,
            policy_manager=self.manager,
        )
        try:
            with patch.object(trading_policy_module, "_manager", self.manager):
                job = service.submit(
                    strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=digest,
                    start_timestamp=1_700_000_000,
                    end_timestamp=1_700_000_000 + 12 * 60,
                    walk_forward={"train_bars": 3, "test_bars": 2,
                                  "step_bars": 1},
                )
                completed = self._wait_service(service, job["job_id"])
            self.assertEqual(completed["status"], "COMPLETED")
            self.assertEqual(completed["analysis_type"],
                             "ROLLING_WALK_FORWARD_DIAGNOSTIC")
            result = service.get_results(job["job_id"])
            self.assertIsNotNone(result)
            self.assertEqual(result["analysis_type"],
                             "ROLLING_WALK_FORWARD_DIAGNOSTIC")
            metrics = result["metrics"]
            self.assertTrue(metrics["test_windows_overlap"])
            self.assertEqual(metrics["aggregate_semantics"],
                             "OVERLAPPING_FOLD_EXPOSURE_SUM")
            self.assertFalse(metrics["independent_aggregation_available"])
            self.assertIsNone(metrics["unique_total_oos_trades"])
            self.assertIsNone(metrics["unique_net_oos_profit"])
            self.assertEqual(len(result["folds"]), 8)
            self.assertGreater(metrics["exposure_sum_oos_trades"], -1)
            self.assertEqual(result["equity_curve"], [])
            self.assertEqual(result["trades"], [])
        finally:
            service.shutdown()

    @staticmethod
    def _wait_service(service, job_id):
        # Canonical replay can compete with the remaining service tests for
        # CPU and filesystem I/O. A five second bound flakes under the full
        # focused suite even though the same persisted job completes in
        # isolation; retain a finite bound and report queue evidence on expiry.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = service.get(job_id)
            if job["status"] not in {"PENDING", "RUNNING"}:
                return job
            time.sleep(0.01)
        job = service.get(job_id)
        raise AssertionError(
            "canonical replay did not reach a terminal state: status=%s queue=%s" %
            (job.get("status"), service.queue_status())
        )


class TestAccumulationSessionReconciliation(unittest.TestCase):
    def test_runtime_admission_is_revoked_when_rebuilt_evidence_fingerprint_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp) / "QuantEngine" / "research" / "backtests"
            service = ResearchBacktestService(state_root=state_root)
            try:
                subject = {
                    "session_id": "fixture-runtime-session",
                    "provider": "DELTA_PUBLIC_REST",
                    "symbol": "BTCUSDT", "timeframe": "1m",
                    "dataset_sha256": "a" * 64,
                    "start_timestamp": 60,
                    "end_timestamp_exclusive": 300060,
                    "evidence_source": "CANONICAL_RUNTIME_JOURNALS",
                    "evidence_fingerprint": "b" * 64,
                }
                measurements = {
                    "unique_candles": 5000, "continuity_ratio": 1.0,
                    "missing_pct": 0.0, "zero_volume_pct": 0.0,
                    "invalid_ohlc": 0, "provenance_complete": True,
                    "market_type_verified": True, "freshness_ok": True,
                    "cost_profile_compatible": True, "holdout_clear": True,
                }
                admitted = service._runtime_admission_store.assess_and_record(
                    subject, measurements,
                    usage_classification="COLLECTION_VERIFIED",
                    evidence_verified=True,
                )
                with patch.object(service, "assess_runtime_admission", return_value={
                    "status": "ADMITTED_FOR_RESEARCH",
                    "subject_sha256": "c" * 64,
                }):
                    result = service._verify_current_runtime_admission(
                        admitted["admission_id"],
                        dataset_sha256=subject["dataset_sha256"],
                        symbol=subject["symbol"], timeframe=subject["timeframe"],
                        start_timestamp=subject["start_timestamp"],
                        end_timestamp_exclusive=subject["end_timestamp_exclusive"],
                    )
                self.assertFalse(result["valid"])
                self.assertEqual(
                    service._runtime_admission_store.list_decisions()[0]["status"],
                    "REVOKED",
                )
            finally:
                service.shutdown()

    def test_reconcile_counts_persisted_closed_candles_and_keeps_gaps(self):
        from datetime import datetime, timezone

        from core.research.accumulation import SessionStore, new_session
        from data.delta.closed_candle_delivery_journal import ClosedCandleDeliveryJournal

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "QuantEngine"
            state_root = root / "research" / "backtests"
            service = ResearchBacktestService(
                state_root=state_root,
                accumulation_repair_interval_seconds=1,
            )
            try:
                def iso(timestamp):
                    return datetime.fromtimestamp(
                        timestamp, timezone.utc).isoformat()

                store = SessionStore(state_root / "accumulation-sessions.json")
                session = new_session(
                    "rest-fixture-BTCUSDT-1m",
                    provider="DELTA_PUBLIC_REST", timeframe="1m",
                    instruments=("BTCUSDT",), start_timestamp=iso(120),
                )
                store.create(session)
                store.apply("rest-fixture-BTCUSDT-1m", "RUNNING",
                            timestamp=iso(120))
                store.apply("rest-fixture-BTCUSDT-1m", "INTERRUPTED",
                            timestamp=iso(360), reason="fixture_stop")

                journal = ClosedCandleDeliveryJournal(
                    root / "paper-lifecycle" / "market-data"
                    / "closed-candle-deliveries.jsonl")
                for stamp in (120, 180, 300):
                    journal.append(
                        observed_at=stamp + 60, symbol="BTCUSDT", resolution="1m",
                        candle_start_timestamp=stamp, dispatch_allowed=True,
                        dispatch_reason="MARKET_DATA_ACCEPTED", callback_result="TRUE",
                        session_id="rest-fixture-BTCUSDT-1m",
                    )
                journal.append(
                    observed_at=240, symbol="ETHUSDT", resolution="1m",
                    candle_start_timestamp=180, dispatch_allowed=True,
                    dispatch_reason="MARKET_DATA_ACCEPTED", callback_result="TRUE",
                )

                deadline = time.monotonic() + 3
                repair_status = service.accumulation_status()["index_repair"]
                while (repair_status.get("records_repaired", 0) < 3
                       and time.monotonic() < deadline):
                    time.sleep(0.02)
                    repair_status = service.accumulation_status()["index_repair"]
                self.assertEqual(repair_status["records_repaired"], 3, repair_status)
                self.assertEqual(
                    repair_status["records_without_session_identity"], 1,
                    repair_status,
                )
                repeated_repair = service._repair_accumulation_index()
                self.assertEqual(repeated_repair["records_repaired"], 0)
                self.assertEqual(repeated_repair["records_already_indexed"], 3)

                result = service.reconcile_accumulation_session(
                    "rest-fixture-BTCUSDT-1m")

                self.assertEqual(result["status"], "COMPLETED_WITH_GAPS")
                self.assertTrue(result["reconciled"])
                health = result["final"]["symbols"]["BTCUSDT"]
                self.assertEqual(health["expected_closed_candles"], 4)
                self.assertEqual(health["unique_candles"], 3)
                self.assertEqual(health["missing_expected_candles"], 1)
                overview = service.accumulation_status()
                persisted_progress = overview["sessions"][0]["incremental_progress"][0]
                self.assertEqual(persisted_progress["unique_successful_candles"], 3)
                self.assertEqual(persisted_progress["expected_closed_candles"], 4)
                self.assertEqual(persisted_progress["missing_expected_candles"], 1)
                stored = store.get("rest-fixture-BTCUSDT-1m")
                self.assertEqual(stored["status"], "COMPLETED_WITH_GAPS")
                self.assertEqual(stored["end_timestamp"], iso(360))
                self.assertEqual(stored["usage_classification"], "COLLECTED_UNASSESSED")
                repeated = service.reconcile_accumulation_session(
                    "rest-fixture-BTCUSDT-1m")
                self.assertTrue(repeated["already_reconciled"])
                self.assertEqual(repeated["final"], result["final"])
            finally:
                service.shutdown()


if __name__ == "__main__":
    unittest.main()

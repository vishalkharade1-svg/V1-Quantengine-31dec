"""Authentication and scope tests for the local research backtest API."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.monitoring.workstation_application_api import (
    API_PREFIX, WorkstationApplicationApiServer,
)
from core.paper_trading.operator_auth import ROLE_RESOLVER, PaperOperatorAuth
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


class _Engine:
    _runtimes = {}


class _Lifecycle:
    pass


class _Backtests:
    def __init__(self):
        self.requests = []
        self.imports = []
        self.configurations = []
        self.configuration_saves = []
        self.configuration_deletes = []
        self.configuration_runs = []
        self.cancelled = []
        self.retried = []
        self.opportunity_imports = []
        self.opportunity_derivations = []
        self.sensex_imports = []
        self.sensex_evaluations = []
        self.campaign_runs = []
        self.campaign_reports = []
        self.campaign_advisories = []
        self.candidate_saves = []
        self.validation_version_saves = []
        self.ranking_requests = []
        self.admission_assessments = []
        self.admission_binds = []
        self.admission_revocations = []
        self.accumulation_reconciliations = []
        from types import SimpleNamespace
        self._runtime_admission_store = SimpleNamespace(
            revoke=lambda admission_id, *, reason: self.admission_revocations.append(
                (admission_id, reason)))

    def assess_runtime_admission(self, session_id, dataset_sha256):
        self.admission_assessments.append((session_id, dataset_sha256))
        return {"admission_id": "admission-fixture", "status": "BLOCKED",
                "readiness": "INSUFFICIENT_HISTORY"}

    def attach_runtime_admission(self, dataset_sha256, admission_id, *,
                                 start_timestamp, end_timestamp_exclusive):
        self.admission_binds.append((dataset_sha256, admission_id,
                                     start_timestamp, end_timestamp_exclusive))
        return {"dataset_sha256": dataset_sha256, "admission_id": admission_id,
                "status": "ADMISSION_BOUND"}

    def revoke_runtime_admission(self, admission_id, *, reason):
        self.admission_revocations.append((admission_id, reason))
        return {"admission_id": admission_id, "status": "REVOKED",
                "active_jobs_cancelled": []}

    def reconcile_accumulation_session(self, session_id):
        self.accumulation_reconciliations.append(session_id)
        return {"session_id": session_id, "status": "COMPLETED_WITH_GAPS",
                "reconciled": True}

    def saved_configurations(self):
        return list(self.configurations)

    def save_configuration(self, **kwargs):
        self.configuration_saves.append(kwargs)
        result = {"configuration_id": "00000000-0000-4000-8000-000000000002",
                  "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
                  **kwargs}
        self.configurations = [result]
        return result

    def delete_configuration(self, configuration_id):
        self.configuration_deletes.append(configuration_id)
        self.configurations = []
        return {"configuration_id": configuration_id, "deleted": True}

    def submit_configuration(self, configuration_id):
        self.configuration_runs.append(configuration_id)
        return {"job_id": "00000000-0000-4000-8000-000000000003",
                "status": "PENDING",
                "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE"}

    def import_dataset(self, raw_json):
        self.imports.append(raw_json)
        payload = json.loads(raw_json)
        return {"name": "dataset-test.json", "sha256": "b" * 64,
                "symbol": payload.get("symbol"), "timeframe": payload.get("timeframe"),
                "rows_declared": len(payload.get("raw", [])),
                "status": "UNVERIFIED_LOCAL_CACHE", "already_present": False}

    def submit(self, **kwargs):
        self.requests.append(kwargs)
        return {"job_id": "00000000-0000-4000-8000-000000000001",
                "status": "PENDING",
                "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE"}

    def queue_status(self):
        return {"queue_depth": 1, "active_jobs": 1, "worker_count": 1,
                "worker_limit": 2, "queue_capacity": 100, "health": "HEALTHY"}

    def research_ranking(self, *, weights=None, min_trades=30):
        self.ranking_requests.append({"weights": weights, "min_trades": min_trades})
        return {"status": "RESEARCH_ONLY_NO_PROMOTION", "candidate_count": 0,
                "ranked_count": 0, "candidates": [], "limitations": [],
                "weights": weights, "minimum_trades": min_trades}

    def research_candidates(self):
        return [{"candidate_version_id": "R" + "a" * 24,
                 "status": "RESEARCH_ONLY_NOT_REGISTERED",
                 "activation_allowed": False}]

    def save_candidate_version(self, job_id):
        self.candidate_saves.append(job_id)
        return {"candidate_version_id": "R" + "b" * 24, "job_id": job_id,
                "status": "RESEARCH_ONLY_NOT_REGISTERED",
                "activation_allowed": False}

    def save_validation_version(self, report_sha256):
        self.validation_version_saves.append(report_sha256)
        return {"candidate_version_id": "R" + "c" * 24,
                "parent_candidate_version_id": "R" + "a" * 24,
                "lineage_type": "VALIDATION_VERSION",
                "status": "RESEARCH_ONLY_NOT_REGISTERED",
                "activation_allowed": False}

    def run_candidate_holdout_diagnostic(self, **kwargs):
        return {"classification": "UNVERIFIED_CHRONOLOGICAL_HOLDOUT_DIAGNOSTIC",
                "outcome_independence": "NOT_CERTIFIED", **kwargs}

    def run_candidate_validation_suite(self, **kwargs):
        return {"classification": "MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC",
                "outcome_independence": "NOT_CERTIFIED", **kwargs}

    def cancel_job(self, job_id):
        self.cancelled.append(job_id)
        return {"job_id": job_id, "status": "CANCELLED"}

    def retry_job(self, job_id, *, priority=0):
        self.retried.append((job_id, priority))
        return {"job_id": "00000000-0000-4000-8000-000000000004",
                "retry_of": job_id, "status": "PENDING"}

    def opportunity_archives(self):
        return [{"sha256": "d" * 64, "record_count": 3,
                 "status": "UNVERIFIED_IMPORTED_JOURNAL"}]

    def import_opportunity_archive(self, raw_json):
        self.opportunity_imports.append(raw_json)
        return {"sha256": "d" * 64, "record_count": 3,
                "status": "UNVERIFIED_IMPORTED_JOURNAL"}

    def derive_opportunity_archive_from_backtest(self, job_id):
        self.opportunity_derivations.append(job_id)
        return {"sha256": "e" * 64, "record_count": 3,
                "derived_from": {"source_job_id": job_id,
                                 "classification": "BACKTEST_DERIVED_CONDITIONAL_POPULATION_NOT_MARKET_EVENTS"}}

    def expiry_squeeze_journals(self):
        return {"journals": [{"journal_sha256": "a" * 64, "event_count": 4,
                              "market_data_provenance": "UNVERIFIED_IMPORTED_SOURCE"}],
                "unavailable": []}

    def expiry_squeeze_evaluations(self):
        return {"evaluations": [{"candidate_state": "REJECTED", "action_authorized": False,
                                 "source_journal_sha256": "a" * 64}],
                "unavailable": []}

    def import_expiry_squeeze_journal(self, raw_jsonl, session_id):
        self.sensex_imports.append((raw_jsonl, session_id))
        return {"journal_sha256": "a" * 64, "session_id": session_id,
                "event_count": 4, "classification": "RESEARCH_ONLY"}

    def evaluate_expiry_squeeze_journal(self, journal_sha256, instrument, **kwargs):
        self.sensex_evaluations.append((journal_sha256, instrument, kwargs))
        return {"candidate_state": "REJECTED", "action_authorized": False,
                "rejection_reasons": ["fixture_missing_data"]}

    def submit_campaign(self, campaign_id, *, priority=0):
        self.campaign_runs.append((campaign_id, priority))
        return [{"job_id": "00000000-0000-4000-8000-000000000005",
                 "campaign_id": campaign_id, "status": "PENDING"}]

    def campaign_evidence_report(self, campaign_id):
        self.campaign_reports.append(campaign_id)
        return {"campaign_id": campaign_id, "classification":
                "DETERMINISTIC_RESEARCH_EVIDENCE_SUMMARY", "report_sha256": "e" * 64}

    def campaign_advisory_report(self, campaign_id, *, provider_name="null"):
        self.campaign_advisories.append((campaign_id, provider_name))
        classification = ("DETERMINISTIC_9H_ADVISORY_NOT_EXTERNAL_AI"
                          if provider_name == "null" else "EXTERNAL_AI_ADVISORY_RESEARCH_ONLY")
        return {"campaign_id": campaign_id, "classification": classification,
                "report_sha256": "f" * 64}

    @staticmethod
    def research_reports():
        return [{"report_sha256": "1" * 64, "classification": "RESEARCH_ONLY"}]

    @staticmethod
    def holdout_reservations():
        return [{"dataset_sha256": "a" * 64, "opportunity_sha256": "b" * 64,
                 "reservation_sha256": "c" * 64}]

    @staticmethod
    def read_research_report(digest):
        return {"report_sha256": digest, "schema": "quantengine-campaign-advisory-v1",
                "classification": "RESEARCH_ONLY"}

    @staticmethod
    def available_strategies():
        return [{"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                 "name": "InstitutionalPipeline",
                 "availability": "EXECUTABLE_DIAGNOSTIC_ONLY"}]

    def recent(self):
        return [{"job_id": "00000000-0000-4000-8000-000000000001",
                 "status": "COMPLETED"}]

    def job_history(self, *, offset=0, limit=100, search=""):
        rows = self.recent()
        if search:
            rows = [row for row in rows if search.casefold() in row["job_id"].casefold()]
        return {"jobs": rows[offset:offset + limit], "offset": offset,
                "limit": limit, "total": len(rows), "archive_total": len(self.recent()),
                "search": search, "unavailable": []}

    def get(self, job_id):
        if job_id == "00000000-0000-4000-8000-000000000001":
            return {"job_id": job_id, "status": "COMPLETED"}
        return None

    def get_results(self, job_id):
        if job_id == "00000000-0000-4000-8000-000000000001":
            return {"job_id": job_id,
                    "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
                    "metrics": {}, "trades": [], "equity_curve": []}
        return None


def _auth_store(root):
    path = root / "auth.sqlite3"
    kwargs = {}
    if os.name == "nt":
        from core.paper_trading.operator_acl import current_process_sid, provision_auth_directory
        sid = current_process_sid()
        directory = root / "auth-protected"
        provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
        path = directory / "auth.sqlite3"
        kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
    return PaperOperatorAuth(path, **kwargs)


class TestWorkstationResearchBacktestApi(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.auth = _auth_store(Path(self.temp.name))
        self.auth.bootstrap_first_admin("admin", "adequate-password-123")
        self.admin_token, _ = self.auth.authenticate("admin", "adequate-password-123")
        admin = self.auth.authenticate_session(self.admin_token)
        self.auth.provision_operator(admin, "reader", "reader-password-123",
                                     role=ROLE_RESOLVER)
        self.reader_token, _ = self.auth.authenticate("reader", "reader-password-123")
        self.service = _Backtests()
        self.origin = "http://127.0.0.1:8788"
        self.server = WorkstationApplicationApiServer(
            _Engine(), _Lifecycle(), self.auth, port=0, ui_origin=self.origin,
            allow_initial_admin_setup=True, backtest_service=self.service,
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)

    def tearDown(self):
        self.server.shutdown()
        self.auth.close()
        self.temp.cleanup()

    def request(self, route, *, token, method="GET", body=None):
        headers = {"Authorization": "Bearer " + token, "Origin": self.origin}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = Request(self.base + route, data=data, headers=headers, method=method)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_local_admin_can_start_and_read_only_result_route_is_scoped(self):
        body = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                "dataset_sha256": "a" * 64,
                "start_timestamp": 1_700_000_000,
                "end_timestamp": 1_700_086_400,
                "execution_costs": {"commission_rate": 0.001,
                                    "slippage_bps": 5.0},
                "confirm": True}
        status, accepted = self.request("/research/backtests", token=self.admin_token,
                                        method="POST", body=body)
        self.assertEqual(status, 202)
        self.assertEqual(accepted["data"]["classification"],
                         "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE")
        self.assertEqual(self.service.requests[0]["dataset_sha256"], "a" * 64)
        self.assertEqual(self.service.requests[0]["strategy_id"],
                         INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        self.assertEqual(self.service.requests[0]["execution_cost_overrides"],
                         {"commission_rate": 0.001, "slippage_bps": 5.0})
        status, history = self.request("/research/backtests", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(history["data"]["oos_independence"], "NOT_ESTABLISHED")
        self.assertEqual(history["data"]["queue"]["worker_limit"], self.service.queue_status()["worker_limit"])
        self.assertEqual(history["data"]["available_strategies"][0]["strategy_id"],
                         INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        status, detail = self.request(
            "/research/backtests/00000000-0000-4000-8000-000000000001",
            token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(detail["data"]["status"], "COMPLETED")
        status, results = self.request(
            "/research/backtests/00000000-0000-4000-8000-000000000001/results",
            token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(results["data"]["job_id"],
                         "00000000-0000-4000-8000-000000000001")

    def test_research_ranking_is_read_scoped_and_returns_no_promotion_classification(self):
        status, result = self.request("/research/ranking", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(result["verification_state"], "RESEARCH_ONLY_NO_PROMOTION")
        self.assertEqual(result["data"]["ranked_count"], 0)
        status, _ = self.request("/research/ranking", token=self.reader_token)
        self.assertEqual(status, 403)

    def test_research_ranking_weights_are_authenticated_validated_and_non_persistent(self):
        weights = {"performance": 4, "risk": 3,
                   "robustness": 2, "reliability": 1}
        normalized = {"performance": 0.4, "risk": 0.3,
                      "robustness": 0.2, "reliability": 0.1}
        status, result = self.request(
            "/research/ranking", token=self.admin_token, method="POST",
            body={"weights": weights, "min_trades": 45},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["verification_state"], "RESEARCH_ONLY_NO_PROMOTION")
        self.assertEqual(self.service.ranking_requests[-1],
                         {"weights": normalized, "min_trades": 45})
        status, _ = self.request(
            "/research/ranking", token=self.reader_token, method="POST",
            body={"weights": weights, "min_trades": 45},
        )
        self.assertEqual(status, 403)
        previous_count = len(self.service.ranking_requests)
        status, _ = self.request(
            "/research/ranking", token=self.admin_token, method="POST",
            body={"weights": {"performance": 1.0, "risk": -1.0,
                               "robustness": 0.0, "reliability": 0.0},
                  "min_trades": 45},
        )
        self.assertEqual(status, 400)
        self.assertEqual(len(self.service.ranking_requests), previous_count)

    def test_paged_research_job_archive_is_read_scoped(self):
        status, result = self.request(
            "/research/backtests/history/0", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["total"], 1)
        self.assertEqual(result["data"]["jobs"][0]["status"], "COMPLETED")
        status, _ = self.request(
            "/research/backtests/history/0", token=self.reader_token,
        )
        self.assertEqual(status, 403)
        status, result = self.request(
            "/research/backtests/history/0/NO_MATCH", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["total"], 0)

    def test_supported_hypothesis_templates_are_read_scoped(self):
        status, result = self.request("/research/templates", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["classification"], "SUPPORTED_COUNTERFACTUAL_TEMPLATES_ONLY")
        templates = result["data"]["templates"]
        self.assertEqual({item["strategy_parameters"]["entry_model"] for item in templates},
                         {"BREAKOUT_CONTINUATION", "MARKET_CONFIRMATION", "LIMIT_RETEST",
                          "SMA_MEAN_REVERSION", "SMA_BAND_REVERSAL"})
        campaign_vocabulary = result["data"]["campaign_vocabulary"]
        self.assertIn("entry_model", campaign_vocabulary["supported_axes"])
        self.assertIn("changed_filters",
                      campaign_vocabulary["schema_axes_without_campaign_semantics"])
        self.assertTrue(campaign_vocabulary["fail_closed_for_unsupported_axes"])
        status, _ = self.request("/research/templates", token=self.reader_token)
        self.assertEqual(status, 403)

    def test_candidate_versions_are_read_scoped_and_save_requires_admin_confirmation(self):
        status, result = self.request("/research/candidates", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(result["verification_state"], "RESEARCH_ONLY_NOT_REGISTERED")
        self.assertFalse(result["data"]["candidate_versions"][0]["activation_allowed"])
        job_id = "00000000-0000-4000-8000-000000000005"
        status, saved = self.request("/research/candidates/save", token=self.admin_token,
                                     method="POST", body={"job_id": job_id, "confirm": True})
        self.assertEqual(status, 201)
        self.assertEqual(saved["data"]["job_id"], job_id)
        self.assertEqual(self.service.candidate_saves, [job_id])
        status, _ = self.request("/research/candidates/save", token=self.reader_token,
                                 method="POST", body={"job_id": job_id, "confirm": True})
        self.assertEqual(status, 403)
        status, _ = self.request("/research/candidates/save", token=self.admin_token,
                                 method="POST", body={"job_id": job_id})
        self.assertEqual(status, 400)

    def test_candidate_holdout_requires_admin_and_explicit_unseen_confirmation(self):
        body = {"candidate_version_id": "R" + "a" * 24,
                "dataset_sha256": "b" * 64, "opportunity_sha256": "c" * 64,
                "confirm_unseen_holdout": True, "confirm": True}
        status, result = self.request("/research/candidates/holdout",
                                      token=self.admin_token, method="POST", body=body)
        self.assertEqual(status, 201)
        self.assertEqual(result["data"]["outcome_independence"], "NOT_CERTIFIED")
        status, _ = self.request("/research/candidates/holdout",
                                 token=self.reader_token, method="POST", body=body)
        self.assertEqual(status, 403)
        unconfirmed = dict(body, confirm_unseen_holdout=False)
        status, _ = self.request("/research/candidates/holdout",
                                 token=self.admin_token, method="POST", body=unconfirmed)
        self.assertEqual(status, 400)

    def test_candidate_validation_suite_requires_admin_and_explicit_confirmation(self):
        body = {"candidate_version_id": "R" + "a" * 24,
                "periods": [{"dataset_sha256": "b" * 64,
                             "opportunity_sha256": "c" * 64},
                            {"dataset_sha256": "d" * 64,
                             "opportunity_sha256": "e" * 64}],
                "confirm_unseen_holdouts": True, "confirm": True}
        status, result = self.request("/research/candidates/validation-suite",
                                      token=self.admin_token, method="POST", body=body)
        self.assertEqual(status, 201)
        self.assertEqual(result["data"]["outcome_independence"], "NOT_CERTIFIED")
        status, _ = self.request("/research/candidates/validation-suite",
                                 token=self.reader_token, method="POST", body=body)
        self.assertEqual(status, 403)
        status, _ = self.request("/research/candidates/validation-suite",
                                 token=self.admin_token,
                                 method="POST", body=dict(body, confirm_unseen_holdouts=False))
        self.assertEqual(status, 400)

    def test_validation_version_save_requires_admin_and_confirmation(self):
        body = {"report_sha256": "f" * 64, "confirm": True}
        status, result = self.request(
            "/research/candidates/validation-version", token=self.admin_token,
            method="POST", body=body,
        )
        self.assertEqual(status, 201)
        self.assertEqual(result["data"]["lineage_type"], "VALIDATION_VERSION")
        self.assertFalse(result["data"]["activation_allowed"])
        self.assertEqual(self.service.validation_version_saves, ["f" * 64])
        status, _ = self.request(
            "/research/candidates/validation-version", token=self.reader_token,
            method="POST", body=body,
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/candidates/validation-version", token=self.admin_token,
            method="POST", body={"report_sha256": "f" * 64},
        )
        self.assertEqual(status, 400)

    def test_read_only_resolver_cannot_start_or_read_research_result(self):
        body = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                "dataset_sha256": "a" * 64,
                "start_timestamp": 1_700_000_000,
                "end_timestamp": 1_700_086_400, "confirm": True}
        status, _ = self.request("/research/backtests", token=self.reader_token,
                                 method="POST", body=body)
        self.assertEqual(status, 403)
        self.assertEqual(self.service.requests, [])
        status, _ = self.request("/research/backtests", token=self.reader_token)
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/backtests/00000000-0000-4000-8000-000000000001/results",
            token=self.reader_token,
        )
        self.assertEqual(status, 403)

    def test_explicit_confirmation_and_exact_fields_are_required(self):
        status, _ = self.request(
            "/research/backtests", token=self.admin_token, method="POST",
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "dataset_sha256": "a" * 64,
                  "start_timestamp": 1_700_000_000,
                  "end_timestamp": 1_700_086_400},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.service.requests, [])

    def test_admin_can_request_explicit_rolling_walk_forward_diagnostic(self):
        body = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                "dataset_sha256": "a" * 64,
                "start_timestamp": 1_700_000_000,
                "end_timestamp": 1_700_086_400,
                "walk_forward": True,
                "train_bars": 20,
                "test_bars": 5,
                "step_bars": 2,
                "execution_costs": {"commission_rate": 0.0005,
                                    "slippage_bps": 2.0},
                "confirm": True}
        status, accepted = self.request("/research/backtests", token=self.admin_token,
                                        method="POST", body=body)
        self.assertEqual(status, 202)
        self.assertEqual(accepted["data"]["status"], "PENDING")
        self.assertEqual(self.service.requests[0]["walk_forward"],
                         {"train_bars": 20, "test_bars": 5, "step_bars": 2})
        self.assertEqual(self.service.requests[0]["execution_cost_overrides"],
                         {"commission_rate": 0.0005, "slippage_bps": 2.0})

    def test_new_research_submission_requires_explicit_cost_scenario(self):
        for extra in ({}, {"walk_forward": True, "train_bars": 20,
                           "test_bars": 5, "step_bars": 2}):
            body = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    "dataset_sha256": "a" * 64,
                    "start_timestamp": 1_700_000_000,
                    "end_timestamp": 1_700_086_400,
                    "confirm": True, **extra}
            status, _ = self.request("/research/backtests",
                                     token=self.admin_token, method="POST",
                                     body=body)
            self.assertEqual(status, 400)
            self.assertEqual(self.service.requests, [])

    def test_walk_forward_request_requires_true_mode_flag(self):
        body = {"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                "dataset_sha256": "a" * 64,
                "start_timestamp": 1_700_000_000,
                "end_timestamp": 1_700_086_400,
                "walk_forward": False,
                "train_bars": 20,
                "test_bars": 5,
                "step_bars": 2,
                "confirm": True}
        status, _ = self.request("/research/backtests", token=self.admin_token,
                                 method="POST", body=body)
        self.assertEqual(status, 400)
        self.assertEqual(self.service.requests, [])

    def test_local_admin_can_save_read_run_and_delete_a_diagnostic_configuration(self):
        status, empty = self.request("/research/configurations", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(empty["data"]["configurations"], [])
        config = {"name": "morning replay",
                  "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "dataset_sha256": "a" * 64,
                  "start_timestamp": 1_700_000_000,
                  "end_timestamp": 1_700_086_400,
                  "confirm": True}
        status, saved = self.request("/research/configurations",
                                     token=self.admin_token, method="POST", body=config)
        self.assertEqual(status, 201)
        self.assertEqual(self.service.configuration_saves,
                         [{key: value for key, value in config.items() if key != "confirm"}])
        self.assertEqual(saved["data"]["name"], "morning replay")

        status, listed = self.request("/research/configurations", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["data"]["configurations"]), 1)
        configuration_id = saved["data"]["configuration_id"]
        status, run = self.request(
            "/research/backtests", token=self.admin_token, method="POST",
            body={"configuration_id": configuration_id, "confirm": True},
        )
        self.assertEqual(status, 202)
        self.assertEqual(self.service.configuration_runs, [configuration_id])
        self.assertEqual(run["data"]["classification"],
                         "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE")

        status, deleted = self.request(
            "/research/configurations/delete", token=self.admin_token,
            method="POST", body={"configuration_id": configuration_id,
                                  "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(deleted["data"]["deleted"])
        self.assertEqual(self.service.configuration_deletes, [configuration_id])
        self.assertEqual(self.service.configurations, [])

    def test_saved_configuration_routes_require_confirmation_and_admin_permission(self):
        config = {"name": "morning replay",
                  "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "dataset_sha256": "a" * 64,
                  "start_timestamp": 1_700_000_000,
                  "end_timestamp": 1_700_086_400}
        status, _ = self.request("/research/configurations", token=self.admin_token,
                                 method="POST", body=config)
        self.assertEqual(status, 400)
        self.assertEqual(self.service.configuration_saves, [])

        confirmed = {**config, "confirm": True}
        status, _ = self.request("/research/configurations", token=self.reader_token)
        self.assertEqual(status, 403)
        status, _ = self.request("/research/configurations", token=self.reader_token,
                                 method="POST", body=confirmed)
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/configurations/delete", token=self.reader_token,
            method="POST", body={"configuration_id":
                                  "00000000-0000-4000-8000-000000000002",
                                  "confirm": True},
        )
        self.assertEqual(status, 403)
        status, _ = self.request("/research/backtests", token=self.admin_token,
                                 method="POST",
                                 body={"configuration_id":
                                       "00000000-0000-4000-8000-000000000002"})
        self.assertEqual(status, 400)
        self.assertEqual(self.service.configuration_runs, [])

    def test_local_admin_can_import_dataset_and_resolver_is_denied(self):
        dataset = {
            "schema_version": "gate-a-raw-v1",
            "symbol": "BTCUSDT",
            "timeframe": "1m",
            "raw": [
                {"time": 1_700_000_000, "open": 100, "high": 101,
                 "low": 99, "close": 100, "volume": 1},
                {"time": 1_700_000_060, "open": 100, "high": 102,
                 "low": 99, "close": 101, "volume": 2},
            ],
        }
        status, response = self.request(
            "/research/datasets", token=self.admin_token, method="POST",
            body={"dataset_json": json.dumps(dataset), "confirm": True},
        )
        self.assertEqual(status, 201)
        self.assertEqual(response["data"]["status"], "UNVERIFIED_LOCAL_CACHE")
        self.assertEqual(self.service.imports, [json.dumps(dataset)])

        status, _ = self.request(
            "/research/datasets", token=self.reader_token, method="POST",
            body={"dataset_json": json.dumps(dataset), "confirm": True},
        )
        self.assertEqual(status, 403)
        self.assertEqual(len(self.service.imports), 1)

    def test_local_dataset_import_requires_explicit_confirmation(self):
        status, _ = self.request(
            "/research/datasets", token=self.admin_token, method="POST",
            body={"dataset_json": '{"schema_version":"gate-a-raw-v1","raw":[]}'} ,
        )
        self.assertEqual(status, 400)

    def test_runtime_admission_actions_are_authenticated_and_confirmed(self):
        body = {"session_id": "ACC-1", "dataset_sha256": "a" * 64,
                "confirm": True}
        status, result = self.request(
            "/research/runtime-admissions/assess", token=self.admin_token,
            method="POST", body=body)
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["status"], "BLOCKED")
        self.assertEqual(self.service.admission_assessments,
                         [("ACC-1", "a" * 64)])
        status, _ = self.request(
            "/research/runtime-admissions/assess", token=self.reader_token,
            method="POST", body=body)
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/runtime-admissions/assess", token=self.admin_token,
            method="POST", body={**body, "confirm": False})
        self.assertEqual(status, 400)
        bind_body = {"admission_id": "admission-fixture",
                     "dataset_sha256": "a" * 64,
                     "start_timestamp": 100, "end_timestamp_exclusive": 200,
                     "confirm": True}
        status, bound = self.request(
            "/research/runtime-admissions/bind", token=self.admin_token,
            method="POST", body=bind_body)
        self.assertEqual(status, 200)
        self.assertEqual(bound["data"]["status"], "ADMISSION_BOUND")
        self.assertEqual(self.service.admission_binds,
                         [("a" * 64, "admission-fixture", 100, 200)])
        status, revoked = self.request(
            "/research/runtime-admissions/revoke", token=self.admin_token,
            method="POST", body={"admission_id": "admission-fixture",
                                  "reason": "fixture", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(revoked["data"]["status"], "REVOKED")
        self.assertEqual(self.service.admission_revocations,
                         [("admission-fixture", "fixture")])
        reconcile_body = {"session_id": "ACC-1", "confirm": True}
        status, reconciled = self.request(
            "/research/accumulation/reconcile", token=self.admin_token,
            method="POST", body=reconcile_body)
        self.assertEqual(status, 200)
        self.assertEqual(reconciled["data"]["status"], "COMPLETED_WITH_GAPS")
        self.assertEqual(self.service.accumulation_reconciliations, ["ACC-1"])
        status, _ = self.request(
            "/research/accumulation/reconcile", token=self.reader_token,
            method="POST", body=reconcile_body)
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/accumulation/reconcile", token=self.admin_token,
            method="POST", body={"session_id": "ACC-1", "confirm": False})
        self.assertEqual(status, 400)
        self.assertEqual(self.service.imports, [])

    def test_queued_job_cancel_requires_admin_confirmation_and_research_run(self):
        job_id = "00000000-0000-4000-8000-000000000001"
        status, result = self.request(
            "/research/backtests/cancel", token=self.admin_token, method="POST",
            body={"job_id": job_id, "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["status"], "CANCELLED")
        self.assertEqual(self.service.cancelled, [job_id])
        status, _ = self.request(
            "/research/backtests/cancel", token=self.admin_token, method="POST",
            body={"job_id": job_id},
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "/research/backtests/cancel", token=self.reader_token, method="POST",
            body={"job_id": job_id, "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_failed_job_retry_is_explicit_priority_bounded_and_admin_only(self):
        job_id = "00000000-0000-4000-8000-000000000001"
        status, result = self.request(
            "/research/backtests/retry", token=self.admin_token, method="POST",
            body={"job_id": job_id, "priority": 3, "confirm": True},
        )
        self.assertEqual(status, 202)
        self.assertEqual(result["data"]["retry_of"], job_id)
        self.assertEqual(self.service.retried, [(job_id, 3)])
        status, _ = self.request(
            "/research/backtests/retry", token=self.admin_token, method="POST",
            body={"job_id": job_id, "priority": 100, "confirm": True},
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "/research/backtests/retry", token=self.reader_token, method="POST",
            body={"job_id": job_id, "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_opportunity_archives_are_read_scoped_and_import_requires_admin_confirmation(self):
        status, data = self.request("/research/opportunities", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(data["data"]["opportunity_archives"][0]["record_count"], 3)
        status, _ = self.request(
            "/research/opportunities", token=self.admin_token, method="POST",
            body={"opportunity_json": '{"schema":"9A-journal-v1"}'},
        )
        self.assertEqual(status, 400)
        raw = '{"schema":"9A-journal-v1","records":[],"events":[]}'
        status, imported = self.request(
            "/research/opportunities", token=self.admin_token, method="POST",
            body={"opportunity_json": raw, "confirm": True},
        )
        self.assertEqual(status, 201)
        self.assertEqual(imported["data"]["sha256"], "d" * 64)
        self.assertEqual(self.service.opportunity_imports, [raw])
        status, _ = self.request(
            "/research/opportunities/from-backtest", token=self.admin_token,
            method="POST", body={"job_id": "job-fixture"},
        )
        self.assertEqual(status, 400)
        status, derived = self.request(
            "/research/opportunities/from-backtest", token=self.admin_token,
            method="POST", body={"job_id": "job-fixture", "confirm": True},
        )
        self.assertEqual(status, 201)
        self.assertEqual(derived["verification_state"],
                         "BACKTEST_DERIVED_CONDITIONAL_POPULATION_NOT_MARKET_EVENTS")
        self.assertEqual(self.service.opportunity_derivations, ["job-fixture"])
        status, _ = self.request(
            "/research/opportunities/from-backtest", token=self.reader_token,
            method="POST", body={"job_id": "job-fixture", "confirm": True},
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/opportunities", token=self.reader_token, method="POST",
            body={"opportunity_json": raw, "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_sensex_journal_import_and_evaluation_are_research_run_scoped(self):
        status, catalog = self.request(
            "/research/expiry-squeeze/journals", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(catalog["data"]["journals"][0]["event_count"], 4)
        raw = '{"schema":"quantengine.expiry_squeeze.event.v1"}\n'
        status, _ = self.request(
            "/research/expiry-squeeze/journals", token=self.admin_token,
            method="POST", body={"journal_jsonl": raw, "session_id": "SENSEX-1"},
        )
        self.assertEqual(status, 400)
        status, imported = self.request(
            "/research/expiry-squeeze/journals", token=self.admin_token,
            method="POST", body={"journal_jsonl": raw, "session_id": "SENSEX-1",
                                  "confirm": True},
        )
        self.assertEqual(status, 201)
        self.assertEqual(imported["data"]["classification"], "RESEARCH_ONLY")
        status, evaluation = self.request(
            "/research/expiry-squeeze/evaluate", token=self.admin_token,
            method="POST", body={
                "journal_sha256": "a" * 64,
                "instrument": {"provider_instrument_id": "fixture"},
                "decision_timestamp": "2026-12-24T10:00:00Z",
                "research_config": {"config_id": "fixture"}, "confirm": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertFalse(evaluation["data"]["action_authorized"])
        self.assertEqual(len(self.service.sensex_evaluations), 1)
        status, _ = self.request(
            "/research/expiry-squeeze/journals", token=self.reader_token,
        )
        self.assertEqual(status, 403)
        status, evaluations = self.request(
            "/research/expiry-squeeze/evaluations", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertFalse(evaluations["data"]["evaluations"][0]["action_authorized"])
        self.assertEqual(evaluations["verification_state"], "RESEARCH_ONLY_NO_PROMOTION")
        status, _ = self.request(
            "/research/expiry-squeeze/evaluations", token=self.reader_token,
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            "/research/expiry-squeeze/journals", token=self.reader_token,
            method="POST", body={"journal_jsonl": raw, "session_id": "SENSEX-1",
                                  "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_campaign_queue_route_is_confirmed_admin_only_and_priority_bounded(self):
        campaign_id = "C" + "a" * 24
        status, result = self.request(
            "/research/campaigns/run", token=self.admin_token, method="POST",
            body={"campaign_id": campaign_id, "priority": 2, "confirm": True},
        )
        self.assertEqual(status, 202)
        self.assertEqual(result["data"]["jobs"][0]["campaign_id"], campaign_id)
        self.assertEqual(self.service.campaign_runs, [(campaign_id, 2)])
        status, _ = self.request(
            "/research/campaigns/run", token=self.admin_token, method="POST",
            body={"campaign_id": campaign_id, "priority": 11, "confirm": True},
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "/research/campaigns/run", token=self.reader_token, method="POST",
            body={"campaign_id": campaign_id, "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_campaign_evidence_report_requires_admin_confirmation(self):
        campaign_id = "C" + "a" * 24
        status, result = self.request(
            "/research/campaigns/report", token=self.admin_token, method="POST",
            body={"campaign_id": campaign_id, "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["report_sha256"], "e" * 64)
        self.assertEqual(self.service.campaign_reports, [campaign_id])
        status, _ = self.request(
            "/research/campaigns/report", token=self.admin_token, method="POST",
            body={"campaign_id": campaign_id},
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "/research/campaigns/report", token=self.reader_token, method="POST",
            body={"campaign_id": campaign_id, "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_campaign_advisory_route_requires_admin_confirmation(self):
        campaign_id = "C" + "b" * 24
        status, result = self.request(
            "/research/campaigns/advisory", token=self.admin_token, method="POST",
            body={"campaign_id": campaign_id, "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["classification"],
                         "DETERMINISTIC_9H_ADVISORY_NOT_EXTERNAL_AI")
        self.assertEqual(self.service.campaign_advisories, [(campaign_id, "null")])
        status, _ = self.request(
            "/research/campaigns/advisory", token=self.reader_token, method="POST",
            body={"campaign_id": campaign_id, "confirm": True},
        )
        self.assertEqual(status, 403)

    def test_external_research_interpretation_requires_transfer_confirmation(self):
        campaign_id = "C" + "c" * 24
        body = {"campaign_id": campaign_id, "provider": "openai", "confirm": True,
                "confirm_external_transfer": True}
        status, result = self.request(
            "/research/campaigns/interpret", token=self.admin_token, method="POST",
            body=body,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["classification"],
                         "EXTERNAL_AI_ADVISORY_RESEARCH_ONLY")
        self.assertEqual(self.service.campaign_advisories[-1], (campaign_id, "openai"))
        unconfirmed = dict(body, confirm_external_transfer=False)
        status, _ = self.request(
            "/research/campaigns/interpret", token=self.admin_token, method="POST",
            body=unconfirmed,
        )
        self.assertEqual(status, 400)
        status, _ = self.request(
            "/research/campaigns/interpret", token=self.reader_token, method="POST",
            body=body,
        )
        self.assertEqual(status, 403)

    def test_provider_readiness_does_not_expose_credentials(self):
        status, result = self.request(
            "/research/ai/providers", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertTrue(result["data"]["external_transfer_requires_confirmation"])
        providers = result["data"]["providers"]
        self.assertTrue(any(item["name"] == "null" and item["available"]
                            for item in providers))
        self.assertFalse(any("key" in field.casefold()
                             for provider in providers for field in provider))

    def test_persisted_research_reports_are_read_scoped_and_retrievable(self):
        status, result = self.request("/research/reports", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["reports"][0]["report_sha256"], "1" * 64)
        status, report = self.request(
            "/research/reports/" + "2" * 64, token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(report["data"]["report_sha256"], "2" * 64)
        status, _ = self.request("/research/reports", token=self.reader_token)
        self.assertEqual(status, 403)

    def test_holdout_reservations_are_read_scoped_and_visible(self):
        status, result = self.request(
            "/research/holdout-reservations", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["classification"],
                         "ONE_USE_RESEARCH_HOLDOUTS_NO_PROMOTION")
        self.assertEqual(result["data"]["reservations"][0]["dataset_sha256"],
                         "a" * 64)
        status, _ = self.request(
            "/research/holdout-reservations", token=self.reader_token,
        )
        self.assertEqual(status, 403)

    def test_local_dataset_import_reaches_real_content_addressed_store(self):
        from core.monitoring.research_backtest_service import ResearchBacktestService

        self.server.shutdown()
        history = Path(self.temp.name) / "research-history"
        service = ResearchBacktestService(
            state_root=Path(self.temp.name) / "backtest-state",
            data_root=history,
        )
        self.service = service
        self.server = WorkstationApplicationApiServer(
            _Engine(), _Lifecycle(), self.auth, port=0, ui_origin=self.origin,
            allow_initial_admin_setup=True, backtest_service=service,
        )
        self.server.serve_forever_threaded()
        previous_base = self.base
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)
        raw_json = json.dumps({
            "schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
            "timeframe": "1m", "raw": [
                {"time": 1_700_000_000, "open": 100, "high": 101,
                 "low": 99, "close": 100, "volume": 1},
                {"time": 1_700_000_060, "open": 100, "high": 102,
                 "low": 99, "close": 101, "volume": 2},
            ],
        }, separators=(",", ":"))
        try:
            status, response = self.request(
                "/research/datasets", token=self.admin_token, method="POST",
                body={"dataset_json": raw_json, "confirm": True},
            )
            self.assertEqual(status, 201)
            imported = response["data"]
            self.assertEqual(imported["rows_declared"], 2)
            self.assertEqual(imported["status"], "UNVERIFIED_LOCAL_CACHE")
            stored = history / imported["name"]
            self.assertEqual(stored.read_bytes(), raw_json.encode("utf-8"))
            self.assertEqual(
                hashlib.sha256(stored.read_bytes()).hexdigest(), imported["sha256"],
            )

            status, repeated = self.request(
                "/research/datasets", token=self.admin_token, method="POST",
                body={"dataset_json": raw_json, "confirm": True},
            )
            self.assertEqual(status, 201)
            self.assertTrue(repeated["data"]["already_present"])
            self.assertEqual(stored.read_bytes(), raw_json.encode("utf-8"))
        finally:
            self.base = previous_base


if __name__ == "__main__":
    unittest.main()

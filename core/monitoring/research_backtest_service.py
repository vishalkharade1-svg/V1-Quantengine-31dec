"""Bounded local-cache diagnostic backtests for the PAPER workstation.

This service replays a byte-identified local candle cache through the existing
canonical Backtester. It does not fetch data, mutate runtime policy, activate a
strategy, connect to an exchange, or produce confirmatory/OOS evidence.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import platform
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading
import time
from uuid import UUID, uuid4


MAX_DATASET_BYTES = 32 * 1024 * 1024
MAX_DATASET_ROWS = 100_000
MAX_JOB_HISTORY = 100
MAX_JOB_HISTORY_PAGE = 1000
MAX_ARCHIVED_JOB_BYTES = 1024 * 1024
MAX_SAVED_CONFIGURATIONS = 100
MAX_RESULT_BYTES = 64 * 1024 * 1024
MAX_WALK_FORWARD_FOLDS = 100
MAX_WALK_FORWARD_TEST_EXPOSURES = 100_000
MAX_RESEARCH_WORKERS = 4
MAX_QUEUED_JOBS = 100
RESEARCH_MEMORY_RESERVE_BYTES = 1024 * 1024 * 1024
RESEARCH_ESTIMATED_MEMORY_PER_WORKER_BYTES = 384 * 1024 * 1024
MAX_COUNTERFACTUAL_RECORDS_PER_JOB = 10_000
MAX_ADVISORY_RECORDS = 200
MAX_ADVISORY_CANDLES = 2_000
DEFAULT_ACCUMULATION_REPAIR_INTERVAL_SECONDS = 60
MAX_PERIODIC_ADMISSION_REVALIDATIONS = 4
MAX_EXPIRY_SQUEEZE_JOURNAL_BYTES = 32 * 1024 * 1024
MAX_HOLDOUT_RESERVATIONS = 10_000
MAX_HOLDOUT_RESERVATION_BYTES = 4 * 1024 * 1024
DATASET_SCHEMA = "gate-a-raw-v1"
RESULT_CLASSIFICATION = "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE"
RESULT_SCHEMA = "quantengine.diagnostic-backtest-result.v1"
CONFIGURATION_SCHEMA = "quantengine.diagnostic-backtest-configurations.v1"


def configured_research_worker_limit(value, *, default=2):
    """Parse a workstation worker limit without permitting unsafe fan-out.

    Missing configuration uses the established default. Malformed or out of
    range configuration fails closed to one worker and remains observable via
    the requested/admitted queue status fields.
    """
    if value is None or str(value).strip() == "":
        return default
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return 1
    return parsed if 1 <= parsed <= MAX_RESEARCH_WORKERS else 1


class BacktestRequestError(ValueError):
    """A request did not identify a safe, supported diagnostic replay."""


class BacktestPolicyUnavailable(BacktestRequestError):
    """The selected strategy has no usable explicit active policy."""


class ReplaySourceChanged(BacktestRequestError):
    """Declared replay inputs changed after the job was captured."""


class RuntimeAdmissionRevoked(BacktestRequestError):
    """A runtime-derived replay lost its persistent admission decision."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _normalize_epoch(value):
    from core.common.timestamp import normalize_timestamp

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BacktestRequestError("dataset timestamp is not numeric")
    if isinstance(value, float) and (not math.isfinite(value) or not value.is_integer()):
        raise BacktestRequestError("dataset timestamp is not an integer")
    try:
        result = int(normalize_timestamp(value))
    except (TypeError, ValueError, OverflowError) as exc:
        raise BacktestRequestError("dataset timestamp is invalid") from exc
    if result <= 0:
        raise BacktestRequestError("dataset timestamp is invalid")
    return result


class ResearchBacktestService:
    """Bounded asynchronous diagnostic replay queue with isolated workers.

    ``data_root`` is a fixed application-owned directory and callers submit
    only the SHA-256 they selected from the metadata catalog, never a path.
    ``state_root`` should be under the current user's LOCALAPPDATA directory.
    """

    # Direction-aware HTF gate semantics version. Included in every
    # normalized HTF descriptor so config/execution fingerprints
    # distinguish v2 (per-signal direction filter) from the legacy
    # direction-agnostic uptrend-only switch.
    HTF_GATE_VERSION = "direction_aware_v2"
    _HTF_BULLISH_TOKENS = frozenset({"BULLISH", "BULL", "LONG", "BUY"})
    _HTF_BEARISH_TOKENS = frozenset({"BEARISH", "BEAR", "SHORT", "SELL"})

    def __init__(self, *, state_root, data_root=None, policy_manager=None,
                 runner=None, max_workers=2, max_queued_jobs=MAX_QUEUED_JOBS,
                 accumulation_repair_interval_seconds=(
                     DEFAULT_ACCUMULATION_REPAIR_INTERVAL_SECONDS)):
        if (isinstance(max_workers, bool) or not isinstance(max_workers, int)
                or not 1 <= max_workers <= MAX_RESEARCH_WORKERS):
            raise ValueError("research worker count must be between 1 and %d" % MAX_RESEARCH_WORKERS)
        if (isinstance(max_queued_jobs, bool) or not isinstance(max_queued_jobs, int)
                or not 1 <= max_queued_jobs <= MAX_QUEUED_JOBS):
            raise ValueError("research queue capacity must be between 1 and %d" % MAX_QUEUED_JOBS)
        if (isinstance(accumulation_repair_interval_seconds, bool)
                or not isinstance(accumulation_repair_interval_seconds, (int, float))
                or not math.isfinite(float(accumulation_repair_interval_seconds))
                or not 1 <= accumulation_repair_interval_seconds <= 3600):
            raise ValueError("accumulation repair interval must be between 1 and 3600 seconds")
        self.state_root = Path(state_root)
        self.data_root = (Path(data_root) if data_root is not None else
                          Path(__file__).resolve().parents[2] / "data" / "history")
        self._policy_manager = policy_manager
        self._runner_override = runner
        cpu_limit = min(max_workers, max(1, os.cpu_count() or 1))
        self._requested_worker_limit = max_workers
        available_memory = self._available_memory_bytes()
        if isinstance(available_memory, int) and available_memory > 0:
            memory_budget = max(0, available_memory - RESEARCH_MEMORY_RESERVE_BYTES)
            memory_limit = max(1, memory_budget // RESEARCH_ESTIMATED_MEMORY_PER_WORKER_BYTES)
        else:
            memory_budget = None
            memory_limit = cpu_limit
        self._available_memory_at_start_bytes = available_memory
        self._memory_budget_bytes = memory_budget
        self._memory_worker_limit = min(cpu_limit, memory_limit)
        self._max_workers = self._memory_worker_limit
        self._max_queued_jobs = max_queued_jobs
        self._lock = threading.RLock()
        self._progress_cond = threading.Condition(self._lock)
        self._holdout_lock = threading.RLock()
        self._expiry_squeeze_lock = threading.RLock()
        self._closed = False
        self._accumulation_repair_interval_seconds = float(
            accumulation_repair_interval_seconds)
        self._accumulation_repair_stop = threading.Event()
        self._accumulation_repair_thread = None
        self._accumulation_repair_status = {
            "state": "STARTING", "last_started_at": None,
            "last_completed_at": None, "records_seen": 0,
            "records_repaired": 0, "records_already_indexed": 0,
            "records_without_session_identity": 0,
            "records_with_invalid_session_identity": 0, "error": None,
        }
        self._admission_revalidation_offset = 0
        self._admission_revalidation_status = {
            "state": "STARTING", "last_started_at": None,
            "last_completed_at": None, "decisions_scanned": 0,
            "admissions_revalidated": 0, "admissions_revoked": 0,
            "non_admitted_skipped": 0, "error": None,
        }
        self._jobs = {}
        self._configurations = {}
        self._configurations_unavailable = False
        self._workers = set()
        self._worker_heartbeats = {}
        self._state_path = self.state_root / "diagnostic-backtests.json"
        self._job_archive_root = self.state_root / "diagnostic-job-archive"
        self._configurations_path = self.state_root / "diagnostic-configurations.json"
        self._holdout_reservations_path = self.state_root / "holdout-reservations.jsonl"
        self._results_root = self.state_root / "results"
        self._research_reports_root = self.state_root / "research-reports"
        self._expiry_squeeze_journals_root = self.state_root / "expiry-squeeze-journals"
        self._expiry_squeeze_evaluations_root = self.state_root / "expiry-squeeze-evaluations"
        self._expiry_recorder_root = self.state_root / "expiry-squeeze-recorder"
        self._expiry_recorder_sessions = {}
        from core.research.runtime_admission import RuntimeAdmissionStore
        self._runtime_admission_store = RuntimeAdmissionStore(
            self.state_root / "runtime-window-admissions.sqlite3")
        from core.research.journal.opportunity_archive import OpportunityArchiveStore
        self._opportunity_store = OpportunityArchiveStore(self.state_root / "opportunities")
        self.state_root.mkdir(parents=True, exist_ok=True)
        from core.research.discovery.campaign_registry import ResearchCampaignRegistry
        self._campaign_registry = ResearchCampaignRegistry(
            self.state_root.parent / "hypothesis-campaigns.jsonl"
        )
        from core.research.discovery.candidate_registry import ResearchCandidateRegistry
        self._candidate_registry = ResearchCandidateRegistry(
            self.state_root.parent / "research-candidate-versions.jsonl"
        )
        self._load_state()
        self._load_configurations()
        # A persisted PENDING job has not started and is safe to resume from
        # its content-addressed inputs. RUNNING jobs are marked INTERRUPTED
        # during state loading because their execution may have been partial.
        with self._lock:
            self._schedule_workers_locked()
        self._accumulation_repair_thread = threading.Thread(
            target=self._accumulation_repair_loop,
            name="quantengine-accumulation-index-repair",
            daemon=True,
        )
        self._accumulation_repair_thread.start()

    @staticmethod
    def _available_memory_bytes():
        """Return OS-reported available physical RAM, or None if unsupported."""
        try:
            if os.name == "nt":
                import ctypes

                class _MemoryStatusEx(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                status = _MemoryStatusEx()
                status.dwLength = ctypes.sizeof(_MemoryStatusEx)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                    return int(status.ullAvailPhys)
                return None
            pages = os.sysconf("SC_AVPHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if isinstance(pages, int) and isinstance(page_size, int) and pages > 0 and page_size > 0:
                return pages * page_size
        except (AttributeError, OSError, ValueError):
            return None
        return None

    def list_campaigns(self):
        """Return immutable research-only hypothesis campaigns."""
        return self._campaign_registry.list()

    def research_candidates(self):
        """Return immutable candidate versions; none are production registered."""
        return self._candidate_registry.list()

    def save_candidate_version(self, job_id):
        """Save lineage for one completed campaign variation without promotion."""
        job = self.get(job_id)
        if job is None or job.get("status") != "COMPLETED":
            raise BacktestRequestError("a completed campaign result is required to save a candidate version")
        if job.get("job_kind") != "COUNTERFACTUAL_CAMPAIGN_VARIATION":
            raise BacktestRequestError("only a completed campaign variation can become a research candidate")
        result = self.get_results(job_id)
        if not isinstance(result, dict):
            raise BacktestRequestError("integrity-checked completed result is unavailable")
        campaign = self._campaign_registry.get(job.get("campaign_id"))
        if campaign is None:
            raise BacktestRequestError("source campaign is unavailable")
        variation = next((item for item in campaign.get("variations", [])
                          if item.get("variation_id") == job.get("variation_id")), None)
        if (variation is None or variation.get("fingerprint") != job.get("variation_fingerprint")
                or result.get("variation_fingerprint") != job.get("variation_fingerprint")):
            raise BacktestRequestError("completed result does not match immutable campaign variation")
        hypothesis = campaign.get("hypothesis", {})
        if not isinstance(hypothesis, dict):
            hypothesis = {}
        metrics = result.get("metrics")
        if not isinstance(metrics, dict):
            raise BacktestRequestError("completed candidate metrics are unavailable")
        summary_fields = ("settled", "filled", "expectancy", "net_profit",
                          "profit_factor", "max_drawdown", "wins", "losses",
                          "cost_basis", "cost_adjustment_status",
                          "net_after_costs", "performance_claim_allowed")
        body = {
            "campaign_id": job["campaign_id"],
            "hypothesis_id": job["hypothesis_id"],
            "parent_strategy_id": hypothesis.get("parent_strategy_id"),
            "parent_candidate_version_id": hypothesis.get("parent_candidate_version_id"),
            "lineage_type": ("IMPROVED_VERSION"
                            if hypothesis.get("lineage_type") == "IMPROVED_VERSION"
                            else "CANDIDATE_VARIATION"),
            "hypothesis_lineage_type": hypothesis.get("lineage_type", "USER_HYPOTHESIS"),
            "variation_id": job["variation_id"],
            "variation_fingerprint": job["variation_fingerprint"],
            "job_id": job["job_id"],
            "result_sha256": job["result_sha256"],
            "dataset_sha256": job["dataset_sha256"],
            "symbol": job["symbol"],
            "timeframe": job["timeframe"],
            "configuration": dict(job.get("experiment_configuration") or {}),
            "metrics": {key: metrics[key] for key in summary_fields if key in metrics},
            "created_at": _utc_now(),
            "status": "RESEARCH_ONLY_NOT_REGISTERED",
            "activation_allowed": False,
        }
        try:
            return self._candidate_registry.append(body)
        except ValueError as error:
            raise BacktestRequestError(str(error)) from error

    def save_validation_version(self, report_sha256):
        """Persist a research-only lineage node for an exact validation report."""
        report = self.read_research_report(report_sha256)
        if (report.get("schema") != "quantengine-candidate-validation-suite-v1"
                or report.get("classification") != "MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC"
                or report.get("outcome_independence") != "NOT_CERTIFIED"
                or report.get("ordered_periods") is not True
                or not isinstance(report.get("period_count"), int)
                or report["period_count"] < 2):
            raise BacktestRequestError("an ordered multi-period candidate validation report is required")
        parent = self._candidate_registry.get(report.get("candidate_version_id"))
        if parent is None:
            raise BacktestRequestError("validation report candidate lineage is unavailable")
        identity = {
            "lineage_type": "VALIDATION_VERSION",
            "parent_candidate_version_id": parent["candidate_version_id"],
            "validation_report_sha256": report_sha256,
        }
        fingerprint = hashlib.sha256(json.dumps(
            identity, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        body = {
            "campaign_id": parent["campaign_id"],
            "hypothesis_id": parent["hypothesis_id"],
            "parent_strategy_id": parent["parent_strategy_id"],
            "parent_candidate_version_id": parent["candidate_version_id"],
            "lineage_type": "VALIDATION_VERSION",
            "hypothesis_lineage_type": parent["hypothesis_lineage_type"],
            "variation_id": "VV" + fingerprint[:24],
            "variation_fingerprint": fingerprint,
            "job_id": parent["job_id"],
            "result_sha256": parent["result_sha256"],
            "dataset_sha256": parent["dataset_sha256"],
            "symbol": parent["symbol"],
            "timeframe": parent["timeframe"],
            "configuration": {
                "candidate_configuration": parent["configuration"],
                "validation_report_sha256": report_sha256,
                "validation_classification": report["classification"],
            },
            "metrics": {
                "validation_report_sha256": report_sha256,
                "validation_classification": report["classification"],
                "period_count": report["period_count"],
                "ordered_periods": report["ordered_periods"],
                "outcome_independence": report["outcome_independence"],
                "data_provenance": report.get("data_provenance"),
                "economic_evidence": report.get("economic_evidence", {}),
            },
            "created_at": _utc_now(),
            "status": "RESEARCH_ONLY_NOT_REGISTERED",
            "activation_allowed": False,
        }
        try:
            return self._candidate_registry.append(body)
        except ValueError as error:
            raise BacktestRequestError(str(error)) from error

    def run_candidate_holdout_diagnostic(self, *, candidate_version_id,
                                         dataset_sha256, opportunity_sha256,
                                         confirm_unseen_holdout=False):
        """Serialize holdout admission and reject reused local evidence."""
        with self._holdout_lock:
            return self._run_candidate_holdout_diagnostic(
                candidate_version_id=candidate_version_id,
                dataset_sha256=dataset_sha256,
                opportunity_sha256=opportunity_sha256,
                confirm_unseen_holdout=confirm_unseen_holdout,
            )

    @staticmethod
    def _candidate_training_source_pair(candidate, campaign):
        """Resolve the exact source pair used by this timeframe candidate."""
        validation = campaign.get("generation_config", {}).get("dataset_validation", {})
        sources = validation.get("timeframe_sources")
        if isinstance(sources, dict) and sources:
            pair = sources.get(candidate.get("timeframe"))
            if (not isinstance(pair, dict)
                    or set(pair) != {"dataset_sha256", "opportunity_sha256"}
                    or pair.get("dataset_sha256") != candidate.get("dataset_sha256")):
                raise BacktestRequestError(
                    "candidate training source pair does not match its timeframe and dataset"
                )
            dataset_sha256 = pair.get("dataset_sha256")
            opportunity_sha256 = pair.get("opportunity_sha256")
        else:
            dataset_sha256 = validation.get("dataset_sha256")
            opportunity_sha256 = validation.get("opportunity_sha256")
            if dataset_sha256 != candidate.get("dataset_sha256"):
                raise BacktestRequestError(
                    "candidate training dataset does not match its campaign source"
                )
        if (not isinstance(dataset_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", dataset_sha256)
                or not isinstance(opportunity_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", opportunity_sha256)):
            raise BacktestRequestError("candidate training source identity is unavailable")
        return dataset_sha256, opportunity_sha256

    def _run_candidate_holdout_diagnostic(self, *, candidate_version_id,
                                          dataset_sha256, opportunity_sha256,
                                          confirm_unseen_holdout=False,
                                          _reservation_sha256=None):
        """Replay an immutable candidate on a later, separately selected slice.

        This is a bounded diagnostic, not certified OOS validation: the local
        candle and opportunity imports currently lack authenticated provider
        provenance and independent-label evidence.
        """
        if confirm_unseen_holdout is not True:
            raise BacktestRequestError("explicit unseen-holdout confirmation is required")
        candidate = self._candidate_registry.get(candidate_version_id)
        if candidate is None:
            raise BacktestRequestError("research candidate version is unavailable")
        if candidate.get("lineage_type") == "VALIDATION_VERSION":
            raise BacktestRequestError(
                "validation versions are lineage records; replay their parent candidate version"
            )
        source_campaign = self._campaign_registry.get(candidate["campaign_id"])
        if source_campaign is None:
            raise BacktestRequestError("candidate source campaign is unavailable")
        source_generation = source_campaign.get("generation_config", {})
        training_dataset_sha256, training_opportunity_sha256 = (
            self._candidate_training_source_pair(candidate, source_campaign)
        )
        if opportunity_sha256 == training_opportunity_sha256:
            raise BacktestRequestError("holdout journal must be distinct from candidate training journal")
        if (not isinstance(dataset_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", dataset_sha256)
                or not isinstance(opportunity_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", opportunity_sha256)):
            raise BacktestRequestError("content-addressed holdout dataset and journal are required")
        if dataset_sha256 == training_dataset_sha256:
            raise BacktestRequestError("holdout candle dataset must be distinct from candidate training data")
        if _reservation_sha256 is None:
            self._assert_holdout_inputs_unused(dataset_sha256, opportunity_sha256)
        else:
            self._require_holdout_reservation(
                _reservation_sha256, candidate_version_id,
                dataset_sha256, opportunity_sha256,
            )
        training = self._read_dataset(training_dataset_sha256)
        holdout = self._read_dataset(dataset_sha256)
        self._require_runtime_dataset_admission(training)
        self._require_runtime_dataset_admission(holdout)
        if (holdout["symbol"].upper() != candidate["symbol"].upper()
                or training["symbol"].upper() != candidate["symbol"].upper()
                or holdout["timeframe"] != candidate["timeframe"]
                or training["timeframe"] != candidate["timeframe"]):
            raise BacktestRequestError("candidate, training, and holdout instrument/timeframe must match")
        if holdout["timestamps"][0] <= training["timestamps"][-1]:
            raise BacktestRequestError("holdout candle window must start after the full candidate training window")
        archive = self._opportunity_store.read(opportunity_sha256)
        records = [item for item in archive["records"]
                   if item.instrument_id.strip().upper() == candidate["symbol"].upper()
                   and item.timeframe.strip() == candidate["timeframe"]]
        raw = holdout["payload"].get("raw", [])
        if (not records or len(records) > MAX_ADVISORY_RECORDS
                or len(raw) > MAX_ADVISORY_CANDLES):
            raise BacktestRequestError("holdout population exceeds bounded diagnostic limits")
        training_archive = self._opportunity_store.read(training_opportunity_sha256)
        training_ids = {
            item.canonical_id for item in training_archive["records"]
            if item.instrument_id.strip().upper() == candidate["symbol"].upper()
            and item.timeframe.strip() == candidate["timeframe"]
        }
        holdout_ids = {item.canonical_id for item in records}
        if training_ids.intersection(holdout_ids):
            raise BacktestRequestError("holdout journal reuses candidate training opportunity identities")
        for item in records:
            source = item.order or {}
            decision_bar = source.get("created_bar")
            if decision_bar is None:
                decision_bar = (item.setup or {}).get("bar")
            if (isinstance(decision_bar, bool) or not isinstance(decision_bar, int)
                    or decision_bar < 0 or decision_bar >= len(holdout["timestamps"])):
                raise BacktestRequestError("holdout journal contains a decision outside the selected candle window")
        from data.candle_builder import CandleBuilder
        builder = CandleBuilder(
            max_history=max(len(holdout["payload"]["raw"]) + 1, 5000),
            timeframe=holdout["timeframe"],
        )
        builder.load_history(holdout["payload"]["raw"])
        candles = list(builder.history)
        if len(candles) != len(holdout["timestamps"]):
            raise BacktestRequestError("holdout candle construction changed the selected population")
        params = dict(candidate["configuration"])
        if isinstance(params.get("changed_filters"), list):
            params["changed_filters"] = tuple(params["changed_filters"])
        base_configuration = source_generation.get("base_configuration", {})
        base_params = (base_configuration.get("strategy_parameters", {})
                       if isinstance(base_configuration, dict) else {})
        if not isinstance(base_params, dict) or not base_params:
            raise BacktestRequestError("captured campaign baseline configuration is unavailable")
        base_params = dict(base_params)
        if isinstance(base_params.get("changed_filters"), list):
            base_params["changed_filters"] = tuple(base_params["changed_filters"])
        try:
            from core.research.counterfactual import CounterfactualConfig, CounterfactualRunner
            from core.research.analyzer.experiment_metrics import metrics_for
            config = CounterfactualConfig(params=params, outcome_bars=None,
                                          baseline_id=candidate["hypothesis_id"])
            experiment_id = config.experiment_id()
            runner = CounterfactualRunner(
                candles, baseline_id=candidate["hypothesis_id"],
            )
            baseline_config = CounterfactualConfig(
                params=base_params, outcome_bars=None,
                baseline_id=candidate["hypothesis_id"],
            )
            baseline_id = baseline_config.experiment_id()
        except (TypeError, ValueError) as error:
            raise BacktestRequestError("candidate holdout configuration is unsupported") from error
        reservation_sha256 = (_reservation_sha256 or self._reserve_holdout_inputs(
            candidate_version_id, dataset_sha256, opportunity_sha256,
        ))
        try:
            outcomes = runner.run_config(records, config, experiment_id=experiment_id)
            baseline_outcomes = runner.run_config(
                records, baseline_config, experiment_id=baseline_id,
            )
        except (TypeError, ValueError) as error:
            raise BacktestRequestError("candidate holdout configuration is unsupported") from error
        if not outcomes or not baseline_outcomes:
            raise BacktestRequestError("candidate or baseline holdout replay produced no outcomes")
        raw_metrics = metrics_for(outcomes)
        metrics = {key: (None if isinstance(value, float) and not math.isfinite(value) else value)
                   for key, value in raw_metrics.items()}
        metrics.update({"cost_basis": "GROSS_COUNTERFACTUAL_NO_COSTS_MODELED",
                        "net_after_costs": None,
                        "performance_claim_allowed": False})
        raw_baseline_metrics = metrics_for(baseline_outcomes)
        baseline_metrics = {
            key: (None if isinstance(value, float) and not math.isfinite(value) else value)
            for key, value in raw_baseline_metrics.items()
        }
        baseline_metrics.update({"cost_basis": "GROSS_COUNTERFACTUAL_NO_COSTS_MODELED",
                                 "net_after_costs": None,
                                 "performance_claim_allowed": False})
        comparison_metrics = ("settled", "filled", "wins", "losses", "win_rate",
                              "profit_factor", "expectancy", "net_pnl", "total_R",
                              "avg_R", "max_drawdown")
        deltas = {}
        for key in comparison_metrics:
            first, second = baseline_metrics.get(key), metrics.get(key)
            if (isinstance(first, (int, float)) and not isinstance(first, bool)
                    and math.isfinite(float(first))
                    and isinstance(second, (int, float)) and not isinstance(second, bool)
                    and math.isfinite(float(second))):
                deltas[key] = float(second) - float(first)
        def summarize_outcomes(items):
            summary = {
                "outcome_count": len(items), "category_counts": {},
                "result_counts": {}, "exit_reason_counts": {},
                "warning_counts": {}, "losing_opportunity_ids": [],
            }
            for outcome in items:
                category = str(getattr(outcome, "category", "") or "UNKNOWN")
                result_name = str(getattr(outcome, "result", "") or "UNSETTLED")
                exit_reason = str(getattr(outcome, "exit_reason", "") or "NONE")
                for field_name, name in (("category_counts", category),
                                         ("result_counts", result_name),
                                         ("exit_reason_counts", exit_reason)):
                    counts = summary[field_name]
                    counts[name] = counts.get(name, 0) + 1
                if result_name == "LOSS" and getattr(outcome, "canonical_id", ""):
                    summary["losing_opportunity_ids"].append(outcome.canonical_id)
                for warning in getattr(outcome, "warnings", []) or []:
                    warning_name = str(warning)
                    counts = summary["warning_counts"]
                    counts[warning_name] = counts.get(warning_name, 0) + 1
            for key in ("category_counts", "result_counts", "exit_reason_counts",
                        "warning_counts"):
                summary[key] = dict(sorted(summary[key].items()))
            summary["losing_opportunity_ids"] = sorted(summary["losing_opportunity_ids"])
            return summary
        baseline_summary = summarize_outcomes(baseline_outcomes)
        candidate_summary = summarize_outcomes(outcomes)
        descriptive_regimes = self._descriptive_regime_summary(
            candles, outcomes, baseline_outcomes,
        )
        cost_sensitivity = self._hypothetical_cost_sensitivity(
            outcomes, baseline_outcomes,
        )
        baseline_ids = [item.canonical_id for item in baseline_outcomes]
        candidate_ids = [item.canonical_id for item in outcomes]
        population_identity = hashlib.sha256(json.dumps(
            sorted(candidate_ids), separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        report = {
            "schema": "quantengine-candidate-holdout-diagnostic-v1",
            "classification": "UNVERIFIED_CHRONOLOGICAL_HOLDOUT_DIAGNOSTIC",
            "candidate_version_id": candidate_version_id,
            "source_campaign_id": candidate["campaign_id"],
            "source_job_id": candidate["job_id"],
            "source_result_sha256": candidate["result_sha256"],
            "variation_fingerprint": candidate["variation_fingerprint"],
            "parent_candidate_version_id": candidate["parent_candidate_version_id"],
            "training_dataset_sha256": candidate["dataset_sha256"],
            "training_opportunity_sha256": training_opportunity_sha256,
            "holdout_dataset_sha256": dataset_sha256,
            "holdout_opportunity_sha256": opportunity_sha256,
            "holdout_reservation_sha256": reservation_sha256,
            "holdout_opportunity_ids_sha256": population_identity,
            "symbol": candidate["symbol"], "timeframe": candidate["timeframe"],
            "training_end_timestamp": training["timestamps"][-1],
            "holdout_start_timestamp": holdout["timestamps"][0],
            "holdout_end_timestamp": holdout["timestamps"][-1],
            "experiment_configuration": params,
            "experiment_id": experiment_id,
            "metrics": metrics,
            "baseline_experiment_id": baseline_id,
            "baseline_configuration": base_params,
            "baseline_metrics": baseline_metrics,
            "comparison": {
                "baseline_population_count": len(baseline_outcomes),
                "candidate_population_count": len(outcomes),
                "same_holdout_population": baseline_ids == candidate_ids,
                "candidate_minus_baseline_deltas": deltas,
                "baseline_outcome_summary": baseline_summary,
                "candidate_outcome_summary": candidate_summary,
                "classification": "DESCRIPTIVE_GROSS_COMPARISON_UNVERIFIED_AND_UNCOSTED",
                "performance_claim_allowed": False,
            },
            "descriptive_regime_summary": descriptive_regimes,
            "hypothetical_cost_sensitivity": cost_sensitivity,
            "outcome_count": len(outcomes),
            "minimum_trades_for_sufficiency": 10,
            "trade_count_sufficient": len(outcomes) >= 10,
            "sufficiency_classification": "DESCRIPTIVE_COUNT_ONLY_NOT_CERTIFIED",
            "outcomes": [item.to_dict() for item in outcomes],
            "selection_frozen_before_holdout": "NOT_INDEPENDENTLY_ESTABLISHED",
            "operator_unseen_holdout_attestation": True,
            "internal_artifact_usage_check": "NO_PRIOR_QUANTENGINE_RESEARCH_USE_FOUND",
            "outcome_independence": "NOT_CERTIFIED",
            "data_provenance": "UNVERIFIED_LOCAL_CACHE_AND_IMPORTED_JOURNAL",
            "economic_evidence": {
                "spread_commission_slippage_funding": "NOT_MODELED",
                "net_after_costs": "UNAVAILABLE",
                "performance_claim_allowed": False,
            },
            "limitations": [
                "Chronology is checked against the full candidate training candle window.",
                "The selected artifacts were not found in prior campaigns, jobs, or saved reports in this QuantEngine instance.",
                "The operator attestation is not independent proof that the holdout was unseen.",
                "Candle and opportunity provenance and their source linkage remain unauthenticated.",
                "This diagnostic is not certified OOS, walk-forward, or robustness evidence.",
                "Candle-derived descriptive regime buckets are local labels, not authenticated market regimes.",
                "Hypothetical R-unit cost stresses are not venue fee, spread, slippage, funding, or tax estimates.",
                "Execution costs are not modeled; no profitability claim is allowed.",
            ],
        }
        canonical = json.dumps(report, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode("utf-8")
        report["report_sha256"] = hashlib.sha256(canonical).hexdigest()
        self._require_runtime_dataset_admission(training)
        self._require_runtime_dataset_admission(holdout)
        return self._persist_research_report(report)

    @staticmethod
    def _descriptive_regime_summary(candles, candidate_outcomes,
                                    baseline_outcomes):
        """Group outcomes by a causal, explicitly local trailing-price label."""
        from core.research.features.indicators import atr
        from core.research.analyzer.experiment_metrics import metrics_for

        def label_at(decision_bar):
            if (isinstance(decision_bar, bool) or not isinstance(decision_bar, int)
                    or decision_bar < 20 or decision_bar >= len(candles)):
                return "UNAVAILABLE_INSUFFICIENT_TRAILING_BARS"
            trailing = candles[decision_bar - 20:decision_bar + 1]
            closes = [float(item.close) for item in trailing]
            highs = [float(item.high) for item in trailing]
            lows = [float(item.low) for item in trailing]
            value = atr(highs, lows, closes, period=14)
            if value is None or not math.isfinite(float(value)) or value <= 0:
                return "UNAVAILABLE_ATR"
            normalized_move = (closes[-1] - closes[0]) / float(value)
            if normalized_move >= 1.0:
                return "UP_TREND_TRAILING_20_BAR_MOVE_GE_1_ATR"
            if normalized_move <= -1.0:
                return "DOWN_TREND_TRAILING_20_BAR_MOVE_LE_MINUS_1_ATR"
            return "RANGE_OR_WEAK_TREND_TRAILING_20_BAR_MOVE_WITHIN_1_ATR"

        grouped = {}
        for side, outcomes in (("candidate", candidate_outcomes),
                               ("baseline", baseline_outcomes)):
            for outcome in outcomes:
                regime = label_at(getattr(outcome, "decision_bar", None))
                entry = grouped.setdefault(regime, {"candidate": [], "baseline": []})
                entry[side].append(outcome)
        rows = []
        for regime, sides in sorted(grouped.items()):
            row = {"label": regime,
                   "candidate_outcomes": len(sides["candidate"]),
                   "baseline_outcomes": len(sides["baseline"])}
            for side in ("candidate", "baseline"):
                outcomes = sides[side]
                raw_metrics = metrics_for(outcomes) if outcomes else {}
                row[side + "_metrics"] = {
                    key: (None if isinstance(value, float) and not math.isfinite(value) else value)
                    for key, value in raw_metrics.items()
                }
            rows.append(row)
        unavailable = sum(
            row["candidate_outcomes"] + row["baseline_outcomes"]
            for row in rows if row["label"].startswith("UNAVAILABLE_")
        )
        return {
            "classification": "DESCRIPTIVE_UNVERIFIED_CAUSAL_CANDLE_BUCKETS",
            "method": "At each recorded decision bar, classify the trailing 20-bar close move against trailing ATR(14): >=+1 ATR up, <=-1 ATR down, otherwise range_or_weak_trend.",
            "labels_are_authenticated": False,
            "performance_claim_allowed": False,
            "classified_outcome_count": len(candidate_outcomes) + len(baseline_outcomes) - unavailable,
            "unclassified_outcome_count": unavailable,
            "groups": rows,
            "limitations": [
                "Labels use only candles at or before each decision bar and describe this imported local dataset.",
                "Labels are not provider-authenticated, externally defined regimes, or evidence of regime stability.",
                "Groups reuse the same diagnostic period and do not model execution costs.",
            ],
        }

    @staticmethod
    def _hypothetical_cost_sensitivity(candidate_outcomes, baseline_outcomes):
        """Stress settled filled outcomes by declared cost burdens in R units."""
        burdens = (0.0, 0.05, 0.10, 0.25)

        def measure(outcomes, burden):
            eligible = [item for item in outcomes
                        if getattr(item, "filled", False)
                        and getattr(item, "result", "") in ("WIN", "LOSS")
                        and isinstance(getattr(item, "r", None), (int, float))
                        and not isinstance(getattr(item, "r", None), bool)
                        and math.isfinite(float(item.r))]
            adjusted = [float(item.r) - burden for item in eligible]
            wins = [value for value in adjusted if value >= 0]
            losses = [value for value in adjusted if value < 0]
            gross_win = sum(wins)
            gross_loss = abs(sum(losses))
            equity = peak = drawdown = 0.0
            ordered = sorted(zip(eligible, adjusted),
                             key=lambda pair: (getattr(pair[0], "exit_bar", 0),
                                               getattr(pair[0], "decision_bar", 0)))
            for _item, value in ordered:
                equity += value
                peak = max(peak, equity)
                drawdown = max(drawdown, peak - equity)
            profit_factor = gross_win / gross_loss if gross_loss else (
                float("inf") if gross_win else 0.0
            )
            return {
                "settled_filled_count": len(adjusted),
                "hypothetical_positive_outcomes": len(wins),
                "hypothetical_negative_outcomes": len(losses),
                "net_expectancy_R": sum(adjusted) / len(adjusted) if adjusted else None,
                "net_total_R": sum(adjusted),
                "profit_factor": profit_factor if math.isfinite(profit_factor) else None,
                "max_drawdown_R": drawdown,
            }

        scenarios = []
        for burden in burdens:
            candidate = measure(candidate_outcomes, burden)
            baseline = measure(baseline_outcomes, burden)
            candidate_expectancy = candidate["net_expectancy_R"]
            baseline_expectancy = baseline["net_expectancy_R"]
            scenarios.append({
                "round_trip_cost_burden_R_per_settled_fill": burden,
                "candidate": candidate,
                "baseline": baseline,
                "candidate_minus_baseline_expectancy_R": (
                    candidate_expectancy - baseline_expectancy
                    if candidate_expectancy is not None and baseline_expectancy is not None
                    else None
                ),
            })
        return {
            "classification": "HYPOTHETICAL_COST_BURDEN_STRESS_NOT_VENUE_ECONOMICS",
            "cost_unit": "initial risk unit R per filled and settled outcome",
            "scenarios": scenarios,
            "actual_venue_costs_applied": False,
            "performance_claim_allowed": False,
            "limitations": [
                "Burden values are transparent stress inputs, not inferred Delta fees or measured execution costs.",
                "Open or unsettled outcomes are counted neither as settled expectancy nor assigned a realized burden.",
                "Results remain gross counterfactual research and cannot establish profitability.",
            ],
        }

    def run_candidate_validation_suite(self, *, candidate_version_id, periods,
                                       confirm_unseen_holdouts=False):
        with self._holdout_lock:
            return self._run_candidate_validation_suite(
                candidate_version_id=candidate_version_id,
                periods=periods,
                confirm_unseen_holdouts=confirm_unseen_holdouts,
            )

    def _run_candidate_validation_suite(self, *, candidate_version_id, periods,
                                        confirm_unseen_holdouts=False):
        """Run a bounded candidate/base comparison across ordered periods."""
        if confirm_unseen_holdouts is not True:
            raise BacktestRequestError("explicit unseen-holdout confirmation is required")
        if (not isinstance(periods, list) or not 2 <= len(periods) <= 12
                or any(not isinstance(item, dict)
                       or set(item) != {"dataset_sha256", "opportunity_sha256"}
                       for item in periods)):
            raise BacktestRequestError("validation suite requires 2 to 12 exact candle/journal period pairs")
        dataset_ids = [item["dataset_sha256"] for item in periods]
        journal_ids = [item["opportunity_sha256"] for item in periods]
        if len(set(dataset_ids)) != len(dataset_ids) or len(set(journal_ids)) != len(journal_ids):
            raise BacktestRequestError("validation periods must use distinct candle and journal artifacts")
        candidate = self._candidate_registry.get(candidate_version_id)
        if candidate is None:
            raise BacktestRequestError("research candidate version is unavailable")
        metadata = []
        period_opportunity_ids = set()
        source_campaign = self._campaign_registry.get(candidate["campaign_id"])
        if source_campaign is None:
            raise BacktestRequestError("candidate source campaign is unavailable")
        training_dataset_sha, training_opportunity_sha = (
            self._candidate_training_source_pair(candidate, source_campaign)
        )
        training_archive = self._opportunity_store.read(training_opportunity_sha)
        training_opportunity_ids = {
            item.canonical_id for item in training_archive["records"]
            if item.instrument_id.strip().upper() == candidate["symbol"].upper()
            and item.timeframe.strip() == candidate["timeframe"]
        }
        for dataset_sha in dataset_ids:
            dataset = self._read_dataset(dataset_sha)
            self._require_runtime_dataset_admission(dataset)
            if (dataset["symbol"].upper() != candidate["symbol"].upper()
                    or dataset["timeframe"] != candidate["timeframe"]):
                raise BacktestRequestError("all validation periods must match candidate instrument and timeframe")
            metadata.append((dataset["timestamps"][0], dataset["timestamps"][-1], dataset_sha))
        for opportunity_sha in journal_ids:
            archive = self._opportunity_store.read(opportunity_sha)
            records = [item for item in archive["records"]
                       if item.instrument_id.strip().upper() == candidate["symbol"].upper()
                       and item.timeframe.strip() == candidate["timeframe"]]
            if not records or len(records) > MAX_ADVISORY_RECORDS:
                raise BacktestRequestError(
                    "validation period opportunity population is missing or exceeds diagnostic limits"
                )
            current_ids = {item.canonical_id for item in records}
            if training_opportunity_ids.intersection(current_ids):
                raise BacktestRequestError(
                    "validation period reuses candidate training opportunity identities"
                )
            if period_opportunity_ids.intersection(current_ids):
                raise BacktestRequestError(
                    "validation periods reuse opportunity identities across journals"
                )
            period_opportunity_ids.update(current_ids)
        metadata.sort()
        training = self._read_dataset(training_dataset_sha)
        self._require_runtime_dataset_admission(training)
        if metadata[0][0] <= training["timestamps"][-1]:
            raise BacktestRequestError("all validation periods must start after candidate training data")
        for previous, current in zip(metadata, metadata[1:]):
            if current[0] <= previous[1]:
                raise BacktestRequestError("validation period candle windows must be strictly chronological and non-overlapping")
        reservation_by_pair = self._reserve_holdout_input_batch(
            candidate_version_id,
            [(item["dataset_sha256"], item["opportunity_sha256"])
             for item in periods],
        )
        reports = []
        for item in periods:
            report = self._run_candidate_holdout_diagnostic(
                candidate_version_id=candidate_version_id,
                dataset_sha256=item["dataset_sha256"],
                opportunity_sha256=item["opportunity_sha256"],
                confirm_unseen_holdout=True,
                _reservation_sha256=reservation_by_pair[
                    (item["dataset_sha256"], item["opportunity_sha256"])
                ],
            )
            reports.append(report)
        reports.sort(key=lambda item: (item["holdout_start_timestamp"],
                                       item["holdout_end_timestamp"],
                                       item["holdout_dataset_sha256"]))
        for previous, current in zip(reports, reports[1:]):
            if current["holdout_start_timestamp"] <= previous["holdout_end_timestamp"]:
                raise BacktestRequestError("validation period candle windows must be strictly chronological and non-overlapping")
        neighbourhood = self._candidate_parameter_neighbourhood(
            candidate, source_campaign, periods, reports,
        )
        metrics_by_period = {}
        metric_names = ("expectancy", "win_rate", "profit_factor", "total_R",
                        "avg_R", "max_drawdown", "settled", "filled")
        for name in metric_names:
            values = []
            for index, report in enumerate(reports, 1):
                value = report["comparison"]["candidate_minus_baseline_deltas"].get(name)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                    values.append({"period": index, "value": float(value),
                                   "holdout_dataset_sha256": report["holdout_dataset_sha256"],
                                   "holdout_report_sha256": report["report_sha256"]})
            if values:
                numeric = [item["value"] for item in values]
                metrics_by_period[name] = {
                    "observations": values, "minimum": min(numeric),
                    "maximum": max(numeric),
                    "positive_periods": sum(value > 0 for value in numeric),
                    "negative_periods": sum(value < 0 for value in numeric),
                    "zero_periods": sum(value == 0 for value in numeric),
                }
        suite = {
            "schema": "quantengine-candidate-validation-suite-v1",
            "classification": "MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC",
            "candidate_version_id": candidate_version_id,
            "period_count": len(reports),
            "minimum_trades_per_period": 10,
            "all_periods_trade_count_sufficient": all(
                int(item.get("outcome_count", 0)) >= 10 for item in reports),
            "sufficiency_classification": "DESCRIPTIVE_COUNT_ONLY_NOT_CERTIFIED",
            "period_report_sha256s": [item["report_sha256"] for item in reports],
            "periods": [{
                "holdout_dataset_sha256": item["holdout_dataset_sha256"],
                "holdout_opportunity_sha256": item["holdout_opportunity_sha256"],
                "start_timestamp": item["holdout_start_timestamp"],
                "end_timestamp": item["holdout_end_timestamp"],
                "baseline_experiment_id": item["baseline_experiment_id"],
                "candidate_experiment_id": item["experiment_id"],
                "baseline_metrics": item["baseline_metrics"],
                "candidate_metrics": item["metrics"],
                "comparison": item["comparison"],
                "outcome_count": item.get("outcome_count", 0),
                "trade_count_sufficient": int(item.get("outcome_count", 0)) >= 10,
                "descriptive_regime_summary": item.get("descriptive_regime_summary", {}),
                "hypothetical_cost_sensitivity": item.get("hypothetical_cost_sensitivity", {}),
            } for item in reports],
            "candidate_minus_baseline_period_summary": metrics_by_period,
            "parameter_neighbourhood": neighbourhood,
            "ordered_periods": all(
                current["holdout_start_timestamp"] > previous["holdout_end_timestamp"]
                for previous, current in zip(reports, reports[1:])
            ),
            "selection_frozen_before_holdout": "NOT_INDEPENDENTLY_ESTABLISHED",
            "outcome_independence": "NOT_CERTIFIED",
            "data_provenance": "UNVERIFIED_LOCAL_CACHE_AND_IMPORTED_JOURNALS",
            "economic_evidence": {
                "spread_commission_slippage_funding": "NOT_MODELED",
                "performance_claim_allowed": False,
            },
            "limitations": [
                "Each period is a separate same-window gross comparison against the captured campaign baseline.",
                "Parameter-neighbourhood results reuse these validation periods and are descriptive sensitivity evidence only.",
                "Chronology and non-overlap are checked; external independence is not verified.",
                "Imported market and opportunity provenance remains unauthenticated.",
                "No costs, regime labels, or statistical significance are established.",
            ],
        }
        canonical = json.dumps(suite, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode("utf-8")
        suite["report_sha256"] = hashlib.sha256(canonical).hexdigest()
        self._require_runtime_dataset_admission(training)
        for dataset_sha in dataset_ids:
            self._require_runtime_dataset_admission(self._read_dataset(dataset_sha))
        return self._persist_research_report(suite)

    def _candidate_parameter_neighbourhood(self, candidate, campaign, periods, reports):
        """Replay the selected variation and up to eight one-axis neighbours.

        Neighbours come from the exact immutable campaign grid. These results
        reuse the supplied holdouts and therefore describe local sensitivity;
        they are not independent validation or a basis to select a winner.
        """
        variations = campaign.get("variations", [])
        selected = next((item for item in variations
                         if item.get("variation_id") == candidate.get("variation_id")
                         and item.get("fingerprint") == candidate.get("variation_fingerprint")), None)
        if not isinstance(selected, dict):
            raise BacktestRequestError("candidate variation is missing from its immutable campaign")
        selected_overrides = selected.get("configuration", {}).get("overrides", {})
        if not isinstance(selected_overrides, dict):
            raise BacktestRequestError("candidate variation parameters are invalid")
        neighbours = []
        for variation in variations:
            if variation is selected or not isinstance(variation, dict):
                continue
            configuration = variation.get("configuration", {})
            overrides = configuration.get("overrides", {}) if isinstance(configuration, dict) else None
            if not isinstance(overrides, dict) or set(overrides) != set(selected_overrides):
                continue
            changed = [axis for axis in selected_overrides
                       if overrides.get(axis) != selected_overrides.get(axis)]
            if len(changed) == 1:
                neighbours.append((changed[0], variation))
        neighbours.sort(key=lambda item: (item[0], item[1].get("variation_id", "")))
        neighbours = neighbours[:8]
        configurations = [("SELECTED", selected)] + neighbours
        if len(configurations) == 1:
            return {
                "classification": "CAMPAIGN_NEIGHBOURHOOD_UNAVAILABLE",
                "selected_variation_id": selected["variation_id"],
                "tested_variation_count": 1,
                "neighbours": [],
                "limitations": ["The source campaign has no generated one-axis neighbouring variation."],
            }
        from data.candle_builder import CandleBuilder
        from core.research.counterfactual import CounterfactualConfig, CounterfactualRunner
        from core.research.analyzer.experiment_metrics import metrics_for
        results = []
        for label, variation in configurations:
            config_record = variation.get("configuration", {})
            base = config_record.get("base", {})
            base_parameters = base.get("strategy_parameters", {}) if isinstance(base, dict) else None
            overrides = config_record.get("overrides", {})
            if not isinstance(base_parameters, dict) or not isinstance(overrides, dict):
                raise BacktestRequestError("campaign neighbourhood configuration is invalid")
            parameters = {**base_parameters, **overrides}
            if isinstance(parameters.get("changed_filters"), list):
                parameters["changed_filters"] = tuple(parameters["changed_filters"])
            per_period = []
            periods_by_dataset = {item["dataset_sha256"]: item for item in periods}
            for report in reports:
                period = periods_by_dataset[report["holdout_dataset_sha256"]]
                dataset = self._read_dataset(period["dataset_sha256"])
                archive = self._opportunity_store.read(period["opportunity_sha256"])
                records = [item for item in archive["records"]
                           if item.instrument_id.strip().upper() == candidate["symbol"].upper()
                           and item.timeframe.strip() == candidate["timeframe"]]
                builder = CandleBuilder(
                    max_history=max(len(dataset["payload"].get("raw", [])) + 1, 5000),
                    timeframe=dataset["timeframe"],
                )
                builder.load_history(dataset["payload"].get("raw", []))
                candles = list(builder.history)
                if len(candles) != len(dataset["timestamps"]):
                    raise BacktestRequestError("neighbourhood candle construction changed the selected population")
                config = CounterfactualConfig(
                    params=parameters, outcome_bars=None,
                    baseline_id=candidate["hypothesis_id"],
                )
                runner = CounterfactualRunner(candles, baseline_id=candidate["hypothesis_id"])
                try:
                    outcomes = runner.run_config(
                        records, config, experiment_id=config.experiment_id(),
                    )
                except (TypeError, ValueError) as error:
                    raise BacktestRequestError("campaign neighbourhood replay configuration is unsupported") from error
                raw_metrics = metrics_for(outcomes)
                clean_metrics = {
                    key: (None if isinstance(value, float) and not math.isfinite(value) else value)
                    for key, value in raw_metrics.items()
                }
                baseline_metrics = report.get("baseline_metrics", {})
                deltas = {}
                for metric in ("expectancy", "profit_factor", "total_R", "avg_R",
                               "max_drawdown", "settled", "filled"):
                    baseline_value = baseline_metrics.get(metric)
                    candidate_value = clean_metrics.get(metric)
                    if (isinstance(baseline_value, (int, float))
                            and not isinstance(baseline_value, bool)
                            and math.isfinite(float(baseline_value))
                            and isinstance(candidate_value, (int, float))
                            and not isinstance(candidate_value, bool)
                            and math.isfinite(float(candidate_value))):
                        deltas[metric] = float(candidate_value) - float(baseline_value)
                per_period.append({
                    "period_report_sha256": report["report_sha256"],
                    "dataset_sha256": period["dataset_sha256"],
                    "opportunity_sha256": period["opportunity_sha256"],
                    "outcome_count": len(outcomes),
                    "metrics": clean_metrics,
                    "candidate_minus_baseline_deltas": deltas,
                })
            consistency = {}
            for metric in ("expectancy", "profit_factor", "total_R", "avg_R",
                           "max_drawdown", "settled", "filled"):
                observations = [item["candidate_minus_baseline_deltas"][metric]
                                for item in per_period
                                if metric in item["candidate_minus_baseline_deltas"]]
                if observations:
                    consistency[metric] = {
                        "observations": len(observations),
                        "positive_periods": sum(value > 0 for value in observations),
                        "negative_periods": sum(value < 0 for value in observations),
                        "zero_periods": sum(value == 0 for value in observations),
                        "minimum_delta": min(observations),
                        "maximum_delta": max(observations),
                    }
            results.append({
                "variation_id": variation["variation_id"],
                "variation_fingerprint": variation["fingerprint"],
                "role": label,
                "changed_axis": None if label == "SELECTED" else label,
                "configuration": parameters,
                "periods": per_period,
                "period_consistency_vs_baseline": consistency,
            })
        return {
            "classification": "DESCRIPTIVE_REUSED_HOLDOUT_PARAMETER_SENSITIVITY",
            "selected_variation_id": selected["variation_id"],
            "tested_variation_count": len(results),
            "neighbours": results,
            "performance_claim_allowed": False,
            "limitations": [
                "Only generated one-axis neighbours from the immutable source campaign are included, capped at eight.",
                "Period consistency counts describe this supplied sample only and have no statistical sufficiency claim.",
                "All variations reuse the same reserved validation periods; this is not independent evidence.",
                "Gross counterfactual metrics do not model execution costs or establish an edge.",
            ],
        }

    def _read_holdout_reservations(self):
        path = self._holdout_reservations_path
        if not path.exists():
            return []
        if (not self._safe_file(path)
                or path.stat().st_size > MAX_HOLDOUT_RESERVATION_BYTES):
            raise BacktestRequestError("holdout reservation history is unavailable")
        try:
            content = path.read_bytes()
            lines = content.splitlines(keepends=True)
            if len(lines) > MAX_HOLDOUT_RESERVATIONS:
                raise BacktestRequestError("holdout reservation history exceeds its limit")
            records = []
            for index, line in enumerate(lines, 1):
                if not line.endswith(b"\n"):
                    raise BacktestRequestError("holdout reservation history is truncated")
                row = json.loads(line.decode("utf-8"))
                if (not isinstance(row, dict)
                        or set(row) != {"schema", "sequence",
                                        "previous_reservation_sha256",
                                        "candidate_version_id",
                                        "dataset_sha256", "opportunity_sha256",
                                        "created_at", "reservation_sha256"}
                        or row.get("schema") != "quantengine-holdout-reservation-v2"
                        or row.get("sequence") != index
                        or row.get("previous_reservation_sha256") != (
                            records[-1]["reservation_sha256"] if records else "0" * 64
                        )
                        or not isinstance(row.get("candidate_version_id"), str)
                        or not isinstance(row.get("created_at"), str)
                        or any(not isinstance(row.get(key), str)
                               or not re.fullmatch(r"[0-9a-f]{64}", row[key])
                               for key in ("dataset_sha256", "opportunity_sha256",
                                           "previous_reservation_sha256",
                                           "reservation_sha256"))):
                    raise BacktestRequestError(
                        "holdout reservation history is invalid at row %d" % index
                    )
                identity = dict(row)
                supplied = identity.pop("reservation_sha256")
                expected = hashlib.sha256(json.dumps(
                    identity, sort_keys=True, separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")).hexdigest()
                if supplied != expected:
                    raise BacktestRequestError(
                        "holdout reservation history identity mismatch at row %d" % index
                    )
                records.append(row)
            return records
        except BacktestRequestError:
            raise
        except (OSError, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            raise BacktestRequestError("holdout reservation history is invalid") from None

    def holdout_reservations(self):
        """Expose durable one-use holdout reservations for research review."""
        return [dict(item) for item in self._read_holdout_reservations()]

    def _assert_research_inputs_not_reserved(self, dataset_sha256,
                                             opportunity_sha256=None):
        reservations = self._read_holdout_reservations()
        for reservation in reservations:
            if (reservation["dataset_sha256"] == dataset_sha256
                    or (opportunity_sha256 is not None
                        and reservation["opportunity_sha256"] == opportunity_sha256)):
                raise BacktestRequestError(
                    "research input is reserved as an evaluated holdout"
                )

    def _reserve_holdout_inputs(self, candidate_version_id, dataset_sha256,
                                opportunity_sha256):
        return self._reserve_holdout_input_batch(
            candidate_version_id, [(dataset_sha256, opportunity_sha256)],
        )[(dataset_sha256, opportunity_sha256)]

    def _reserve_holdout_input_batch(self, candidate_version_id, pairs):
        if (not isinstance(candidate_version_id, str) or not candidate_version_id
                or not isinstance(pairs, list) or not pairs
                or any(not isinstance(pair, tuple) or len(pair) != 2
                       or any(not isinstance(value, str)
                              or not re.fullmatch(r"[0-9a-f]{64}", value)
                              for value in pair)
                       for pair in pairs)):
            raise BacktestRequestError("holdout reservation batch is invalid")
        if (len({pair[0] for pair in pairs}) != len(pairs)
                or len({pair[1] for pair in pairs}) != len(pairs)):
            raise BacktestRequestError("holdout reservation batch repeats an input artifact")
        for dataset_sha256, opportunity_sha256 in pairs:
            self._assert_holdout_inputs_unused(dataset_sha256, opportunity_sha256)
        reservations = self._read_holdout_reservations()
        existing_datasets = {row["dataset_sha256"] for row in reservations}
        existing_journals = {row["opportunity_sha256"] for row in reservations}
        if any(dataset_sha in existing_datasets or journal_sha in existing_journals
               for dataset_sha, journal_sha in pairs):
            raise BacktestRequestError("holdout artifacts were already reserved")
        path = self._holdout_reservations_path
        if path.exists() and not self._safe_file(path):
            raise BacktestRequestError("holdout reservation history is unsafe")
        self.state_root.mkdir(parents=True, exist_ok=True)
        if len(reservations) + len(pairs) > MAX_HOLDOUT_RESERVATIONS:
            raise BacktestRequestError("holdout reservation history is full")
        rows = []
        previous = reservations[-1]["reservation_sha256"] if reservations else "0" * 64
        for offset, (dataset_sha256, opportunity_sha256) in enumerate(pairs, 1):
            row = {
                "schema": "quantengine-holdout-reservation-v2",
                "sequence": len(reservations) + offset,
                "previous_reservation_sha256": previous,
                "candidate_version_id": candidate_version_id,
                "dataset_sha256": dataset_sha256,
                "opportunity_sha256": opportunity_sha256,
                "created_at": _utc_now(),
            }
            row["reservation_sha256"] = hashlib.sha256(json.dumps(
                row, sort_keys=True, separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")).hexdigest()
            rows.append(row)
            previous = row["reservation_sha256"]
        encoded = b"".join(
            (json.dumps(row, sort_keys=True, separators=(",", ":"),
                        allow_nan=False) + "\n").encode("utf-8")
            for row in rows
        )
        try:
            current_bytes = path.stat().st_size if path.exists() else 0
        except OSError as error:
            raise BacktestRequestError("holdout reservation history is unavailable") from error
        if current_bytes + len(encoded) > MAX_HOLDOUT_RESERVATION_BYTES:
            raise BacktestRequestError("holdout reservation history exceeds its byte limit")
        try:
            with path.open("ab") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as error:
            raise BacktestRequestError("holdout reservation could not be persisted") from error
        return {(row["dataset_sha256"], row["opportunity_sha256"]):
                row["reservation_sha256"] for row in rows}

    def _require_holdout_reservation(self, reservation_sha256, candidate_version_id,
                                     dataset_sha256, opportunity_sha256):
        if (not isinstance(reservation_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", reservation_sha256)):
            raise BacktestRequestError("holdout reservation identity is unavailable")
        matches = [row for row in self._read_holdout_reservations()
                   if row["reservation_sha256"] == reservation_sha256]
        if (len(matches) != 1
                or matches[0]["candidate_version_id"] != candidate_version_id
                or matches[0]["dataset_sha256"] != dataset_sha256
                or matches[0]["opportunity_sha256"] != opportunity_sha256):
            raise BacktestRequestError("holdout reservation does not match this period")

    def _assert_holdout_inputs_unused(self, dataset_sha256, opportunity_sha256):
        """Fail closed when either artifact already entered recorded research."""
        self._assert_research_inputs_not_reserved(dataset_sha256, opportunity_sha256)
        for campaign in self.list_campaigns():
            validation = campaign.get("generation_config", {}).get(
                "dataset_validation", {}
            )
            if (validation.get("dataset_sha256") == dataset_sha256
                    or validation.get("opportunity_sha256") == opportunity_sha256):
                raise BacktestRequestError(
                    "holdout artifacts were already used by a research campaign"
                )
        for job in self.recent():
            if (job.get("dataset_sha256") == dataset_sha256
                    or job.get("opportunity_sha256") == opportunity_sha256):
                raise BacktestRequestError(
                    "holdout artifacts were already used by a research job"
                )

        root = self._research_reports_root
        if not root.exists():
            return
        if not self._safe_directory(root):
            raise BacktestRequestError(
                "research report archive cannot verify holdout artifact history"
            )
        for path in root.glob("*.json"):
            try:
                report = self.read_research_report(path.stem)
            except BacktestRequestError as exc:
                raise BacktestRequestError(
                    "research report archive cannot verify holdout artifact history"
                ) from exc
            used_datasets = {report.get("dataset_sha256"),
                             report.get("holdout_dataset_sha256")}
            used_journals = {report.get("opportunity_sha256"),
                             report.get("holdout_opportunity_sha256")}
            for period in report.get("periods", []):
                if isinstance(period, dict):
                    used_datasets.add(period.get("holdout_dataset_sha256"))
                    used_journals.add(period.get("holdout_opportunity_sha256"))
            if dataset_sha256 in used_datasets or opportunity_sha256 in used_journals:
                raise BacktestRequestError(
                    "holdout artifacts were already used in a saved research report"
                )

    def campaign_evidence_report(self, campaign_id):
        """Persist a deterministic, evidence-linked summary of campaign jobs.

        This report deliberately does not score or select a winner. Every
        variation remains visible, and incomplete or unverified evidence is
        stated alongside its source job and immutable result digest.
        """
        campaigns = self.list_campaigns()
        campaign = next((item for item in campaigns
                         if item.get("campaign_id") == campaign_id), None)
        if campaign is None:
            raise BacktestRequestError("research campaign is unavailable")
        jobs = [item for item in self._all_job_history(search=campaign_id)
                if item.get("campaign_id") == campaign_id]
        jobs.sort(key=lambda item: (str(item.get("variation_id", "")),
                                    str(item.get("created_at", "")),
                                    str(item.get("job_id", ""))))
        expected = len(campaign.get("variations", []))
        entries = []
        gaps = []
        for job in jobs:
            entry = {
                "job_id": job.get("job_id"),
                "variation_id": job.get("variation_id"),
                "variation_fingerprint": job.get("variation_fingerprint"),
                "status": job.get("status"),
                "failure_code": job.get("failure_code"),
                "result_sha256": job.get("result_sha256"),
                "configuration": job.get("experiment_configuration", {}),
                "metrics": job.get("metrics"),
                "experiment_id": None,
                "outcome_categories": {},
                "outcome_diagnostics": {},
            }
            if job.get("status") == "COMPLETED" and job.get("detail_available"):
                try:
                    result = self.get_results(job["job_id"])
                except (OSError, ValueError, BacktestRequestError):
                    result = None
                if isinstance(result, dict):
                    entry["experiment_id"] = result.get("experiment_id")
                    categories, results, exits, warnings = {}, {}, {}, {}
                    losing_ids = []
                    outcomes = result.get("outcomes", [])
                    if not isinstance(outcomes, list):
                        outcomes = []
                    for outcome in outcomes:
                        if not isinstance(outcome, dict):
                            continue
                        category = str(outcome.get("category") or "UNKNOWN")
                        categories[category] = categories.get(category, 0) + 1
                        result_name = str(outcome.get("result") or "UNSETTLED")
                        results[result_name] = results.get(result_name, 0) + 1
                        exit_reason = str(outcome.get("exit_reason") or "NONE")
                        exits[exit_reason] = exits.get(exit_reason, 0) + 1
                        if result_name == "LOSS" and outcome.get("canonical_id"):
                            losing_ids.append(str(outcome["canonical_id"]))
                        for warning in outcome.get("warnings", []):
                            warning_text = str(warning)
                            warnings[warning_text] = warnings.get(warning_text, 0) + 1
                    entry["outcome_categories"] = dict(sorted(categories.items()))
                    entry["outcome_diagnostics"] = {
                        "outcome_count": len(outcomes),
                        "result_counts": dict(sorted(results.items())),
                        "exit_reason_counts": dict(sorted(exits.items())),
                        "warning_counts": dict(sorted(warnings.items())),
                        "losing_opportunity_count": len(losing_ids),
                        "losing_opportunity_ids_sample": sorted(losing_ids)[:100],
                    }
                else:
                    gaps.append("Result artifact unavailable for job "
                                + str(job.get("job_id")))
            elif job.get("status") != "COMPLETED":
                gaps.append("Variation " + str(job.get("variation_id"))
                            + " has status " + str(job.get("status")))
            entries.append(entry)
        completed = sum(item.get("status") == "COMPLETED" for item in jobs)
        if len(jobs) != expected:
            gaps.append("Expected " + str(expected) + " variation jobs; found "
                        + str(len(jobs)))
        parameter_groups = {}
        for job in jobs:
            configuration = job.get("experiment_configuration")
            metrics = job.get("metrics")
            if not isinstance(configuration, dict) or not isinstance(metrics, dict):
                continue
            expectancy = metrics.get("expectancy")
            if (isinstance(expectancy, bool) or not isinstance(expectancy, (int, float))
                    or not math.isfinite(float(expectancy))):
                continue
            for axis, value in sorted(configuration.items()):
                key = (axis, json.dumps(value, sort_keys=True, separators=(",", ":")))
                parameter_groups.setdefault(key, []).append({
                    "job_id": job.get("job_id"),
                    "variation_id": job.get("variation_id"),
                    "expectancy": expectancy,
                    "settled": metrics.get("settled"),
                })
        axes = {}
        for (axis, value), observations in sorted(parameter_groups.items()):
            axes.setdefault(axis, []).append({"value": json.loads(value),
                                              "observations": observations})
        stability = []
        for axis, value_rows in sorted(axes.items()):
            if len(value_rows) < 2:
                continue
            returns = [item["expectancy"] for row in value_rows
                       for item in row["observations"]]
            signs = {"POSITIVE" if value > 0 else "NEGATIVE"
                     for value in returns if value != 0}
            if len(returns) < 2:
                state = "INSUFFICIENT_VARIATION_EVIDENCE"
            elif len(signs) > 1:
                state = "OBSERVED_EXPECTANCY_SIGN_CHANGE"
            else:
                state = "NO_EXPECTANCY_SIGN_CHANGE_OBSERVED"
            stability.append({"parameter": axis, "state": state,
                              "tested_values": value_rows,
                              "interpretation": "DESCRIPTIVE_ONLY_NOT_PARAMETER_STABILITY_VALIDATION"})
        if not stability:
            gaps.append("No completed finite expectancy observations were available for parameter comparison.")
        cost_axes = ("commission_bps_per_side", "slippage_bps_per_side",
                     "spread_bps_full")
        cost_scenarios = []
        for job in jobs:
            configuration = job.get("experiment_configuration", {})
            assumptions = {key: configuration.get(key, 0.0) for key in cost_axes}
            if any(isinstance(value, (int, float)) and not isinstance(value, bool)
                   and value > 0 for value in assumptions.values()):
                cost_scenarios.append({"job_id": job.get("job_id"),
                                       "assumptions_bps": assumptions,
                                       "venue_verified": False})
        gaps.extend([
            "Imported opportunity provenance is not authenticated.",
            "Opportunity records are not linked to provider-authenticated candle events.",
            ("Cost scenarios are user assumptions, not venue-verified; funding, taxes, fee tiers, and liquidity impact remain unmodeled."
             if cost_scenarios else "Counterfactual campaign execution costs are not modeled."),
            "This report does not establish independent out-of-sample performance.",
        ])
        validation = campaign.get("generation_config", {}).get("dataset_validation", {})
        timeframe_sources = validation.get("timeframe_sources", {})
        opportunity_sources = {}
        if isinstance(timeframe_sources, dict):
            for timeframe, pair in sorted(timeframe_sources.items()):
                if not isinstance(pair, dict):
                    continue
                try:
                    archive = self._opportunity_store.read(pair.get("opportunity_sha256"))
                except (TypeError, ValueError):
                    opportunity_sources[timeframe] = {"status": "UNAVAILABLE"}
                    continue
                opportunity_sources[timeframe] = {
                    "sha256": archive["sha256"],
                    "record_count": len(archive["records"]),
                    "declared_provenance": dict(sorted({
                        str(record.provenance): sum(
                            str(item.provenance) == str(record.provenance)
                            for item in archive["records"]
                        ) for record in archive["records"]
                    }.items())),
                    "declared_derivation": archive["payload"].get("derived_from"),
                    "verification_state": "UNVERIFIED_IMPORTED_JOURNAL",
                }
                derivation = archive["payload"].get("derived_from")
                if (isinstance(derivation, dict) and derivation.get("schema")
                        == "quantengine.backtest-derived-opportunities.v1"):
                    gaps.append(
                        "Timeframe " + str(timeframe)
                        + " uses a source-strategy-selected completed-trade population; "
                        "entry-population and whole-strategy performance claims are invalid."
                    )
        report = {
            "schema": "quantengine-campaign-evidence-report-v1",
            "classification": "DETERMINISTIC_RESEARCH_EVIDENCE_SUMMARY",
            "campaign_id": campaign_id,
            "hypothesis_id": campaign.get("hypothesis_id"),
            "expected_variations": expected,
            "job_count": len(jobs),
            "completed_jobs": completed,
            "state": "COMPLETE_DIAGNOSTIC_SET" if expected and completed == expected
                     and len(jobs) == expected else "INCOMPLETE",
            "dataset_sha256": campaign.get("generation_config", {}).get(
                "dataset_validation", {}).get("dataset_sha256"),
            "opportunity_sha256": campaign.get("generation_config", {}).get(
                "dataset_validation", {}).get("opportunity_sha256"),
            "timeframe_sources": timeframe_sources,
            "opportunity_sources": opportunity_sources,
            "variations": entries,
            "cost_scenarios": cost_scenarios,
            "cost_scenario_status": (
                "USER_ASSUMED_NOT_VENUE_VERIFIED" if cost_scenarios
                else "GROSS_ONLY_NO_COST_ASSUMPTION"
            ),
            "parameter_comparison": stability,
            "parameter_comparison_limits": [
                "This compares observed campaign values only; it is not a robustness or stability gate.",
                "The imported 9A opportunity population and its source times are not independently authenticated.",
                "No multiple-testing correction or unseen-data confirmation is applied here.",
            ],
            "evidence_gaps": gaps,
            "interpretation": (
                "All variation results are retained for inspection. No candidate "
                "is selected or promoted by this report; use predeclared, "
                "independent validation before making comparative claims."
            ),
        }
        canonical = json.dumps(report, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        report["report_sha256"] = digest
        return self._persist_research_report(report)

    def campaign_advisory_report(self, campaign_id, *, provider_name="null"):
        """Run bounded 9H research; optionally request cited external advice.

        The default is the offline NullProvider path. External interpretation
        sends only a compact evidence summary when the API caller has explicitly
        confirmed transfer; both paths stay advisory and cannot mutate strategy,
        PAPER, or risk state.
        """
        campaign = next((item for item in self.list_campaigns()
                         if item.get("campaign_id") == campaign_id), None)
        if campaign is None:
            raise BacktestRequestError("research campaign is unavailable")
        validation = campaign.get("generation_config", {}).get("dataset_validation", {})
        dataset_sha = validation.get("dataset_sha256")
        opportunity_sha = validation.get("opportunity_sha256")
        if not isinstance(dataset_sha, str) or not isinstance(opportunity_sha, str):
            raise BacktestRequestError("campaign source fingerprints are unavailable")
        source_pairs = validation.get("timeframe_sources")
        if not isinstance(source_pairs, dict) or not source_pairs:
            root_dataset = self._read_dataset(dataset_sha)
            source_pairs = {root_dataset["timeframe"]: {
                "dataset_sha256": dataset_sha,
                "opportunity_sha256": opportunity_sha,
            }}
        from data.candle_builder import CandleBuilder
        from core.research.counterfactual import CounterfactualConfig
        from core.research.researcher.researcher import AutonomousResearcher
        from core.research.researcher.memory import ResearchMemory
        from core.research.researcher.providers import NullProvider
        base_parameters = campaign.get("generation_config", {}).get(
            "base_configuration", {}).get("strategy_parameters", {})
        if not isinstance(base_parameters, dict):
            raise BacktestRequestError("campaign captured base strategy configuration is unavailable")
        scoped_sources = {}
        scoped_datasets = []
        reports_by_timeframe = {}
        for timeframe, pair in sorted(source_pairs.items()):
            if (not isinstance(pair, dict)
                    or set(pair) != {"dataset_sha256", "opportunity_sha256"}):
                raise BacktestRequestError("campaign advisory timeframe source binding is invalid")
            self._assert_research_inputs_not_reserved(
                pair["dataset_sha256"], pair["opportunity_sha256"],
            )
            dataset = self._read_dataset(pair["dataset_sha256"])
            self._require_runtime_dataset_admission(dataset)
            scoped_datasets.append(dataset)
            archive = self._opportunity_store.read(pair["opportunity_sha256"])
            if dataset["timeframe"] != timeframe:
                raise BacktestRequestError("advisory candle timeframe changed from its campaign binding")
            records = [record for record in archive["records"]
                       if record.instrument_id.strip().upper() == dataset["symbol"].upper()
                       and record.timeframe.strip() == timeframe]
            raw = dataset.get("payload", {}).get("raw", [])
            if (not records or len(records) > MAX_ADVISORY_RECORDS
                    or len(raw) > MAX_ADVISORY_CANDLES):
                raise BacktestRequestError(
                    "9H advisory source population exceeds its bounded record or candle limit"
                )
            builder = CandleBuilder(max_history=max(len(raw) + 1, 5000),
                                    timeframe=timeframe)
            builder.load_history(raw)
            candles = list(builder.history)
            if len(candles) != len(dataset.get("timestamps", [])):
                raise BacktestRequestError(
                    "advisory candle construction changed the selected population"
                )
            parameters = dict(base_parameters)
            parameters["timeframe"] = timeframe
            try:
                base_config = CounterfactualConfig(
                    params=parameters,
                    baseline_id=campaign.get("hypothesis_id", "campaign-baseline"),
                )
            except (TypeError, ValueError) as error:
                raise BacktestRequestError(
                    "captured campaign configuration cannot seed a bounded 9H advisory"
                ) from error
            researcher = AutonomousResearcher(
                provider=NullProvider(),
                memory=ResearchMemory(
                    path=str(self.state_root / "research-memory.json")),
                base_config=base_config, candles=candles,
                baseline_id=campaign.get("hypothesis_id", "campaign-baseline"),
            )
            reports_by_timeframe[timeframe] = researcher.investigate(
                records, candles=candles, base_config=base_config,
                symbol=dataset["symbol"],
            ).to_dict()
            scoped_sources[timeframe] = {
                "dataset_sha256": dataset["sha256"],
                "opportunity_sha256": archive["sha256"],
                "symbol": dataset["symbol"],
                "timeframe": timeframe,
            }
        if not scoped_sources:
            raise BacktestRequestError("campaign has no timeframe source pairs for 9H advisory")
        primary_timeframe = self._read_dataset(dataset_sha)["timeframe"]
        primary_report = reports_by_timeframe.get(primary_timeframe)
        if primary_report is None:
            primary_report = reports_by_timeframe[sorted(reports_by_timeframe)[0]]
        report = dict(primary_report)
        report["timeframe_reports"] = reports_by_timeframe
        report["timeframe_scope"] = sorted(reports_by_timeframe)
        linked_jobs = [job for job in self._all_job_history(search=campaign_id)
                       if job.get("campaign_id") == campaign_id]
        linked_jobs.sort(key=lambda job: (str(job.get("variation_id", "")),
                                          str(job.get("created_at", ""))))
        evidence_report = self.campaign_evidence_report(campaign_id)
        from core.research.researcher.agent_roles import build_agent_role_views
        agent_role_views = []
        for timeframe, source in sorted(scoped_sources.items()):
            dataset = self._read_dataset(source["dataset_sha256"])
            timeframe_jobs = [job for job in linked_jobs
                              if job.get("timeframe") == timeframe]
            views = build_agent_role_views(
                campaign={
                    **campaign,
                    "variations": [
                        variation for variation in campaign.get("variations", [])
                        if (variation.get("configuration", {}).get("overrides", {}).get(
                            "timeframe", validation.get("timeframe")) == timeframe)
                    ],
                },
                dataset=dataset,
                jobs=timeframe_jobs,
                evidence_report=evidence_report,
                researcher_report=reports_by_timeframe[timeframe],
                source_pair={
                    "dataset_sha256": source["dataset_sha256"],
                    "opportunity_sha256": source["opportunity_sha256"],
                },
            )
            for view in views:
                view["timeframe_scope"] = timeframe
            agent_role_views.extend(views)
        advisory = {
            "schema": "quantengine-campaign-advisory-v1",
            "classification": "DETERMINISTIC_9H_ADVISORY_NOT_EXTERNAL_AI",
            "campaign_id": campaign_id,
            "hypothesis_id": campaign.get("hypothesis_id"),
            "dataset_sha256": dataset_sha,
            "opportunity_sha256": opportunity_sha,
            "timeframe_sources": scoped_sources,
            "timeframe_scope": sorted(scoped_sources),
            "linked_variation_jobs": [{
                "job_id": job.get("job_id"),
                "variation_id": job.get("variation_id"),
                "result_sha256": job.get("result_sha256"),
                "experiment_id": job.get("experiment_id"),
            } for job in linked_jobs],
            "researcher_report": report,
            "agent_role_views": agent_role_views,
            "limitations": [
                "The 9H run used the offline deterministic NullProvider, not an external language model.",
                "The selected source artifacts are locally hashed but their provider provenance is not authenticated.",
                "The 9H counterfactual evidence does not establish independent or confirmatory out-of-sample performance.",
                "No strategy, risk setting, PAPER account, or exchange execution state was modified.",
            ],
        }
        if provider_name != "null":
            from core.research.researcher.providers import (
                registered_providers, ProviderUnavailable,
            )
            provider = next((item for item in registered_providers()
                             if item.name == provider_name), None)
            if provider is None or provider.name == "null":
                raise BacktestRequestError("requested advisory provider is unsupported")
            if not provider.available():
                raise BacktestRequestError(provider.unavailable_note())
            evidence_refs = ["campaign:" + campaign_id,
                             "dataset:" + dataset_sha,
                             "opportunity_archive:" + opportunity_sha]
            for source in scoped_sources.values():
                evidence_refs.append("dataset:" + source["dataset_sha256"])
                evidence_refs.append("opportunity_archive:" + source["opportunity_sha256"])
            for job in linked_jobs:
                if job.get("job_id"):
                    evidence_refs.append("job:" + str(job["job_id"]))
                if job.get("result_sha256"):
                    evidence_refs.append("result:" + str(job["result_sha256"]))
                if job.get("experiment_id"):
                    evidence_refs.append("experiment:" + str(job["experiment_id"]))
            # The compatibility report at the top level represents only the
            # primary timeframe. Include citations from every scoped report so
            # provider output can cite any recommendation it receives below.
            for scoped_report in reports_by_timeframe.values():
                if not isinstance(scoped_report, dict):
                    continue
                for recommendation in scoped_report.get("recommendations", []):
                    if not isinstance(recommendation, dict):
                        continue
                    for item in recommendation.get("evidence", []):
                        if (isinstance(item, dict)
                                and isinstance(item.get("experiment_id"), str)):
                            evidence_refs.append("experiment:" + item["experiment_id"])
            evidence_refs = sorted(set(evidence_refs))
            evidence = {
                "allowed_evidence_refs": evidence_refs,
                "campaign_id": campaign_id,
                "source_dataset_sha256": dataset_sha,
                "source_opportunity_sha256": opportunity_sha,
                "timeframe_sources": scoped_sources,
                "timeframe_researcher_reports": reports_by_timeframe,
                "campaign_parameter_comparison": evidence_report.get(
                    "parameter_comparison", []),
                "agent_role_views": agent_role_views,
                "variation_jobs": [{
                    "job_id": job.get("job_id"),
                    "experiment_id": job.get("experiment_id"),
                    "result_sha256": job.get("result_sha256"),
                    "status": job.get("status"),
                    "metrics": job.get("metrics"),
                } for job in linked_jobs],
                "researcher_context": report.get("context"),
                "deterministic_recommendations": report.get("recommendations"),
            }
            for dataset in scoped_datasets:
                self._require_runtime_dataset_admission(dataset)
            try:
                interpretation = provider.interpret_evidence(evidence)
            except (ProviderUnavailable, ValueError, TypeError) as exc:
                raise BacktestRequestError(str(exc)[:180]) from None
            advisory["classification"] = "EXTERNAL_AI_ADVISORY_RESEARCH_ONLY"
            advisory["external_interpretation"] = {
                "provider": provider.name,
                "model": __import__("os").environ.get(provider.model_key, "")
                if getattr(provider, "model_key", "") else "",
                "interpretation": interpretation,
                "evidence_refs_allowed": evidence_refs,
                "explicit_external_transfer_confirmation": True,
            }
        canonical = json.dumps(advisory, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode("utf-8")
        advisory["report_sha256"] = hashlib.sha256(canonical).hexdigest()
        for dataset in scoped_datasets:
            self._require_runtime_dataset_admission(dataset)
        return self._persist_research_report(advisory)

    def _persist_research_report(self, report):
        self._research_reports_root.mkdir(parents=True, exist_ok=True)
        if not self._safe_directory(self._research_reports_root):
            raise BacktestRequestError("research report storage is unavailable")
        digest = report.get("report_sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise BacktestRequestError("research report fingerprint is invalid")
        target = self._research_reports_root / (digest + ".json")
        stored = json.dumps(report, sort_keys=True, separators=(",", ":"),
                            allow_nan=False).encode("utf-8")
        if target.exists():
            if not self._safe_file(target) or target.read_bytes() != stored:
                raise BacktestRequestError("content-addressed research report changed")
        else:
            fd, temporary = tempfile.mkstemp(prefix="research-report-", suffix=".tmp",
                                             dir=str(self._research_reports_root))
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(stored)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, target)
                except FileExistsError:
                    if not self._safe_file(target) or target.read_bytes() != stored:
                        raise BacktestRequestError("content-addressed research report changed")
            finally:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
        return report

    def research_reports(self):
        """Return metadata for integrity-checked persisted research reports."""
        root = self._research_reports_root
        if not self._safe_directory(root):
            return []
        items = []
        for path in sorted(root.glob("*.json"), key=lambda item: item.name,
                           reverse=True):
            digest = path.stem
            try:
                report = self.read_research_report(digest)
            except BacktestRequestError:
                continue
            external = report.get("external_interpretation")
            researcher = report.get("researcher_report")
            neighbourhood = report.get("parameter_neighbourhood")
            regime_summary = report.get("descriptive_regime_summary")
            cost_sensitivity = report.get("hypothetical_cost_sensitivity")
            recommendations = (researcher.get("recommendations", [])
                               if isinstance(researcher, dict) else [])
            items.append({
                "report_sha256": digest,
                "schema": report.get("schema"),
                "classification": report.get("classification"),
                "campaign_id": report.get("campaign_id"),
                "candidate_version_id": report.get("candidate_version_id"),
                "outcome_independence": report.get("outcome_independence"),
                "parameter_neighbourhood_classification": (
                    neighbourhood.get("classification")
                    if isinstance(neighbourhood, dict) else None
                ),
                "parameter_neighbourhood_variation_count": (
                    neighbourhood.get("tested_variation_count")
                    if isinstance(neighbourhood, dict) else None
                ),
                "descriptive_regime_classification": (
                    regime_summary.get("classification")
                    if isinstance(regime_summary, dict) else None
                ),
                "descriptive_regime_classified_count": (
                    regime_summary.get("classified_outcome_count")
                    if isinstance(regime_summary, dict) else None
                ),
                "descriptive_regime_unclassified_count": (
                    regime_summary.get("unclassified_outcome_count")
                    if isinstance(regime_summary, dict) else None
                ),
                "hypothetical_cost_scenario_count": (
                    len(cost_sensitivity.get("scenarios", []))
                    if isinstance(cost_sensitivity, dict)
                    and isinstance(cost_sensitivity.get("scenarios"), list) else None
                ),
                "hypothesis_id": report.get("hypothesis_id"),
                "dataset_sha256": report.get("dataset_sha256"),
                "opportunity_sha256": report.get("opportunity_sha256"),
                "provider": external.get("provider") if isinstance(external, dict) else "null",
                "recommendation_count": len(recommendations),
                "external_observation_count": len(
                    external.get("interpretation", {}).get("observations", [])
                    if isinstance(external, dict) else []
                ),
            })
        return items[:500]

    def read_research_report(self, digest):
        """Read a content-addressed report after canonical digest verification."""
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise BacktestRequestError("research report fingerprint is invalid")
        path = self._research_reports_root / (digest + ".json")
        if not self._safe_file(path):
            raise BacktestRequestError("research report is unavailable")
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                raise BacktestRequestError("research report exceeds its read limit")
            raw = path.read_bytes()
            def unique_pairs(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate JSON key")
                    result[key] = value
                return result
            def reject_constant(token):
                raise ValueError("non-finite JSON number")
            report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                                parse_constant=reject_constant)
        except BacktestRequestError:
            raise
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
            raise BacktestRequestError("research report is invalid or unavailable") from None
        schemas = {"quantengine-campaign-evidence-report-v1",
                   "quantengine-campaign-advisory-v1",
                   "quantengine-candidate-holdout-diagnostic-v1",
                   "quantengine-candidate-validation-suite-v1"}
        if (not isinstance(report, dict) or report.get("schema") not in schemas
                or report.get("report_sha256") != digest):
            raise BacktestRequestError("research report identity is invalid")
        identity = dict(report)
        identity.pop("report_sha256", None)
        canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode("utf-8")
        if hashlib.sha256(canonical).hexdigest() != digest:
            raise BacktestRequestError("research report content failed integrity verification")
        return report

    def import_opportunity_archive(self, raw_json):
        """Validate and content-address one imported 9A research journal."""
        try:
            return self._opportunity_store.import_json(raw_json)
        except ValueError as exc:
            raise BacktestRequestError(str(exc)) from exc

    def derive_opportunity_archive_from_backtest(self, job_id):
        """Create a clearly labeled conditional journal from one canonical replay.

        These rows describe trades emitted by a saved local backtest. They are
        BACKTEST provenance, not exchange events, and their population is
        selected by the source strategy's entries.
        """
        from core.research.journal.research_repository import ResearchRepository

        job = self.get(job_id)
        if (not isinstance(job, dict) or job.get("status") != "COMPLETED"
                or job.get("job_kind") == "COUNTERFACTUAL_CAMPAIGN_VARIATION"
                or job.get("analysis_type") != "SINGLE_REPLAY_DIAGNOSTIC"
                or job.get("execution_model") != "CANONICAL_BACKTESTER"):
            raise BacktestRequestError(
                "a completed canonical single-replay backtest is required"
            )
        result = self.get_results(job["job_id"])
        if not isinstance(result, dict):
            raise BacktestRequestError("integrity-checked backtest trade detail is unavailable")
        run = result.get("run_configuration")
        dataset_sha = job.get("dataset_sha256")
        if (not isinstance(run, dict) or run.get("dataset_sha256") != dataset_sha
                or result.get("analysis_type") != "SINGLE_REPLAY_DIAGNOSTIC"):
            raise BacktestRequestError("backtest result is not bound to its captured candle dataset")
        dataset = self._read_dataset(dataset_sha)
        indices = {timestamp: index for index, timestamp in enumerate(dataset["timestamps"])}
        trades = result.get("trades")
        if (not isinstance(trades, list) or not trades
                or len(trades) > MAX_COUNTERFACTUAL_RECORDS_PER_JOB):
            raise BacktestRequestError("backtest has no bounded completed trade population")
        records = []
        seen_trade_ids = set()
        for trade in trades:
            if not isinstance(trade, dict):
                raise BacktestRequestError("backtest trade detail is malformed")
            trade_id = trade.get("trade_id")
            timestamp = trade.get("entry_time")
            direction = str(trade.get("direction", "")).upper()
            symbol = str(trade.get("symbol", "")).strip().upper()
            values = (trade.get("entry"), trade.get("initial_stop_loss"),
                      trade.get("take_profit"))
            if (not isinstance(trade_id, str) or not trade_id or trade_id in seen_trade_ids
                    or isinstance(timestamp, bool) or not isinstance(timestamp, int)
                    or timestamp not in indices
                    or direction not in {"BULLISH", "BEARISH"}
                    or symbol != dataset["symbol"].upper()
                    or any(isinstance(value, bool) or not isinstance(value, (int, float))
                           or not math.isfinite(float(value)) for value in values)):
                raise BacktestRequestError("backtest trade identity or candle binding is invalid")
            entry, stop, target = (float(value) for value in values)
            risk = abs(entry - stop)
            geometry_ok = (risk > 0 and
                           (stop < entry < target if direction == "BULLISH" else
                            target < entry < stop))
            if not geometry_ok:
                raise BacktestRequestError("backtest trade geometry cannot form a research opportunity")
            seen_trade_ids.add(trade_id)
            stable_id = hashlib.sha256(
                (job["job_id"] + "\0" + trade_id).encode("utf-8")
            ).hexdigest()[:32]
            records.append({
                "canonical_id": "BACKTEST-" + stable_id,
                "provenance": "BACKTEST",
                "exchange": "",
                "instrument_id": dataset["symbol"],
                "timeframe": dataset["timeframe"],
                "direction": direction,
                "strategy": job.get("strategy_id", ""),
                "setup_id": "BACKTEST-" + stable_id,
                "setup": {
                    "bar": indices[timestamp], "entry": entry,
                    "stop_loss": stop, "take_profit": target,
                    "risk_reward": abs(target - entry) / risk,
                    "source_trade_id": trade_id,
                },
                "order": {},
                "trade": {**trade, "derived_from_backtest": True},
                "terminal_outcome": "FILLED_CLOSED",
                "hub_timestamp": timestamp,
            })
        repository = ResearchRepository.from_dict({
            "schema": ResearchRepository.SCHEMA, "records": records, "events": [],
        })
        derived_from = {
            "schema": "quantengine.backtest-derived-opportunities.v1",
            "classification": "BACKTEST_DERIVED_CONDITIONAL_POPULATION_NOT_MARKET_EVENTS",
            "source_job_id": job["job_id"],
            "source_result_sha256": job["result_sha256"],
            "source_dataset_sha256": dataset_sha,
            "source_dataset_provenance": job.get("dataset_status", "UNVERIFIED_LOCAL_CACHE"),
            "source_execution_model": job["execution_model"],
            "selection_scope": "SOURCE_STRATEGY_COMPLETED_TRADES_ONLY",
            "entry_population_complete": False,
            "independent_oos_evidence": False,
        }
        payload = {**repository.to_dict(),
                   "content_identity": repository.content_identity(),
                   "derived_from": derived_from}
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                         allow_nan=False)
        try:
            archived = self._opportunity_store.import_json(raw)
        except ValueError as exc:
            raise BacktestRequestError(str(exc)) from exc
        return {**archived, "derived_from": derived_from}

    def opportunity_archives(self):
        return self._opportunity_store.catalog()

    def import_expiry_squeeze_journal(self, raw_jsonl, session_id):
        """Verify and persist a bounded SENSEX journal by exact byte digest."""
        from core.research.expiry_squeeze import JournalReplaySource, RecorderError

        if not isinstance(raw_jsonl, str) or not isinstance(session_id, str):
            raise BacktestRequestError("journal text and session identity are required")
        raw = raw_jsonl.encode("utf-8")
        if not raw or len(raw) > MAX_EXPIRY_SQUEEZE_JOURNAL_BYTES:
            raise BacktestRequestError("SENSEX journal byte count is outside the import limit")
        root = self._expiry_squeeze_journals_root
        root.mkdir(parents=True, exist_ok=True)
        if not self._safe_directory(root):
            raise BacktestRequestError("SENSEX journal archive is unavailable")
        digest = hashlib.sha256(raw).hexdigest()
        fd, temporary = tempfile.mkstemp(prefix="sensex-import-", suffix=".tmp", dir=str(root))
        temp_path = Path(temporary)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                event_count = sum(1 for _ in JournalReplaySource(temp_path, session_id).iter_events())
                if event_count < 1:
                    raise BacktestRequestError("SENSEX journal must contain at least one event")
            except (RecorderError, OSError) as exc:
                raise BacktestRequestError("SENSEX journal integrity verification failed: "
                                           + type(exc).__name__) from None
            target = root / (digest + ".jsonl")
            if target.exists():
                if not self._safe_file(target) or target.stat().st_size != len(raw):
                    raise BacktestRequestError("SENSEX journal content-address conflict")
                existing_hash = hashlib.sha256(target.read_bytes()).hexdigest()
                if existing_hash != digest:
                    raise BacktestRequestError("SENSEX journal archive failed digest verification")
            else:
                os.replace(temp_path, target)
                if not self._safe_file(target) or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    raise BacktestRequestError("SENSEX journal failed post-write verification")
            return {"journal_sha256": digest, "session_id": session_id,
                    "event_count": event_count,
                    "bytes": len(raw), "journal_integrity": "VERIFIED_HASH_CHAIN",
                    "market_data_provenance": "UNVERIFIED_IMPORTED_SOURCE",
                    "classification": "RESEARCH_ONLY_NO_PROVIDER_AUTHENTICATION"}
        finally:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass

    def expiry_squeeze_journals(self):
        """List verified journals and report every visible invalid archive file."""
        from core.research.expiry_squeeze import JournalReplaySource

        root = self._expiry_squeeze_journals_root
        if not root.exists():
            return {"journals": [], "unavailable": []}
        if not self._safe_directory(root):
            return {"journals": [], "unavailable": [{
                "file_name": root.name, "reason": "ARCHIVE_ROOT_UNAVAILABLE",
            }]}
        rows = []
        unavailable = []
        for path in sorted(root.glob("*.jsonl"), key=lambda item: item.name):
            digest = path.stem
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                unavailable.append({"file_name": path.name, "reason": "INVALID_CONTENT_ADDRESS_NAME"})
                continue
            if not self._safe_file(path):
                unavailable.append({"file_name": path.name, "reason": "NOT_A_SAFE_REGULAR_FILE"})
                continue
            try:
                if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                    unavailable.append({"file_name": path.name, "reason": "CONTENT_DIGEST_MISMATCH"})
                    continue
                session_id = self._journal_session_from_path(path)
                if not session_id:
                    unavailable.append({"file_name": path.name, "reason": "SESSION_ID_UNAVAILABLE"})
                    continue
                event_count = 0
                for event in JournalReplaySource(path, session_id).iter_events():
                    event_count = event.get("sequence")
                rows.append({"journal_sha256": digest,
                             "session_id": session_id,
                             "event_count": event_count if path.stat().st_size else 0,
                             "bytes": path.stat().st_size,
                             "journal_integrity": "VERIFIED_HASH_CHAIN",
                             "market_data_provenance": "UNVERIFIED_IMPORTED_SOURCE"})
            except (BacktestRequestError, OSError, ValueError) as exc:
                unavailable.append({"file_name": path.name,
                                    "reason": "INTEGRITY_VERIFICATION_FAILED",
                                    "error_type": type(exc).__name__})
                continue
        return {"journals": rows, "unavailable": unavailable}

    @staticmethod
    def _journal_session_from_path(path):
        # Journal bytes are content-addressed and already hash checked before
        # this reads the first event to discover the chain's expected session.
        try:
            with path.open("rb") as stream:
                first = json.loads(stream.readline().decode("utf-8"))
            session_id = first.get("session_id") if isinstance(first, dict) else None
            if isinstance(session_id, str) and session_id:
                return session_id
        except (OSError, ValueError, UnicodeError):
            pass
        return ""

    # -- SENSEX expiry recorder sessions (research-only, no provider) --

    def start_expiry_recorder_session(self, session_id, expiry, timestamp):
        from core.research.expiry_squeeze import ExpirySessionManager, RecorderError

        with self._expiry_squeeze_lock:
            existing = self._expiry_recorder_sessions.get(session_id)
            if existing is not None and existing.state not in (
                    "COMPLETED", "FAILED", "CANCELLED"):
                raise BacktestRequestError("expiry recorder session already active")
            root = self._expiry_recorder_root
            root.mkdir(parents=True, exist_ok=True)
            if not self._safe_directory(root):
                raise BacktestRequestError("expiry recorder archive is unavailable")
            try:
                manager = ExpirySessionManager(
                    root / f"{session_id}.jsonl", session_id, expiry)
                manager.start(timestamp)
            except RecorderError as exc:
                raise BacktestRequestError(str(exc)) from None
            self._expiry_recorder_sessions[session_id] = manager
            return manager.status()

    def stop_expiry_recorder_session(self, session_id, timestamp, reason="operator_stop"):
        from core.research.expiry_squeeze import RecorderError

        with self._expiry_squeeze_lock:
            manager = self._expiry_recorder_sessions.get(session_id)
            if manager is None:
                raise BacktestRequestError("expiry recorder session is not active in this process")
            try:
                manager.finalize(timestamp, reason=str(reason))
            except RecorderError as exc:
                raise BacktestRequestError(str(exc)) from None
            return manager.status()

    def _repair_accumulation_index(self):
        """Repair only journal rows that carry an unambiguous session identity."""
        from core.research.accumulation import AccumulationIndex, SessionStore
        from data.delta.closed_candle_delivery_journal import (
            ClosedCandleDeliveryJournal,
        )

        started_at = _utc_now()
        journal_path = self._accumulation_journal_path()
        index = AccumulationIndex(
            self.state_root / "accumulation-index.sqlite3")
        sessions = SessionStore(
            self.state_root / "accumulation-sessions.json").list_sessions()
        counters = {
            "records_seen": 0, "records_repaired": 0,
            "records_already_indexed": 0,
            "records_without_session_identity": 0,
            "records_with_invalid_session_identity": 0,
            "records_attributed_by_window": 0,
        }
        # Historical delivery rows predate session stamping
        # (session_id=None). Attribute them only when exactly one
        # session window contains the observation; rows predating every
        # session go to an explicit pre-session bucket so aggregate
        # health matches the journal instead of silently undercounting.
        # Ambiguous overlaps stay skipped and counted.
        session_windows = []
        for sid, sess in sessions.items():
            if not isinstance(sess, dict):
                continue
            try:
                st = datetime.fromisoformat(
                    str(sess.get("start_timestamp")).replace("Z", "+00:00"))
                if st.tzinfo is None:
                    continue
                en_raw = sess.get("end_timestamp")
                en = (datetime.fromisoformat(str(en_raw).replace("Z", "+00:00"))
                      if en_raw else None)
                if en is not None and en.tzinfo is None:
                    continue
                session_windows.append((
                    sid, st.timestamp(),
                    en.timestamp() if en is not None else float("inf"),
                    tuple(sess.get("instruments") or ()),
                    sess.get("timeframe"),
                ))
            except (TypeError, ValueError, OverflowError):
                continue
        earliest_start = min((w[1] for w in session_windows), default=None)
        journal = ClosedCandleDeliveryJournal(
            journal_path, initialize_next_ordinal=False)
        for record in journal.records():
            counters["records_seen"] += 1
            session_id = record.session_id
            if not session_id:
                matches = [sid for (sid, st, en, inst, tf) in session_windows
                           if record.symbol in inst
                           and record.resolution == tf
                           and st <= record.observed_at <= en]
                if len(matches) == 1:
                    session_id = matches[0]
                elif (not matches and earliest_start is not None
                        and record.observed_at < earliest_start):
                    session_id = "UNATTRIBUTED_PRE_SESSION"
                else:
                    counters["records_without_session_identity"] += 1
                    continue
                counters["records_attributed_by_window"] += 1
                if index.record(session_id, record):
                    counters["records_repaired"] += 1
                else:
                    counters["records_already_indexed"] += 1
                continue
            session = sessions.get(session_id)
            try:
                start_time = datetime.fromisoformat(
                    str(session.get("start_timestamp")).replace("Z", "+00:00")
                ) if isinstance(session, dict) else None
                end_value = session.get("end_timestamp") if isinstance(session, dict) else None
                end_time = (datetime.fromisoformat(str(end_value).replace("Z", "+00:00"))
                            if end_value else None)
                timezone_valid = (
                    start_time is not None and start_time.tzinfo is not None
                    and (end_time is None or end_time.tzinfo is not None)
                )
                start = start_time.timestamp() if timezone_valid else None
                end = end_time.timestamp() if end_time is not None and timezone_valid else float("inf")
                identity_valid = (
                    isinstance(session, dict)
                    and record.symbol in session.get("instruments", [])
                    and record.resolution == session.get("timeframe")
                    and timezone_valid
                    and start is not None
                    and start <= record.observed_at <= end
                )
            except (TypeError, ValueError, OverflowError):
                identity_valid = False
            if not identity_valid:
                counters["records_with_invalid_session_identity"] += 1
                continue
            if index.record(session_id, record):
                counters["records_repaired"] += 1
            else:
                counters["records_already_indexed"] += 1
        completed_at = _utc_now()
        with self._lock:
            self._accumulation_repair_status = {
                "state": "IDLE", "last_started_at": started_at,
                "last_completed_at": completed_at, **counters, "error": None,
            }
        return {"state": "IDLE", "last_started_at": started_at,
                "last_completed_at": completed_at, **counters}

    def _accumulation_repair_loop(self):
        while not self._accumulation_repair_stop.is_set():
            try:
                self._repair_accumulation_index()
            except Exception as exc:
                with self._lock:
                    self._accumulation_repair_status = {
                        **self._accumulation_repair_status,
                        "state": "ERROR", "last_completed_at": _utc_now(),
                        "error": type(exc).__name__,
                    }
            if self._accumulation_repair_stop.wait(
                    self._accumulation_repair_interval_seconds):
                return

    def _accumulation_journal_path(self):
        # state_root is .../QuantEngine/research/backtests in production;
        # journals live under .../QuantEngine/paper-lifecycle/market-data.
        return (self.state_root.parent.parent / "paper-lifecycle"
                / "market-data" / "closed-candle-deliveries.jsonl")

    def accumulation_status(self):
        """Per-symbol delivery health + persisted accumulation sessions."""
        from datetime import datetime, timezone

        from core.research.accumulation import SessionStore
        from data.candle_builder import TIMEFRAME_SECONDS

        store = SessionStore(self.state_root / "accumulation-sessions.json")
        from core.research.accumulation import AccumulationError, AccumulationIndex
        index_rows = []
        health = {}
        index_error = None
        try:
            index = AccumulationIndex(
                self.state_root / "accumulation-index.sqlite3", create=False,
            )
            index_rows = index.snapshot()
            health = index.symbol_health()
        except (AccumulationError, OSError, ValueError) as exc:
            index_error = type(exc).__name__
        progress_by_session = {}
        for progress in index_rows:
            progress_by_session.setdefault(progress["session_id"], []).append(progress)
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        sessions = []
        for sid, s in sorted(store.list_sessions().items()):
            progress_rows = progress_by_session.get(sid, [])
            step = TIMEFRAME_SECONDS.get(s.get("timeframe"))
            try:
                start_epoch = int(datetime.fromisoformat(
                    str(s.get("start_timestamp")).replace("Z", "+00:00")
                ).timestamp())
            except (TypeError, ValueError, OverflowError):
                start_epoch = None
            try:
                end_epoch = int(datetime.fromisoformat(
                    str(s.get("end_timestamp")).replace("Z", "+00:00")
                ).timestamp()) if s.get("end_timestamp") else now_epoch
            except (TypeError, ValueError, OverflowError):
                end_epoch = now_epoch
            if step is not None and start_epoch is not None:
                first_expected = ((start_epoch + step - 1) // step) * step
                last_expected = (end_epoch // step) * step - step
                expected = (max(0, (last_expected - first_expected) // step + 1)
                            if last_expected >= first_expected else 0)
                for progress in progress_rows:
                    progress["expected_closed_candles"] = expected
                    progress["missing_expected_candles"] = max(
                        0, expected - int(progress.get("unique_successful_candles", 0)))
                    latest = progress.get("latest_completed_candle")
                    progress["latest_candle_age_seconds"] = (
                        max(0, now_epoch - (int(latest) + step))
                        if isinstance(latest, int) and not isinstance(latest, bool)
                        else None
                    )
            sessions.append({
                "session_id": sid, "status": s.get("status"),
                "provider": s.get("provider"),
                "exchange": s.get("exchange"),
                "market_type": s.get("market_type"),
                "collection_method": s.get("collection_method"),
                "instruments": s.get("instruments", []),
                "timeframe": s.get("timeframe"),
                "reconciled": s.get("reconciled") is True,
                "usage_classification": s.get("usage_classification"),
                "start_timestamp": s.get("start_timestamp"),
                "end_timestamp": s.get("end_timestamp"),
                "reconciled_at": s.get("reconciled_at"),
                "final": s.get("final", {}),
                "incremental_progress": progress_rows,
                "transitions": s.get("transitions", []),
            })
        return {"available": bool(health or sessions), "symbols": health,
                "sessions": sessions,
                "index_repair": copy.deepcopy(self._accumulation_repair_status),
                "accumulation_index": {
                    "available": index_error is None,
                    "error": index_error,
                    "sessions": index_rows,
                },
                "runtime_admissions": self._runtime_admission_store.list_decisions(),
                "active_sessions": [s["session_id"] for s in sessions
                                    if s["status"] not in (
                                        "COMPLETED", "COMPLETED_WITH_GAPS",
                                        "FAILED", "CANCELLED")]}

    def reconcile_accumulation_session(self, session_id):
        """Finalize one interrupted collection session from durable delivery evidence."""
        from datetime import datetime, timezone

        from core.research.accumulation import (
            AccumulationIndex, SessionStore, compute_symbol_health,
        )
        from data.candle_builder import TIMEFRAME_SECONDS
        from data.delta.closed_candle_delivery_journal import (
            ClosedCandleDeliveryJournal,
        )

        store = SessionStore(self.state_root / "accumulation-sessions.json")
        session = store.get(session_id)
        if session is None:
            raise BacktestRequestError("accumulation session is unknown")
        if session.get("status") in ("COMPLETED", "COMPLETED_WITH_GAPS") \
                and session.get("reconciled") is True:
            return {
                "session_id": session_id, "status": session["status"],
                "reconciled": True,
                "reconciled_at": session.get("reconciled_at"),
                "final": session.get("final", {}),
                "usage_classification": session.get("usage_classification"),
                "already_reconciled": True,
            }
        if session.get("status") != "INTERRUPTED":
            raise BacktestRequestError("only an interrupted accumulation session can be reconciled")
        timeframe = session.get("timeframe")
        step = TIMEFRAME_SECONDS.get(timeframe)
        symbols = session.get("instruments")
        if (session.get("provider") != "DELTA_PUBLIC_REST"
                or step is None or not isinstance(symbols, list) or not symbols
                or any(not isinstance(symbol, str) or not symbol.strip()
                       for symbol in symbols)
                or len(set(symbols)) != len(symbols)):
            raise BacktestRequestError("accumulation session identity is incomplete")

        def epoch(value):
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except (TypeError, ValueError) as exc:
                raise BacktestRequestError("accumulation session timestamps are invalid") from exc
            if parsed.tzinfo is None:
                raise BacktestRequestError("accumulation session timestamps must include a timezone")
            return int(parsed.timestamp())

        start = epoch(session.get("start_timestamp"))
        end = epoch(session.get("end_timestamp"))
        if end < start:
            raise BacktestRequestError("accumulation session end precedes its start")
        journal = ClosedCandleDeliveryJournal(self._accumulation_journal_path())
        delivery_records = list(journal.records())
        index = AccumulationIndex(
            self.state_root / "accumulation-index.sqlite3")
        for record in delivery_records:
            if (record.symbol in symbols and record.resolution == timeframe
                    and start <= record.observed_at <= end):
                index.record(session_id, record)
        first_expected = ((start + step - 1) // step) * step
        last_expected = (end // step) * step - step
        expected = (max(0, (last_expected - first_expected) // step + 1)
                    if last_expected >= first_expected else 0)
        per_symbol = {}
        has_gaps = False
        for symbol in sorted(set(symbols)):
            attempts = [
                record for record in delivery_records
                if record.symbol == symbol and record.resolution == timeframe
                and start <= record.observed_at <= end
            ]
            in_window = [
                record for record in attempts
                if first_expected <= record.candle_start_timestamp <= last_expected
            ]
            successful = [
                record for record in in_window
                if record.dispatch_allowed is True
                and record.callback_result == "TRUE"
            ]
            rows = [{
                "symbol": record.symbol,
                "candle_start_timestamp": record.candle_start_timestamp,
                "observed_at": record.observed_at,
            } for record in successful]
            health = compute_symbol_health(rows, step_seconds=step).get(symbol, {
                "deliveries": 0, "unique_candles": 0,
                "duplicate_deliveries": 0, "out_of_order_deliveries": 0,
                "misaligned_deliveries": 0, "estimated_missing": 0,
            })
            missing = max(0, expected - health["unique_candles"])
            rejected = len(attempts) - len(successful)
            symbol_gaps = bool(
                missing or rejected or health["duplicate_deliveries"]
                or health["out_of_order_deliveries"]
                or health["misaligned_deliveries"]
                or len(in_window) != len(attempts)
            )
            has_gaps = has_gaps or symbol_gaps
            per_symbol[symbol] = {
                **health,
                "expected_closed_candles": expected,
                "missing_expected_candles": missing,
                "rejected_delivery_records": rejected,
                "out_of_session_candle_records": len(attempts) - len(in_window),
                "gap_detected": symbol_gaps,
            }
        now = datetime.now(timezone.utc).isoformat()
        final = {
            "reconciliation_source": "CLOSED_CANDLE_DELIVERY_JOURNAL",
            "reconciled_at": now,
            "timeframe": timeframe,
            "collection_start_timestamp": start,
            "collection_end_timestamp": end,
            "symbols": per_symbol,
        }
        try:
            completed = store.finalize_reconciliation(
                session_id, final, has_gaps=has_gaps, timestamp=now)
        except Exception as exc:
            raise BacktestRequestError("accumulation session reconciliation could not be persisted") from exc
        return {
            "session_id": session_id,
            "status": completed["status"],
            "reconciled": completed["reconciled"],
            "reconciled_at": completed.get("reconciled_at"),
            "final": completed["final"],
            "usage_classification": completed.get("usage_classification"),
        }

    def assess_runtime_admission(self, session_id, dataset_sha256, *, persist=True):
        """Rebuild and assess a runtime window from canonical persisted evidence.

        ``persist=False`` is used for evidence revalidation; it performs the
        same reconstruction and checks without adding a new decision record.
        """
        from datetime import datetime, timezone

        from core.research.accumulation import (
            SessionStore, USAGE_COLLECTION_VERIFIED, compute_symbol_health,
        )
        from core.research.strategy_lab import classify_timing_class, canonical_sha256
        from core.research.untouched import classify_window, measure_rows
        from data.candle_builder import TIMEFRAME_SECONDS
        from data.market_terminal import dataset_reference

        try:
            dataset = self._read_dataset(dataset_sha256)
        except BacktestRequestError:
            raise
        provenance = dataset.get("timing_provenance") or {}
        if classify_timing_class(provenance) != "CLASS_A_POINT_IN_TIME_VERIFIED":
            raise BacktestRequestError("runtime admission requires a Class A runtime dataset")
        if provenance.get("source") != "LIVE_PROVIDER" or not provenance.get("provider"):
            raise BacktestRequestError("runtime provider provenance is incomplete")
        symbol = dataset["symbol"]
        timeframe = dataset["timeframe"]
        step = TIMEFRAME_SECONDS[timeframe]
        timestamps = dataset["timestamps"]
        if not timestamps:
            raise BacktestRequestError("runtime dataset has no candle timestamps")
        start_timestamp = timestamps[0]
        end_timestamp = timestamps[-1] + step

        session_store = SessionStore(self.state_root / "accumulation-sessions.json")
        session = session_store.get(session_id)
        if session is None:
            raise BacktestRequestError("accumulation session is unknown")
        if session.get("status") not in ("COMPLETED", "COMPLETED_WITH_GAPS") \
                or session.get("reconciled") is not True:
            raise BacktestRequestError("accumulation session must be terminal and reconciled")
        if session.get("timeframe") != timeframe or symbol not in session.get("instruments", []):
            raise BacktestRequestError("dataset identity does not match the accumulation session")

        def epoch(value):
            try:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except (TypeError, ValueError) as exc:
                raise BacktestRequestError("accumulation session timestamps are invalid") from exc
            if parsed.tzinfo is None:
                raise BacktestRequestError("accumulation session timestamps must include a timezone")
            return int(parsed.timestamp())

        session_start = epoch(session.get("start_timestamp"))
        session_end = epoch(session.get("end_timestamp"))
        if start_timestamp < session_start or end_timestamp > session_end:
            raise BacktestRequestError("dataset window falls outside the completed session")

        delivery_path = self._accumulation_journal_path()
        normalized_path = delivery_path.parent / "normalized-events.jsonl"
        if not delivery_path.is_file() or not normalized_path.is_file():
            raise BacktestRequestError("canonical delivery or normalized-event journal is missing")
        try:
            from core.research.strategy_lab import build_class_a_dataset
            rebuilt = build_class_a_dataset(
                delivery_path, normalized_path, symbol=symbol, timeframe=timeframe,
                provider=provenance["provider"],
                venue=str(provenance.get("venue") or "DELTA"),
                max_receipt_delay_seconds=600,
            )
        except (OSError, ValueError) as exc:
            raise BacktestRequestError("canonical runtime journals could not rebuild the dataset") from exc
        rebuilt_rows = [
            {"time": candle.timestamp, "open": candle.open, "high": candle.high,
             "low": candle.low, "close": candle.close, "volume": candle.volume}
            for candle in rebuilt["candles"]
            if start_timestamp <= candle.timestamp < end_timestamp
        ]
        rebuilt_selected = tuple(
            candle for candle in rebuilt["candles"]
            if start_timestamp <= candle.timestamp < end_timestamp
        )
        dataset_rows = [row for row in dataset["payload"]["raw"]
                        if start_timestamp <= int(row["time"]) < end_timestamp]
        if rebuilt_rows != dataset_rows:
            raise BacktestRequestError(
                "runtime dataset does not exactly match current canonical journal evidence")
        if dataset_reference(rebuilt_selected) != provenance.get("archive_reference"):
            raise BacktestRequestError("runtime archive reference does not match rebuilt candles")

        delivery_rows = []
        rejected_delivery_evidence = 0
        evidence_lines = []
        try:
            with delivery_path.open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    if (not isinstance(record, dict)
                            or record.get("symbol") != symbol
                            or record.get("resolution") != timeframe):
                        continue
                    stamp = record.get("candle_start_timestamp")
                    observed = record.get("observed_at")
                    if (isinstance(stamp, bool) or not isinstance(stamp, int)
                            or not start_timestamp <= stamp < end_timestamp):
                        continue
                    if (record.get("dispatch_allowed") is not True
                            or record.get("callback_result") != "TRUE"
                            or isinstance(observed, bool) or not isinstance(observed, int)
                            or not session_start <= observed <= session_end):
                        rejected_delivery_evidence += 1
                        continue
                    delivery_rows.append(record)
                    evidence_lines.append(json.dumps(
                        record, sort_keys=True, separators=(",", ":"),
                        ensure_ascii=False, allow_nan=False))
        except (OSError, UnicodeError, ValueError, TypeError) as exc:
            raise BacktestRequestError("delivery journal is malformed or unreadable") from exc
        health = compute_symbol_health(delivery_rows, step_seconds=step)
        symbol_health = health.get(symbol, {})
        measurements = measure_rows(dataset_rows, step)
        unique = measurements["unique_timestamps"]
        expected_deliveries = len(set(row["time"] for row in dataset_rows))
        provenance_checks = {
            "journal_candles_match_dataset": len(rebuilt_rows) == len(dataset_rows),
            "unique_delivery_count_matches_dataset": (
                symbol_health.get("unique_candles", 0) == expected_deliveries),
            "one_delivery_per_candle": len(delivery_rows) == expected_deliveries,
            "no_rejected_delivery_evidence": rejected_delivery_evidence == 0,
            "session_reconciled": session.get("reconciled") is True,
            "market_type_verified": (
                isinstance(provenance.get("market_type"), str)
                and bool(provenance.get("market_type").strip())
                and provenance.get("market_type_verified") is True),
        }
        journal_reconstruction_complete = all(
            value for key, value in provenance_checks.items()
            if key != "market_type_verified")
        provenance_missing_fields = [
            field for field, passed in (
                ("market_type", provenance_checks["market_type_verified"]),
            ) if not passed
        ]
        measurements.update({
            "window_id": (f"{session_id}:{symbol}:{timeframe}:"
                          f"{start_timestamp}:{end_timestamp}"),
            "expected_bars": max(0, (end_timestamp - start_timestamp) // step),
            "observed_bars": len(dataset_rows),
            "unique_candles": unique,
            "continuity_ratio": (unique / (unique + measurements["estimated_missing"])
                                 if unique + measurements["estimated_missing"] else None),
            "out_of_order_deliveries": symbol_health.get("out_of_order_deliveries", 0),
            "duplicate_deliveries": symbol_health.get("duplicate_deliveries", 0),
            "misaligned_timestamps": sum(1 for stamp in timestamps
                                         if stamp % step),
            "journal_reconstruction_complete": journal_reconstruction_complete,
            "provenance_complete": all(provenance_checks.values()),
            "market_type_verified": provenance_checks["market_type_verified"],
            "provenance_missing_fields": provenance_missing_fields,
            "provenance_checks": provenance_checks,
            "invalid_ohlcv_count": measurements.get("invalid_ohlc", 0),
            "latest_candle_close_timestamp": end_timestamp,
            "ingestion_start_timestamp": session_start,
            "ingestion_end_timestamp": session_end,
        })
        classification = classify_window(
            symbol, timeframe, start_timestamp, end_timestamp,
            bars=unique, dataset_sha256=dataset_sha256)
        measurements["holdout_clear"] = classification["classification"] == "NEW_UNTOUCHED"
        age_seconds = int(datetime.now(timezone.utc).timestamp()) - end_timestamp
        from core.local_market_data_profile import LocalMarketDataProfileStore
        profile_path = (self.state_root.parent.parent / "local-platform"
                        / "market-data-profile.json")
        try:
            market_profile = LocalMarketDataProfileStore(profile_path).load()
        except Exception as exc:
            raise BacktestRequestError("saved market-data freshness profile is unavailable") from exc
        freshness_limit = market_profile.get("max_age_seconds")
        profile_matches = (
            market_profile.get("transport") == "DELTA_PUBLIC_REST"
            and market_profile.get("configured") is True
            and isinstance(freshness_limit, (int, float))
            and not isinstance(freshness_limit, bool)
            and math.isfinite(float(freshness_limit))
            and freshness_limit >= 0
            and (market_profile.get("symbols") is None
                 or symbol in market_profile.get("symbols", []))
        )
        measurements["freshness_ok"] = bool(
            profile_matches and 0 <= age_seconds <= freshness_limit)
        measurements["freshness_limit_seconds"] = freshness_limit
        cost_profile = self.research_execution_assumptions()
        measurements["cost_profile_compatible"] = bool(
            isinstance(cost_profile, dict)
            and all(key in cost_profile for key in (
                "commission_per_trade", "commission_rate", "slippage_bps",
                "cost_provenance", "cost_application"))
        )
        measurements["delivery_count"] = len(delivery_rows)
        measurements["expected_delivery_count"] = expected_deliveries
        measurements["duplicate_timestamps"] = max(
            measurements.get("duplicate_timestamps", 0),
            symbol_health.get("duplicate_deliveries", 0))

        # Collection becomes verified only after exact reconstruction and
        # session reconciliation. Research quality gates remain separate.
        if persist and measurements["provenance_complete"] \
                and session.get("usage_classification") != USAGE_COLLECTION_VERIFIED:
            session_store.set_usage(
                session_id, USAGE_COLLECTION_VERIFIED,
                reason="canonical journals rebuilt the immutable runtime dataset")
        subject = {
            "window_id": (f"{session_id}:{symbol}:{timeframe}:"
                          f"{start_timestamp}:{end_timestamp}"),
            "session_id": session_id,
            "provider": provenance["provider"],
            "exchange": provenance.get("venue") or "UNKNOWN_NOT_VERIFIED",
            "market_type": (provenance.get("market_type")
                            if provenance_checks["market_type_verified"]
                            else "UNKNOWN_NOT_VERIFIED"),
            "symbol": symbol,
            "timeframe": timeframe,
            "dataset_sha256": dataset_sha256,
            "start_timestamp": start_timestamp,
            "end_timestamp_exclusive": end_timestamp,
            "evidence_source": "CANONICAL_RUNTIME_JOURNALS",
            "exchange": provenance.get("venue") or "UNKNOWN_NOT_VERIFIED",
            "market_type": (provenance.get("market_type")
                            if provenance_checks["market_type_verified"]
                            else "UNKNOWN_NOT_VERIFIED"),
            "evidence_fingerprint": canonical_sha256({
                "dataset_sha256": dataset_sha256,
                "archive_reference": provenance.get("archive_reference"),
                "session_id": session_id,
                "delivery_evidence": evidence_lines,
                "market_data_profile": {
                    "transport": market_profile.get("transport"),
                    "max_age_seconds": freshness_limit,
                    "updated_at": market_profile.get("updated_at"),
                },
            }),
            "cost_profile": cost_profile,
            "market_data_profile": {
                "transport": market_profile.get("transport"),
                "max_age_seconds": freshness_limit,
                "updated_at": market_profile.get("updated_at"),
            },
            "window_classification": classification["classification"],
        }
        assess = (self._runtime_admission_store.assess_and_record if persist
                  else self._runtime_admission_store.preview)
        return assess(
            subject, measurements,
            usage_classification=USAGE_COLLECTION_VERIFIED
            if measurements["provenance_complete"]
            else session.get("usage_classification"),
            evidence_verified=measurements["provenance_complete"],
        )

    def preview_live_accumulation_admission(self, symbol, timeframe="1m", *, persist=True):
        """Evaluate admission for a still-accumulating runtime window.

        Canonical persisted sources only: closed-candle deliveries for
        completed bars, latest retrieved raw rows for OHLCV integrity.
        The candidate window starts after the last consumed span for
        this symbol/timeframe so previously consumed bars can never be
        re-admitted as untouched. Records idempotently via the runtime
        admission store (changed evidence appends a new decision).
        """
        import json as _json

        from core.research.accumulation import SessionStore
        from core.research.runtime_admission import measure_live_accumulation
        from core.research.untouched import CONSUMED_WINDOWS
        from data.candle_builder import TIMEFRAME_SECONDS

        if timeframe not in TIMEFRAME_SECONDS:
            raise BacktestRequestError("unsupported timeframe for live admission preview")
        step = TIMEFRAME_SECONDS[timeframe]
        store = SessionStore(self.state_root / "accumulation-sessions.json")
        session = None
        for candidate in sorted(store._sessions.values(),
                                key=lambda s: str(s.get("session_id") or "")):
            instruments = candidate.get("instruments") or candidate.get("symbols") or []
            if symbol in instruments and candidate.get("timeframe") in (None, timeframe):
                if str(candidate.get("status") or "").upper() == "RUNNING":
                    session = candidate
                    break
                session = session or candidate
        if session is None:
            raise BacktestRequestError("no accumulation session covers this symbol")
        session_id = session.get("session_id")
        try:
            from datetime import datetime as _dt

            parsed = _dt.fromisoformat(
                str(session.get("start_timestamp")).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timezone required")
            session_start = int(parsed.timestamp())
        except Exception:
            session_start = 0
        consumed_end = max(
            (end for (csym, ctf, _s, end, _f) in CONSUMED_WINDOWS
             if csym == symbol and ctf == timeframe),
            default=0,
        )
        window_start = max(session_start, consumed_end)
        journal_dir = self._accumulation_journal_path().parent
        deliveries = []
        delivery_path = journal_dir / "closed-candle-deliveries.jsonl"
        if delivery_path.is_file():
            with delivery_path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        record = _json.loads(line)
                    except ValueError:
                        continue
                    if (record.get("symbol") == symbol
                            and record.get("resolution", timeframe) == timeframe
                            and record.get("dispatch_allowed") is True
                            and isinstance(record.get("candle_start_timestamp"), (int, float))
                            and int(record["candle_start_timestamp"]) >= window_start):
                        deliveries.append(record)
        rows_by_ts = {}
        venues = set()
        conflicts = 0
        finalized_ts = set()
        # Canonical completion (mirrors build_class_a_dataset): a bar is
        # completed evidence only via an accepted delivery (dispatch
        # allowed, callback TRUE, receipt delay within 600s) joined to
        # the latest normalized event received by observation time.
        # Raw polls and delivery dispatch alone do not define completion.
        normalized_path = journal_dir / "normalized-events.jsonl"
        latest_event = {}
        if normalized_path.is_file():
            with normalized_path.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        record = _json.loads(line)
                    except ValueError:
                        continue
                    event = record.get("event") or {}
                    provenance = event.get("provenance") or {}
                    if (provenance.get("instrument") != symbol
                            or event.get("resolution") != timeframe
                            or provenance.get("normalization_status") != "VALID"
                            or event.get("price_basis") != "TRADED_PRICE"):
                        continue
                    ts = event.get("candle_start_timestamp")
                    receipt = provenance.get("receipt_timestamp")
                    if isinstance(ts, bool) or not isinstance(ts, int) \
                            or isinstance(receipt, bool) or not isinstance(receipt, int) \
                            or ts < window_start:
                        continue
                    venues.add(str(provenance.get("venue") or ""))
                    previous = latest_event.get(ts)
                    if previous is None or receipt >= previous[0]:
                        latest_event[ts] = (receipt, event)
        delivery_counts = {}
        for record in deliveries:
            stamp = record.get("candle_start_timestamp")
            if isinstance(stamp, int) and not isinstance(stamp, bool):
                delivery_counts[stamp] = delivery_counts.get(stamp, 0) + 1
        for record in deliveries:
            stamp = record.get("candle_start_timestamp")
            observed = record.get("observed_at")
            if isinstance(stamp, bool) or not isinstance(stamp, int) \
                    or isinstance(observed, bool) or not isinstance(observed, int) \
                    or record.get("dispatch_allowed") is not True \
                    or str(record.get("callback_result", "")) != "TRUE" \
                    or delivery_counts.get(stamp, 0) > 1:
                continue
            delay = observed - (stamp + step)
            if delay < 0 or delay > 600:
                continue
            chosen = latest_event.get(stamp)
            if chosen is None or chosen[0] > observed:
                continue
            event = chosen[1]
            finalized_ts.add(stamp)
            rows_by_ts[stamp] = {"open": event.get("open"), "high": event.get("high"),
                                 "low": event.get("low"), "close": event.get("close"),
                                 "volume": event.get("volume")}
        freshness_limit = None
        try:
            from core.local_market_data_profile import LocalMarketDataProfileStore

            profile_path = (self.state_root.parent.parent / "local-platform"
                            / "market-data-profile.json")
            profile = LocalMarketDataProfileStore(profile_path).load()
            limit = profile.get("max_age_seconds")
            if isinstance(limit, (int, float)) and not isinstance(limit, bool):
                freshness_limit = float(limit)
        except Exception:
            freshness_limit = None
        subject, measurements = measure_live_accumulation(
            symbol=symbol, timeframe=timeframe, step_seconds=step,
            window_start=window_start, session_id=session_id,
            deliveries=deliveries, rows_by_ts=rows_by_ts,
            conflicting_duplicates=conflicts, venues=venues,
            profile_max_age_seconds=freshness_limit,
            cost_profile_compatible=True,
            completed_ts=finalized_ts & set(rows_by_ts),
        )
        usage = session.get("usage_classification") or "COLLECTED_UNASSESSED"
        if persist:
            return self._runtime_admission_store.record_current(
                subject, measurements, usage_classification=usage,
                evidence_verified=False)
        return self._runtime_admission_store.preview(
            subject, measurements, usage_classification=usage,
            evidence_verified=False)

    def runtime_admission_current(self):
        """Latest persisted admission decision per session/symbol/timeframe."""
        try:
            return self._runtime_admission_store.current_decisions()
        except Exception:
            return []

    def _verify_current_runtime_admission(self, admission_id, *, dataset_sha256,
                                          symbol, timeframe, start_timestamp,
                                          end_timestamp_exclusive):
        """Verify a registry binding and rebuild its evidence before use."""
        verified = self._runtime_admission_store.verify(
            admission_id, dataset_sha256=dataset_sha256, symbol=symbol,
            timeframe=timeframe, start_timestamp=start_timestamp,
            end_timestamp_exclusive=end_timestamp_exclusive,
        )
        if not verified.get("valid"):
            return verified
        try:
            current = self.assess_runtime_admission(
                verified.get("session_id"), dataset_sha256, persist=False)
        except Exception as exc:
            # If canonical inputs can no longer be reconstructed, an old
            # admission cannot continue authorizing a queued or running replay.
            reason = "CANONICAL_EVIDENCE_REVALIDATION_FAILED:%s" % type(exc).__name__
            self.revoke_runtime_admission(admission_id, reason=reason)
            return {"valid": False,
                    "reason": "canonical runtime evidence could not be revalidated",
                    "revocation_reason": reason}
        if (current.get("status") != "ADMITTED_FOR_RESEARCH"
                or current.get("subject_sha256") != verified.get("subject_sha256")):
            reason = "CANONICAL_EVIDENCE_FINGERPRINT_CHANGED"
            self.revoke_runtime_admission(admission_id, reason=reason)
            return {"valid": False,
                    "reason": "canonical runtime evidence changed after admission",
                    "revocation_reason": reason}
        return verified

    def attach_runtime_admission(self, dataset_sha256, admission_id, *,
                                 start_timestamp, end_timestamp_exclusive):
        """Bind an existing runtime admission to the selected immutable dataset."""
        dataset = self._read_dataset(dataset_sha256)
        provenance = dataset.get("timing_provenance") or {}
        if provenance.get("publication_evidence") is not True:
            raise BacktestRequestError("selected dataset is not runtime-derived Class A data")
        decision = self._verify_current_runtime_admission(
            admission_id, dataset_sha256=dataset_sha256,
            symbol=dataset["symbol"], timeframe=dataset["timeframe"],
            start_timestamp=start_timestamp,
            end_timestamp_exclusive=end_timestamp_exclusive)
        if not decision.get("valid"):
            raise BacktestRequestError("runtime admission refused: " + decision["reason"])
        provenance.update({
            "runtime_admission_id": admission_id,
            "runtime_admitted_window_start": start_timestamp,
            "runtime_admitted_window_end_exclusive": end_timestamp_exclusive,
        })
        sidecar = dataset["path"].with_suffix(".provenance.json")
        encoded = json.dumps(provenance, sort_keys=True, separators=(",", ":"),
                             allow_nan=False) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=".quantengine-admission-", suffix=".tmp",
                                         dir=str(self.data_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, sidecar)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
        return {"dataset_sha256": dataset_sha256, "admission_id": admission_id,
                "bound_window": [start_timestamp, end_timestamp_exclusive],
                "status": "ADMISSION_BOUND"}

    def nse_provider_status(self):
        """Persisted NSE MCP capability-probe summary (metadata only).

        Reads docs/research/nse_mcp_capability_report.json when present.
        Never returns market-data payloads; data-use state stays
        CAPABILITY_PROBE_ONLY until an owner authorization record exists.
        """
        import json as _json
        from pathlib import Path as _Path

        report_path = (_Path(__file__).resolve().parents[2]
                       / "docs" / "research" / "nse_mcp_capability_report.json")
        try:
            report = _json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"available": False, "reason": "no persisted NSE capability report",
                    "data_use_state": "CAPABILITY_PROBE_ONLY"}
        providers = []
        for pid, info in sorted((report.get("providers") or {}).items()):
            providers.append({
                "provider": pid,
                "endpoint": info.get("endpoint"),
                "reachable": info.get("reachable"),
                "protocol_version": info.get("protocol_version"),
                "tool_count": info.get("tool_count"),
                "latency_ms": info.get("latency_ms"),
                "error_category": info.get("error_category"),
            })
        return {"available": True,
                "generated_at": report.get("generated_at"),
                "data_use_state": report.get("data_use_state"),
                "providers": providers,
                "sensex_decision": report.get("sensex_decision"),
                "community_implementation": report.get("community_implementation")}

    def expiry_squeeze_recorder_status(self):
        from core.research.expiry_squeeze import (
            ExpirySessionManager, expiry_squeeze_capability_report,
        )

        rows = []
        unavailable = []
        with self._expiry_squeeze_lock:
            for session_id, manager in sorted(self._expiry_recorder_sessions.items()):
                rows.append({**manager.status(), "active_in_process": True})
            root = self._expiry_recorder_root
            if root.exists() and self._safe_directory(root):
                for path in sorted(root.glob("*.jsonl"), key=lambda p: p.name):
                    session_id = path.stem
                    if session_id in self._expiry_recorder_sessions:
                        continue
                    try:
                        manager = ExpirySessionManager(path, session_id, "UNKNOWN")
                        rows.append({**manager.status(), "active_in_process": False})
                    except Exception as exc:
                        unavailable.append({"file_name": path.name,
                                              "reason": "SESSION_RECOVERY_FAILED",
                                              "error_type": type(exc).__name__})
        return {"sessions": rows, "unavailable": unavailable,
                "capabilities": expiry_squeeze_capability_report(),
                "live_recording_possible": False}

    def evaluate_expiry_squeeze_journal(
        self, journal_sha256, instrument, *, decision_timestamp,
        research_config, bid=None, ask=None, index_bar=None,
    ):
        """Evaluate configured research features from one imported journal."""
        from core.research.expiry_squeeze import JournalReplaySource

        if (not isinstance(journal_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", journal_sha256)):
            raise BacktestRequestError("SENSEX journal fingerprint is invalid")
        path = self._expiry_squeeze_journals_root / (journal_sha256 + ".jsonl")
        if not self._safe_file(path):
            raise BacktestRequestError("SENSEX journal is unavailable")
        try:
            if hashlib.sha256(path.read_bytes()).hexdigest() != journal_sha256:
                raise BacktestRequestError("SENSEX journal content changed after import")
            session_id = self._journal_session_from_path(path)
            if not session_id:
                raise BacktestRequestError("SENSEX journal session identity is unavailable")
            evaluation = JournalReplaySource(path, session_id).evaluate_instrument_candidate(
                instrument, decision_timestamp=decision_timestamp,
                research_config=research_config, bid=bid, ask=ask,
                index_bar=index_bar,
            )
            evaluation["source_journal_sha256"] = journal_sha256
            evaluation["source_journal_session_id"] = session_id
            evaluation["evaluation_persistence"] = self._persist_expiry_squeeze_evaluation(
                evaluation, source_journal_sha256=journal_sha256,
            )
            return evaluation
        except BacktestRequestError:
            raise
        except Exception as exc:
            raise BacktestRequestError("SENSEX journal feature evaluation failed: "
                                       + type(exc).__name__) from None

    def persist_expiry_squeeze_labels(self, journal_sha256, *, as_of,
                                      horizons_minutes=None):
        """Generate elapsed future-path labels for one imported journal.

        Labels are computed read-only from the verified source events and
        appended to a separate derived journal keyed by the source hash;
        the imported source file is never mutated. Idempotent by
        (candidate_id, horizon). Research-only: never authorizes action.
        """
        from core.research.expiry_squeeze import (
            ExpirySqueezeRecorder, iter_verified_journal_events,
        )
        from core.research.expiry_squeeze.labels import (
            _iso, _timestamp, generate_future_path_labels,
        )

        if (not isinstance(journal_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", journal_sha256)):
            raise BacktestRequestError("SENSEX journal fingerprint is invalid")
        path = self._expiry_squeeze_journals_root / (journal_sha256 + ".jsonl")
        if not self._safe_file(path):
            raise BacktestRequestError("SENSEX journal is unavailable")
        with self._expiry_squeeze_lock:
            try:
                if hashlib.sha256(path.read_bytes()).hexdigest() != journal_sha256:
                    raise BacktestRequestError("SENSEX journal content changed after import")
                session_id = self._journal_session_from_path(path)
                if not session_id:
                    raise BacktestRequestError("SENSEX journal session identity is unavailable")
                events = list(iter_verified_journal_events(path, session_id))
                if horizons_minutes is None:
                    labels = generate_future_path_labels(events, as_of=as_of)
                else:
                    labels = generate_future_path_labels(
                        events, as_of=as_of, horizons_minutes=horizons_minutes)
                generated_at = _iso(_timestamp(as_of, "as_of"))
                root = self._expiry_squeeze_evaluations_root
                if not self._safe_directory(root):
                    try:
                        root.mkdir(parents=True, exist_ok=True)
                    except OSError:
                        raise BacktestRequestError(
                            "SENSEX evaluation archive is unavailable") from None
                if not self._safe_directory(root):
                    raise BacktestRequestError("SENSEX evaluation archive is unavailable")
                derived_session = "SENSEX-LBL-" + journal_sha256[:20]
                derived_path = root / (derived_session + ".jsonl")
                if derived_path.exists() and not self._safe_file(derived_path):
                    raise BacktestRequestError(
                        "SENSEX label journal is not a regular local file")
                existing = set()
                if derived_path.exists():
                    for event in iter_verified_journal_events(
                            derived_path, derived_session):
                        if event.get("event_type") != "OUTCOME_LABEL":
                            continue
                        payload = event.get("payload")
                        label = payload.get("label") if isinstance(payload, dict) else None
                        if (isinstance(payload, dict)
                                and payload.get("label_version") == "future-path-v1"
                                and isinstance(label, dict)):
                            existing.add((label.get("candidate_id"),
                                          label.get("horizon_minutes")))
                recorder = ExpirySqueezeRecorder(
                    derived_path, derived_session,
                    max_events=200_000, max_bytes=256 * 1024 * 1024,
                )
                appended = []
                try:
                    for label in labels:
                        key = (label["candidate_id"], label["horizon_minutes"])
                        if key in existing:
                            continue
                        appended.append(recorder.append(
                            "OUTCOME_LABEL", exchange_timestamp=generated_at,
                            instrument=label["instrument"],
                            payload={"label_version": "future-path-v1",
                                     "label": label},
                        ))
                        existing.add(key)
                finally:
                    recorder.close()
                candles_by_identity = {}
                for event in events:
                    if event.get("event_type") != "OPTION_CANDLE_1M":
                        continue
                    identity = json.dumps(
                        dict(event.get("instrument") or {}), sort_keys=True,
                        separators=(",", ":"), allow_nan=False)
                    candles_by_identity.setdefault(identity, []).append(event)

                def _regime_bucket(label):
                    identity = json.dumps(
                        dict(label.get("instrument") or {}), sort_keys=True,
                        separators=(",", ":"), allow_nan=False)
                    decision = label.get("decision_timestamp_utc") or ""
                    rows = [
                        ev.get("payload") or {}
                        for ev in candles_by_identity.get(identity, [])
                        if str(ev.get("exchange_timestamp_utc") or "") <= decision
                    ]
                    if len(rows) < 21:
                        return "UNAVAILABLE_INSUFFICIENT_TRAILING_BARS"
                    try:
                        from core.research.features.indicators import atr as _atr
                        window = rows[-21:]
                        closes = [float(item["close"]) for item in window]
                        highs = [float(item["high"]) for item in window]
                        lows = [float(item["low"]) for item in window]
                        value = _atr(highs, lows, closes, period=14)
                    except Exception:
                        return "UNAVAILABLE_ATR"
                    if (value is None or not math.isfinite(float(value))
                            or float(value) <= 0):
                        return "UNAVAILABLE_ATR"
                    normalized_move = (closes[-1] - closes[0]) / float(value)
                    if normalized_move >= 1.0:
                        return "UP_TREND_TRAILING_20_BAR_MOVE_GE_1_ATR"
                    if normalized_move <= -1.0:
                        return "DOWN_TREND_TRAILING_20_BAR_MOVE_LE_MINUS_1_ATR"
                    return "RANGE_OR_WEAK_TREND_TRAILING_20_BAR_MOVE_WITHIN_1_ATR"

                def _group_summary(keyfn):
                    grouped = {}
                    for label in labels:
                        key = keyfn(label)
                        bucket = grouped.setdefault(key, {
                            "label_count": 0, "complete_count": 0,
                            "mae_pct": [], "mfe_pct": []})
                        bucket["label_count"] += 1
                        if label.get("complete"):
                            bucket["complete_count"] += 1
                        if isinstance(label.get("mae_pct"), (int, float)):
                            bucket["mae_pct"].append(float(label["mae_pct"]))
                        if isinstance(label.get("mfe_pct"), (int, float)):
                            bucket["mfe_pct"].append(float(label["mfe_pct"]))
                    return {
                        key: {
                            "label_count": bucket["label_count"],
                            "complete_count": bucket["complete_count"],
                            "mean_mae_pct": (
                                sum(bucket["mae_pct"]) / len(bucket["mae_pct"])
                                if bucket["mae_pct"] else None),
                            "mean_mfe_pct": (
                                sum(bucket["mfe_pct"]) / len(bucket["mfe_pct"])
                                if bucket["mfe_pct"] else None),
                        }
                        for key, bucket in sorted(grouped.items())
                    }

                by_expiry = _group_summary(
                    lambda label: str(
                        (label.get("instrument") or {}).get("expiry") or "UNKNOWN"))
                by_regime = _group_summary(_regime_bucket)
                return {
                    "status": "PERSISTED" if appended else "ALREADY_PERSISTED",
                    "appended_count": len(appended),
                    "label_count": len(labels),
                    "by_expiry": by_expiry,
                    "by_regime": by_regime,
                    "labels_journal_session_id": derived_session,
                    "source_journal_sha256": journal_sha256,
                    "action_authorized": False,
                    "labels": labels,
                }
            except BacktestRequestError:
                raise
            except ValueError as exc:
                raise BacktestRequestError(str(exc)[:240]) from None
            except Exception as exc:
                raise BacktestRequestError(
                    "SENSEX future-path label persistence failed: "
                    + type(exc).__name__) from None

    def _persist_expiry_squeeze_evaluation(self, evaluation, *, source_journal_sha256):
        with self._expiry_squeeze_lock:
            return self._persist_expiry_squeeze_evaluation_locked(
                evaluation, source_journal_sha256=source_journal_sha256,
            )

    def _persist_expiry_squeeze_evaluation_locked(self, evaluation, *, source_journal_sha256):
        """Idempotently append an evaluation to its separate derived journal."""
        from core.research.expiry_squeeze import (
            ExpirySqueezeRecorder, candidate_identity, iter_verified_journal_events,
        )

        if not self._safe_directory(self._expiry_squeeze_evaluations_root):
            try:
                self._expiry_squeeze_evaluations_root.mkdir(parents=True, exist_ok=True)
            except OSError:
                raise BacktestRequestError("SENSEX evaluation archive is unavailable") from None
        root = self._expiry_squeeze_evaluations_root
        if not self._safe_directory(root):
            raise BacktestRequestError("SENSEX evaluation archive is unavailable")
        config_digest = evaluation.get("research_config_sha256")
        if not isinstance(config_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", config_digest):
            raise BacktestRequestError("SENSEX research configuration fingerprint is invalid")
        session_id = ("SENSEX-EVAL-" + source_journal_sha256[:20]
                      + "-" + config_digest[:20])
        path = root / (session_id + ".jsonl")
        if path.exists() and not self._safe_file(path):
            raise BacktestRequestError("SENSEX evaluation journal is not a regular local file")
        try:
            recorder = ExpirySqueezeRecorder(
                path, session_id, max_events=200_000, max_bytes=256 * 1024 * 1024,
            )
            candidate_id = candidate_identity(
                session_id, str(evaluation["instrument"].get("provider_instrument_id") or ""),
                evaluation["decision_timestamp"],
            )
            existing = []
            if path.exists():
                existing = [event for event in iter_verified_journal_events(path, session_id)
                            if event.get("event_type") == "CANDIDATE"
                            and isinstance(event.get("payload"), dict)
                            and event["payload"].get("candidate_id") == candidate_id]
            enriched = dict(evaluation)
            enriched["journal_session_id"] = session_id
            enriched["source_journal_sha256"] = source_journal_sha256
            if existing:
                persisted_features = existing[-1]["payload"].get("features", {})
                if (persisted_features.get("research_config_sha256")
                        != evaluation.get("research_config_sha256")
                        or persisted_features.get("values") != evaluation.get("features")
                        or persisted_features.get("source_journal_sha256") != source_journal_sha256):
                    raise BacktestRequestError(
                        "decision identity already exists with different research evidence"
                    )
                event = existing[-1]
                state = "ALREADY_PERSISTED"
            else:
                event = recorder.record_feature_evaluation(enriched)
                state = "PERSISTED"
            recorder.close()
            return {
                "status": state,
                "evaluation_journal_session_id": session_id,
                "evaluation_event_hash": event.get("event_hash"),
                "evaluation_sequence": event.get("sequence"),
                "source_journal_sha256": source_journal_sha256,
                "action_authorized": False,
            }
        except BacktestRequestError:
            raise
        except Exception as exc:
            raise BacktestRequestError("SENSEX evaluation persistence failed: "
                                       + type(exc).__name__) from None

    def expiry_squeeze_evaluations(self):
        """Expose verified evaluation summaries and explicit archive failures."""
        from core.research.expiry_squeeze import iter_verified_journal_events

        root = self._expiry_squeeze_evaluations_root
        if not root.exists():
            return {"evaluations": [], "unavailable": []}
        if not self._safe_directory(root):
            return {"evaluations": [], "unavailable": [{
                "file_name": root.name, "reason": "ARCHIVE_ROOT_UNAVAILABLE",
            }]}
        rows = []
        unavailable = []
        for path in sorted(root.glob("SENSEX-EVAL-*.jsonl"), key=lambda item: item.name):
            session_id = path.stem
            if not re.fullmatch(r"SENSEX-EVAL-[0-9a-f]{20}-[0-9a-f]{20}", session_id):
                unavailable.append({"file_name": path.name, "reason": "INVALID_EVALUATION_SESSION_NAME"})
                continue
            if not self._safe_file(path):
                unavailable.append({"file_name": path.name, "reason": "NOT_A_SAFE_REGULAR_FILE"})
                continue
            try:
                events = iter_verified_journal_events(path, session_id)
                for event in events:
                    if event.get("event_type") != "CANDIDATE":
                        continue
                    payload = event.get("payload")
                    features = payload.get("features") if isinstance(payload, dict) else None
                    if not isinstance(features, dict):
                        continue
                    rows.append({
                        "evaluation_journal_session_id": session_id,
                        "evaluation_event_hash": event.get("event_hash"),
                        "evaluation_sequence": event.get("sequence"),
                        "candidate_id": payload.get("candidate_id"),
                        "candidate_state": payload.get("candidate_state"),
                        "decision_timestamp": event.get("exchange_timestamp_utc"),
                        "instrument": event.get("instrument"),
                        "research_config_id": features.get("research_config_id"),
                        "research_config_sha256": features.get("research_config_sha256"),
                        "source_journal_sha256": features.get("source_journal_sha256"),
                        "source_journal_session_id": features.get("source_journal_session_id"),
                        "rejection_reasons": payload.get("rejection_reasons", []),
                        "action_authorized": payload.get("action_authorized"),
                    })
            except (OSError, ValueError) as exc:
                unavailable.append({"file_name": path.name,
                                    "reason": "INTEGRITY_VERIFICATION_FAILED",
                                    "error_type": type(exc).__name__})
                continue
        return {"evaluations": rows[-10_000:], "unavailable": unavailable}

    def create_campaign(self, *, hypothesis, ranges, max_experiments,
                        base_configuration=None):
        with self._holdout_lock:
            return self._create_campaign(
                hypothesis=hypothesis, ranges=ranges,
                max_experiments=max_experiments,
                base_configuration=base_configuration,
            )

    def _create_campaign(self, *, hypothesis, ranges, max_experiments,
                         base_configuration=None):
        """Persist a deterministic campaign bound to available local candles."""
        from core.research.discovery.campaign_registry import (
            ResearchHypothesis, generate_variations,
        )
        hypothesis_fields = {
                "description", "market_scope", "instruments", "timeframes",
                "entry_conditions", "exit_conditions", "stop_definition",
                "target_definition", "indicators", "regime_assumptions",
                "invalidating_conditions", "data_requirements", "provenance",
                "parent_strategy_id", "lineage_type"}
        if (not isinstance(hypothesis, dict)
                or set(hypothesis) not in (hypothesis_fields,
                                           hypothesis_fields | {"parent_candidate_version_id"})):
            raise BacktestRequestError("hypothesis fields are incomplete or unsupported")
        if (not isinstance(base_configuration, dict)
                or set(base_configuration) not in (
                    {"dataset_sha256", "opportunity_sha256"},
                    {"dataset_sha256", "opportunity_sha256", "strategy_parameters"},
                    {"dataset_sha256", "opportunity_sha256", "timeframe_sources"},
                    {"dataset_sha256", "opportunity_sha256", "strategy_parameters",
                     "timeframe_sources"},
                )):
            raise BacktestRequestError(
                "campaign must select content-addressed candle and opportunity datasets and optional supported strategy parameters"
            )
        try:
            from core.research.counterfactual import CounterfactualConfig
            model = ResearchHypothesis(**hypothesis)
            self._assert_research_inputs_not_reserved(
                base_configuration["dataset_sha256"],
                base_configuration["opportunity_sha256"],
            )
            if model.parent_candidate_version_id and not self._candidate_registry.get(
                    model.parent_candidate_version_id):
                raise BacktestRequestError("parent candidate version is not in the immutable research registry")
            dataset = self._read_dataset(base_configuration["dataset_sha256"])
            opportunity_archive = self._opportunity_store.read(
                base_configuration["opportunity_sha256"]
            )
            from data.candle_builder import TIMEFRAME_SECONDS
            if (len(model.instruments) != 1
                    or model.instruments[0].strip().upper() != dataset["symbol"].upper()
                    or not model.timeframes
                    or len(set(model.timeframes)) != len(model.timeframes)
                    or any(value not in TIMEFRAME_SECONDS for value in model.timeframes)):
                raise BacktestRequestError(
                    "hypothesis instrument and timeframes must exactly match supported source datasets"
                )
            raw_timeframe_sources = base_configuration.get("timeframe_sources")
            if raw_timeframe_sources is None:
                if len(model.timeframes) != 1 or model.timeframes[0] != dataset["timeframe"]:
                    raise BacktestRequestError(
                        "multi-timeframe hypotheses require an explicit content-addressed source pair for every timeframe"
                    )
                timeframe_sources = {dataset["timeframe"]: {
                    "dataset_sha256": dataset["sha256"],
                    "opportunity_sha256": opportunity_archive["sha256"],
                }}
                if dataset["timeframe"] not in model.timeframes:
                    raise BacktestRequestError(
                        "hypothesis timeframe must exactly match the selected dataset"
                    )
            else:
                if (not isinstance(raw_timeframe_sources, dict)
                        or set(raw_timeframe_sources) != set(model.timeframes)):
                    raise BacktestRequestError(
                        "timeframe_sources must provide exactly one candle and opportunity pair for every hypothesis timeframe"
                    )
                timeframe_sources = {}
                for timeframe, pair in raw_timeframe_sources.items():
                    if (not isinstance(pair, dict)
                            or set(pair) != {"dataset_sha256", "opportunity_sha256"}):
                        raise BacktestRequestError(
                            "each timeframe source must contain only dataset_sha256 and opportunity_sha256"
                        )
                    self._assert_research_inputs_not_reserved(
                        pair["dataset_sha256"], pair["opportunity_sha256"],
                    )
                    source_dataset = self._read_dataset(pair["dataset_sha256"])
                    source_archive = self._opportunity_store.read(pair["opportunity_sha256"])
                    if (source_dataset["timeframe"] != timeframe
                            or source_dataset["symbol"].upper() != dataset["symbol"].upper()):
                        raise BacktestRequestError(
                            "every timeframe candle dataset must match the hypothesis instrument and timeframe"
                        )
                    source_records = [record for record in source_archive["records"]
                                      if record.instrument_id.strip().upper() == dataset["symbol"].upper()
                                      and record.timeframe.strip() == timeframe]
                    if not source_records:
                        raise BacktestRequestError(
                            "an opportunity archive has no records for its selected instrument and timeframe"
                        )
                    timeframe_sources[timeframe] = {
                        "dataset_sha256": source_dataset["sha256"],
                        "opportunity_sha256": source_archive["sha256"],
                    }
                if timeframe_sources.get(dataset["timeframe"]) != {
                        "dataset_sha256": dataset["sha256"],
                        "opportunity_sha256": opportunity_archive["sha256"],
                }:
                    raise BacktestRequestError(
                        "selected candle and opportunity sources must be included unchanged in timeframe_sources"
                    )
            if set(timeframe_sources) != set(model.timeframes):
                raise BacktestRequestError(
                    "every hypothesis timeframe must have a verified local source pair"
                )
            matching_records = [record for record in opportunity_archive["records"]
                                if record.instrument_id.strip().upper() == dataset["symbol"].upper()
                                and record.timeframe.strip() == dataset["timeframe"]]
            if not matching_records:
                raise BacktestRequestError(
                    "opportunity archive contains no records for the selected instrument and timeframe"
                )
            strategy_parameters = base_configuration.get("strategy_parameters", {})
            if not isinstance(strategy_parameters, dict):
                raise BacktestRequestError("base strategy parameters must be an object")
            strategy_parameters = dict(strategy_parameters)
            if isinstance(strategy_parameters.get("changed_filters"), list):
                strategy_parameters["changed_filters"] = tuple(
                    strategy_parameters["changed_filters"]
                )
            from core.research.discovery.candidate_space import validate_campaign_overrides
            validate_campaign_overrides({key: [value]
                                         for key, value in strategy_parameters.items()})
            from core.research.counterfactual import SUPPORTED_ENTRY_MODELS
            declared_model = model.entry_conditions.get("model")
            configured_model = strategy_parameters.get("entry_model", "BREAKOUT_CONTINUATION")
            if declared_model not in SUPPORTED_ENTRY_MODELS:
                raise BacktestRequestError(
                    "hypothesis entry_conditions.model must name a supported executable 9C model"
                )
            if declared_model != configured_model:
                raise BacktestRequestError(
                    "hypothesis entry model must match the captured counterfactual entry_model"
                )
            for hypothesis_object, field_name, config_name in (
                (model.exit_conditions, "target_mode", "target_mode"),
                (model.stop_definition, "mode", "stop_mode"),
                (model.target_definition, "mode", "target_mode"),
            ):
                declared = hypothesis_object.get(field_name)
                if declared is not None and declared != strategy_parameters.get(
                        config_name, "FIXED_RR" if config_name == "target_mode" else "EXISTING_STOP"):
                    raise BacktestRequestError(
                        "hypothesis %s.%s must match the captured %s" %
                        ("exit_conditions" if hypothesis_object is model.exit_conditions else
                         ("stop_definition" if hypothesis_object is model.stop_definition else
                          "target_definition"), field_name, config_name)
                    )
            canonical_base_parameters = CounterfactualConfig(
                params=dict(strategy_parameters), baseline_id=model.hypothesis_id,
            ).to_config().to_dict()
            bound_configuration = {
                "dataset_sha256": base_configuration["dataset_sha256"],
                "opportunity_sha256": base_configuration["opportunity_sha256"],
                "strategy_parameters": canonical_base_parameters,
                "timeframe_sources": timeframe_sources,
            }
            generated = generate_variations(
                model, ranges, max_experiments=max_experiments,
                base_configuration=bound_configuration,
            )
            batch_capacity = min(self._max_queued_jobs, MAX_JOB_HISTORY)
            if len(generated.get("variations", [])) > batch_capacity:
                raise BacktestRequestError(
                    "unique campaign variation count exceeds the current one-batch queue/history capacity"
                )
            generated["hypothesis"] = model.payload()
            generated["generation_config"]["hypothesis_execution_binding"] = {
                "entry_condition_model": declared_model,
                "captured_entry_model": canonical_base_parameters["entry_model"],
                "entry_model_match": True,
                "target_mode": canonical_base_parameters["target_mode"],
                "stop_mode": canonical_base_parameters["stop_mode"],
                "executed_hypothesis_fields": ["entry_conditions.model", "stop_definition.mode",
                                                "target_definition.mode", "exit_conditions.target_mode"],
                "descriptive_only_fields": ["entry condition details other than model",
                                             "exit condition details other than target_mode",
                                             "stop and target details other than mode",
                                             "indicators",
                                             "regime assumptions beyond explicit regime_filter parameters",
                                             "volume conditions beyond volume_filter_min_ratio and volume_filter_lookback",
                                             "liquidity assumptions beyond an explicit regime_filter dimension"],
            }
            generated["generation_config"]["dataset_validation"] = {
                "dataset_sha256": dataset["sha256"],
                "symbol": dataset["symbol"],
                "timeframe": dataset["timeframe"],
                "rows": len(dataset["timestamps"]),
                "coverage_start": dataset["timestamps"][0],
                "coverage_end": dataset["timestamps"][-1],
                "data_provenance": "UNVERIFIED_LOCAL_CACHE",
                "execution_eligibility": "NOT_ESTABLISHED",
                "opportunity_sha256": opportunity_archive["sha256"],
                "timeframe_sources": {
                    timeframe: dict(pair)
                    for timeframe, pair in sorted(timeframe_sources.items())
                },
                "opportunities_matching_scope": len(matching_records),
                "opportunities_excluded_from_other_scope": (
                    len(opportunity_archive["records"]) - len(matching_records)
                ),
                "opportunity_provenance_counts": {
                    value: sum(str(item.provenance) == value for item in matching_records)
                    for value in sorted({str(item.provenance) for item in matching_records})
                },
                "candle_to_opportunity_source_linkage": "NOT_ESTABLISHED",
            }
            return self._campaign_registry.append(generated)
        except (TypeError, ValueError) as error:
            raise BacktestRequestError(str(error)) from error

    def submit_campaign(self, campaign_id, *, priority=0):
        with self._holdout_lock:
            return self._submit_campaign(campaign_id, priority=priority)

    def _submit_campaign(self, campaign_id, *, priority=0):
        """Queue each immutable campaign variation in the existing bounded workers."""
        if isinstance(priority, bool) or not isinstance(priority, int) or not -10 <= priority <= 10:
            raise BacktestRequestError("job priority must be an integer from -10 through 10")
        campaign = self._campaign_registry.get(campaign_id)
        if campaign is None:
            raise BacktestRequestError("research campaign was not found")
        generation = campaign["generation_config"]
        validation = generation.get("dataset_validation", {})
        dataset_sha = validation.get("dataset_sha256")
        opportunity_sha = validation.get("opportunity_sha256")
        self._assert_research_inputs_not_reserved(dataset_sha, opportunity_sha)
        default_dataset = self._read_dataset(dataset_sha)
        source_pairs = validation.get("timeframe_sources")
        if not isinstance(source_pairs, dict) or not source_pairs:
            source_pairs = {default_dataset["timeframe"]: {
                "dataset_sha256": dataset_sha,
                "opportunity_sha256": opportunity_sha,
            }}
        inputs_by_timeframe = {}
        for source_timeframe, pair in source_pairs.items():
            if (not isinstance(pair, dict)
                    or set(pair) != {"dataset_sha256", "opportunity_sha256"}):
                raise BacktestRequestError("campaign timeframe source binding is invalid")
            self._assert_research_inputs_not_reserved(
                pair["dataset_sha256"], pair["opportunity_sha256"],
            )
            source_dataset = self._read_dataset(pair["dataset_sha256"])
            runtime_admission = None
            from core.research.strategy_lab import classify_timing_class
            source_timing = source_dataset.get("timing_provenance") or {}
            if classify_timing_class(source_timing) == "CLASS_A_POINT_IN_TIME_VERIFIED":
                step = __import__(
                    "data.candle_builder", fromlist=["TIMEFRAME_SECONDS"],
                ).TIMEFRAME_SECONDS[source_dataset["timeframe"]]
                runtime_admission = self._verify_current_runtime_admission(
                    source_timing.get("runtime_admission_id"),
                    dataset_sha256=source_dataset["sha256"],
                    symbol=source_dataset["symbol"],
                    timeframe=source_dataset["timeframe"],
                    start_timestamp=source_dataset["timestamps"][0],
                    end_timestamp_exclusive=source_dataset["timestamps"][-1] + step,
                )
                if not runtime_admission.get("valid"):
                    raise BacktestRequestError(
                        "runtime-derived campaign dataset requires a matching active "
                        "admission: " + runtime_admission["reason"]
                    )
            source_archive = self._opportunity_store.read(pair["opportunity_sha256"])
            if (source_dataset["timeframe"] != source_timeframe
                    or source_dataset["symbol"].upper() != default_dataset["symbol"].upper()):
                raise BacktestRequestError("campaign timeframe source no longer matches its binding")
            selected = [record for record in source_archive["records"]
                        if record.instrument_id.strip().upper() == source_dataset["symbol"].upper()
                        and record.timeframe.strip() == source_timeframe]
            if not selected:
                raise BacktestRequestError("campaign no longer has matching opportunity records")
            if len(selected) > MAX_COUNTERFACTUAL_RECORDS_PER_JOB:
                raise BacktestRequestError(
                    "campaign opportunity population exceeds the per-job counterfactual limit"
                )
            inputs_by_timeframe[source_timeframe] = {
                "dataset": source_dataset, "archive": source_archive,
                "records": selected, "runtime_admission": runtime_admission,
            }
        variations = campaign.get("variations")
        if not isinstance(variations, list) or not variations:
            raise BacktestRequestError("research campaign contains no variations")
        if len(variations) > self._max_queued_jobs:
            raise BacktestRequestError("campaign variation count exceeds the current queue capacity")
        timeframe_seconds_by_name = __import__(
            "data.candle_builder", fromlist=["TIMEFRAME_SECONDS"],
        ).TIMEFRAME_SECONDS
        with self._lock:
            if self._closed:
                raise BacktestRequestError("diagnostic backtest service is stopping")
            pending = sum(job.get("status") == "PENDING" for job in self._jobs.values())
            existing_fingerprints = {job.get("job_fingerprint") for job in self._jobs.values()}
            prepared = []
            for variation in variations:
                config = variation.get("configuration", {})
                overrides = config.get("overrides") if isinstance(config, dict) else None
                if not isinstance(overrides, dict):
                    raise BacktestRequestError("campaign variation configuration is invalid")
                timeframe = overrides.get("timeframe", default_dataset["timeframe"])
                inputs = inputs_by_timeframe.get(timeframe)
                if inputs is None:
                    raise BacktestRequestError(
                        "campaign variation timeframe has no matching content-addressed sources"
                    )
                dataset, archive, selected_records = (
                    inputs["dataset"], inputs["archive"], inputs["records"]
                )
                base_parameters = config.get("base", {}).get("strategy_parameters", {})
                if not isinstance(base_parameters, dict):
                    raise BacktestRequestError("campaign base strategy parameters are invalid")
                merged_parameters = {**base_parameters, **overrides}
                merged_parameters["timeframe"] = timeframe
                if isinstance(merged_parameters.get("changed_filters"), list):
                    merged_parameters["changed_filters"] = tuple(
                        merged_parameters["changed_filters"]
                    )
                try:
                    from core.research.counterfactual import CounterfactualConfig
                    complete_configuration = CounterfactualConfig(
                        params=merged_parameters, baseline_id=campaign["hypothesis_id"],
                    ).to_config().to_dict()
                except (TypeError, ValueError) as error:
                    raise BacktestRequestError("campaign variation does not form a supported complete strategy configuration") from error
                job_fingerprint = hashlib.sha256(json.dumps({
                    "campaign_id": campaign_id,
                    "variation_id": variation.get("variation_id"),
                    "dataset_sha256": dataset["sha256"],
                    "opportunity_sha256": archive["sha256"],
                }, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
                if job_fingerprint in existing_fingerprints:
                    continue
                prepared.append({
                    "job_id": str(uuid4()),
                    "job_fingerprint": job_fingerprint,
                    "job_kind": "COUNTERFACTUAL_CAMPAIGN_VARIATION",
                    "status": "PENDING",
                    "classification": "COUNTERFACTUAL_ONLY_UNVERIFIED_INPUTS",
                    "analysis_type": "COUNTERFACTUAL_CAMPAIGN_DIAGNOSTIC",
                    "campaign_id": campaign_id,
                    "hypothesis_id": campaign["hypothesis_id"],
                    "variation_id": variation.get("variation_id"),
                    "variation_fingerprint": variation.get("fingerprint"),
                    "experiment_configuration": complete_configuration,
                    "experiment_overrides": overrides,
                    "dataset_sha256": dataset["sha256"],
                    "dataset_name": dataset["path"].name,
                    "dataset_status": "UNVERIFIED_LOCAL_CACHE",
                    "dataset_source_order": dataset["source_order"],
                    "runtime_admission": inputs.get("runtime_admission"),
                    "opportunity_sha256": archive["sha256"],
                    "opportunity_count": len(selected_records),
                    "opportunity_provenance": validation.get("opportunity_provenance_counts", {}),
                    "symbol": dataset["symbol"],
                    "timeframe": dataset["timeframe"],
                    "start_timestamp": dataset["timestamps"][0],
                    "end_timestamp_exclusive": dataset["timestamps"][-1] + timeframe_seconds_by_name[timeframe],
                    "priority": priority,
                    "created_at": _utc_now(),
                    "updated_at": _utc_now(),
                    "progress_state": "QUEUED",
                    "software_environment": self._software_environment_identity(),
                    "execution_model": "FROZEN_9C_COUNTERFACTUAL_RUNNER",
                    "execution_assumptions": {
                        "source": "existing counterfactual engine",
                        "exchange_costs": (
                            "USER_ASSUMED_BPS_NOT_VENUE_VERIFIED"
                            if any(float(complete_configuration.get(key, 0.0) or 0.0) > 0
                                   for key in ("commission_bps_per_side",
                                               "slippage_bps_per_side", "spread_bps_full"))
                            else "NOT_MODELED_BY_COUNTERFACTUAL_ENGINE"
                        ),
                        "commission_bps_per_side": complete_configuration.get(
                            "commission_bps_per_side", 0.0),
                        "slippage_bps_per_side": complete_configuration.get(
                            "slippage_bps_per_side", 0.0),
                        "spread_bps_full": complete_configuration.get(
                            "spread_bps_full", 0.0),
                        "funding": "NOT_MODELED",
                        "paper_ledger_access": False,
                        "candle_opportunity_source_linkage": "NOT_ESTABLISHED",
                    },
                    "metrics": None,
                })
            if not prepared:
                return [self._public(job) for job in self._jobs.values()
                        if job.get("campaign_id") == campaign_id]
            if pending + len(prepared) > self._max_queued_jobs:
                raise BacktestRequestError("campaign does not fit in the available research queue")
            for job in prepared:
                self._verify_job_runtime_admissions_locked(job)
            self._make_job_history_room_locked(additional=len(prepared))
            for job in prepared:
                self._jobs[job["job_id"]] = job
            try:
                self._save_state()
                self._schedule_workers_locked()
            except Exception as exc:
                for job in prepared:
                    self._jobs.pop(job["job_id"], None)
                self._save_state()
                raise BacktestRequestError("campaign jobs could not be persisted") from exc
            return [self._public(job) for job in prepared]

    @staticmethod
    def _software_environment_identity():
        """Fingerprint declared environment inputs without claiming a full lock."""
        root = Path(__file__).resolve().parents[2]

        def digest(name):
            path = root / name
            try:
                if path.is_symlink() or not path.is_file():
                    return None
                # LF-normalized hashing: identical sources hash alike
                # across CRLF/LF checkouts (deterministic_hash contract).
                from core.research.deterministic_hash import normalize_line_endings

                return hashlib.sha256(
                    normalize_line_endings(path.read_bytes())
                ).hexdigest()
            except OSError:
                return None

        # These on-disk files cover replay entry points, principal execution
        # components, and the research simulator semantics used by candidate
        # campaigns. Imported dependencies and loaded code may differ.
        replay_files = (
            "core/monitoring/research_backtest_service.py",
            "backtesting/backtester.py",
            "core/backtesting/trade_simulator.py",
            "core/pipeline/institutional_pipeline.py",
            "core/setup/decision_engine.py",
            "core/risk/risk_engine.py",
            "core/risk/costs.py",
            "data/candle_builder.py",
            "core/research/counterfactual/opportunity_simulator.py",
            "core/research/counterfactual/counterfactual_config.py",
            "core/research/counterfactual/counterfactual_runner.py",
            "core/research/lab/counterfactual.py",
            "core/research/lab/experiment_config.py",
            "core/research/lab/exit_models.py",
            "core/research/lab/entry_models.py",
            "core/research/analyzer/experiment_metrics.py",
            "core/execution/entry_model.py",
            "core/research/discovery/candidate_space.py",
            "core/setup/trade_setup_builder.py",
            "core/backtesting/accounting.py",
            "core/pipeline/pipeline_context.py",
            "core/execution/order_registry.py",
            "core/indicators/ema.py",
            "core/indicators/atr.py",
            "core/indicators/adx.py",
            "core/indicators/rsi.py",
            "core/indicators/sma.py",
            "core/indicators/indicator_engine.py",
            "core/research/strategy_lab.py",
            "data/market_terminal.py",
            "config/risk_settings.py",
        )
        file_hashes = {name: digest(name) for name in replay_files}
        replay_digest = hashlib.sha256(json.dumps(
            file_hashes, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest() if all(file_hashes.values()) else None
        return {
            "capture_status": "DECLARED_INPUTS_ONLY",
            "replay_source_sha256": replay_digest,
            "replay_source_files": list(replay_files),
            "python_implementation": platform.python_implementation(),
            "python_version": platform.python_version(),
            "platform_system": platform.system(),
            "platform_release": platform.release(),
            "requirements_sha256": digest("requirements.txt"),
            "build_manifest_sha256": digest("BUILD_MANIFEST.sha256"),
        }

    @classmethod
    def execution_environment_source_digest(cls):
        return cls._software_environment_identity()["replay_source_sha256"]

    @staticmethod
    def execution_assumptions():
        """Capture the configured replay economics without changing the model."""
        from config import risk_settings
        from core.risk.costs import describe, from_settings

        costs = from_settings()
        return {
            "starting_balance": float(risk_settings.STARTING_BALANCE),
            "commission_per_trade": costs.per_trade,
            "commission_rate": costs.rate,
            "slippage_bps": costs.slippage_bps,
            "cost_provenance": describe(costs),
            "cost_application": ("LEGACY_ORDER_COSTS" if
                costs.per_trade == costs.rate == costs.slippage_bps == 0
                else "NOTIONAL_COST_SPEC"),
            "tick_size": float(getattr(risk_settings, "ECONOMIC_TICK_SIZE", 0.0) or 0.0),
            "gap_fill_mode": "CONSERVATIVE",
            "funding_schedule": "NONE",
        }

    @classmethod
    def research_execution_assumptions(cls, cost_overrides=None):
        """Capture local replay costs, keeping user assumptions unverified."""
        assumptions = cls.execution_assumptions()
        if cost_overrides is None:
            return assumptions
        allowed = {"commission_per_trade", "commission_rate", "slippage_bps"}
        if (not isinstance(cost_overrides, dict) or not cost_overrides
                or set(cost_overrides) - allowed):
            raise BacktestRequestError("research execution cost fields are invalid")
        normalized = {}
        limits = {"commission_per_trade": 1_000_000.0,
                  "commission_rate": 1.0, "slippage_bps": 100_000.0}
        for key, maximum in limits.items():
            value = cost_overrides.get(key, assumptions[key])
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise BacktestRequestError("research execution costs are outside supported bounds")
            try:
                amount = float(value)
            except (OverflowError, ValueError):
                raise BacktestRequestError(
                    "research execution costs are outside supported bounds"
                ) from None
            if not math.isfinite(amount) or not 0 <= amount <= maximum:
                raise BacktestRequestError("research execution costs are outside supported bounds")
            normalized[key] = amount
        assumptions.update(normalized)
        assumptions["cost_provenance"] = "USER_ASSUMED_NOT_VENUE_VERIFIED"
        assumptions["cost_application"] = (
            "NOTIONAL_COST_SPEC" if any(normalized.values())
            else "LEGACY_ORDER_COSTS"
        )
        return assumptions

    @staticmethod
    def _replay_components(assumptions):
        from core.backtesting.trade_simulator import TradeSimulator
        from core.risk.account import Account
        from core.risk.costs import CostSpec

        costs = CostSpec(per_trade=assumptions["commission_per_trade"],
                         rate=assumptions["commission_rate"],
                         slippage_bps=assumptions["slippage_bps"])
        spec = costs if assumptions["cost_application"] == "NOTIONAL_COST_SPEC" else None
        simulator = TradeSimulator(tick_size=assumptions["tick_size"],
                                   gap_fill_mode=assumptions["gap_fill_mode"])
        account = Account(starting_balance=assumptions["starting_balance"])
        return simulator, account, spec

    @staticmethod
    def _backtester(pipeline, event_bus, simulator, account, spec):
        from backtesting.backtester import Backtester

        tester = Backtester(pipeline, event_bus, simulator, account, cost_spec=spec)
        # Preserve the canonical zero-cost legacy order handling.
        tester.cost_spec = spec
        return tester

    # Always-retained stages. Beyond the decision chain, this includes
    # the full mandatory input chain for TradeSetupBuilder candidates:
    #   * trend (TrendEngine) and regime (RegimeEngine) — builder guard
    #   * liquidity_target (LiquidityTargetEngine <- LiquidityPoolEngine
    #     <- SwingEngine swings) — builder guard
    #   * order_blocks with actual blocks: OrderBlockScanner only mints
    #     blocks from strong DisplacementScanner events matched to
    #     active FVGScanner gaps, so both scanners are mandatory too
    #     (without them the registry is non-None but forever empty).
    # A variant that dropped any of these could never produce a setup
    # on any data; retaining them here makes every pipeline variant
    # executable by construction, with families differing only in the
    # optional stages (structure chain, block lifecycle, breaker and
    # mitigation regime scoring).
    _CORE_PIPELINE_ENGINES = (
        "TradeSetupBuilder", "DecisionEngine", "ExecutionEngine", "RiskEngine",
        "TrendEngine", "SwingEngine", "RegimeEngine",
        "LiquidityPoolEngine", "LiquidityTargetEngine",
        "DisplacementScanner", "FVGScanner", "OrderBlockScanner",
    )
    _KNOWN_PIPELINE_ENGINES = frozenset(_CORE_PIPELINE_ENGINES) | frozenset({
        "TrendEngine", "SwingEngine", "StructureEngine", "BOSEngine",
        "CHoCHEngine", "MarketStructureEngine", "LiquidityPoolEngine",
        "LiquidityTargetEngine", "DisplacementScanner", "FVGScanner",
        "OrderBlockScanner", "OrderBlockLifecycleEngine", "BreakerEngine",
        "MitigationEngine", "RegimeEngine",
    })

    @classmethod
    def _normalize_pipeline_variant(cls, variant):
        if variant is None:
            return None
        if not isinstance(variant, dict) \
                or set(variant) not in ({"name", "keep_engines"},
                                        {"name", "keep_engines", "direction"}) \
                or not isinstance(variant.get("name"), str) \
                or not variant["name"].strip() \
                or not isinstance(variant.get("keep_engines"), (list, tuple)):
            raise BacktestRequestError("pipeline_variant is invalid")
        direction = variant.get("direction")
        if direction is not None and direction not in ("BULLISH_ONLY", "BEARISH_ONLY"):
            raise BacktestRequestError(
                "pipeline_variant direction is invalid: %r" % (direction,))
        keep = set()
        for engine_name in variant["keep_engines"]:
            if not isinstance(engine_name, str) \
                    or engine_name not in cls._KNOWN_PIPELINE_ENGINES:
                raise BacktestRequestError(
                    "unknown pipeline engine in variant: %r" % (engine_name,))
            keep.add(engine_name)
        keep.update(cls._CORE_PIPELINE_ENGINES)
        normalized = {"name": variant["name"].strip(), "keep_engines": sorted(keep)}
        if direction is not None:
            normalized["direction"] = direction
        return normalized

    @classmethod
    def _apply_pipeline_variant(cls, pipeline, variant):
        if not variant:
            return
        keep = set(variant["keep_engines"]) | set(cls._CORE_PIPELINE_ENGINES)
        for engine in list(getattr(pipeline, "engines", [])):
            if getattr(engine, "name", None) not in keep:
                pipeline.unregister(engine.name)
        direction = variant.get("direction")
        if direction in ("BULLISH_ONLY", "BEARISH_ONLY"):
            # Experiment-local direction filter (preregistered entry-
            # precision hypothesis): DecisionEngine output is filtered
            # before ExecutionEngine/RiskEngine ever see it. Filtered
            # candidates are recorded as rejections, never dropped
            # silently. Absent direction = canonical behavior unchanged.
            keep_direction = "BULLISH" if direction == "BULLISH_ONLY" else "BEARISH"
            decision = next(
                (e for e in pipeline.engines if getattr(e, "name", None) == "DecisionEngine"),
                None,
            )
            if decision is not None:
                original_analyze = decision.analyze

                def _direction_filtered_analyze(context, _orig=original_analyze,
                                                _keep=keep_direction,
                                                _engine=decision):
                    _orig(context)
                    registry = getattr(context, "decision", None)
                    if registry is None:
                        return
                    from core.setup.setup_rejection import SetupRejection

                    for setup in list(registry.all()):
                        actual = str(getattr(setup, "direction", "") or "").upper()
                        if actual != _keep:
                            registry.remove(setup)
                            rejection = SetupRejection()
                            rejection.direction = actual
                            rejection.candidate = setup
                            rejection.add("DIRECTION_FILTER")
                            _engine.rejected.append(rejection)

                decision.analyze = _direction_filtered_analyze

    def _normalize_htf(self, htf_timeframe, htf_dataset_sha256, primary_dataset,
                       feature_weights=None, feature_vetoes=None,
                       feature_override=None):
        weights = self._normalize_htf_feature_weights(feature_weights)
        vetoes = self._normalize_htf_feature_vetoes(feature_vetoes)
        override = self._normalize_htf_override(feature_override)
        if htf_timeframe is None and htf_dataset_sha256 is None:
            if weights or vetoes or override:
                raise BacktestRequestError(
                    "HTF feature weights/vetoes/override require a higher timeframe")
            return None
        from data.candle_builder import TIMEFRAME_SECONDS

        primary_step = TIMEFRAME_SECONDS.get(primary_dataset["timeframe"])
        if htf_dataset_sha256 is not None:
            if not isinstance(htf_dataset_sha256, str) \
                    or not re.fullmatch(r"[0-9a-f]{64}", htf_dataset_sha256):
                raise BacktestRequestError("higher-timeframe dataset fingerprint is invalid")
            htf_dataset = self._read_dataset(htf_dataset_sha256)
            if htf_dataset["symbol"] != primary_dataset["symbol"]:
                raise BacktestRequestError(
                    "higher-timeframe dataset symbol does not match primary dataset")
            if htf_timeframe is not None \
                    and htf_dataset["timeframe"] != htf_timeframe:
                raise BacktestRequestError(
                    "higher-timeframe dataset timeframe does not match request")
            htf_step = TIMEFRAME_SECONDS[htf_dataset["timeframe"]]
            if not primary_step or htf_step <= primary_step \
                    or htf_step % primary_step:
                raise BacktestRequestError(
                    "higher timeframe must be a strict multiple of the primary timeframe")
            return {"timeframe": htf_dataset["timeframe"],
                    "dataset_sha256": htf_dataset_sha256, "derived": False,
                    "gate_version": self.HTF_GATE_VERSION,
                    "feature_snapshot": self.HTF_FEATURE_SCHEMA,
                    "feature_weights": weights, "feature_vetoes": vetoes,
                    "feature_override": override}
        if htf_timeframe not in TIMEFRAME_SECONDS:
            raise BacktestRequestError("unsupported higher timeframe")
        htf_step = TIMEFRAME_SECONDS[htf_timeframe]
        if not primary_step or htf_step <= primary_step \
                or htf_step % primary_step:
            raise BacktestRequestError(
                "higher timeframe must be a strict multiple of the primary timeframe")
        return {"timeframe": htf_timeframe, "dataset_sha256": None, "derived": True,
                "gate_version": self.HTF_GATE_VERSION,
                "feature_snapshot": self.HTF_FEATURE_SCHEMA,
                "feature_weights": weights, "feature_vetoes": vetoes,
                "feature_override": override}

    @staticmethod
    def _derive_htf_bars(bars, primary_step, htf_step):
        """Aggregate complete aligned buckets only (explicit derivation)."""
        from types import SimpleNamespace

        if primary_step <= 0 or htf_step <= primary_step \
                or htf_step % primary_step:
            raise BacktestRequestError("higher timeframe must be a multiple of primary")
        ratio = htf_step // primary_step
        buckets = {}
        for bar in bars:
            buckets.setdefault(bar.timestamp // htf_step * htf_step, []).append(bar)
        out = []
        for start in sorted(buckets):
            chunk = sorted(buckets[start], key=lambda b: b.timestamp)
            if len(chunk) != ratio:
                continue
            if any(chunk[j].timestamp != start + j * primary_step
                   for j in range(ratio)):
                continue
            volumes = [getattr(b, "volume", None) for b in chunk]
            out.append(SimpleNamespace(
                timestamp=start, open=chunk[0].open,
                high=max(b.high for b in chunk), low=min(b.low for b in chunk),
                close=chunk[-1].close,
                volume=None if any(v is None for v in volumes) else sum(volumes)))
        return out

    # Per-signal HTF feature snapshot schema. Included in normalized
    # HTF descriptors so config/execution fingerprints distinguish
    # runs that record HTF context on each candidate from runs that
    # only apply the trend gate.
    HTF_FEATURE_SCHEMA = "htf-feature-snapshot/2"

    # Governed HTF feature-scoring groups (Stage 3). Weights are
    # experiment configuration: they travel inside the HTF descriptor
    # (hence config/execution fingerprints and result artifacts) and
    # adjust candidate confidence before DecisionEngine evaluation
    # with per-candidate traceable contributions. Absent/empty weights
    # reproduce the gate-only baseline exactly.
    HTF_SCORE_GROUPS = ("trend", "momentum", "volatility", "range", "volume")

    @classmethod
    def _normalize_htf_feature_weights(cls, weights):
        if weights is None:
            return {}
        if not isinstance(weights, dict):
            raise BacktestRequestError("HTF feature weights must be an object")
        normalized = {}
        for group, value in weights.items():
            if group not in cls.HTF_SCORE_GROUPS:
                raise BacktestRequestError(
                    "unknown HTF feature group: %r" % (group,))
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(float(value)) or not 0 <= float(value) <= 20:
                raise BacktestRequestError(
                    "HTF feature weight %s must be a finite number in [0, 20]" % group)
            if float(value):
                normalized[group] = float(value)
        return {group: normalized[group] for group in sorted(normalized)}

    @classmethod
    def _normalize_htf_feature_vetoes(cls, vetoes):
        """Validate an optional HTF momentum veto descriptor.

        Shape: {"momentum": {"bullish_rsi_below": float,
        "bearish_rsi_above": float}} (either threshold optional).
        Thresholds are RSI units in [0, 100]; when both are present
        the bullish threshold must be below the bearish threshold.
        """
        if vetoes is None:
            return {}
        if not isinstance(vetoes, dict) or set(vetoes) - {"momentum"}:
            raise BacktestRequestError("HTF feature vetoes are invalid")
        momentum = vetoes.get("momentum") or {}
        if not isinstance(momentum, dict) \
                or set(momentum) - {"bullish_rsi_below", "bearish_rsi_above"}:
            raise BacktestRequestError("HTF momentum veto thresholds are invalid")
        normalized = {}
        for key in ("bearish_rsi_above", "bullish_rsi_below"):
            if key in momentum:
                value = momentum[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)) \
                        or not math.isfinite(float(value)) \
                        or not 0 <= float(value) <= 100:
                    raise BacktestRequestError(
                        "HTF momentum veto %s must be in [0, 100]" % key)
                normalized[key] = float(value)
        if "bullish_rsi_below" in normalized and "bearish_rsi_above" in normalized \
                and not normalized["bullish_rsi_below"] < normalized["bearish_rsi_above"]:
            raise BacktestRequestError(
                "bullish RSI veto threshold must be below bearish threshold")
        return {"momentum": normalized} if normalized else {}

    @classmethod
    def _normalize_htf_override(cls, override):
        """Validate an optional HTF trend-substitution descriptor.

        Shape: {"allow_trend_override": bool}. When enabled, the gate
        rescues candidates DecisionEngine rejected solely for the LTF
        "Trend Filter" reason when the eligible HTF trend aligns with
        candidate direction. Default off ({}), preserving gate-only
        behaviour exactly.
        """
        if override is None:
            return {}
        if not isinstance(override, dict) or set(override) - {"allow_trend_override"}:
            raise BacktestRequestError("HTF override descriptor is invalid")
        value = override.get("allow_trend_override", False)
        if not isinstance(value, bool):
            raise BacktestRequestError("allow_trend_override must be boolean")
        return {"allow_trend_override": True} if value else {}

    @classmethod
    def _rescue_trend_rejected(cls, engine, snapshot, override):
        """Move sole-"Trend Filter" rejections aligned with the HTF
        trend back into the accepted registry. Returns rescued
        candidates. Mutates engine.rejected/accepted in place."""
        if not override or not isinstance(snapshot, dict):
            return []
        trend_up = snapshot.get("trend_up")
        if trend_up is None:
            return []
        rejected = getattr(engine, "rejected", None)
        accepted = getattr(engine, "accepted", None)
        if not isinstance(rejected, list) or accepted is None:
            return []
        rescued = []
        remaining = []
        for rejection in list(rejected):
            candidate = getattr(rejection, "candidate", None)
            reasons = list(getattr(rejection, "reasons", []) or [])
            if candidate is not None and reasons == ["Trend Filter"] \
                    and cls._htf_direction_allowed(
                        getattr(candidate, "direction", ""), trend_up):
                rescued.append(candidate)
            else:
                remaining.append(rejection)
        if rescued:
            rejected[:] = remaining
            for candidate in rescued:
                try:
                    candidate.lifecycle = "ACCEPTED"
                except Exception:
                    pass
                try:
                    diags = getattr(candidate, "zone_diagnostics", None)
                    if isinstance(diags, list) and "HTF Trend Override" not in diags:
                        diags.append("HTF Trend Override")
                except Exception:
                    pass
                add = getattr(accepted, "add", None)
                if callable(add):
                    add(candidate)
                else:
                    try:
                        accepted.all().append(candidate)
                    except Exception:
                        pass
        return rescued

    @classmethod
    def _htf_momentum_vetoed(cls, snapshot, direction, vetoes):
        """True when a causal HTF snapshot's RSI contradicts direction
        beyond the configured thresholds. Missing RSI never vetoes."""
        momentum = (vetoes or {}).get("momentum") or {}
        if not momentum or not isinstance(snapshot, dict):
            return False
        rsi = snapshot.get("rsi_14")
        if rsi is None:
            return False
        token = str(direction or "").strip().upper()
        if token in cls._HTF_BULLISH_TOKENS and "bullish_rsi_below" in momentum:
            return float(rsi) < momentum["bullish_rsi_below"]
        if token in cls._HTF_BEARISH_TOKENS and "bearish_rsi_above" in momentum:
            return float(rsi) > momentum["bearish_rsi_above"]
        return False

    @classmethod
    def _filter_registry_by_htf_veto(cls, registry, snapshot, vetoes):
        if registry is None or not vetoes:
            return []
        try:
            items = registry.all()
        except Exception:
            return []
        if not isinstance(items, list):
            return []
        kept, blocked = [], []
        for setup in list(items):
            snap = getattr(setup, "htf_snapshot", None) or snapshot
            if cls._htf_momentum_vetoed(snap, getattr(setup, "direction", ""), vetoes):
                blocked.append(setup)
            else:
                kept.append(setup)
        if blocked:
            items[:] = kept
            backing = getattr(registry, "_items", None)
            if isinstance(backing, list) and backing is not items:
                backing[:] = kept
        return blocked

    @classmethod
    def _htf_score_contributions(cls, snapshot, direction, weights):
        """Deterministic per-group HTF score points for one candidate.

        Only features present in the snapshot contribute; unavailable
        features contribute nothing and are omitted. Direction tokens
        follow the gate's bullish/bearish vocabulary. All rules use
        only snapshot fields (causal by construction).
        """
        if not weights:
            return {}
        token = str(direction or "").strip().upper()
        bullish = token in cls._HTF_BULLISH_TOKENS
        bearish = token in cls._HTF_BEARISH_TOKENS
        out = {}
        if "trend" in weights:
            trend_up = snapshot.get("trend_up")
            if trend_up is True and bullish:
                out["trend"] = weights["trend"]
            elif trend_up is False and bearish:
                out["trend"] = weights["trend"]
            elif trend_up is not None and (bullish or bearish):
                out["trend"] = 0.0
        if "momentum" in weights:
            rsi = snapshot.get("rsi_14")
            if rsi is not None and (bullish or bearish):
                aligned = (bullish and rsi >= 55.0) or (bearish and rsi <= 45.0)
                out["momentum"] = weights["momentum"] if aligned else 0.0
        if "volatility" in weights:
            pct = snapshot.get("atr_percentile")
            if pct is not None:
                out["volatility"] = weights["volatility"] if pct >= 0.8 else 0.0
        if "range" in weights:
            pos = snapshot.get("htf_range_position")
            if pos is not None and (bullish or bearish):
                aligned = (bullish and pos >= 0.8) or (bearish and pos <= 0.2)
                out["range"] = weights["range"] if aligned else 0.0
        if "volume" in weights:
            rel = snapshot.get("volume_relative")
            if rel is not None:
                out["volume"] = weights["volume"] if rel >= 1.5 else 0.0
        return out

    @staticmethod
    def _htf_trend_up_flags(htf_bars):
        from core.indicators.ema import EMA

        fast = EMA(10).calculate(htf_bars)
        slow = EMA(30).calculate(htf_bars)
        return [None if f is None or s is None else f > s
                for f, s in zip(fast, slow)]

    @classmethod
    def _htf_bars_fingerprint(cls, htf_bars):
        """Deterministic fingerprint over HTF bar tuples (derived-
        source identity when no source dataset fingerprint exists)."""
        from core.research.strategy_lab import canonical_sha256

        return canonical_sha256([
            [b.timestamp, float(b.open), float(b.high), float(b.low),
             float(b.close),
             None if getattr(b, "volume", None) is None else float(b.volume)]
            for b in htf_bars
        ])

    @classmethod
    def _htf_feature_snapshots(cls, htf_bars, htf_step, *, htf_timeframe=None,
                               htf_dataset_sha256=None, htf_derived=False):
        """Causal per-bar HTF feature snapshots (one per HTF bar).

        Each snapshot at index i is computed only from HTF bars
        0..i, so it is exactly the context available at any primary
        decision with close_time <= that bar's close. Raises
        ValueError on duplicate/non-monotonic timestamps or
        timestamps misaligned to the HTF step grid; callers fail
        closed. Uses only verified indicator implementations
        (EMA/RSI/ATR/ADX classes; Bollinger position uses the same
        SMA ± 2σ population formula as technical_series).
        """
        import math as _math

        stamps = [b.timestamp for b in htf_bars]
        if any(stamps[i] <= stamps[i - 1] for i in range(1, len(stamps))):
            raise ValueError("HTF timestamps must be strictly increasing")
        if any(s % htf_step for s in stamps):
            raise ValueError("HTF timestamps must align to the HTF step grid")

        from core.indicators.ema import EMA
        from core.indicators.rsi import RSI
        from core.indicators.atr import ATR
        from core.indicators.adx import ADX

        fast = EMA(10).calculate(htf_bars)
        slow = EMA(30).calculate(htf_bars)
        rsi = RSI(14).calculate(htf_bars)
        atr = ATR(14).calculate(htf_bars)
        adx = ADX(14).calculate(htf_bars)
        closes = [float(b.close) for b in htf_bars]

        fingerprint = htf_dataset_sha256 or cls._htf_bars_fingerprint(htf_bars)
        snapshots = []
        prior_atr = []
        prior_volumes = []
        for i, bar in enumerate(htf_bars):
            atr_now = atr[i] if i < len(atr) else None
            atr_percentile = None
            if atr_now is not None and prior_atr:
                atr_percentile = (
                    sum(1 for v in prior_atr if v <= atr_now) / len(prior_atr))
            if atr_now is not None:
                prior_atr.append(float(atr_now))
            volume_now = getattr(bar, "volume", None)
            volume_relative = None
            if volume_now is not None and len(prior_volumes) >= 5:
                mean_volume = sum(prior_volumes) / len(prior_volumes)
                if mean_volume > 0:
                    volume_relative = float(volume_now) / mean_volume
            if volume_now is not None:
                prior_volumes.append(float(volume_now))
            f = fast[i] if i < len(fast) else None
            s = slow[i] if i < len(slow) else None
            trend_up = None if f is None or s is None else bool(f > s)
            bollinger_position = bollinger_middle = None
            if i + 1 >= 20:
                window = closes[i - 19:i + 1]
                bollinger_middle = sum(window) / 20.0
                deviation = _math.sqrt(
                    sum((v - bollinger_middle) ** 2 for v in window) / 20.0)
                upper = bollinger_middle + 2.0 * deviation
                lower = bollinger_middle - 2.0 * deviation
                if upper > lower:
                    bollinger_position = (closes[i] - lower) / (upper - lower)
            rng = float(bar.high) - float(bar.low)
            snapshot = {
                "schema": cls.HTF_FEATURE_SCHEMA,
                "htf_timeframe": htf_timeframe,
                "htf_source": "derived" if htf_derived else "dataset",
                "htf_dataset_fingerprint": fingerprint,
                "htf_open_time": int(bar.timestamp),
                "htf_close_time": int(bar.timestamp) + int(htf_step),
                "ema_fast": None if f is None else float(f),
                "ema_slow": None if s is None else float(s),
                "trend_up": trend_up,
                "rsi_14": None if rsi[i] is None else float(rsi[i]),
                "atr_14": None if atr[i] is None else float(atr[i]),
                "adx_14": None if adx[i] is None else float(adx[i]),
                "bollinger_middle": bollinger_middle,
                "bollinger_position": bollinger_position,
                "htf_candle_direction": (
                    "BULLISH" if float(bar.close) > float(bar.open)
                    else "BEARISH" if float(bar.close) < float(bar.open)
                    else "FLAT"),
                "htf_range_position": (
                    (float(bar.close) - float(bar.low)) / rng if rng > 0 else None),
                "htf_volume": (
                    None if getattr(bar, "volume", None) is None
                    else float(bar.volume)),
                "atr_percentile": atr_percentile,
                "volume_relative": volume_relative,
                "features_available": [
                    name for name, value in (
                        ("ema_fast", f), ("ema_slow", s),
                        ("rsi_14", rsi[i]), ("atr_14", atr[i]),
                        ("adx_14", adx[i]),
                        ("bollinger_position", bollinger_position),
                        ("atr_percentile", atr_percentile),
                        ("volume_relative", volume_relative),
                    ) if value is not None
                ],
            }
            snapshots.append(snapshot)
        return snapshots

    def _resolve_htf_bars(self, primary_bars_all, primary_timeframe, htf):
        if not htf:
            return None
        from data.candle_builder import CandleBuilder, TIMEFRAME_SECONDS

        htf_step = TIMEFRAME_SECONDS[htf["timeframe"]]
        if htf.get("dataset_sha256"):
            dataset = self._read_dataset(htf["dataset_sha256"])
            builder = CandleBuilder(
                max_history=max(len(dataset["payload"]["raw"]) + 1, 5000),
                timeframe=dataset["timeframe"])
            builder.load_history(dataset["payload"]["raw"])
            return list(builder.history), htf_step
        primary_step = TIMEFRAME_SECONDS[primary_timeframe]
        return self._derive_htf_bars(
            list(primary_bars_all), primary_step, htf_step), htf_step

    @classmethod
    def _htf_direction_allowed(cls, direction, trend_up):
        """Per-signal HTF alignment: bullish needs HTF uptrend, bearish
        needs HTF downtrend. Unknown direction or unknown trend
        (warm-up/gap) fails closed."""
        if trend_up is not True and trend_up is not False:
            return False
        token = str(direction or "").strip().upper()
        if token in cls._HTF_BULLISH_TOKENS:
            return trend_up is True
        if token in cls._HTF_BEARISH_TOKENS:
            return trend_up is False
        return False

    @classmethod
    def _filter_registry_by_htf(cls, registry, trend_up):
        """Remove counter-trend setups from a registry in place.

        Returns the blocked setups (in registry order). Registries
        whose ``all()`` returns their live backing list (the canonical
        BaseRegistry) are filtered by slice assignment; a copy-returning
        registry is filtered via its ``_items`` backing list when present.
        """
        if registry is None:
            return []
        try:
            items = registry.all()
        except Exception:
            return []
        if not isinstance(items, list):
            return []
        kept = []
        blocked = []
        for setup in list(items):
            if cls._htf_direction_allowed(getattr(setup, "direction", ""), trend_up):
                kept.append(setup)
            else:
                blocked.append(setup)
        if blocked:
            items[:] = kept
            backing = getattr(registry, "_items", None)
            if isinstance(backing, list) and backing is not items:
                backing[:] = kept
        return blocked

    @classmethod
    def _install_htf_gate(cls, pipeline, htf_bars, htf_step, primary_step, *,
                          htf_timeframe=None, htf_dataset_sha256=None,
                          htf_derived=False, feature_weights=None,
                          feature_vetoes=None, feature_override=None):
        """Point-in-time, direction-aware HTF gate (gate_version v2),
        patched before bus subscription.

        At each primary decision (candle close), only HTF candles with
        close_time <= decision time are eligible. Evaluation runs only
        when an eligible HTF trend is known (EMA(10) vs EMA(30) both
        available); warm-up/missing HTF data fails closed with
        evaluation disabled. When the trend is known, the gate is
        per-signal: DecisionEngine-accepted bullish setups are kept
        only in an HTF uptrend and bearish setups only in an HTF
        downtrend; counter-trend setups are moved to the engine's
        rejected list with reason "HTF Counter-Trend" so the journal
        and stage observations remain truthful. Unknown setup
        directions fail closed. A future HTF candle can never affect
        an earlier decision (bisect on close times).

        Each candidate built at a gated decision also receives an
        immutable HTF feature snapshot (schema
        ``HTF_FEATURE_SCHEMA``) computed causally from eligible HTF
        bars only; the ResearchJournal persists it on the setup
        record. Invalid HTF series (duplicate/non-monotonic or
        misaligned timestamps, calculation failure) fail closed:
        evaluation stays disabled and no snapshots are attached.
        """
        import bisect

        try:
            snapshots = cls._htf_feature_snapshots(
                htf_bars, htf_step, htf_timeframe=htf_timeframe,
                htf_dataset_sha256=htf_dataset_sha256,
                htf_derived=htf_derived)
            flags = [snap["trend_up"] for snap in snapshots]
        except (ValueError, TypeError, IndexError, KeyError, AttributeError):
            snapshots = None
            flags = [None] * len(htf_bars)
        close_times = [b.timestamp + htf_step for b in htf_bars]
        context = pipeline.context
        original = pipeline.on_candle
        state = {"trend_up": None, "htf_index": -1}

        def _attach_htf_snapshots(ctx):
            idx = state.get("htf_index", -1)
            if snapshots is None or idx is None or idx < 0 or idx >= len(snapshots):
                return
            snapshot = snapshots[idx]
            pending = list(getattr(ctx, "trade_setups", None) or [])
            decision = getattr(ctx, "decision", None)
            if decision is not None:
                try:
                    pending.extend(decision.all())
                except Exception:
                    pass
            seen = set()
            for candidate in pending:
                marker = id(candidate)
                if marker in seen:
                    continue
                seen.add(marker)
                try:
                    attached = dict(snapshot)
                    if feature_weights:
                        contributions = cls._htf_score_contributions(
                            snapshot, getattr(candidate, "direction", ""),
                            feature_weights)
                        adjustment = round(sum(contributions.values()), 4)
                        before = float(getattr(candidate, "confidence", 0.0) or 0.0)
                        after = round(max(0.0, min(100.0, before + adjustment)), 4)
                        candidate.confidence = after
                        attached["score_contributions"] = contributions
                        attached["confidence_adjustment"] = adjustment
                        attached["confidence_before"] = before
                        attached["confidence_after"] = after
                    candidate.htf_snapshot = attached
                except Exception:
                    pass

        def _record_htf_rejections(engine, blocked, seen_ids,
                                   reason="HTF Counter-Trend"):
            if engine is None or not blocked:
                return
            from core.setup.setup_rejection import SetupRejection

            rejected = getattr(engine, "rejected", None)
            for setup in blocked:
                marker = id(setup)
                if marker in seen_ids:
                    continue
                seen_ids.add(marker)
                try:
                    setup.lifecycle = "REJECTED"
                except Exception:
                    pass
                # Journal records candidate zone_diagnostics verbatim, so
                # the gate's reason is auditable in the decision ledger,
                # not only in the engine's in-memory rejection list.
                try:
                    diags = getattr(setup, "zone_diagnostics", None)
                    if isinstance(diags, list) and reason not in diags:
                        diags.append(reason)
                except Exception:
                    pass
                if isinstance(rejected, list):
                    rejection = SetupRejection()
                    rejection.direction = getattr(setup, "direction", "") or ""
                    rejection.candidate = setup
                    rejection.add(reason)
                    rejected.append(rejection)

        engines = getattr(pipeline, "engines", None) or []
        decision_engine = next(
            (e for e in engines if getattr(e, "name", "") == "DecisionEngine"), None)
        if decision_engine is not None:
            original_analyze = decision_engine.analyze

            def wrapped_analyze(ctx, _orig=original_analyze):
                _attach_htf_snapshots(ctx)
                result = _orig(ctx)
                if feature_override:
                    idx = state.get("htf_index", -1)
                    current_snap = snapshots[idx] if (
                        snapshots is not None and 0 <= idx < len(snapshots)) else None
                    cls._rescue_trend_rejected(
                        decision_engine, current_snap, feature_override)
                blocked = cls._filter_registry_by_htf(
                    getattr(decision_engine, "accepted", None), state["trend_up"])
                ctx_decision = getattr(ctx, "decision", None)
                if ctx_decision is not getattr(decision_engine, "accepted", None):
                    blocked = blocked + cls._filter_registry_by_htf(
                        ctx_decision, state["trend_up"])
                _record_htf_rejections(decision_engine, blocked, set())
                if feature_vetoes:
                    idx = state.get("htf_index", -1)
                    current_snap = snapshots[idx] if (
                        snapshots is not None and 0 <= idx < len(snapshots)) else None
                    vetoed = cls._filter_registry_by_htf_veto(
                        getattr(decision_engine, "accepted", None),
                        current_snap, feature_vetoes)
                    if ctx_decision is not getattr(decision_engine, "accepted", None):
                        vetoed = vetoed + cls._filter_registry_by_htf_veto(
                            ctx_decision, current_snap, feature_vetoes)
                    _record_htf_rejections(
                        decision_engine, vetoed, set(), reason="HTF Momentum Veto")
                return result

            decision_engine.analyze = wrapped_analyze
        else:
            # Fallback for pipelines without a DecisionEngine stage:
            # filter the decision registry at the execution boundary.
            execution_engine = next(
                (e for e in engines if getattr(e, "name", "") == "ExecutionEngine"), None)
            if execution_engine is not None:
                original_exec_analyze = execution_engine.analyze

                def wrapped_exec_analyze(ctx, _orig=original_exec_analyze):
                    _attach_htf_snapshots(ctx)
                    cls._filter_registry_by_htf(
                        getattr(ctx, "decision", None), state["trend_up"])
                    if feature_vetoes:
                        idx = state.get("htf_index", -1)
                        current_snap = snapshots[idx] if (
                            snapshots is not None and 0 <= idx < len(snapshots)) else None
                        cls._filter_registry_by_htf_veto(
                            getattr(ctx, "decision", None),
                            current_snap, feature_vetoes)
                    return _orig(ctx)

                execution_engine.analyze = wrapped_exec_analyze

        def gated(event):
            candle = getattr(event, "candle", None)
            stamp = getattr(candle, "timestamp", None)
            trend_up = None
            idx = -1
            if isinstance(stamp, int) and not isinstance(stamp, bool):
                idx = bisect.bisect_right(close_times, stamp + primary_step) - 1
                if idx >= 0:
                    trend_up = flags[idx]
            state["trend_up"] = trend_up
            state["htf_index"] = idx
            context.strategy_evaluation_enabled = trend_up is not None
            return original(event)

        pipeline.on_candle = gated

    def _manager(self):
        if self._policy_manager is None:
            from core.risk.trading_policy import trading_policy_manager
            return trading_policy_manager()
        return self._policy_manager

    @staticmethod
    def available_strategies():
        """Return only strategies with an explicit safe replay implementation.

        Strategy registry records are metadata and are not executable code.
        Add a strategy here only alongside a reviewed canonical replay adapter.
        """
        from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

        return [{
            "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            "name": "InstitutionalPipeline",
            "implementation": "canonical_backtester",
            "availability": "EXECUTABLE_DIAGNOSTIC_ONLY",
        }]

    @classmethod
    def _require_executable_strategy(cls, strategy_id):
        if not isinstance(strategy_id, str):
            raise BacktestRequestError("an executable strategy must be selected")
        strategies = cls.available_strategies()
        selected = next((row for row in strategies
                         if row["strategy_id"] == strategy_id), None)
        if selected is None:
            raise BacktestRequestError(
                "selected strategy has no supported diagnostic replay implementation"
            )
        return selected

    def _validate_policy(self, strategy_id):
        manager = self._manager()
        try:
            policy = manager.get(strategy_id)
            definition = manager.definition_for(strategy_id)
        except Exception as exc:
            raise BacktestPolicyUnavailable(
                "strategy requires an explicitly saved valid policy"
            ) from exc
        if (not isinstance(getattr(policy, "rr_denominator", None), int)
                or isinstance(policy.rr_denominator, bool)
                or not 1 <= policy.rr_denominator <= 20):
            raise BacktestPolicyUnavailable("strategy policy is invalid")
        version = getattr(definition, "policy_version", None)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise BacktestPolicyUnavailable("strategy policy version is unavailable")
        strategy_version = getattr(definition, "strategy_version", None)
        if not isinstance(strategy_version, str) or not strategy_version.strip():
            raise BacktestPolicyUnavailable("strategy definition version is unavailable")
        return policy, definition

    @staticmethod
    def _safe_file(path):
        try:
            if path.is_symlink():
                return False
            st = path.stat()
            if (os.name == "nt" and
                    getattr(st, "st_file_attributes", 0) & 0x400):
                return False
            return stat.S_ISREG(st.st_mode)
        except OSError:
            return False

    @staticmethod
    def _safe_directory(path):
        try:
            if path.is_symlink():
                return False
            st = path.stat()
            if (os.name == "nt" and
                    getattr(st, "st_file_attributes", 0) & 0x400):
                return False
            return stat.S_ISDIR(st.st_mode)
        except OSError:
            return False

    def _read_dataset(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise BacktestRequestError("dataset fingerprint is invalid")
        root = self.data_root
        if not self._safe_directory(root):
            raise BacktestRequestError("local candle cache is unavailable")
        matches = []
        for path in root.iterdir():
            if path.suffix.casefold() != ".json" or not self._safe_file(path):
                continue
            before = path.stat()
            if before.st_size <= 0 or before.st_size > MAX_DATASET_BYTES:
                continue
            try:
                content = path.read_bytes()
                after = path.stat()
            except OSError:
                continue
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                continue
            if hashlib.sha256(content).hexdigest() == digest:
                matches.append((path, content, after))
        if len(matches) != 1:
            raise BacktestRequestError("selected dataset is missing, changed, or ambiguous")
        path, content, observed = matches[0]
        if not self._safe_file(path):
            raise BacktestRequestError("selected dataset is no longer a regular file")
        parsed = self._parse_dataset_content(path, content, digest, observed.st_size)
        # Optional timing-provenance sidecar (Class A archive imports):
        # named after the published dataset file, validated strictly;
        # absent/invalid sidecars never upgrade the classification.
        sidecar = path.with_name(path.stem + ".provenance.json")
        if self._safe_file(sidecar):
            try:
                record = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                record = None
            if isinstance(record, dict) and re.fullmatch(
                    r"sha256:[0-9a-f]{64}", str(record.get("archive_reference", ""))):
                parsed["timing_provenance"] = record
        return parsed

    def verify_runtime_dataset_admission(self, dataset_sha256, *,
                                         start_timestamp=None,
                                         end_timestamp_exclusive=None):
        """Public service check for scheduler/cache paths before data reuse."""
        dataset = self._read_dataset(dataset_sha256)
        return self._require_runtime_dataset_admission(
            dataset, start_timestamp=start_timestamp,
            end_timestamp_exclusive=end_timestamp_exclusive,
        )

    def _require_runtime_dataset_admission(self, dataset, *,
                                           start_timestamp=None,
                                           end_timestamp_exclusive=None):
        """Fail closed for Class A datasets in synchronous research paths."""
        from core.research.strategy_lab import classify_timing_class

        provenance = dataset.get("timing_provenance") or {}
        if classify_timing_class(provenance) != "CLASS_A_POINT_IN_TIME_VERIFIED":
            return None
        from data.candle_builder import TIMEFRAME_SECONDS

        timeframe = dataset["timeframe"]
        step = TIMEFRAME_SECONDS[timeframe]
        start_timestamp = (dataset["timestamps"][0] if start_timestamp is None
                           else start_timestamp)
        end_timestamp_exclusive = (
            dataset["timestamps"][-1] + step
            if end_timestamp_exclusive is None else end_timestamp_exclusive)
        result = self._verify_current_runtime_admission(
            provenance.get("runtime_admission_id"),
            dataset_sha256=dataset["sha256"],
            symbol=dataset["symbol"],
            timeframe=timeframe,
            start_timestamp=start_timestamp,
            end_timestamp_exclusive=end_timestamp_exclusive,
        )
        if not result.get("valid"):
            raise BacktestRequestError(
                "runtime-derived research dataset requires a matching active admission: "
                + result.get("reason", "admission verification failed")
            )
        return result

    @staticmethod
    def _parse_dataset_content(path, content, digest, size_bytes):
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BacktestRequestError("selected dataset is not valid UTF-8 JSON") from exc
        if (not isinstance(payload, dict) or payload.get("schema_version") != DATASET_SCHEMA
                or not isinstance(payload.get("raw"), list)):
            raise BacktestRequestError("selected dataset schema is unsupported")
        rows = payload["raw"]
        if not 2 <= len(rows) <= MAX_DATASET_ROWS:
            raise BacktestRequestError("selected dataset row count is outside the supported range")
        symbol = payload.get("symbol")
        timeframe = payload.get("timeframe")
        from data.candle_builder import TIMEFRAME_SECONDS
        if (not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", symbol)
                or not isinstance(timeframe, str)
                or timeframe not in TIMEFRAME_SECONDS):
            raise BacktestRequestError("dataset instrument metadata is invalid")

        normalized = []
        for row in rows:
            if not isinstance(row, dict):
                raise BacktestRequestError("dataset contains a malformed candle row")
            normalized.append(_normalize_epoch(row.get("time")))
        if len(set(normalized)) != len(normalized):
            raise BacktestRequestError("dataset contains duplicate timestamps")
        ascending = all(a < b for a, b in zip(normalized, normalized[1:]))
        descending = all(a > b for a, b in zip(normalized, normalized[1:]))
        if not ascending and not descending:
            raise BacktestRequestError("dataset timestamps must have a consistent order")
        source_order = "ASCENDING" if ascending else "DESCENDING"
        if descending:
            # Preserve the original bytes and digest. Only the replay view is
            # reversed so the backtester always receives chronological bars.
            normalized.reverse()
            payload = {**payload, "raw": list(reversed(rows))}
        expected_seconds = TIMEFRAME_SECONDS[timeframe]
        gap_interval_count = 0
        estimated_missing_candles = 0
        for earlier, later in zip(normalized, normalized[1:]):
            delta = later - earlier
            if delta != expected_seconds:
                gap_interval_count += 1
                if delta > expected_seconds:
                    estimated_missing_candles += delta // expected_seconds - 1
        misaligned_timestamps = sum(
            1 for stamp in normalized if stamp % expected_seconds)
        return {
            "path": path,
            "payload": payload,
            "source_order": source_order,
            "content": content,
            "size_bytes": size_bytes,
            "sha256": digest,
            "timestamps": normalized,
            "symbol": symbol,
            "timeframe": timeframe,
            "gap_interval_count": gap_interval_count,
            "estimated_missing_candles": estimated_missing_candles,
            "misaligned_timestamps": misaligned_timestamps,
        }

    def import_dataset(self, raw_json):
        """Validate and atomically add a user-selected local candle dataset.

        The dashboard passes the selected file's JSON text, never a filesystem
        path. Original UTF-8 bytes receive a content-derived name; existing
        datasets are never overwritten.
        """
        if not isinstance(raw_json, str):
            raise BacktestRequestError("dataset JSON text is required")
        try:
            content = raw_json.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise BacktestRequestError("dataset JSON text is not valid UTF-8") from exc
        if not content or len(content) > MAX_DATASET_BYTES:
            raise BacktestRequestError("dataset size is outside the supported range")
        digest = hashlib.sha256(content).hexdigest()
        def unique_object(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("duplicate JSON key")
                value[key] = item
            return value

        def reject_constant(token):
            raise ValueError("non-finite JSON number: " + token)

        try:
            payload = json.loads(
                content.decode("utf-8"), object_pairs_hook=unique_object,
                parse_constant=reject_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise BacktestRequestError("dataset is not strict UTF-8 JSON") from exc
        if not isinstance(payload, dict):
            raise BacktestRequestError("dataset must be a JSON object")
        root = self.data_root
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BacktestRequestError("local candle cache cannot be created") from exc
        if not self._safe_directory(root):
            raise BacktestRequestError("local candle cache is unavailable")

        # Detect byte-identical existing records before publishing. Multiple
        # copies are ambiguous and are preserved for operator investigation.
        matching = []
        try:
            candidates = tuple(root.iterdir())
        except OSError as exc:
            raise BacktestRequestError("local candle cache cannot be read") from exc
        for path in candidates:
            if path.suffix.casefold() != ".json" or not self._safe_file(path):
                continue
            try:
                if path.stat().st_size <= MAX_DATASET_BYTES and hashlib.sha256(
                        path.read_bytes()).hexdigest() == digest:
                    matching.append(path)
            except OSError:
                continue
        if len(matching) > 1:
            raise BacktestRequestError("identical dataset copies are ambiguous; none were changed")
        if matching:
            existing = self._read_dataset(digest)
            return self._dataset_import_metadata(existing, already_present=True)

        destination = root / ("dataset-" + digest + ".json")
        parsed = self._parse_dataset_content(destination, content, digest, len(content))
        fd, temp_name = tempfile.mkstemp(prefix=".quantengine-dataset-", suffix=".tmp",
                                         dir=str(root))
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temp_name, destination)
            except FileExistsError:
                existing = self._read_dataset(digest)
                return self._dataset_import_metadata(existing, already_present=True)
            except OSError as exc:
                raise BacktestRequestError("dataset could not be safely published") from exc
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
        return self._dataset_import_metadata(parsed, already_present=False)

    def import_terminal_archive(self, archive_json):
        """Import a verified market-candles/1 archive as a service dataset.

        The archive payload is fully re-validated (contract version,
        reference hash, per-candle schema, single identity, closed
        provider candles only) before conversion to the service's
        gate-a-raw-v1 cache format. The archive reference and timing
        provenance are persisted in a sidecar so later jobs stamp the
        correct data timing class instead of the cache default.
        """
        if not isinstance(archive_json, str):
            raise BacktestRequestError("terminal archive JSON text is required")
        try:
            content = archive_json.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise BacktestRequestError("terminal archive JSON text is not valid UTF-8") from exc
        if not content or len(content) > MAX_DATASET_BYTES:
            raise BacktestRequestError("terminal archive size is outside the supported range")
        try:
            payload = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BacktestRequestError("terminal archive is not valid UTF-8 JSON") from exc
        from data.market_terminal import (
            CONTRACT_VERSION, dataset_reference, merge_candles, normalize_candle,
        )

        if not isinstance(payload, dict) \
                or payload.get("contract_version") != CONTRACT_VERSION \
                or not isinstance(payload.get("candles"), list) \
                or not payload["candles"]:
            raise BacktestRequestError("terminal archive payload is unsupported")
        reference = payload.get("reference")
        candles = []
        provenance_keys = set()
        for row in payload["candles"]:
            if not isinstance(row, dict):
                raise BacktestRequestError("terminal archive contains a malformed candle")
            try:
                candle = normalize_candle(
                    row, symbol=row["symbol"], timeframe=row["timeframe"],
                    source=row["source"], provider=row["provider"],
                    received_at=row["received_at"], closed=row["closed"],
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise BacktestRequestError("terminal archive candle is invalid") from exc
            if not candle.closed or candle.source == "SYNTHETIC_TEST" \
                    or candle.volume is None:
                raise BacktestRequestError(
                    "terminal archive must contain closed provider candles with volume")
            provenance_keys.add((candle.symbol, candle.timeframe, candle.provider))
            candles.append(candle)
        if len(provenance_keys) != 1:
            raise BacktestRequestError("terminal archive mixes candle identities")
        merged = merge_candles(candles)
        if merged != tuple(candles) or dataset_reference(merged) != reference:
            raise BacktestRequestError("terminal archive reference does not match content")
        symbol, timeframe, provider = next(iter(provenance_keys))
        converted = {
            "schema_version": DATASET_SCHEMA,
            "symbol": symbol,
            "timeframe": timeframe,
            "raw": [
                {"time": c.timestamp, "open": c.open, "high": c.high,
                 "low": c.low, "close": c.close, "volume": c.volume}
                for c in merged
            ],
        }
        imported = self.import_dataset(
            json.dumps(converted, separators=(",", ":"), allow_nan=False)
        )
        sidecar = {
            "timing_class": "CLASS_A_POINT_IN_TIME_VERIFIED",
            "publication_evidence": True,
            "archive_reference": reference,
            "archive_sha256": hashlib.sha256(content).hexdigest(),
            "source": "LIVE_PROVIDER",
            "provider": provider,
            "symbol": symbol,
            "timeframe": timeframe,
        }
        sidecar_path = self.data_root / (
            Path(imported["name"]).stem + ".provenance.json"
        )
        encoded = json.dumps(sidecar, sort_keys=True, separators=(",", ":"),
                             allow_nan=False) + "\n"
        try:
            if sidecar_path.exists():
                if sidecar_path.read_text(encoding="utf-8") != encoded:
                    raise BacktestRequestError(
                        "timing provenance sidecar conflicts with the archive")
            else:
                fd, temp_name = tempfile.mkstemp(
                    prefix=".quantengine-provenance-", suffix=".tmp",
                    dir=str(self.data_root))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        stream.write(encoded)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.link(temp_name, sidecar_path)
                except FileExistsError:
                    pass
                finally:
                    try:
                        os.unlink(temp_name)
                    except FileNotFoundError:
                        pass
        except OSError as exc:
            raise BacktestRequestError("timing provenance could not be persisted") from exc
        return {**imported, "timing_class": sidecar["timing_class"],
                "archive_reference": reference}

    @staticmethod
    def _provenance_label(dataset_status):
        """Map a local dataset status onto the five-label vocabulary."""
        return ("UNVERIFIED" if dataset_status == "UNVERIFIED_LOCAL_CACHE"
                else "MISSING")

    @staticmethod
    def _dataset_import_metadata(dataset, *, already_present):
        return {
            "name": dataset["path"].name,
            "sha256": dataset["sha256"],
            "symbol": dataset["symbol"],
            "timeframe": dataset["timeframe"],
            "rows_declared": len(dataset["timestamps"]),
            "source_order": dataset["source_order"],
            "first_timestamp": dataset["timestamps"][0],
            "last_timestamp": dataset["timestamps"][-1],
            "size_bytes": dataset["size_bytes"],
            "gap_interval_count": dataset.get("gap_interval_count", 0),
            "estimated_missing_candles": dataset.get("estimated_missing_candles", 0),
            "misaligned_timestamps": dataset.get("misaligned_timestamps", 0),
            "status": "UNVERIFIED_LOCAL_CACHE",
            "provenance_label": "UNVERIFIED",
            "already_present": already_present,
        }

    def _load_state(self):
        if not self._state_path.exists():
            return
        try:
            if not self._safe_file(self._state_path) or self._state_path.stat().st_size > 2 * 1024 * 1024:
                return
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            jobs = raw.get("jobs") if isinstance(raw, dict) else None
            if (not isinstance(raw, dict)
                    or raw.get("schema") != "quantengine.diagnostic-backtests.v1"
                    or not isinstance(jobs, list)):
                return
            for job in jobs[-MAX_JOB_HISTORY:]:
                if not isinstance(job, dict) or not isinstance(job.get("job_id"), str):
                    continue
                try:
                    UUID(job["job_id"])
                except ValueError:
                    continue
                if job.get("status") == "RUNNING":
                    if not self._recover_atomic_result_artifact(job):
                        job["status"] = "INTERRUPTED"
                        job["failure_code"] = "process_restarted_before_completion"
                        job["updated_at"] = _utc_now()
                self._jobs[job["job_id"]] = job
            self._save_state()
        except (OSError, UnicodeError, ValueError, TypeError):
            # A malformed history file is not trusted or overwritten.
            self._jobs = {}

    def _recover_atomic_result_artifact(self, job):
        """Reconcile a committed result whose job-state write was interrupted."""
        try:
            canonical = str(UUID(job["job_id"]))
            path = self._results_root / (canonical + ".json")
            if not self._safe_file(path) or path.stat().st_size > MAX_RESULT_BYTES:
                return False
            encoded = path.read_bytes()
            result = json.loads(encoded.decode("utf-8"))
        except (KeyError, OSError, UnicodeError, ValueError, TypeError):
            return False
        metrics = result.get("metrics") if isinstance(result, dict) else None
        if (not isinstance(result, dict)
                or result.get("schema") != RESULT_SCHEMA
                or result.get("job_id") != canonical
                or result.get("classification") != job.get("classification", RESULT_CLASSIFICATION)
                or result.get("run_configuration") != self._run_configuration(job)
                or not isinstance(metrics, dict)
                or any(isinstance(value, (int, float)) and not isinstance(value, bool)
                       and not math.isfinite(float(value)) for value in metrics.values())
                or not isinstance(result.get("trades"), list)
                or not isinstance(result.get("equity_curve"), list)
                or not isinstance(result.get("detail_available"), bool)
                or (result.get("analysis_type") == "ROLLING_WALK_FORWARD_DIAGNOSTIC"
                    and not isinstance(result.get("folds"), list))
                or (result.get("analysis_type") == "COUNTERFACTUAL_CAMPAIGN_DIAGNOSTIC"
                    and not isinstance(result.get("outcomes"), list))):
            return False
        job.update({
            "status": "COMPLETED",
            "progress_state": "RESULT_RECOVERED_AFTER_RESTART",
            "metrics": metrics,
            "detail_available": result["detail_available"],
            "experiment_id": result.get("experiment_id"),
            "variation_fingerprint": result.get(
                "variation_fingerprint", job.get("variation_fingerprint")
            ),
            "result_sha256": hashlib.sha256(encoded).hexdigest(),
            "completed_at": _utc_now(),
            "updated_at": _utc_now(),
            "recovery_note": "atomic result artifact matched the captured job configuration",
        })
        job.pop("failure_code", None)
        return True

    def _save_state(self):
        self.state_root.mkdir(parents=True, exist_ok=True)
        payload = {"schema": "quantengine.diagnostic-backtests.v1",
                   "jobs": list(self._jobs.values())[-MAX_JOB_HISTORY:]}
        fd, temp_name = tempfile.mkstemp(prefix="backtest-", suffix=".tmp",
                                         dir=str(self.state_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, sort_keys=True, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self._state_path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
        try:
            self._progress_cond.notify_all()
        except RuntimeError:
            pass

    @staticmethod
    def _configuration_name(value):
        if not isinstance(value, str):
            raise BacktestRequestError("configuration name is required")
        name = value.strip()
        if (not name or len(name) > 80
                or any(ord(character) < 32 or ord(character) == 127
                       for character in name)):
            raise BacktestRequestError("configuration name is invalid")
        return name

    @staticmethod
    def _valid_configuration_record(value):
        if not isinstance(value, dict):
            return False
        try:
            canonical_id = str(UUID(value.get("configuration_id", "")))
        except (TypeError, ValueError, AttributeError):
            return False
        return (
            canonical_id == value.get("configuration_id")
            and isinstance(value.get("name"), str)
            and 1 <= len(value["name"]) <= 80
            and isinstance(value.get("strategy_id"), str)
            and re.fullmatch(r"strat_[0-9a-f]{32}", value["strategy_id"]) is not None
            and isinstance(value.get("strategy_version"), str)
            and bool(value["strategy_version"])
            and isinstance(value.get("policy_version"), int)
            and not isinstance(value.get("policy_version"), bool)
            and value["policy_version"] >= 1
            and isinstance(value.get("selected_rr"), str)
            and re.fullmatch(r"0\.5:(?:[1-9]|1[0-9]|20)", value["selected_rr"]) is not None
            and isinstance(value.get("dataset_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", value["dataset_sha256"]) is not None
            and isinstance(value.get("dataset_name"), str)
            and isinstance(value.get("symbol"), str)
            and isinstance(value.get("timeframe"), str)
            and isinstance(value.get("start_timestamp"), int)
            and not isinstance(value.get("start_timestamp"), bool)
            and isinstance(value.get("end_timestamp_exclusive"), int)
            and not isinstance(value.get("end_timestamp_exclusive"), bool)
            and 0 < value["start_timestamp"] < value["end_timestamp_exclusive"]
            and isinstance(value.get("created_at"), str)
            and bool(value["created_at"])
            and isinstance(value.get("updated_at"), str)
            and bool(value["updated_at"])
            and value.get("classification") == RESULT_CLASSIFICATION
        )

    def _load_configurations(self):
        path = self._configurations_path
        if not path.exists():
            return
        try:
            if not self._safe_file(path) or path.stat().st_size > 1024 * 1024:
                raise ValueError("saved configuration file is unsafe or oversized")
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows = raw.get("configurations") if isinstance(raw, dict) else None
            if (not isinstance(raw, dict) or raw.get("schema") != CONFIGURATION_SCHEMA
                    or not isinstance(rows, list)
                    or len(rows) > MAX_SAVED_CONFIGURATIONS
                    or any(not self._valid_configuration_record(row) for row in rows)):
                raise ValueError("saved configuration file has an unsupported shape")
            ids = [row["configuration_id"] for row in rows]
            names = [row["name"].casefold() for row in rows]
            if len(ids) != len(set(ids)) or len(names) != len(set(names)):
                raise ValueError("saved configuration file contains duplicate records")
            self._configurations = {row["configuration_id"]: row for row in rows}
        except (OSError, UnicodeError, ValueError, TypeError):
            # Preserve ambiguous/corrupt history and block writes rather than
            # silently resetting or replacing the operator's saved records.
            self._configurations_unavailable = True

    def _save_configurations(self):
        if self._configurations_unavailable:
            raise BacktestRequestError("saved configurations are unavailable for safe update")
        self.state_root.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": CONFIGURATION_SCHEMA,
            "configurations": list(self._configurations.values()),
        }
        fd, temp_name = tempfile.mkstemp(prefix="configurations-", suffix=".tmp",
                                         dir=str(self.state_root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, sort_keys=True, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self._configurations_path)
        except OSError as exc:
            raise BacktestRequestError("saved configuration could not be persisted") from exc
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def saved_configurations(self):
        with self._lock:
            if self._configurations_unavailable:
                raise BacktestRequestError("saved configurations are unavailable")
            rows = sorted(
                self._configurations.values(),
                key=lambda row: (row.get("updated_at", ""), row["configuration_id"]),
                reverse=True,
            )
            return [self._public(row) for row in rows]

    def save_configuration(self, *, name, strategy_id, dataset_sha256,
                           start_timestamp, end_timestamp):
        name = self._configuration_name(name)
        if (isinstance(start_timestamp, bool) or not isinstance(start_timestamp, int)
                or isinstance(end_timestamp, bool) or not isinstance(end_timestamp, int)
                or start_timestamp <= 0 or end_timestamp <= start_timestamp):
            raise BacktestRequestError("UTC date window is invalid")
        self._require_executable_strategy(strategy_id)
        manager = self._manager()
        manager_lock = getattr(manager, "_lock", None)
        if manager_lock is None:
            raise BacktestPolicyUnavailable("active policy authority cannot be locked")
        with manager_lock:
            policy, definition = self._validate_policy(strategy_id)
            dataset = self._read_dataset(dataset_sha256)
            if sum(start_timestamp <= stamp < end_timestamp
                   for stamp in dataset["timestamps"]) < 2:
                raise BacktestRequestError(
                    "saved date window must contain at least two dataset candles"
                )
            record = {
                "configuration_id": str(uuid4()),
                "name": name,
                "classification": RESULT_CLASSIFICATION,
                "strategy_id": strategy_id,
                "strategy_version": str(getattr(definition, "strategy_version", "")),
                "policy_version": definition.policy_version,
                "metadata_version": getattr(definition, "metadata_version", 1),
                "selected_rr": "0.5:%d" % policy.rr_denominator,
                "dataset_sha256": dataset_sha256,
                "dataset_name": dataset["path"].name,
                "symbol": dataset["symbol"],
                "timeframe": dataset["timeframe"],
                "start_timestamp": start_timestamp,
                "end_timestamp_exclusive": end_timestamp,
                "created_at": _utc_now(),
                "updated_at": _utc_now(),
            }
        with self._lock:
            if self._configurations_unavailable:
                raise BacktestRequestError("saved configurations are unavailable for safe update")
            if len(self._configurations) >= MAX_SAVED_CONFIGURATIONS:
                raise BacktestRequestError("saved configuration limit reached")
            if any(item["name"].casefold() == name.casefold()
                   for item in self._configurations.values()):
                raise BacktestRequestError("a saved configuration already uses this name")
            self._configurations[record["configuration_id"]] = record
            try:
                self._save_configurations()
            except Exception:
                self._configurations.pop(record["configuration_id"], None)
                raise
            return self._public(record)

    def delete_configuration(self, configuration_id):
        try:
            canonical = str(UUID(str(configuration_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("configuration identifier is invalid") from exc
        with self._lock:
            if self._configurations_unavailable:
                raise BacktestRequestError("saved configurations are unavailable for safe update")
            record = self._configurations.pop(canonical, None)
            if record is None:
                raise BacktestRequestError("saved configuration was not found")
            try:
                self._save_configurations()
            except Exception:
                self._configurations[canonical] = record
                raise
            return {"configuration_id": canonical, "deleted": True}

    def submit_configuration(self, configuration_id, *, priority=0):
        try:
            canonical = str(UUID(str(configuration_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("configuration identifier is invalid") from exc
        with self._lock:
            if self._configurations_unavailable:
                raise BacktestRequestError("saved configurations are unavailable")
            record = self._configurations.get(canonical)
            if record is None:
                raise BacktestRequestError("saved configuration was not found")
            record = self._public(record)
        return self.submit(
            strategy_id=record["strategy_id"],
            dataset_sha256=record["dataset_sha256"],
            start_timestamp=record["start_timestamp"],
            end_timestamp=record["end_timestamp_exclusive"],
            expected_strategy_version=record["strategy_version"],
            expected_policy_version=record["policy_version"],
            expected_selected_rr=record["selected_rr"],
            priority=priority,
        )

    @staticmethod
    def _public(job):
        return json.loads(json.dumps(job))

    def recent(self):
        with self._lock:
            rows = sorted(self._jobs.values(), key=lambda row: row.get("created_at", ""),
                          reverse=True)
            return [self._public(row) for row in rows[:MAX_JOB_HISTORY]]

    def list_datasets(self, symbol=None):
        """Bounded metadata listing of local candle-catalog datasets."""
        root = self.data_root
        if not self._safe_directory(root):
            return []
        out = []
        try:
            candidates = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            return []
        for path in candidates:
            if len(out) >= 200:
                break
            if path.suffix.casefold() != ".json" or path.name.endswith(".provenance.json") \
                    or not self._safe_file(path):
                continue
            try:
                content = path.read_bytes()
                if not content or len(content) > MAX_DATASET_BYTES:
                    continue
                digest = hashlib.sha256(content).hexdigest()
                parsed = self._parse_dataset_content(path, content, digest, len(content))
            except Exception:
                continue
            if symbol is not None and parsed["symbol"] != symbol:
                continue
            timing = parsed.get("timing_provenance") or {}
            if not timing:
                # Same optional timing sidecar the submit path honours,
                # so catalog/scheduler classification matches execution
                # classification (e.g. CLASS_C for derived datasets).
                sidecar = path.with_name(path.stem + ".provenance.json")
                if self._safe_file(sidecar):
                    try:
                        record = json.loads(sidecar.read_text(encoding="utf-8"))
                    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                        record = None
                    if isinstance(record, dict) and re.fullmatch(
                            r"sha256:[0-9a-f]{64}",
                            str(record.get("archive_reference", ""))):
                        timing = record
            from core.research.strategy_lab import classify_timing_class
            timing_class = classify_timing_class(timing)
            if timing_class == "CLASS_UNKNOWN":
                timing_class = "CLASS_B_HISTORICAL_FINALIZED"
            runtime_admission_status = None
            runtime_admission_reason = None
            runtime_admission_id = timing.get("runtime_admission_id")
            if timing_class == "CLASS_A_POINT_IN_TIME_VERIFIED":
                try:
                    from data.candle_builder import TIMEFRAME_SECONDS
                    step = TIMEFRAME_SECONDS[parsed["timeframe"]]
                    verified = self._runtime_admission_store.verify(
                        runtime_admission_id,
                        dataset_sha256=parsed["sha256"],
                        symbol=parsed["symbol"],
                        timeframe=parsed["timeframe"],
                        start_timestamp=parsed["timestamps"][0],
                        end_timestamp_exclusive=parsed["timestamps"][-1] + step,
                    )
                    runtime_admission_status = (
                        "ADMITTED_FOR_RESEARCH" if verified.get("valid") else
                        "EXPIRED" if verified.get("reason") == "admission has expired" else
                        "REVOKED" if verified.get("reason") == "admission was revoked" else
                        "BLOCKED")
                    runtime_admission_reason = verified.get("reason")
                except Exception as exc:
                    runtime_admission_status = "UNAVAILABLE"
                    runtime_admission_reason = type(exc).__name__
            out.append({
                "sha256": parsed["sha256"],
                "name": path.name,
                "symbol": parsed["symbol"],
                "timeframe": parsed["timeframe"],
                "rows": len(parsed["timestamps"]),
                "first_timestamp": parsed["timestamps"][0],
                "last_timestamp": parsed["timestamps"][-1],
                "source_order": parsed.get("source_order"),
                "gap_interval_count": parsed.get("gap_interval_count", 0),
                "estimated_missing_candles": parsed.get("estimated_missing_candles", 0),
                "misaligned_timestamps": parsed.get("misaligned_timestamps", 0),
                "data_timing_class": timing_class,
                "archive_reference": timing.get("archive_reference"),
                "runtime_admission_id": runtime_admission_id,
                "runtime_admission_status": runtime_admission_status,
                "runtime_admission_reason": runtime_admission_reason,
            })
        return out

    def job_history(self, *, offset=0, limit=100, search=""):
        """Return paged current and archived jobs without dropping old records."""
        if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
                or isinstance(limit, bool) or not isinstance(limit, int)
                or not 1 <= limit <= MAX_JOB_HISTORY_PAGE
                or not isinstance(search, str) or len(search) > 200):
            raise BacktestRequestError("job history pagination is invalid")
        with self._lock:
            rows_by_id = {job_id: self._public(job)
                          for job_id, job in self._jobs.items()}
            unavailable = []
            root = self._job_archive_root
            if root.exists() or root.is_symlink():
                if not self._safe_directory(root):
                    return {"jobs": [], "offset": offset, "limit": limit,
                            "total": 0, "unavailable": [{
                                "reason": "ARCHIVE_ROOT_UNAVAILABLE",
                            }]}
                for path in root.glob("*.json"):
                    try:
                        job_id = str(UUID(path.stem))
                        archived = self._read_archived_job(job_id)
                        if archived is None:
                            raise BacktestRequestError("archive content is unavailable")
                        rows_by_id[job_id] = archived
                    except (ValueError, OSError, BacktestRequestError) as exc:
                        unavailable.append({
                            "file_name": path.name,
                            "reason": "ARCHIVED_JOB_INTEGRITY_FAILURE",
                            "error_type": type(exc).__name__,
                        })
            rows = sorted(rows_by_id.values(),
                          key=lambda row: (str(row.get("created_at", "")),
                                           str(row.get("job_id", ""))),
                          reverse=True)
            archive_total = len(rows)
            needle = search.strip().casefold()
            if needle:
                fields = ("job_id", "status", "job_kind", "analysis_type",
                          "strategy_id",
                          "symbol", "timeframe", "dataset_sha256",
                          "failure_code", "campaign_id", "hypothesis_id")
                rows = [row for row in rows
                        if any(needle in str(row.get(key, "")).casefold()
                               for key in fields)]
            return {"jobs": rows[offset:offset + limit], "offset": offset,
                    "limit": limit, "total": len(rows),
                    "archive_total": archive_total, "search": search,
                    "unavailable": unavailable}

    def _all_job_history(self, *, search=""):
        """Load complete integrity-checked history for internal research views."""
        first = self.job_history(offset=0, limit=MAX_JOB_HISTORY_PAGE, search=search)
        if first.get("unavailable"):
            raise BacktestRequestError("archived research job history is unavailable")
        rows = list(first.get("jobs", []))
        total = first.get("total", len(rows))
        offset = len(rows)
        while offset < total:
            page = self.job_history(offset=offset, limit=MAX_JOB_HISTORY_PAGE,
                                    search=search)
            if page.get("unavailable"):
                raise BacktestRequestError("archived research job history is unavailable")
            next_rows = page.get("jobs", [])
            if not next_rows:
                raise BacktestRequestError("archived research job history is incomplete")
            rows.extend(next_rows)
            offset += len(next_rows)
        return rows

    def _archive_job(self, job):
        """Publish immutable metadata for a terminal job before live-state eviction."""
        job_id = str(UUID(str(job.get("job_id"))))
        self._job_archive_root.mkdir(parents=True, exist_ok=True)
        if not self._safe_directory(self._job_archive_root):
            raise BacktestRequestError("diagnostic job archive is unavailable")
        clean_job = self._public(job)
        job_bytes = json.dumps(clean_job, sort_keys=True, separators=(",", ":"),
                               allow_nan=False).encode("utf-8")
        stored = {"schema": "quantengine.diagnostic-job-archive.v1",
                  "job_sha256": hashlib.sha256(job_bytes).hexdigest(),
                  "job": clean_job}
        encoded = (json.dumps(stored, sort_keys=True, separators=(",", ":"),
                              allow_nan=False) + "\n").encode("utf-8")
        if len(encoded) > MAX_ARCHIVED_JOB_BYTES:
            raise BacktestRequestError("diagnostic job archive record exceeds the supported size")
        destination = self._job_archive_root / (job_id + ".json")
        if destination.exists():
            existing = self._read_archived_job(job_id)
            if existing != clean_job:
                raise BacktestRequestError("archived diagnostic job conflicts with saved content")
            return
        fd, temp_name = tempfile.mkstemp(prefix="job-archive-", suffix=".tmp",
                                         dir=str(self._job_archive_root))
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temp_name, destination)
            except FileExistsError:
                existing = self._read_archived_job(job_id)
                if existing != clean_job:
                    raise BacktestRequestError(
                        "archived diagnostic job conflicts with saved content"
                    )
        except OSError as exc:
            raise BacktestRequestError("diagnostic job could not be archived safely") from exc
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def _read_archived_job(self, job_id):
        path = self._job_archive_root / (str(UUID(str(job_id))) + ".json")
        if (not self._safe_directory(self._job_archive_root)
                or not self._safe_file(path)):
            return None
        try:
            if path.stat().st_size > MAX_ARCHIVED_JOB_BYTES:
                return None
            stored = json.loads(path.read_text(encoding="utf-8"))
            job = stored.get("job") if isinstance(stored, dict) else None
            encoded = json.dumps(job, sort_keys=True, separators=(",", ":"),
                                 allow_nan=False).encode("utf-8")
        except (OSError, UnicodeError, ValueError, TypeError, AttributeError):
            return None
        if (not isinstance(stored, dict)
                or set(stored) != {"schema", "job_sha256", "job"}
                or stored.get("schema") != "quantengine.diagnostic-job-archive.v1"
                or not isinstance(job, dict)
                or job.get("job_id") != str(UUID(str(job_id)))
                or stored.get("job_sha256") != hashlib.sha256(encoded).hexdigest()):
            return None
        return self._public(job)

    def get(self, job_id):
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError):
            return None
        with self._lock:
            job = self._jobs.get(canonical)
            if job is not None:
                return self._public(job)
            return self._read_archived_job(canonical)

    def get_results(self, job_id):
        """Load a completed replay's bounded trade/equity detail artifact."""
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError):
            return None
        with self._lock:
            job = self._jobs.get(canonical)
            if job is None:
                job = self._read_archived_job(canonical)
            if (job is None or job.get("status") != "COMPLETED"
                    or not job.get("detail_available")):
                return None
            path = self._results_root / (canonical + ".json")
            if not self._safe_file(path):
                return None
            try:
                if path.stat().st_size > MAX_RESULT_BYTES:
                    return None
                encoded = path.read_bytes()
                if hashlib.sha256(encoded).hexdigest() != job.get("result_sha256"):
                    return None
                result = json.loads(encoded.decode("utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                return None
            if (not isinstance(result, dict)
                    or result.get("schema") != RESULT_SCHEMA
                    or result.get("job_id") != canonical
                    or result.get("classification") != job.get("classification", RESULT_CLASSIFICATION)
                    or not isinstance(result.get("trades"), list)
                    or not isinstance(result.get("equity_curve"), list)
                    or not isinstance(result.get("metrics"), dict)
                    or (result.get("economic_evidence") is not None
                        and not isinstance(result.get("economic_evidence"), dict))
                    or (result.get("analysis_type") == "ROLLING_WALK_FORWARD_DIAGNOSTIC"
                        and not isinstance(result.get("folds"), list))
                    or (result.get("analysis_type") == "COUNTERFACTUAL_CAMPAIGN_DIAGNOSTIC"
                        and not isinstance(result.get("outcomes"), list))):
                return None
            # New artifacts carry the configuration captured at execution.
            # Older artifacts can only be associated with their job record.
            expected = self._run_configuration(job)
            embedded = result.get("run_configuration")
            if embedded is not None and embedded != expected:
                return None
            result["run_configuration"] = expected
            result["configuration_binding"] = (
                "ARTIFACT_AND_JOB" if embedded is not None else "LEGACY_JOB_ONLY"
            )
            result["reproducibility"] = {
                "status": "PARTIAL_CONFIGURATION_DATASET_AND_DECLARED_ENVIRONMENT",
                "config_fingerprint": job.get("config_fingerprint"),
                "output_fingerprint": result.get("output_fingerprint")
                    or job.get("output_fingerprint"),
                "data_timing_class": job.get("data_timing_class"),
                "not_established": [
                    "provider authenticity",
                    "complete source-tree revision identity beyond the recorded on-disk file fingerprints",
                    "installed dependency versions and complete runtime environment pinning",
                ],
            }
            return self._public(result)

    def _robustness_evidence_from_validation(self, saved_candidate,
                                             latest_validation):
        """Build ranking robustness evidence from a saved suite report.

        Descriptive wiring only: outcome independence stays as recorded
        (NOT_CERTIFIED for current diagnostics), so ranking still refuses
        composite scoring — with specific reasons instead of a generic
        missing-evidence rejection. Never upgrades certification.
        """
        if not saved_candidate or not latest_validation:
            return None
        try:
            report_sha = latest_validation["metrics"]["validation_report_sha256"]
            report = self.read_research_report(report_sha)
        except Exception:
            return None
        if not isinstance(report, dict):
            return None

        def finite(value):
            return (isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and math.isfinite(float(value)))

        def pick(metrics, keys):
            if not isinstance(metrics, dict):
                return None
            for key in keys:
                if finite(metrics.get(key)):
                    return float(metrics[key])
            return None

        periods = report.get("periods") or []
        oos_returns, oos_ids = [], []
        for period in periods:
            value = pick(period.get("candidate_metrics") or {},
                         ("net_profit", "total_R"))
            period_id = period.get("holdout_dataset_sha256")
            if value is not None and isinstance(period_id, str) and period_id:
                oos_returns.append(value)
                oos_ids.append(period_id)
        param_returns, param_ids = [], []
        neighbourhood = report.get("parameter_neighbourhood") or {}
        for entry in neighbourhood.get("neighbours") or []:
            if entry.get("role") == "SELECTED":
                continue
            total = 0.0
            seen = False
            for item in entry.get("periods") or []:
                value = pick(item.get("metrics") or {}, ("total_R", "net_profit"))
                if value is not None:
                    total += value
                    seen = True
            variation_id = entry.get("variation_id")
            if seen and isinstance(variation_id, str) and variation_id:
                param_returns.append(total)
                param_ids.append(variation_id)
        regime_totals = {}
        regime_order = []
        for period in periods:
            summary = period.get("descriptive_regime_summary") or {}
            for group in summary.get("groups") or []:
                label = group.get("label")
                if not isinstance(label, str) or label.startswith("UNAVAILABLE_"):
                    continue
                value = pick(group.get("candidate_metrics") or {},
                             ("total_R", "net_profit"))
                if value is None:
                    continue
                if label not in regime_totals:
                    regime_order.append(label)
                    regime_totals[label] = 0.0
                regime_totals[label] += value
        burdens = {}
        for period in periods:
            sensitivity = period.get("hypothetical_cost_sensitivity") or {}
            for scenario in sensitivity.get("scenarios") or []:
                burden = scenario.get(
                    "round_trip_cost_burden_R_per_settled_fill")
                value = pick(scenario.get("candidate") or {}, ("net_total_R",))
                if finite(burden) and value is not None:
                    burdens.setdefault(float(burden), []).append(value)
        cost_returns = []
        cost_ids = []
        for burden in sorted(burdens):
            values = burdens[burden]
            cost_returns.append(sum(values) / len(values))
            cost_ids.append("burden-%s" % burden)
        return {
            "dataset_sha256": saved_candidate.get("dataset_sha256"),
            "validation_report_sha256": report_sha,
            "outcome_independence": latest_validation["metrics"].get(
                "outcome_independence") or "NOT_CERTIFIED",
            "confirmatory_independence": False,
            "outcome_boundary_evidence_supplied": False,
            "selection_frozen_before_oos": False,
            "oos_net_returns": oos_returns,
            "oos_period_ids": oos_ids,
            "parameter_neighbourhood_returns": param_returns,
            "parameter_neighbourhood_ids": param_ids,
            "regime_returns": [regime_totals[label] for label in regime_order],
            "regime_ids": regime_order,
            "cost_sensitivity_returns": cost_returns,
            "cost_scenario_ids": cost_ids,
            "producer": "SERVICE_SUITE_DIAGNOSTIC_NOT_CERTIFIED",
        }

    def research_ranking(self, *, weights=None, min_trades=30):
        """Rank all persisted jobs and retain unscored failures for visibility."""
        from core.research.evaluation import rank_candidates
        saved_versions = self.research_candidates()
        candidates_by_job = {
            (item["job_id"], item["result_sha256"]): item
            for item in saved_versions if item.get("lineage_type") != "VALIDATION_VERSION"
        }
        validations_by_parent = {}
        for item in saved_versions:
            if item.get("lineage_type") == "VALIDATION_VERSION":
                validations_by_parent.setdefault(
                    item.get("parent_candidate_version_id"), []
                ).append(item)
        candidates = []
        for job in self._all_job_history():
            result = (self.get_results(job.get("job_id"))
                      if job.get("status") == "COMPLETED" else None)
            configuration = self._run_configuration(job)
            cohort_fields = {key: configuration.get(key) for key in (
                "analysis_type", "dataset_sha256", "start_timestamp",
                "end_timestamp_exclusive", "execution_assumptions", "environment_replay_source_sha256",
            )}
            cohort_id = hashlib.sha256(json.dumps(
                cohort_fields, sort_keys=True, separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")).hexdigest()
            saved_candidate = candidates_by_job.get(
                (job.get("job_id"), job.get("result_sha256")),
            )
            validation_versions = (validations_by_parent.get(
                saved_candidate.get("candidate_version_id"), [],
            ) if saved_candidate else [])
            validation_versions.sort(key=lambda item: (
                str(item.get("created_at", "")),
                str(item.get("candidate_version_id", "")),
            ))
            latest_validation = validation_versions[-1] if validation_versions else None
            candidates.append({
                "candidate_id": job["job_id"], "cohort_id": cohort_id,
                "metrics": (result.get("metrics") if isinstance(result, dict)
                            else job.get("metrics")),
                "trades": (result.get("trades") if isinstance(result, dict) else None),
                "equity_curve": (result.get("equity_curve")
                                 if isinstance(result, dict) else None),
                "source_result_sha256": job.get("result_sha256"),
                "execution_status": job.get("status", "UNKNOWN"),
                "failure_code": job.get("failure_code"),
                "configuration": configuration,
                "data_provenance": self._provenance_label(
                    job.get("dataset_status")),
                "robustness_evidence": (
                    result.get("robustness_evidence")
                    if isinstance(result, dict)
                    and isinstance(result.get("robustness_evidence"), dict)
                    else self._robustness_evidence_from_validation(
                        saved_candidate, latest_validation)),
                "validation_evidence": ({
                    "candidate_version_id": saved_candidate["candidate_version_id"],
                    "validation_version_id": latest_validation["candidate_version_id"],
                    "validation_report_sha256": latest_validation["metrics"].get(
                        "validation_report_sha256"),
                    "classification": latest_validation["metrics"].get(
                        "validation_classification"),
                    "outcome_independence": latest_validation["metrics"].get(
                        "outcome_independence"),
                    "period_count": latest_validation["metrics"].get("period_count"),
                } if latest_validation else {
                    "candidate_version_id": saved_candidate.get("candidate_version_id")
                    if saved_candidate else None,
                    "validation_version_id": None,
                    "validation_report_sha256": None,
                    "classification": "NOT_RUN",
                    "outcome_independence": "NOT_CERTIFIED",
                    "period_count": 0,
                }),
            })
        return rank_candidates(candidates, weights=weights, min_trades=min_trades)

    @staticmethod
    def _run_configuration(job):
        config = {key: job.get(key) for key in (
            "analysis_type", "job_kind", "walk_forward", "strategy_id", "strategy_version",
            "policy_version", "selected_rr", "dataset_sha256", "dataset_name",
            "dataset_status", "dataset_source_order", "symbol", "timeframe", "start_timestamp",
            "end_timestamp_exclusive", "created_at", "execution_assumptions",
            "execution_model", "campaign_id", "hypothesis_id", "variation_id",
            "variation_fingerprint", "opportunity_sha256", "opportunity_count",
            "experiment_configuration", "experiment_overrides",
            "pipeline_variant", "htf",
        )}
        environment = job.get("software_environment")
        if isinstance(environment, dict):
            config.update({"environment_" + key: value
                           for key, value in environment.items()})
        return config

    def _save_result_artifact(self, job_id, result, *, run_configuration):
        canonical = str(UUID(str(job_id)))
        self._results_root.mkdir(parents=True, exist_ok=True)
        if not self._safe_directory(self._results_root):
            raise OSError("diagnostic result directory is not a safe local directory")
        path = self._results_root / (canonical + ".json")
        if path.is_symlink():
            raise OSError("refusing to replace a linked diagnostic result")
        _htf_cfg = run_configuration.get("htf") if isinstance(run_configuration, dict) else None
        _gate_version = result.get("htf_gate_version") or (
            _htf_cfg.get("gate_version") if isinstance(_htf_cfg, dict) else None)
        _feature_schema = result.get("htf_feature_snapshot") or (
            _htf_cfg.get("feature_snapshot") if isinstance(_htf_cfg, dict) else None)
        _feature_vetoes = result.get("htf_feature_vetoes") or (
            _htf_cfg.get("feature_vetoes") if isinstance(_htf_cfg, dict) else None) or {}
        _feature_override = result.get("htf_feature_override") or (
            _htf_cfg.get("feature_override") if isinstance(_htf_cfg, dict) else None) or {}
        stored = {
            "schema": RESULT_SCHEMA,
            "job_id": canonical,
            "classification": result.get("classification", RESULT_CLASSIFICATION),
            "detail_available": bool(result.get("detail_available")),
            "metrics": result.get("metrics", {}),
            "economic_evidence": result.get("economic_evidence"),
            "trades": result.get("trades", []),
            "equity_curve": result.get("equity_curve", []),
            "analysis_type": result.get("analysis_type", "SINGLE_REPLAY_DIAGNOSTIC"),
            "experiment_id": result.get("experiment_id"),
            "variation_fingerprint": result.get("variation_fingerprint"),
            "folds": result.get("folds", []),
            "outcomes": result.get("outcomes", []),
            "opportunity_population": result.get("opportunity_population"),
            "limitations": result.get("limitations", []),
            "decision_ledger": result.get("decision_ledger"),
            "pipeline_variant": result.get("pipeline_variant"),
            "htf_timeframe": result.get("htf_timeframe"),
            "htf_gate_version": _gate_version,
            "htf_feature_snapshot": _feature_schema,
            "htf_feature_vetoes": _feature_vetoes,
            "htf_feature_override": _feature_override,
            "config_fingerprint": result.get("config_fingerprint"),
            "output_fingerprint": result.get("output_fingerprint"),
            "run_configuration": run_configuration,
        }
        payload = json.dumps(stored, sort_keys=True, separators=(",", ":"),
                             allow_nan=False) + "\n"
        encoded = payload.encode("utf-8")
        if len(encoded) > MAX_RESULT_BYTES:
            raise ValueError("diagnostic detail report exceeds the supported size")
        fd, temp_name = tempfile.mkstemp(prefix="result-", suffix=".tmp",
                                         dir=str(self._results_root))
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, path)
            return hashlib.sha256(encoded).hexdigest()
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass

    def _make_job_history_room_locked(self, *, additional=1, preserve=()):
        """Archive terminal jobs before bounding the hot in-memory index."""
        if (isinstance(additional, bool) or not isinstance(additional, int)
                or additional < 1):
            raise BacktestRequestError("job history admission count is invalid")
        preserve = set(preserve)
        while len(self._jobs) + additional > MAX_JOB_HISTORY:
            removable = next((key for key, value in self._jobs.items()
                              if key not in preserve and value.get("status") not in
                              {"PENDING", "RUNNING"}), None)
            if removable is None:
                raise BacktestRequestError(
                    "research job history is full of active jobs; no job was removed"
                )
            self._archive_job(self._jobs[removable])
            self._jobs.pop(removable)

    def submit(self, *, strategy_id, dataset_sha256, start_timestamp, end_timestamp,
               expected_strategy_version=None, expected_policy_version=None,
               expected_selected_rr=None, walk_forward=None, priority=0,
               retry_of=None, execution_cost_overrides=None, _force_new=False,
               pipeline_variant=None, htf_timeframe=None, htf_dataset_sha256=None,
               htf_feature_weights=None, htf_feature_vetoes=None,
               htf_feature_override=None):
        with self._holdout_lock:
            return self._submit(
                strategy_id=strategy_id, dataset_sha256=dataset_sha256,
                start_timestamp=start_timestamp, end_timestamp=end_timestamp,
                expected_strategy_version=expected_strategy_version,
                expected_policy_version=expected_policy_version,
                expected_selected_rr=expected_selected_rr,
                walk_forward=walk_forward, priority=priority,
                retry_of=retry_of,
                execution_cost_overrides=execution_cost_overrides,
                _force_new=_force_new,
                pipeline_variant=pipeline_variant,
                htf_timeframe=htf_timeframe,
                htf_dataset_sha256=htf_dataset_sha256,
                htf_feature_weights=htf_feature_weights,
                htf_feature_vetoes=htf_feature_vetoes,
                htf_feature_override=htf_feature_override,
            )

    def _submit(self, *, strategy_id, dataset_sha256, start_timestamp, end_timestamp,
                expected_strategy_version=None, expected_policy_version=None,
                expected_selected_rr=None, walk_forward=None, priority=0,
                retry_of=None, execution_cost_overrides=None, _force_new=False,
                pipeline_variant=None, htf_timeframe=None, htf_dataset_sha256=None,
                htf_feature_weights=None, htf_feature_vetoes=None,
                htf_feature_override=None):
        self._assert_research_inputs_not_reserved(dataset_sha256, None)
        if (isinstance(priority, bool) or not isinstance(priority, int)
                or not -10 <= priority <= 10):
            raise BacktestRequestError("job priority must be an integer from -10 through 10")
        if (isinstance(start_timestamp, bool) or not isinstance(start_timestamp, int)
                or isinstance(end_timestamp, bool) or not isinstance(end_timestamp, int)
                or start_timestamp <= 0 or end_timestamp <= start_timestamp):
            raise BacktestRequestError("UTC date window is invalid")
        self._require_executable_strategy(strategy_id)
        policy, definition = self._validate_policy(strategy_id)
        if (expected_strategy_version is not None
                and str(getattr(definition, "strategy_version", ""))
                    != expected_strategy_version):
            raise BacktestPolicyUnavailable("saved configuration strategy version changed")
        if (expected_policy_version is not None
                and definition.policy_version != expected_policy_version):
            raise BacktestPolicyUnavailable("saved configuration policy version changed")
        if (expected_selected_rr is not None
                and "0.5:%d" % policy.rr_denominator != expected_selected_rr):
            raise BacktestPolicyUnavailable("saved configuration selected target changed")
        dataset = self._read_dataset(dataset_sha256)
        variant = self._normalize_pipeline_variant(pipeline_variant)
        htf = self._normalize_htf(htf_timeframe, htf_dataset_sha256, dataset,
                                  feature_weights=htf_feature_weights,
                                  feature_vetoes=htf_feature_vetoes,
                                  feature_override=htf_feature_override)
        htf_runtime_admission = None
        if htf is not None and not htf.get("derived") and htf.get("dataset_sha256"):
            from core.research.strategy_lab import classify_timing_class
            htf_dataset = self._read_dataset(htf["dataset_sha256"])
            htf_provenance = htf_dataset.get("timing_provenance") or {}
            if classify_timing_class(htf_provenance) == "CLASS_A_POINT_IN_TIME_VERIFIED":
                htf_runtime_admission = self._verify_current_runtime_admission(
                    htf_provenance.get("runtime_admission_id"),
                    dataset_sha256=htf["dataset_sha256"],
                    symbol=htf_dataset["symbol"], timeframe=htf_dataset["timeframe"],
                    start_timestamp=start_timestamp,
                    end_timestamp_exclusive=end_timestamp,
                )
                if not htf_runtime_admission.get("valid"):
                    raise BacktestRequestError(
                        "runtime-derived higher-timeframe data requires a matching "
                        "active admission: " + htf_runtime_admission["reason"]
                    )
                htf["runtime_admission_id"] = htf_provenance.get(
                    "runtime_admission_id")
        execution_assumptions = self.research_execution_assumptions(
            execution_cost_overrides,
        )
        if not any(start_timestamp <= stamp < end_timestamp for stamp in dataset["timestamps"]):
            raise BacktestRequestError("selected date window contains no dataset candles")
        walk_forward_config = None
        if walk_forward is not None:
            if (not isinstance(walk_forward, dict)
                    or set(walk_forward) != {"train_bars", "test_bars", "step_bars"}):
                raise BacktestRequestError("walk-forward window settings are invalid")
            values = (walk_forward.get("train_bars"), walk_forward.get("test_bars"),
                      walk_forward.get("step_bars"))
            if any(isinstance(value, bool) or not isinstance(value, int)
                   or value < 1 or value > MAX_DATASET_ROWS for value in values):
                raise BacktestRequestError("walk-forward bar counts must be positive whole numbers")
            selected_count = sum(
                1 for stamp in dataset["timestamps"]
                if start_timestamp <= stamp < end_timestamp
            )
            train_bars, test_bars, step_bars = values
            available_after_first = selected_count - train_bars - test_bars
            fold_count = (available_after_first // step_bars + 1
                          if available_after_first >= 0 else 0)
            test_exposures = fold_count * test_bars
            if fold_count < 2:
                raise BacktestRequestError(
                    "the selected window must contain at least two complete test folds"
                )
            if (fold_count > MAX_WALK_FORWARD_FOLDS
                    or test_exposures > MAX_WALK_FORWARD_TEST_EXPOSURES):
                raise BacktestRequestError(
                    "walk-forward request exceeds the local fold or exposure limit"
                )
            walk_forward_config = {
                "train_bars": train_bars,
                "test_bars": test_bars,
                "step_bars": step_bars,
            }
        with self._lock:
            if self._closed:
                raise BacktestRequestError("diagnostic backtest service is stopping")
            from core.research.strategy_lab import (
                classify_timing_class, config_fingerprint,
            )

            software_environment = self._software_environment_identity()
            policy_snapshot = {
                "rr_numerator": policy.rr_numerator,
                "rr_denominator": policy.rr_denominator,
                "trailing_enabled": policy.trailing_enabled,
                "trailing_activation_r": policy.trailing_activation_r,
                "trailing_distance_r": policy.trailing_distance_r,
                "trailing_method": policy.trailing_method,
                "trailing_step_r": policy.trailing_step_r,
                "auto_exit_on_opposite_signal": policy.auto_exit_on_opposite_signal,
            }
            data_timing_class = classify_timing_class(
                dataset.get("timing_provenance")
                or {"source": "UNVERIFIED_LOCAL_CACHE"}
            )
            runtime_admission = None
            timing_provenance = dataset.get("timing_provenance") or {}
            if data_timing_class == "CLASS_A_POINT_IN_TIME_VERIFIED":
                admission_id = timing_provenance.get("runtime_admission_id")
                runtime_admission = self._verify_current_runtime_admission(
                    admission_id, dataset_sha256=dataset_sha256,
                    symbol=dataset["symbol"], timeframe=dataset["timeframe"],
                    start_timestamp=start_timestamp,
                    end_timestamp_exclusive=end_timestamp,
                )
                if not runtime_admission.get("valid"):
                    raise BacktestRequestError(
                        "runtime-derived dataset requires a matching active admission: "
                        + runtime_admission["reason"]
                    )
            fingerprint = config_fingerprint({
                "strategy_id": strategy_id,
                "strategy_version": str(getattr(definition, "strategy_version", "")),
                "policy_version": definition.policy_version,
                "selected_rr": "0.5:%d" % policy.rr_denominator,
                "policy_snapshot": policy_snapshot,
                "dataset_sha256": dataset_sha256,
                "symbol": dataset["symbol"],
                "timeframe": dataset["timeframe"],
                "start_timestamp": start_timestamp,
                "end_timestamp_exclusive": end_timestamp,
                "walk_forward": walk_forward_config,
                "pipeline_variant": variant,
                "htf": htf,
                "execution_assumptions": execution_assumptions,
                "software_environment": software_environment,
                "data_timing_class": data_timing_class,
                "runtime_admission": runtime_admission,
                "htf_runtime_admission": htf_runtime_admission,
                "archive_reference": (dataset.get("timing_provenance") or {}).get(
                    "archive_reference"),
                "analysis_type": ("ROLLING_WALK_FORWARD_DIAGNOSTIC"
                                  if walk_forward_config is not None
                                  else "SINGLE_REPLAY_DIAGNOSTIC"),
            })
            # Fingerprint is recorded for identity/reproduction; distinct
            # submissions remain distinct jobs (concurrency/priority
            # semantics are an established service contract). Accidental
            # double-submits are mitigated by the API confirm flag and
            # UI disabling, and can be detected via config_fingerprint.
            pending_count = sum(job.get("status") == "PENDING" for job in self._jobs.values())
            if pending_count >= self._max_queued_jobs:
                raise BacktestRequestError("research job queue is full")
            job_id = str(uuid4())
            job = {
                "job_id": job_id,
                "status": "PENDING",
                "classification": RESULT_CLASSIFICATION,
                "analysis_type": ("ROLLING_WALK_FORWARD_DIAGNOSTIC"
                                  if walk_forward_config is not None
                                  else "SINGLE_REPLAY_DIAGNOSTIC"),
                "strategy_id": strategy_id,
                "strategy_version": str(getattr(definition, "strategy_version", "")),
                "policy_version": definition.policy_version,
                "selected_rr": "0.5:%d" % policy.rr_denominator,
                "dataset_sha256": dataset_sha256,
                "dataset_name": dataset["path"].name,
                "dataset_status": "UNVERIFIED_LOCAL_CACHE",
                "dataset_source_order": dataset["source_order"],
                "symbol": dataset["symbol"],
                "timeframe": dataset["timeframe"],
                "start_timestamp": start_timestamp,
                "end_timestamp_exclusive": end_timestamp,
                "walk_forward": walk_forward_config,
                "pipeline_variant": variant,
                "htf": htf,
                "priority": priority,
                "retry_of": retry_of,
                "retry_count": 1 if retry_of is not None else 0,
                "progress_state": "QUEUED",
                "policy_snapshot": policy_snapshot,
                "config_fingerprint": fingerprint,
                "data_timing_class": data_timing_class,
                "created_at": _utc_now(),
                "software_environment": software_environment,
                "execution_assumptions": execution_assumptions,
                "execution_model": ("INJECTED_RUNNER" if self._runner_override is not None
                    and walk_forward_config is None else "CANONICAL_BACKTESTER"),
                "updated_at": _utc_now(),
                "failure_code": None,
                "metrics": None,
            }
            self._verify_job_runtime_admissions_locked(job)
            self._make_job_history_room_locked()
            self._jobs[job_id] = job
            worker = threading.Thread(target=self._run_job,
                                      args=(job_id,),
                                      name="QuantEngineDiagnosticBacktest", daemon=True)
            try:
                self._save_state()
                self._schedule_workers_locked()
            except Exception as exc:
                self._jobs.pop(job_id, None)
                raise BacktestRequestError("diagnostic job could not be persisted") from exc
            return self._public(job)

    def _touch_worker_heartbeat_locked(self, job_id):
        """Record liveness for the calling worker thread (lock held)."""
        ident = threading.get_ident()
        now = _utc_now()
        entry = self._worker_heartbeats.setdefault(
            ident, {"started_at": now, "job_id": job_id})
        entry["job_id"] = job_id
        entry["last_seen_at"] = now

    def _verify_job_runtime_admissions_locked(self, job):
        """Recheck runtime data admissions while the service state lock is held."""
        primary = job.get("runtime_admission")
        if primary is not None:
            verified = self._verify_current_runtime_admission(
                primary.get("admission_id"),
                dataset_sha256=job.get("dataset_sha256"),
                symbol=job.get("symbol"), timeframe=job.get("timeframe"),
                start_timestamp=job.get("start_timestamp"),
                end_timestamp_exclusive=job.get("end_timestamp_exclusive"),
            )
            if not verified.get("valid"):
                raise RuntimeAdmissionRevoked(
                    "primary runtime admission is no longer valid: "
                    + verified.get("reason", "unknown admission failure"))
        htf_admission = job.get("htf_runtime_admission")
        htf = job.get("htf")
        if htf_admission is not None:
            if not isinstance(htf, dict) or not htf.get("dataset_sha256"):
                raise RuntimeAdmissionRevoked("higher-timeframe admission binding is incomplete")
            verified = self._verify_current_runtime_admission(
                htf_admission.get("admission_id"),
                dataset_sha256=htf["dataset_sha256"],
                symbol=job.get("symbol"), timeframe=htf.get("timeframe"),
                start_timestamp=job.get("start_timestamp"),
                end_timestamp_exclusive=job.get("end_timestamp_exclusive"),
            )
            if not verified.get("valid"):
                raise RuntimeAdmissionRevoked(
                    "higher-timeframe runtime admission is no longer valid: "
                    + verified.get("reason", "unknown admission failure"))

    def revoke_runtime_admission(self, admission_id, *, reason):
        """Revoke atomically with submit/start/finalization and cancel its active jobs."""
        with self._lock:
            self._runtime_admission_store.revoke(admission_id, reason=reason)
            affected = []
            for job in self._jobs.values():
                primary = job.get("runtime_admission") or {}
                htf_admission = job.get("htf_runtime_admission") or {}
                if admission_id not in (primary.get("admission_id"),
                                        htf_admission.get("admission_id")):
                    continue
                if job.get("status") not in ("PENDING", "RUNNING"):
                    continue
                self.cancel_job(job["job_id"])
                affected.append(job["job_id"])
            return {"admission_id": admission_id, "status": "REVOKED",
                    "active_jobs_cancelled": affected}

    def _schedule_workers_locked(self):
        """Start highest-priority queued jobs while bounded worker slots remain."""
        active = sum(1 for worker in self._workers if worker.is_alive())
        queued = sorted(
            (job for job in self._jobs.values() if job.get("status") == "PENDING"),
            key=lambda job: (-job.get("priority", 0), job.get("created_at", ""), job["job_id"]),
        )
        for job in queued[:max(0, self._max_workers - active)]:
            worker = threading.Thread(
                target=self._run_job, args=(job["job_id"],),
                name="QuantEngineDiagnosticBacktest", daemon=True,
            )
            self._workers.add(worker)
            try:
                worker.start()
            except Exception:
                self._workers.discard(worker)
                job["status"] = "FAILED"
                job["failure_code"] = "diagnostic_worker_start_failed"
                job["progress_state"] = "FAILED"
                job["updated_at"] = _utc_now()
                self._save_state()

    def cancel_job(self, job_id):
        """Cancel a queued job, or cooperatively cancel a running job at
        the next opportunity/candle boundary. Injected test runners
        are not interrupted mid-run."""
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("diagnostic job identifier is invalid") from exc
        with self._lock:
            job = self._jobs.get(canonical)
            if job is None:
                raise BacktestRequestError("diagnostic job was not found")
            if job.get("status") == "RUNNING" and (
                    job.get("job_kind") == "COUNTERFACTUAL_CAMPAIGN_VARIATION"
                    or self._runner_override is None):
                job["cancel_requested"] = True
                job["progress_state"] = "CANCELLING"
                job["updated_at"] = _utc_now()
                self._save_state()
                return self._public(job)
            if job.get("status") != "PENDING":
                raise BacktestRequestError("only a queued job can be cancelled safely")
            job["status"] = "CANCELLED"
            job["progress_state"] = "CANCELLED_BEFORE_EXECUTION"
            job["completed_at"] = _utc_now()
            job["updated_at"] = job["completed_at"]
            self._save_state()
            return self._public(job)

    def retry_job(self, job_id, *, priority=0):
        """Explicitly retry one isolated replay failure at most once."""
        if isinstance(priority, bool) or not isinstance(priority, int) or not -10 <= priority <= 10:
            raise BacktestRequestError("job priority must be an integer from -10 through 10")
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("diagnostic job identifier is invalid") from exc
        with self._lock:
            original = self._jobs.get(canonical)
            if original is None:
                raise BacktestRequestError("diagnostic job was not found")
            if (original.get("status") != "FAILED"
                    or original.get("failure_code") != "diagnostic_replay_failed"):
                raise BacktestRequestError("only an isolated replay failure can be retried")
            if original.get("retry_count", 0) >= 1 or original.get("retry_job_id"):
                raise BacktestRequestError("diagnostic job retry limit has been reached")
            original["retry_count"] = 1
            original["retry_requested_at"] = _utc_now()
            self._save_state()
            snapshot = self._public(original)
        if snapshot.get("job_kind") == "COUNTERFACTUAL_CAMPAIGN_VARIATION":
            # A campaign retry must preserve its captured variation and exact
            # dataset/opportunity bindings. Re-submitting it as an ordinary
            # strategy job would silently change the replay semantics.
            with self._lock:
                original = self._jobs.get(canonical)
                if original is None or original.get("retry_count") != 1:
                    raise BacktestRequestError("campaign retry state changed before scheduling")
                if sum(job.get("status") == "PENDING" for job in self._jobs.values()) >= self._max_queued_jobs:
                    original["retry_count"] = 0
                    original.pop("retry_requested_at", None)
                    self._save_state()
                    raise BacktestRequestError("research job queue is full")
                try:
                    self._make_job_history_room_locked(preserve={canonical})
                except BacktestRequestError:
                    original["retry_count"] = 0
                    original.pop("retry_requested_at", None)
                    self._save_state()
                    raise
                retried = copy.deepcopy(original)
                retried.update({
                    "job_id": str(uuid4()),
                    "status": "PENDING",
                    "retry_of": canonical,
                    "retry_count": 1,
                    "retry_job_id": None,
                    "priority": priority,
                    "progress_state": "QUEUED_RETRY",
                    "created_at": _utc_now(),
                    "updated_at": _utc_now(),
                    "metrics": None,
                    "result_sha256": None,
                    "completed_at": None,
                    "failure_code": None,
                })
                retried.pop("recovery_note", None)
                original["retry_job_id"] = retried["job_id"]
                self._jobs[retried["job_id"]] = retried
                try:
                    self._save_state()
                    self._schedule_workers_locked()
                except Exception as exc:
                    self._jobs.pop(retried["job_id"], None)
                    original["retry_count"] = 0
                    original.pop("retry_requested_at", None)
                    original.pop("retry_job_id", None)
                    self._save_state()
                    raise BacktestRequestError("campaign retry could not be persisted") from exc
                return self._public(retried)
        try:
            retried = self.submit(
                strategy_id=snapshot["strategy_id"],
                dataset_sha256=snapshot["dataset_sha256"],
                start_timestamp=snapshot["start_timestamp"],
                end_timestamp=snapshot["end_timestamp_exclusive"],
                expected_strategy_version=snapshot["strategy_version"],
                expected_policy_version=snapshot["policy_version"],
                expected_selected_rr=snapshot["selected_rr"],
                walk_forward=snapshot.get("walk_forward"),
                execution_cost_overrides=(
                    {key: snapshot.get("execution_assumptions", {}).get(key)
                     for key in ("commission_per_trade", "commission_rate", "slippage_bps")}
                    if snapshot.get("execution_assumptions", {}).get("cost_provenance")
                    == "USER_ASSUMED_NOT_VENUE_VERIFIED" else None
                ),
                priority=priority, retry_of=canonical,
            )
        except Exception:
            with self._lock:
                original = self._jobs.get(canonical)
                if original is not None:
                    original["retry_count"] = 0
                    original.pop("retry_requested_at", None)
                    self._save_state()
            raise
        with self._lock:
            original = self._jobs.get(canonical)
            if original is not None:
                original["retry_job_id"] = retried["job_id"]
                self._save_state()
        return retried

    def _load_job(self, canonical):
        with self._lock:
            job = self._jobs.get(canonical)
            if job is None:
                job = self._read_archived_job(canonical)
            return copy.deepcopy(job) if job is not None else None

    def reproduce_job(self, job_id):
        """Re-run a completed experiment from its captured snapshot.

        The rerun is a new immutable job linked via ``reproduces``;
        the original is never mutated except for appending the rerun
        id to its ``reproduction_job_ids`` list.
        """
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("diagnostic job identifier is invalid") from exc
        original = self._load_job(canonical)
        if original is None:
            raise BacktestRequestError("diagnostic job was not found")
        if original.get("status") != "COMPLETED":
            raise BacktestRequestError("only a completed experiment can be reproduced")
        if original.get("job_kind") == "COUNTERFACTUAL_CAMPAIGN_VARIATION":
            raise BacktestRequestError(
                "campaign variations reproduce through the campaign retry path"
            )
        assumptions = original.get("execution_assumptions") or {}
        rerun = self.submit(
            strategy_id=original["strategy_id"],
            dataset_sha256=original["dataset_sha256"],
            start_timestamp=original["start_timestamp"],
            end_timestamp=original["end_timestamp_exclusive"],
            expected_strategy_version=original.get("strategy_version"),
            expected_policy_version=original.get("policy_version"),
            expected_selected_rr=original.get("selected_rr"),
            walk_forward=original.get("walk_forward"),
            execution_cost_overrides=(
                {key: assumptions.get(key)
                 for key in ("commission_per_trade", "commission_rate", "slippage_bps")}
                if assumptions.get("cost_provenance")
                == "USER_ASSUMED_NOT_VENUE_VERIFIED" else None
            ),
            _force_new=True,
        )
        with self._lock:
            job = self._jobs.get(rerun["job_id"])
            source = self._jobs.get(canonical)
            if job is not None:
                job["reproduces"] = canonical
                job["reproduction_of_config_fingerprint"] = \
                    original.get("config_fingerprint")
                if source is not None:
                    ids = source.setdefault("reproduction_job_ids", [])
                    if rerun["job_id"] not in ids:
                        ids.append(rerun["job_id"])
                self._save_state()
                return self._public(job)
        return rerun

    def reproduction_verdict_for(self, job_id):
        """Compare a rerun (or an original with reruns) by fingerprint."""
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("diagnostic job identifier is invalid") from exc
        job = self._load_job(canonical)
        if job is None:
            raise BacktestRequestError("diagnostic job was not found")
        from core.research.strategy_lab import reproduction_verdict

        parent_id = job.get("reproduces")
        if parent_id:
            original = self._load_job(parent_id)
            verdict = reproduction_verdict(original, job)
            verdict["rerun_job_id"] = canonical
            return verdict
        with self._lock:
            rerun_ids = [job_id for job_id, item in self._jobs.items()
                         if item.get("reproduces") == canonical]
        if not rerun_ids:
            return reproduction_verdict(job, None)
        rerun = self._load_job(rerun_ids[-1])
        return reproduction_verdict(job, rerun)

    def export_package(self, job_id):
        """Assemble the complete reproducible research package for a job."""
        result = self.get_results(job_id)
        if result is None:
            raise BacktestRequestError("diagnostic result is unavailable for export")
        job = self._load_job(str(UUID(str(job_id))))
        package = {
            "schema": "quantengine.strategy-lab.export.v1",
            "job_id": str(UUID(str(job_id))),
            "classification": result.get("classification", RESULT_CLASSIFICATION),
            "config_fingerprint": (job or {}).get("config_fingerprint"),
            "output_fingerprint": result.get("output_fingerprint"),
            "data_timing_class": (job or {}).get("data_timing_class"),
            "run_configuration": result.get("run_configuration"),
            "metrics": result.get("metrics", {}),
            "trades": result.get("trades", []),
            "equity_curve": result.get("equity_curve", []),
            "folds": result.get("folds", []),
            "outcomes": result.get("outcomes", []),
            "decision_ledger": result.get("decision_ledger"),
            "reproducibility": result.get("reproducibility"),
            "limitations": result.get("limitations", []),
            "safety": "PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED",
        }
        from core.research.strategy_lab import export_checksum, sign_export_package

        package["package_sha256"] = export_checksum(package)
        # Adds an HMAC-SHA256 signature only when QE_EXPORT_SIGNING_KEY
        # is configured in the environment; otherwise a no-op and the
        # export remains checksum-sealed as before.
        return sign_export_package(package)

    def wait_progress(self, job_id, since_percent, wait_seconds):
        """Long-poll job progress until it changes or the wait expires.

        Returns a small snapshot dict; ``changed`` is False on timeout
        with no state change. Raises BacktestRequestError for invalid
        arguments or an unknown job.
        """
        try:
            canonical = str(UUID(str(job_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise BacktestRequestError("diagnostic job identifier is invalid") from exc
        if isinstance(since_percent, bool) or not isinstance(since_percent, int) \
                or not 0 <= since_percent <= 100:
            raise BacktestRequestError("since_percent must be an integer from 0 through 100")
        if isinstance(wait_seconds, bool) or not isinstance(wait_seconds, int) \
                or not 0 <= wait_seconds <= 25:
            raise BacktestRequestError("wait_seconds must be an integer from 0 through 25")
        deadline = time.monotonic() + wait_seconds
        with self._progress_cond:
            while True:
                job = self._jobs.get(canonical)
                if job is None:
                    job = self._read_archived_job(canonical)
                if job is None:
                    raise BacktestRequestError("diagnostic job was not found")
                percent = job.get("progress_percent")
                status = job.get("status")
                state = job.get("progress_state")
                terminal = status not in ("PENDING", "RUNNING")
                changed = terminal or percent != since_percent
                if changed or time.monotonic() >= deadline:
                    return {
                        "job_id": canonical,
                        "status": status,
                        "progress_state": state,
                        "progress_percent": percent if isinstance(percent, int) else 0,
                        "changed": bool(changed),
                    }
                self._progress_cond.wait(timeout=max(0.0, deadline - time.monotonic()))

    def queue_status(self):
        with self._lock:
            status_counts = {}
            for job in self._jobs.values():
                status = str(job.get("status") or "UNKNOWN")
                status_counts[status] = status_counts.get(status, 0) + 1
            pending = status_counts.get("PENDING", 0)
            running = status_counts.get("RUNNING", 0)
            alive = sum(worker.is_alive() for worker in self._workers)
            alive_workers = [worker for worker in self._workers if worker.is_alive()]
            alive_idents = {worker.ident for worker in alive_workers}
            self._worker_heartbeats = {
                ident: entry for ident, entry in self._worker_heartbeats.items()
                if ident in alive_idents
            }
            worker_rows = [{
                "worker_id": "%s-%s" % (worker.name, worker.ident),
                "alive": True,
                "current_job_id": self._worker_heartbeats.get(
                    worker.ident, {}).get("job_id"),
                "started_at": self._worker_heartbeats.get(
                    worker.ident, {}).get("started_at"),
                "last_seen_at": self._worker_heartbeats.get(
                    worker.ident, {}).get("last_seen_at"),
            } for worker in sorted(alive_workers, key=lambda item: str(item.ident))]
            try:
                _usage = shutil.disk_usage(self.state_root)
                storage_free_bytes, storage_total_bytes = _usage.free, _usage.total
            except OSError:
                storage_free_bytes = storage_total_bytes = None
            return {
                "queue_depth": pending,
                "active_jobs": running,
                "completed_jobs": status_counts.get("COMPLETED", 0),
                "failed_jobs": status_counts.get("FAILED", 0),
                "cancelled_jobs": status_counts.get("CANCELLED", 0),
                "interrupted_jobs": status_counts.get("INTERRUPTED", 0),
                "retained_job_count": len(self._jobs),
                "worker_count": alive,
                "workers": worker_rows,
                "requested_worker_limit": self._requested_worker_limit,
                "worker_limit": self._max_workers,
                "queue_capacity": self._max_queued_jobs,
                "storage_root": str(self.state_root),
                "storage_free_bytes": storage_free_bytes,
                "storage_total_bytes": storage_total_bytes,
                "health": "HEALTHY" if not self._closed else "STOPPING",
                "available_memory_at_start_bytes": self._available_memory_at_start_bytes,
                "memory_budget_after_reserve_bytes": self._memory_budget_bytes,
                "estimated_memory_per_worker_bytes": RESEARCH_ESTIMATED_MEMORY_PER_WORKER_BYTES,
                "memory_admission": (
                    "MEMORY_AWARE_CONCURRENCY_CAP"
                    if self._available_memory_at_start_bytes is not None
                    else "MEMORY_AVAILABILITY_UNSUPPORTED_CPU_CAP_ONLY"
                ),
                "memory_pressure_fallback": (
                    self._available_memory_at_start_bytes is not None
                    and self._available_memory_at_start_bytes
                    < RESEARCH_MEMORY_RESERVE_BYTES + RESEARCH_ESTIMATED_MEMORY_PER_WORKER_BYTES
                ),
                "resource_policy": "CPU_COUNT_CAPPED; STARTUP_AVAILABLE_RAM_ADMISSION_ESTIMATE; PER_JOB_ISOLATED_PIPELINE_SIMULATOR_ACCOUNT; NO_HARD_PER_JOB_MEMORY_LIMIT",
            }

    @staticmethod
    def _policy_capture(job, symbol):
        from core.risk.trading_policy import CapturedTradingPolicy, TradingPolicy
        values = job.get("policy_snapshot")
        if not isinstance(values, dict):
            raise BacktestPolicyUnavailable("captured research policy is unavailable")
        try:
            policy = TradingPolicy(**values).validate()
        except (TypeError, ValueError) as exc:
            raise BacktestPolicyUnavailable("captured research policy is invalid") from exc
        return CapturedTradingPolicy(
            capture_id=job["job_id"], strategy_id=job["strategy_id"],
            symbol=symbol, policy=policy,
            strategy_version=job["strategy_version"],
            policy_version=job["policy_version"], metadata_version=job.get("metadata_version", 1),
        )

    def _canonical_run(self, dataset, start_timestamp, end_timestamp, strategy_id,
                       assumptions=None, policy_capture=None, job_id=None,
                       pipeline_variant=None, htf=None):
        from data.candle_builder import CandleBuilder, TIMEFRAME_SECONDS
        from core.analytics.performance import PerformanceAnalytics
        from core.events.event_bus import EventBus
        from core.market_state import MarketState
        from core.pipeline.pipeline_context import PipelineContext
        from core.pipeline.institutional_pipeline import InstitutionalPipeline

        timeframe = dataset["timeframe"]
        if timeframe not in TIMEFRAME_SECONDS:
            raise BacktestRequestError("dataset timeframe is unsupported for backtesting")
        builder = CandleBuilder(max_history=max(len(dataset["payload"]["raw"]) + 1, 5000),
                                timeframe=timeframe)
        builder.load_history(dataset["payload"]["raw"])
        candles = [candle for candle in builder.history
                   if start_timestamp <= candle.timestamp < end_timestamp]
        if len(candles) < 2:
            raise BacktestRequestError("date window must contain at least two valid candles")

        context = PipelineContext(strategy_id=strategy_id)
        context.market = MarketState(symbol=dataset["symbol"], timeframe=timeframe)
        context.policy_capture = policy_capture
        pipeline = InstitutionalPipeline(context)
        self._apply_pipeline_variant(pipeline, pipeline_variant)
        if htf:
            _htf_bars, _htf_step = self._resolve_htf_bars(
                list(builder.history), timeframe, htf)
            self._install_htf_gate(
                pipeline, _htf_bars, _htf_step, TIMEFRAME_SECONDS[timeframe],
                htf_timeframe=htf.get("timeframe"),
                htf_dataset_sha256=htf.get("dataset_sha256"),
                htf_derived=bool(htf.get("derived")),
                feature_weights=htf.get("feature_weights") or {},
                feature_vetoes=htf.get("feature_vetoes") or {},
                feature_override=htf.get("feature_override") or {})
        event_bus = EventBus()
        pipeline.subscribe(event_bus)
        assumptions = assumptions or self.execution_assumptions()
        simulator, account, spec = self._replay_components(assumptions)
        cancel_check = None
        progress_callback = None
        if job_id:
            def cancel_check():
                with self._lock:
                    current = self._jobs.get(job_id) or {}
                    return bool(current.get("cancel_requested"))

            _last_bucket = {"bucket": -1}

            def progress_callback(done, total):
                if not total:
                    return
                percent = (100 * done) // total
                bucket = percent // 10
                if bucket == _last_bucket["bucket"] and done < total:
                    return
                _last_bucket["bucket"] = bucket
                with self._lock:
                    current = self._jobs.get(job_id)
                    if current is None:
                        return
                    current["progress_percent"] = percent
                    current["updated_at"] = _utc_now()
                    self._touch_worker_heartbeat_locked(job_id)
                    self._save_state()

        backtester = self._backtester(pipeline, event_bus, simulator, account, spec)
        # Attach the research journal so every setup/order/terminal
        # outcome (including rejections and expiries) is persisted in
        # the result artifact, not just closed trades.
        from core.research.journal.research_journal import ResearchJournal

        journal = ResearchJournal()
        backtester.run(candles, cancel_check=cancel_check,
                       progress_callback=progress_callback, journal=journal)
        journal.finalize()
        repository = journal.repository
        # Journal records may carry Decimal/datetime values; normalize
        # through JSON (default=str) so the artifact writer's strict
        # dumps cannot fail the job after a successful replay.
        records = json.loads(json.dumps(
            [record.to_dict() for record in repository.records],
            default=str,
        ))
        outcome_counts = {}
        for record in records:
            outcome = str(record.get("terminal_outcome", "") or "UNKNOWN")
            outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
        decision_ledger = {
            "journal_schema": repository.SCHEMA,
            "journal_content_identity": repository.content_identity(),
            "journal_failures": journal.failures,
            "record_count": len(records),
            "outcome_counts": outcome_counts,
            "records": records[:10000],
            "records_truncated": len(records) > 10000,
        }
        report = PerformanceAnalytics.analyze(account, simulator.registry)
        fields = (
            "starting_balance", "final_balance", "net_profit", "total_trades",
            "wins", "losses", "breakeven", "win_rate", "gross_profit",
            "gross_loss", "profit_factor", "expectancy", "max_drawdown",
            "max_drawdown_percent", "total_modeled_costs", "cost_basis",
        )
        metrics = {name: getattr(report, name) for name in fields}
        metrics["closed_trades"] = sum(
            1 for trade in simulator.registry.all()
            if str(getattr(trade, "status", "")).upper() == "CLOSED"
        )
        metrics["processed_bars"] = backtester.processed_bars
        ordered = sorted(
            (trade for trade in simulator.registry.all()
             if str(getattr(trade, "status", "")).upper() == "CLOSED"),
            key=lambda trade: (trade.exit_time, trade.entry_time,
                               trade.trade_id or ""),
        )
        trades = [self._trade_detail(trade) for trade in ordered]
        return {
            "metrics": metrics,
            "trades": trades,
            "equity_curve": [[int(timestamp), float(equity)]
                             for timestamp, equity in report.equity_curve],
            "detail_available": True,
            "analysis_type": "SINGLE_REPLAY_DIAGNOSTIC",
            "decision_ledger": decision_ledger,
            "pipeline_variant": pipeline_variant,
            "htf_timeframe": (htf or {}).get("timeframe") if htf else None,
            "htf_gate_version": self.HTF_GATE_VERSION if htf else None,
            "htf_feature_snapshot": self.HTF_FEATURE_SCHEMA if htf else None,
            "htf_feature_vetoes": (htf or {}).get("feature_vetoes") or {} if htf else {},
            "htf_feature_override": (htf or {}).get("feature_override") or {} if htf else {},
        }

    def _canonical_walk_forward(self, dataset, start_timestamp, end_timestamp,
                                strategy_id, settings, assumptions=None,
                                policy_capture=None, job_id=None,
                                pipeline_variant=None, htf=None):
        """Run fixed-strategy rolling folds with fresh state for each replay.

        This is a diagnostic partitioning workflow, not parameter training or
        confirmatory OOS evaluation. Fold results remain separate whenever
        test windows overlap or any independence precondition is not proven.
        """
        from data.candle_builder import CandleBuilder, TIMEFRAME_SECONDS
        from core.events.event_bus import EventBus
        from core.market_state import MarketState
        from core.pipeline.pipeline_context import PipelineContext
        from core.pipeline.institutional_pipeline import InstitutionalPipeline
        from core.validation.walk_forward import WalkForwardTester

        timeframe = dataset["timeframe"]
        if timeframe not in TIMEFRAME_SECONDS:
            raise BacktestRequestError("dataset timeframe is unsupported for walk-forward replay")
        builder = CandleBuilder(
            max_history=max(len(dataset["payload"]["raw"]) + 1, 5000),
            timeframe=timeframe,
        )
        builder.load_history(dataset["payload"]["raw"])
        candles = [candle for candle in builder.history
                   if start_timestamp <= candle.timestamp < end_timestamp]
        train_bars = settings["train_bars"]
        test_bars = settings["test_bars"]
        step_bars = settings["step_bars"]
        if len(candles) < train_bars + test_bars + step_bars:
            raise BacktestRequestError(
                "validated candle window no longer contains two complete test folds"
            )

        assumptions = assumptions or self.execution_assumptions()

        folds_estimate = 0
        if step_bars > 0:
            available_after_first = len(candles) - train_bars - test_bars
            if available_after_first >= 0:
                folds_estimate = available_after_first // step_bars + 1
        execution_total = folds_estimate * 2
        execution_state = {"completed": 0, "bucket": -1}
        _htf_resolved = None
        if htf:
            _htf_resolved = self._resolve_htf_bars(
                list(builder.history), timeframe, htf)

        def _wf_cancel_check():
            if not job_id:
                return False
            with self._lock:
                current = self._jobs.get(job_id) or {}
                return bool(current.get("cancel_requested"))

        def _wf_execution_completed():
            if not job_id or not execution_total:
                return
            execution_state["completed"] += 1
            percent = (100 * execution_state["completed"]) // execution_total
            bucket = percent // 10
            if (bucket == execution_state["bucket"]
                    and execution_state["completed"] < execution_total):
                return
            execution_state["bucket"] = bucket
            with self._lock:
                current = self._jobs.get(job_id)
                if current is None:
                    return
                current["progress_percent"] = percent
                current["updated_at"] = _utc_now()
                self._touch_worker_heartbeat_locked(job_id)
                self._save_state()

        def runner_factory():
            # Each train and test execution gets its own mutable pipeline,
            # simulator, registry, event bus, and account. The factory is
            # internal to this bounded implementation, not caller supplied.
            context = PipelineContext(strategy_id=strategy_id)
            context.market = MarketState(symbol=dataset["symbol"], timeframe=timeframe)
            context.policy_capture = policy_capture
            pipeline = InstitutionalPipeline(context)
            self._apply_pipeline_variant(pipeline, pipeline_variant)
            if _htf_resolved is not None:
                self._install_htf_gate(
                    pipeline, _htf_resolved[0], _htf_resolved[1],
                    TIMEFRAME_SECONDS[timeframe],
                    htf_timeframe=(htf or {}).get("timeframe"),
                    htf_dataset_sha256=(htf or {}).get("dataset_sha256"),
                    htf_derived=bool((htf or {}).get("derived")),
                    feature_weights=(htf or {}).get("feature_weights") or {},
                    feature_vetoes=(htf or {}).get("feature_vetoes") or {},
                    feature_override=(htf or {}).get("feature_override") or {})
            event_bus = EventBus()
            pipeline.subscribe(event_bus)
            simulator, account, spec = self._replay_components(assumptions)

            def run(bars, _config=None):
                self._backtester(pipeline, event_bus, simulator, account, spec).run(
                    bars,
                    cancel_check=_wf_cancel_check if job_id else None,
                )
                _wf_execution_completed()
                return account, simulator.registry

            return run

        def isolation_validator(current, previous):
            # WalkForwardTester also performs identity checks. This explicit
            # contract verifies every returned common mutable handle; the
            # factory above owns the hidden pipeline and event-bus state and
            # constructs fresh instances for each invocation.
            previous_ids = {id(value) for value in previous}
            return bool(current) and all(id(value) not in previous_ids
                                         for value in current)

        tester = WalkForwardTester(
            runner=None,
            history=candles,
            train_size=train_bars,
            test_size=test_bars,
            step=step_bars,
            runner_factory=runner_factory,
            state_isolation_validator=isolation_validator,
        )
        result = tester.run()
        if result.fold_count < 2:
            raise BacktestRequestError(
                "validated candle window did not produce two complete test folds"
            )

        folds = []
        for fold in result.folds:
            test_start, test_end = fold.test_range
            train_start, train_end = fold.train_range
            folds.append({
                "fold": fold.index + 1,
                "train_indices_half_open": [train_start, train_end],
                "test_indices_half_open": [test_start, test_end],
                "train_timestamp_start": fold.train_timestamps[0],
                "train_timestamp_end": fold.train_timestamps[-1],
                "test_timestamp_start": fold.test_timestamps[0],
                "test_timestamp_end": fold.test_timestamps[-1],
                "oos_trades": fold.oos_trades,
                "oos_net_profit": fold.oos_net_profit,
                "oos_sharpe": fold.oos_sharpe,
                "oos_starting_balance": fold.oos_starting_balance,
                "open_positions_at_end": fold.open_positions_at_end,
                "outcome_boundary_status": fold.outcome_boundary_status,
                "repeated_test_indices": list(fold.repeated_test_indices),
                "repeated_test_timestamps": list(fold.repeated_test_timestamps),
            })

        metrics = {
            "fold_count": result.fold_count,
            "train_bars": result.train_size,
            "test_bars": result.test_size,
            "step_bars": step_bars,
            "test_windows_overlap": result.test_windows_overlap,
            "aggregate_semantics": result.aggregate_semantics,
            "fold_state_independence": result.fold_state_independence,
            "independent_aggregation_available": result.independent_aggregation_available,
            "exposure_sum_oos_trades": result.exposure_sum_trades,
            "exposure_sum_net_oos_profit": result.exposure_sum_net_profit,
            "unique_total_oos_trades": result.total_trades,
            "unique_net_oos_profit": result.net_profit,
            "repeated_test_ranges": [list(value) for value in result.repeated_test_ranges],
            "omitted_test_ranges": [list(value) for value in result.omitted_test_ranges],
        }
        return {
            "analysis_type": "ROLLING_WALK_FORWARD_DIAGNOSTIC",
            "metrics": metrics,
            "folds": folds,
            "trades": [],
            "equity_curve": [],
            "detail_available": True,
        }

    @staticmethod
    def _trade_detail(trade):
        """Return the closed-trade fields needed to inspect booked economics."""
        return {
            "trade_id": str(getattr(trade, "trade_id", "") or ""),
            "strategy_id": str(getattr(trade, "strategy_id", "") or ""),
            "symbol": str(getattr(trade, "symbol", "") or ""),
            "direction": str(getattr(trade, "direction", "") or ""),
            "entry_time": int(getattr(trade, "entry_time", 0) or 0),
            "exit_time": int(getattr(trade, "exit_time", 0) or 0),
            "entry": float(getattr(trade, "entry", 0.0) or 0.0),
            "initial_stop_loss": float(
                getattr(trade, "initial_stop_loss", 0.0) or 0.0
            ),
            "stop_loss": float(getattr(trade, "stop_loss", 0.0) or 0.0),
            "take_profit": float(getattr(trade, "take_profit", 0.0) or 0.0),
            "exit_price": float(getattr(trade, "exit_price", 0.0) or 0.0),
            "quantity": float(getattr(trade, "quantity", 0.0) or 0.0),
            "pnl": float(getattr(trade, "pnl", 0.0) or 0.0),
            "commission": float(getattr(trade, "commission", 0.0) or 0.0),
            "slippage": float(getattr(trade, "slippage", 0.0) or 0.0),
            "funding": float(getattr(trade, "funding", 0.0) or 0.0),
            "exit_reason": str(getattr(trade, "exit_reason", "") or ""),
            "ambiguous": bool(getattr(trade, "ambiguous", False)),
            "bars_held": int(getattr(trade, "bars_held", 0) or 0),
        }

    def _run_counterfactual_campaign_variation(self, job, dataset):
        """Use frozen 9C counterfactuals; never touch PAPER ledgers or policy."""
        from data.candle_builder import CandleBuilder
        from core.research.counterfactual import (
            CounterfactualCancelled, CounterfactualConfig, CounterfactualRunner,
        )
        from core.research.analyzer.experiment_metrics import metrics_for

        archive = self._opportunity_store.read(job["opportunity_sha256"])
        declared_derivation = archive["payload"].get("derived_from")
        opportunity_population = {
            "classification": "IMPORTED_UNVERIFIED_OPPORTUNITY_RECORDS",
            "entry_population_complete": False,
            "independent_oos_evidence": False,
        }
        if (isinstance(declared_derivation, dict)
                and declared_derivation.get("schema")
                == "quantengine.backtest-derived-opportunities.v1"):
            source_job = self.get(declared_derivation.get("source_job_id"))
            source_result = (self.get_results(declared_derivation.get("source_job_id"))
                             if isinstance(source_job, dict) else None)
            source_matches = (
                isinstance(source_job, dict)
                and source_job.get("status") == "COMPLETED"
                and source_job.get("execution_model") == "CANONICAL_BACKTESTER"
                and source_job.get("analysis_type") == "SINGLE_REPLAY_DIAGNOSTIC"
                and source_job.get("dataset_sha256") == dataset["sha256"]
                and source_job.get("result_sha256")
                    == declared_derivation.get("source_result_sha256")
                and declared_derivation.get("source_dataset_sha256") == dataset["sha256"]
                and isinstance(source_result, dict)
            )
            if not source_matches:
                raise BacktestRequestError(
                    "backtest-derived opportunity source binding is unavailable or changed"
                )
            opportunity_population = {
                "classification": declared_derivation.get("classification"),
                "source_job_id": source_job["job_id"],
                "source_result_sha256": source_job["result_sha256"],
                "source_dataset_sha256": dataset["sha256"],
                "source_dataset_provenance": source_job.get(
                    "dataset_status", "UNVERIFIED_LOCAL_CACHE"),
                "entry_population_complete": False,
                "independent_oos_evidence": False,
            }
        records = [record for record in archive["records"]
                   if record.instrument_id.strip().upper() == dataset["symbol"].upper()
                   and record.timeframe.strip() == dataset["timeframe"]]
        if not records or len(records) > MAX_COUNTERFACTUAL_RECORDS_PER_JOB:
            raise BacktestRequestError("campaign opportunity population is unavailable or over limit")
        builder = CandleBuilder(
            max_history=max(len(dataset["payload"]["raw"]) + 1, 5000),
            timeframe=dataset["timeframe"],
        )
        builder.load_history(dataset["payload"]["raw"])
        candles = list(builder.history)
        if len(candles) != len(dataset["timestamps"]):
            raise BacktestRequestError("counterfactual candle construction changed the selected population")
        params = job.get("experiment_configuration")
        if not isinstance(params, dict):
            raise BacktestRequestError("campaign variation parameters are unavailable")
        params = dict(params)
        if "changed_filters" in params:
            params["changed_filters"] = tuple(params["changed_filters"])
        try:
            config = CounterfactualConfig(
                params=params, outcome_bars=None,
                baseline_id=job["hypothesis_id"],
            )
            experiment_id = config.experiment_id()
            def _cancel_requested():
                with self._lock:
                    current = self._jobs.get(job["job_id"]) or {}
                    return bool(current.get("cancel_requested"))

            def _progress(done, total):
                if not total:
                    return
                percent = (100 * done) // total
                with self._lock:
                    current = self._jobs.get(job["job_id"])
                    if current is None:
                        return
                    previous = current.get("progress_percent")
                    current["progress_percent"] = percent
                    current["updated_at"] = _utc_now()
                    self._touch_worker_heartbeat_locked(job["job_id"])
                    if (previous is None or percent // 10 != previous // 10
                            or done >= total):
                        self._save_state()

            outcomes = CounterfactualRunner(
                candles, baseline_id=job["hypothesis_id"],
            ).run_config(records, config, experiment_id=experiment_id,
                         cancel_check=_cancel_requested,
                         progress_callback=_progress)
        except (TypeError, ValueError) as exc:
            raise BacktestRequestError("counterfactual variation is unsupported") from exc
        if not outcomes:
            raise BacktestRequestError("counterfactual variation produced no opportunity outcomes")
        detailed = [item.to_dict() for item in outcomes]
        raw_metrics = metrics_for(outcomes)
        non_finite_metrics = [key for key, value in raw_metrics.items()
                              if isinstance(value, (int, float))
                              and not isinstance(value, bool)
                              and not math.isfinite(float(value))]
        metric_values = {key: (None if key in non_finite_metrics else value)
                         for key, value in raw_metrics.items()}
        cost_fields = ("commission_bps_per_side", "slippage_bps_per_side",
                       "spread_bps_full")
        assumed_costs = any(float(config.to_config().to_params().get(key, 0.0) or 0.0) > 0
                            for key in cost_fields)
        settled_outcomes = [item for item in outcomes
                            if getattr(item, "gross_result", "") in ("WIN", "LOSS")]
        gross_pnl = sum(float(item.gross_pnl) for item in settled_outcomes)
        assumed_cost_total = sum(float(item.estimated_cost_per_unit)
                                 for item in settled_outcomes)
        metric_values.update({
            "gross_pnl": gross_pnl,
            "assumed_cost_per_unit_total": assumed_cost_total,
            "cost_basis": ("USER_ASSUMED_BPS_NOT_VENUE_VERIFIED"
                           if assumed_costs else "GROSS_COUNTERFACTUAL_NO_COSTS_MODELED"),
            "cost_adjustment_status": ("APPLIED_USER_ASSUMPTIONS_NOT_VENUE_VERIFIED"
                                       if assumed_costs else "NOT_MODELED"),
            "net_after_costs": metric_values.get("net_pnl") if assumed_costs else None,
            "performance_claim_allowed": False,
        })
        limitations = [
            "Imported opportunity provenance is not authenticated.",
            "The journal-to-candle source linkage is not established.",
            ("Counterfactual execution costs use user-assumed basis-point inputs; funding, taxes, venue tiers, and liquidity impact remain unmodeled."
             if assumed_costs else "Counterfactual engine execution costs are not modeled here."),
            "These outcomes are not PAPER trades, production strategy results, or OOS validation.",
        ]
        if opportunity_population.get("source_job_id"):
            limitations.extend([
                "The opportunity population contains only completed trades selected by the source strategy; entry-population and whole-strategy performance claims are invalid.",
                "Backtest-derived rows are simulated research observations, not exchange events or market history.",
            ])
        if non_finite_metrics:
            limitations.append("Non-finite metrics were recorded as unavailable: "
                               + ", ".join(non_finite_metrics))
        return {
            "analysis_type": "COUNTERFACTUAL_CAMPAIGN_DIAGNOSTIC",
            "classification": "COUNTERFACTUAL_ONLY_UNVERIFIED_INPUTS",
            "metrics": metric_values,
            "economic_evidence": {
                "gross_counterfactual_metrics_only": not assumed_costs,
                "spread_commission_slippage_funding": (
                    "SPREAD_COMMISSION_SLIPPAGE_USER_ASSUMED_NOT_VENUE_VERIFIED; FUNDING_NOT_MODELED"
                    if assumed_costs else "NOT_MODELED"
                ),
                "assumption_values": {
                    key: config.to_config().to_params().get(key, 0.0)
                    for key in cost_fields
                },
                "net_after_costs": ("USER_ASSUMED_ONLY" if assumed_costs
                                    else "UNAVAILABLE"),
                "performance_claim_allowed": False,
                "venue_specific_cost_inputs": "NOT_ESTABLISHED",
            },
            "opportunity_population": opportunity_population,
            "outcomes": detailed,
            "trades": [],
            "equity_curve": [],
            "detail_available": True,
            "limitations": limitations,
            "experiment_id": experiment_id,
            "variation_fingerprint": job.get("variation_fingerprint"),
        }

    def _run_job(self, job_id):
        from core.research.counterfactual.counterfactual_runner import (
            CounterfactualCancelled,
        )
        from backtesting.backtester import BacktestCancelled
        try:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None or self._closed or job.get("status") != "PENDING":
                    return
                self._verify_job_runtime_admissions_locked(job)
                job["status"] = "RUNNING"
                job["progress_state"] = "VALIDATING_CAPTURED_POLICY"
                job["updated_at"] = _utc_now()
                self._touch_worker_heartbeat_locked(job_id)
                self._save_state()
                job_snapshot = self._public(job)
            dataset = self._read_dataset(job_snapshot["dataset_sha256"])
            captured_source = job_snapshot.get("software_environment", {}).get("replay_source_sha256")
            if captured_source and self.execution_environment_source_digest() != captured_source:
                raise ReplaySourceChanged("replay source files changed before execution")
            if job_snapshot.get("job_kind") == "COUNTERFACTUAL_CAMPAIGN_VARIATION":
                with self._lock:
                    current = self._jobs.get(job_id)
                    if current is None or current.get("status") != "RUNNING":
                        return
                    current["progress_state"] = "RUNNING_COUNTERFACTUAL_REPLAY"
                    current["updated_at"] = _utc_now()
                    self._touch_worker_heartbeat_locked(job_id)
                    self._save_state()
                result = self._run_counterfactual_campaign_variation(job_snapshot, dataset)
            else:
                manager = self._manager()
                lock = getattr(manager, "_lock", None)
                if lock is None:
                    raise BacktestPolicyUnavailable("active policy authority cannot be locked")
                with lock:
                    strategy_id = job_snapshot.get("strategy_id")
                    self._require_executable_strategy(strategy_id)
                    policy, definition = self._validate_policy(strategy_id)
                    current_policy = {
                        "rr_numerator": policy.rr_numerator,
                        "rr_denominator": policy.rr_denominator,
                        "trailing_enabled": policy.trailing_enabled,
                        "trailing_activation_r": policy.trailing_activation_r,
                        "trailing_distance_r": policy.trailing_distance_r,
                        "trailing_method": policy.trailing_method,
                        "trailing_step_r": policy.trailing_step_r,
                        "auto_exit_on_opposite_signal": policy.auto_exit_on_opposite_signal,
                    }
                    if (definition.policy_version != job_snapshot["policy_version"]
                            or str(definition.strategy_version) != job_snapshot["strategy_version"]
                            or "0.5:%d" % policy.rr_denominator != job_snapshot["selected_rr"]
                            or current_policy != job_snapshot.get("policy_snapshot")):
                        raise BacktestPolicyUnavailable("strategy policy changed before replay")
                policy_capture = self._policy_capture(job_snapshot, dataset["symbol"])
                with self._lock:
                    current = self._jobs.get(job_id)
                    if current is None or current.get("status") != "RUNNING":
                        return
                    current["progress_state"] = "RUNNING_ISOLATED_REPLAY"
                    current["updated_at"] = _utc_now()
                    self._touch_worker_heartbeat_locked(job_id)
                    self._save_state()
                if job_snapshot.get("analysis_type") == "ROLLING_WALK_FORWARD_DIAGNOSTIC":
                    result = self._canonical_walk_forward(
                        dataset, job_snapshot["start_timestamp"],
                        job_snapshot["end_timestamp_exclusive"],
                        job_snapshot["strategy_id"], job_snapshot["walk_forward"],
                        assumptions=job_snapshot["execution_assumptions"],
                        policy_capture=policy_capture,
                        job_id=job_id,
                        pipeline_variant=job_snapshot.get("pipeline_variant"),
                        htf=job_snapshot.get("htf"),
                    )
                elif self._runner_override is not None:
                    result = self._runner_override(
                        dataset, job_snapshot["start_timestamp"],
                        job_snapshot["end_timestamp_exclusive"],
                    )
                else:
                    result = self._canonical_run(
                        dataset, job_snapshot["start_timestamp"],
                        job_snapshot["end_timestamp_exclusive"],
                        job_snapshot["strategy_id"],
                        assumptions=job_snapshot["execution_assumptions"],
                        policy_capture=policy_capture,
                        job_id=job_id,
                        pipeline_variant=job_snapshot.get("pipeline_variant"),
                        htf=job_snapshot.get("htf"),
                    )
            if not isinstance(result, dict):
                raise ValueError("diagnostic runner returned an invalid result")
            if "metrics" in result:
                metrics = result.get("metrics")
                detail = result
            else:
                # Compatibility for injected test runners that only return
                # metrics; these jobs do not claim trade-level detail.
                metrics = result
                detail = {"metrics": metrics, "trades": [],
                          "equity_curve": [], "detail_available": False}
            if not isinstance(metrics, dict) or any(
                    isinstance(value, (int, float)) and not isinstance(value, bool)
                    and not math.isfinite(float(value)) for value in metrics.values()):
                raise ValueError("canonical analytics returned invalid metrics")
            from core.research.strategy_lab import output_fingerprint

            detail["config_fingerprint"] = job_snapshot.get("config_fingerprint")
            detail["output_fingerprint"] = output_fingerprint({
                "metrics": detail.get("metrics", {}),
                "trades": detail.get("trades", []),
                "equity_curve": detail.get("equity_curve", []),
                "folds": detail.get("folds", []),
                "outcomes": detail.get("outcomes", []),
                "decision_ledger": detail.get("decision_ledger"),
                "analysis_type": detail.get(
                    "analysis_type", "SINGLE_REPLAY_DIAGNOSTIC"),
                "experiment_id": detail.get("experiment_id"),
                "variation_fingerprint": detail.get("variation_fingerprint"),
            })
            result_sha256 = self._save_result_artifact(
                job_id, detail, run_configuration=self._run_configuration(job)
            )
            with self._lock:
                job = self._jobs[job_id]
                self._verify_job_runtime_admissions_locked(job)
                job["status"] = "COMPLETED"
                job["progress_state"] = "RESULT_PERSISTED"
                job["metrics"] = metrics
                job["detail_available"] = bool(detail.get("detail_available"))
                job["experiment_id"] = detail.get("experiment_id")
                job["variation_fingerprint"] = detail.get(
                    "variation_fingerprint", job.get("variation_fingerprint")
                )
                job["result_sha256"] = result_sha256
                job["output_fingerprint"] = detail.get("output_fingerprint")
                job["completed_at"] = _utc_now()
                job["updated_at"] = job["completed_at"]
                self._save_state()
        except (CounterfactualCancelled, BacktestCancelled):
            self._finish_cancelled(job_id)
        except RuntimeAdmissionRevoked:
            self._finish_failure(job_id, "runtime_admission_revoked")
        except ReplaySourceChanged:
            self._finish_failure(job_id, "replay_source_changed")
        except BacktestPolicyUnavailable:
            self._finish_failure(job_id, "strategy_policy_unavailable")
        except BacktestRequestError:
            self._finish_failure(job_id, "dataset_or_window_invalid")
        except Exception as exc:
            self._finish_failure(job_id, "diagnostic_replay_failed",
                                 exception_type=type(exc).__name__)
        finally:
            current = threading.current_thread()
            with self._lock:
                self._workers.discard(current)
                if not self._closed:
                    self._schedule_workers_locked()

    def _finish_cancelled(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.get("status") == "RUNNING":
                job["status"] = "CANCELLED"
                job["progress_state"] = "CANCELLED"
                job["completed_at"] = _utc_now()
                job["updated_at"] = job["completed_at"]
                self._save_state()

    def _finish_failure(self, job_id, reason, *, exception_type=None):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["status"] = "FAILED"
                job["failure_code"] = reason
                if isinstance(exception_type, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", exception_type):
                    job["failure_exception_type"] = exception_type
                job["progress_state"] = "FAILED"
                job["updated_at"] = _utc_now()
                self._save_state()

    def shutdown(self):
        self._accumulation_repair_stop.set()
        repair_worker = self._accumulation_repair_thread
        current = threading.current_thread()
        if repair_worker is not None and repair_worker is not current:
            repair_worker.join()
        with self._lock:
            self._closed = True
            workers = tuple(self._workers)
        # A completed diagnostic job publishes both its result artifact and
        # terminal state. Wait for work already in progress so the owning
        # application can close cleanly without leaving a daemon worker to
        # race shutdown. A worker that has not started observes _closed and
        # exits; its persisted PENDING state is marked INTERRUPTED on restart.
        for worker in workers:
            if worker is not current:
                worker.join()

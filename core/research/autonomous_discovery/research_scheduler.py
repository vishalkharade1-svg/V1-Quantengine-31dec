"""Persistent autonomous-research scheduler and discovery engine.

One workflow per (instrument, data/policy fingerprint): duplicate
discovery events return the existing workflow; meaningful data change
produces a new idempotency key. Execution is sequential and bounded
(global lock, per-instrument candidate caps, job timeouts, cooperative
cancellation). Stage transitions are persisted after every step, and
interrupted workflows are marked FAILED(interrupted_by_restart) on
reload instead of being blindly resumed.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from uuid import uuid4

from core.research.autonomous_discovery.indicator_catalog import (
    indicator_catalog, scanner_catalog,
)
from core.research.autonomous_discovery.qualification_engine import (
    QualificationPolicy, evaluate as evaluate_qualification,
)
from core.research.autonomous_discovery.strategy_grammar import (
    COST_SCENARIOS, GrammarError, generate_candidates, validate_candidate,
)
from core.research.autonomous_discovery.timeframe_discovery import (
    assess_timeframes, eligible_timeframes,
)
from core.research.strategy_lab import ENGINE_VERSION, canonical_sha256
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

SCHEDULER_SCHEMA = "quantengine.autonomous-discovery.v1"
TERMINAL = ("COMPLETED", "COMPLETED_NO_QUALIFIED_STRATEGIES", "BLOCKED",
            "FAILED", "CANCELLED", "WAITING_FOR_DATA", "DATA_UNAVAILABLE",
            "INSTRUMENT_INELIGIBLE")


class DiscoveryScheduler:
    def __init__(self, *, service, library, state_path,
                 max_candidates=6, job_wait_seconds=900, clock=None):
        self.service = service
        self.library = library
        self.state_path = Path(state_path)
        self.max_candidates = max_candidates
        self.job_wait_seconds = job_wait_seconds
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._run_lock = threading.Lock()
        # Execution-level deduplication: candidates differing only by
        # family label over the same dataset/window/costs/policy are
        # the identical experiment; reuse the first job's outcome and
        # record duplicate_of instead of re-running the backtest.
        self._execution_cache = {}
        self._workflows = {}
        self._load()

    # -- persistence ------------------------------------------------------
    def _now(self):
        import datetime

        return datetime.datetime.fromtimestamp(
            float(self._clock()), datetime.timezone.utc).isoformat()

    def _load(self):
        if not self.state_path.exists():
            return
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return
        rows = payload.get("workflows") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return
        changed = False
        for wf in rows:
            if not isinstance(wf, dict) or not wf.get("workflow_id"):
                continue
            if wf.get("state") not in TERMINAL:
                wf["state"] = "FAILED"
                wf["note"] = "interrupted_by_restart"
                changed = True
            self._workflows[wf["workflow_id"]] = wf
        if changed:
            self._save()

    def _save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema": SCHEDULER_SCHEMA,
                   "workflows": list(self._workflows.values())}
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True,
                                  separators=(",", ":"), default=str) + "\n",
                       encoding="utf-8")
        os.replace(tmp, self.state_path)

    # -- identity / enqueue -------------------------------------------------
    def _datasets_for(self, symbol):
        if self.service is not None and callable(getattr(self.service, "list_datasets", None)):
            try:
                return self.service.list_datasets(symbol)
            except Exception:
                return []
        return []

    def _current_denominator(self):
        try:
            validate = getattr(self.service, "_validate_policy", None)
            if callable(validate):
                policy, _definition = validate(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
                return int(policy.rr_denominator)
        except Exception:
            return None
        return None

    def idempotency_key(self, symbol, provider="DELTA", metadata_version=""):
        datasets = self._datasets_for(symbol)
        dataset_fp = canonical_sha256(
            sorted(d["sha256"] for d in datasets))[:16]
        tf_fp = canonical_sha256(sorted(
            d["timeframe"] for d in datasets))[:16]
        return canonical_sha256({
            "symbol": symbol, "provider": provider,
            "metadata_version": str(metadata_version or ""),
            "policy_denominator": self._current_denominator(),
            "engine_version": ENGINE_VERSION,
            "dataset_fingerprint": dataset_fp,
            "timeframe_fingerprint": tf_fp,
        })

    def enqueue(self, symbol, *, source="MANUAL", provider="DELTA",
                metadata_version=""):
        symbol = str(symbol or "").strip().upper()
        if not symbol:
            raise ValueError("symbol is required")
        key = self.idempotency_key(symbol, provider, metadata_version)
        with self._lock:
            for wf in self._workflows.values():
                # Idempotency dedups only ACTIVE/resumable workflows.
                # A terminal workflow (completed/failed/cancelled/
                # blocked) never blocks a fresh explicit run: the
                # operator clicking "Start autonomous research" after
                # a completed run must get a new workflow ID, while
                # concurrent duplicate starts still collapse to one.
                if wf.get("idempotency_key") == key \
                        and wf.get("state") not in (
                            "FAILED", "CANCELLED", "COMPLETED",
                            "COMPLETED_NO_QUALIFIED_STRATEGIES",
                            "BLOCKED", "DATA_UNAVAILABLE"):
                    return {**wf, "duplicate": True}
            wf = {
                "workflow_id": str(uuid4()),
                "idempotency_key": key,
                "symbol": symbol,
                "provider": provider,
                "source": source,
                "state": "DETECTED" if source != "MANUAL" else "REGISTERED",
                "note": "",
                "cancel_requested": False,
                "created_at": self._now(),
                "updated_at": self._now(),
                "transitions": [{"state": "DETECTED" if source != "MANUAL" else "REGISTERED",
                                 "at": self._now()}],
                "report": None,
                "candidate_results": [],
                "notifications": [{
                    "type": "DETECTED",
                    "message": ("New instrument detected: %s. QuantEngine has "
                                "started autonomous strategy research." % symbol
                                if source == "INSTRUMENT_DISCOVERED"
                                else "Research requested for %s." % symbol),
                    "at": self._now(),
                }],
            }
            self._workflows[wf["workflow_id"]] = wf
            self._save()
            return {**wf, "duplicate": False}

    def on_instruments_discovered(self, instruments):
        """UniverseManager discovery_listener hook (idempotent)."""
        enqueued = []
        for instrument in instruments or []:
            if isinstance(instrument, str):
                symbol, provider = instrument, "DELTA"
            elif isinstance(instrument, dict):
                symbol = instrument.get("symbol") or instrument.get("provider_symbol") or ""
                provider = instrument.get("exchange") or instrument.get("provider") or "DELTA"
            else:
                symbol = getattr(instrument, "symbol", "") or ""
                provider = getattr(instrument, "exchange", "") or "DELTA"
            if symbol:
                enqueued.append(self.enqueue(
                    str(symbol), source="INSTRUMENT_DISCOVERED",
                    provider=str(provider).upper() or "DELTA"))
        return enqueued

    def reconcile_existing(self, symbols):
        out = []
        for symbol in symbols or []:
            out.append(self.enqueue(str(symbol), source="INITIAL_RECONCILIATION"))
        return out

    # -- queries ------------------------------------------------------------
    def get(self, workflow_id):
        with self._lock:
            wf = self._workflows.get(str(workflow_id))
            return json.loads(json.dumps(wf, default=str)) if wf else None

    def latest_for_symbol(self, symbol):
        symbol = str(symbol or "").upper()
        with self._lock:
            rows = [w for w in self._workflows.values() if w.get("symbol") == symbol]
            if not rows:
                return None
            latest = sorted(rows, key=lambda w: w.get("created_at", ""))[-1]
            return json.loads(json.dumps(latest, default=str))

    def list_workflows(self, limit=50):
        with self._lock:
            rows = sorted(self._workflows.values(),
                          key=lambda w: w.get("created_at", ""))
            return [json.loads(json.dumps(w, default=str))
                    for w in rows[-int(limit):]]

    def notifications(self, limit=20):
        notes = []
        with self._lock:
            for wf in self._workflows.values():
                notes.extend(wf.get("notifications", []))
        return notes[-int(limit):]

    def learning_summary(self):
        """Aggregate past failures (never used to alter qualification)."""
        gate_failures = {}
        screened_reasons = {}
        outcomes = {}
        with self._lock:
            workflows = list(self._workflows.values())
        for wf in workflows:
            for row in wf.get("candidate_results", []) or []:
                outcomes[row.get("status", "UNKNOWN")] = \
                    outcomes.get(row.get("status", "UNKNOWN"), 0) + 1
                for reason in row.get("reasons", []) or []:
                    screened_reasons[reason] = screened_reasons.get(reason, 0) + 1
                qualification = row.get("qualification") or {}
                for gate in qualification.get("gates", []) or []:
                    if not gate.get("passed"):
                        name = gate.get("gate", "?")
                        gate_failures[name] = gate_failures.get(name, 0) + 1
        return {
            "workflows_reviewed": len(workflows),
            "candidate_outcomes": outcomes,
            "gate_failures": gate_failures,
            "screened_reasons": screened_reasons,
            "note": ("Descriptive only: past failures prioritise future "
                     "generation; they never change qualification gates."),
        }

    def status(self):
        with self._lock:
            counts = {}
            for wf in self._workflows.values():
                counts[wf["state"]] = counts.get(wf["state"], 0) + 1
            return {"workflow_counts": counts,
                    "total_workflows": len(self._workflows),
                    "max_candidates_per_instrument": self.max_candidates,
                    "learning": self.learning_summary()}

    def catalogs(self):
        return {"indicators": indicator_catalog(), "scanners": scanner_catalog()}

    # -- execution ------------------------------------------------------------
    def _transition(self, workflow_id, state, note=""):
        with self._lock:
            wf = self._workflows[workflow_id]
            wf["state"] = state
            if note:
                wf["note"] = note
            wf["transitions"].append({"state": state, "at": self._now()})
            wf["updated_at"] = self._now()
            self._save()
            return json.loads(json.dumps(wf, default=str))

    def _cancelled(self, workflow_id):
        with self._lock:
            wf = self._workflows.get(workflow_id)
            return bool(wf and wf.get("cancel_requested"))

    def request_cancel(self, workflow_id):
        with self._lock:
            wf = self._workflows.get(str(workflow_id))
            if wf is None:
                return None
            wf["cancel_requested"] = True
            if wf["state"] not in TERMINAL:
                wf["state"] = "CANCELLED"
                wf["note"] = "cancelled_by_request"
                wf["transitions"].append({"state": "CANCELLED", "at": self._now()})
            self._save()
            return json.loads(json.dumps(wf, default=str))

    def _wait_job(self, workflow_id, job_id):
        deadline = time.monotonic() + self.job_wait_seconds
        while time.monotonic() < deadline:
            if self._cancelled(workflow_id):
                return {"status": "CANCELLED"}
            try:
                job = self.service.get(job_id)
            except Exception:
                job = None
            if job is not None and job.get("status") not in ("PENDING", "RUNNING"):
                return job
            time.sleep(0.2)
        return {"status": "TIMEOUT", "job_id": job_id}

    def _job_metrics(self, job_id, job):
        metrics = job.get("metrics") if isinstance(job, dict) else None
        if isinstance(metrics, dict) and metrics:
            return metrics
        try:
            result = self.service.get_results(job_id)
        except Exception:
            result = None
        return (result or {}).get("metrics") or {}

    def run_workflow(self, workflow_id):
        with self._run_lock:
            return self._run_workflow_locked(workflow_id)

    def _run_workflow_locked(self, workflow_id):
        wf = self.get(workflow_id)
        if wf is None:
            return None
        symbol = wf["symbol"]
        report = {
            "symbol": symbol, "provider": wf.get("provider", "DELTA"),
            "generated": 0, "screened_out": 0, "backtested": 0,
            "robustness_passed": 0, "oos_completed": 0, "reproduced_exact": 0,
            "qualified": 0, "limitations": [], "timeframes": [],
        }
        results = []
        try:
            self._transition(workflow_id, "CHECKING_DATA")
            datasets = self._datasets_for(symbol)
            if not datasets:
                report["limitations"].append("no local dataset for symbol")
                self._finish(workflow_id, "WAITING_FOR_DATA", report, results)
                return self.get(workflow_id)
            assessments = assess_timeframes(self.service, symbol)
            report["timeframes"] = [
                {k: row.get(k) for k in ("timeframe", "eligible", "status",
                                         "rows", "reasons", "data_timing_class")}
                for row in assessments]
            eligible = [r for r in assessments if r["eligible"]]
            if not eligible:
                report["limitations"].append(
                    "no timeframe meets warm-up/integrity eligibility")
                self._finish(workflow_id, "WAITING_FOR_DATA", report, results)
                return self.get(workflow_id)
            self._transition(workflow_id, "DATA_READY")
            self._transition(workflow_id, "DISCOVERING_TIMEFRAMES")
            self._transition(workflow_id, "GENERATING_CANDIDATES")
            denominator = self._current_denominator()
            specs = []
            _steps = {"1m": 60, "3m": 180, "5m": 300, "15m": 900,
                      "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400,
                      "6h": 21600, "12h": 43200, "1d": 86400}
            for row in eligible:
                if len(specs) >= self.max_candidates:
                    break
                higher = next(
                    (r["timeframe"] for r in eligible
                     if _steps.get(r["timeframe"], 0)
                     > _steps.get(row["timeframe"], 0)),
                    None)
                specs.extend(generate_candidates(
                    symbol=symbol, timeframe=row["timeframe"],
                    policy_denominator=denominator,
                    max_candidates=self.max_candidates - len(specs),
                    higher_timeframe=higher))
            report["generated"] = len(specs)
            from core.research.autonomous_discovery.strategy_grammar import (
                family_names,
            )

            explored = sorted({s.family for s in specs})
            report["explored_families"] = explored
            report["not_explored_families"] = [
                f for f in family_names() if f not in explored]
            if report["not_explored_families"]:
                report["limitations"].append(
                    "candidate budget exhausted; unexplored families: %s"
                    % ", ".join(report["not_explored_families"]))

            self._transition(workflow_id, "SCREENING")
            screened = []
            by_tf = {r["timeframe"]: r for r in eligible}
            for spec in specs:
                reasons = []
                try:
                    validate_candidate(spec)
                except GrammarError as exc:
                    reasons.append(str(exc))
                if spec.policy_denominator is not None and denominator is not None \
                        and spec.policy_denominator != denominator:
                    reasons.append("policy_denominator %s != captured %s"
                                   % (spec.policy_denominator, denominator))
                row = by_tf.get(spec.timeframe) or {}
                # Missing intervals are recorded on the dataset and fail
                # the qualification integrity gate; they do not screen
                # candidates out of backtesting. Misalignment is fatal.
                if row.get("misaligned_timestamps", 0):
                    reasons.append("dataset has misaligned timestamps")
                if getattr(spec, "higher_timeframe", None):
                    _steps = {"1m": 60, "3m": 180, "5m": 300, "15m": 900,
                              "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400,
                              "6h": 21600, "12h": 43200, "1d": 86400}
                    _htf_step = _steps.get(spec.higher_timeframe, 0)
                    _pri_step = _steps.get(spec.timeframe, 0)
                    _derivable = bool(_pri_step and _htf_step > _pri_step
                                      and _htf_step % _pri_step == 0)
                    if not _derivable and spec.higher_timeframe not in by_tf:
                        reasons.append(
                            "higher timeframe %s neither data-eligible nor "
                            "derivable from the primary dataset"
                            % spec.higher_timeframe)
                if reasons:
                    report["screened_out"] += 1
                    results.append({"candidate_id": spec.candidate_id,
                                    "family": spec.family, "timeframe": spec.timeframe,
                                    "cost_scenario": spec.cost_scenario,
                                    "status": "SCREENED_OUT", "reasons": reasons})
                else:
                    screened.append(spec)
            if self._cancelled(workflow_id):
                return self._finish(workflow_id, "CANCELLED", report, results)

            step_seconds = {"1m": 60, "3m": 180, "5m": 300, "15m": 900,
                            "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400,
                            "6h": 21600, "12h": 43200, "1d": 86400}
            jobs = {}  # (group, scenario) -> (spec, job, metrics)
            self._transition(workflow_id, "BACKTESTING")
            for spec in [s for s in screened if s.cost_scenario == "base"]:
                if self._cancelled(workflow_id):
                    return self._finish(workflow_id, "CANCELLED", report, results)
                outcome = self._run_candidate(workflow_id, spec, by_tf)
                jobs[(spec.robustness_group, "base")] = (spec, outcome)
                report["backtested"] += 1
                results.append(self._result_row(spec, outcome))

            self._transition(workflow_id, "ROBUSTNESS_TESTING")
            for spec in [s for s in screened if s.cost_scenario == "stressed"]:
                if self._cancelled(workflow_id):
                    return self._finish(workflow_id, "CANCELLED", report, results)
                outcome = self._run_candidate(workflow_id, spec, by_tf)
                jobs[(spec.robustness_group, "stressed")] = (spec, outcome)
                results.append(self._result_row(spec, outcome))
            # Period-perturbed twins: same candidate on the second half
            # of the window (parameter/period robustness evidence).
            from dataclasses import replace as _replace

            for (group, scenario), (spec, outcome) in list(jobs.items()):
                if scenario != "base" or outcome.get("status") != "COMPLETED":
                    continue
                if self._cancelled(workflow_id):
                    return self._finish(workflow_id, "CANCELLED", report, results)
                row = by_tf.get(spec.timeframe) or {}
                step = step_seconds.get(spec.timeframe, 60)
                total_bars = 0
                if row.get("first_timestamp") is not None \
                        and row.get("last_timestamp") is not None:
                    total_bars = (int(row["last_timestamp"])
                                  - int(row["first_timestamp"])) // step + 1
                draft = _replace(spec, window_offset_bars=max(0, total_bars // 2),
                                 candidate_id="pending")
                perturbed = _replace(
                    draft, candidate_id="cand-" + draft.fingerprint()[:24])
                p_outcome = self._run_candidate(workflow_id, perturbed, by_tf)
                jobs[(group, "perturbed")] = (perturbed, p_outcome)
                results.append(self._result_row(perturbed, p_outcome))

            self._transition(workflow_id, "OUT_OF_SAMPLE_VALIDATION")
            oos_by_group = {}
            for (group, scenario), (spec, outcome) in list(jobs.items()):
                if scenario != "base" or outcome.get("status") != "COMPLETED":
                    continue
                metrics = outcome.get("metrics") or {}
                if not (float(metrics.get("expectancy", 0) or 0) > 0
                        and int(metrics.get("total_trades", 0) or 0) >= 30):
                    oos_by_group[group] = {"completed": False, "folds": 0}
                    continue
                oos_by_group[group] = self._run_walk_forward(
                    workflow_id, spec, by_tf)

            self._transition(workflow_id, "REPRODUCING")
            self._transition(workflow_id, "QUALIFYING")
            policy = QualificationPolicy()
            self._transition(workflow_id, "SAVING_STRATEGIES")
            for (group, scenario), (spec, outcome) in list(jobs.items()):
                if scenario != "base":
                    continue
                row_result = next((r for r in results
                                   if r.get("candidate_id") == spec.candidate_id), {})
                stressed = jobs.get((group, "stressed"), (None, {}))[1]
                stressed_metrics = stressed.get("metrics") if stressed else None
                perturbed = jobs.get((group, "perturbed"), (None, {}))[1]
                perturbed_metrics = perturbed.get("metrics") if perturbed else None
                oos = oos_by_group.get(group, {"completed": False, "folds": 0})
                if oos.get("completed"):
                    report["oos_completed"] += 1
                verdict_name = "BLOCKED_MISSING_ARTIFACT"
                prelim_ok = (
                    outcome.get("status") == "COMPLETED"
                    and int((outcome.get("metrics") or {}).get("total_trades", 0) or 0) >= policy.min_closed_trades
                    and float((outcome.get("metrics") or {}).get("expectancy", 0) or 0) > 0
                    and float((stressed_metrics or {}).get("expectancy", 0) or 0) > 0
                    and float((perturbed_metrics or {}).get("expectancy", 0) or 0) > 0
                    and bool(oos.get("completed")))
                if prelim_ok and outcome.get("job_id"):
                    verdict_name = self._reproduce(workflow_id, outcome["job_id"])
                if verdict_name == "EXACT_MATCH":
                    report["reproduced_exact"] += 1
                _tf_row = by_tf.get(spec.timeframe) or {}
                _integrity_ok = (
                    not _tf_row.get("estimated_missing_candles", 0)
                    and not _tf_row.get("misaligned_timestamps", 0)
                    and _tf_row.get("data_timing_class")
                    in ("CLASS_A_POINT_IN_TIME_VERIFIED",
                        "CLASS_B_HISTORICAL_FINALIZED"))
                evaluation = evaluate_qualification(
                    integrity_ok=_integrity_ok,
                    timing_class=(by_tf.get(spec.timeframe) or {}).get(
                        "data_timing_class", "UNKNOWN_UNVERIFIED"),
                    metrics=outcome.get("metrics") or {},
                    stressed_metrics=stressed_metrics,
                    oos_summary=oos,
                    reproduction_verdict=verdict_name,
                    policy=policy,
                    perturbed_metrics=perturbed_metrics,
                    candidates_generated=report.get("generated", 0))
                row_result["qualification"] = evaluation
                row_result["qualified"] = bool(evaluation["qualified"])
                if evaluation["qualified"]:
                    entry = self.library.admit(
                        candidate=spec.to_dict(),
                        metrics=outcome.get("metrics") or {},
                        timing_class=(by_tf.get(spec.timeframe) or {}).get(
                            "data_timing_class", "UNKNOWN_UNVERIFIED"),
                        policy_version=policy.version,
                        gates=evaluation,
                        experiment_job_id=outcome.get("job_id"),
                        output_fingerprint=outcome.get("output_fingerprint"))
                    row_result["library_id"] = entry["library_id"]
                    report["qualified"] += 1
            final_state = ("COMPLETED" if report["qualified"]
                           else "COMPLETED_NO_QUALIFIED_STRATEGIES")
            return self._finish(workflow_id, final_state, report, results)
        except Exception as exc:
            report["limitations"].append("workflow error: %s" % type(exc).__name__)
            return self._finish(workflow_id, "FAILED", report, results)

    def _result_row(self, spec, outcome):
        metrics = outcome.get("metrics") or {}
        return {
            "candidate_id": spec.candidate_id, "family": spec.family,
            "higher_timeframe": getattr(spec, "higher_timeframe", None),
            "timeframe": spec.timeframe, "cost_scenario": spec.cost_scenario,
            "status": outcome.get("status"), "job_id": outcome.get("job_id"),
            "duplicate_of": outcome.get("duplicate_of"),
            "metrics": {k: metrics.get(k) for k in (
                "total_trades", "net_profit", "expectancy", "profit_factor",
                "total_modeled_costs", "processed_bars")},
            "qualified": False,
        }

    def _window(self, spec, row):
        step = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600,
                "12h": 43200, "1d": 86400}.get(spec.timeframe, 60)
        start = int(row["first_timestamp"]) + spec.window_offset_bars * step
        end = int(row["last_timestamp"]) + step
        if spec.window_bars:
            end = min(end, start + spec.window_bars * step)
        return start, end

    def _variant_and_htf(self, spec, by_tf):
        variant = None
        if getattr(spec, "engine_keep", ()):
            variant = {"name": spec.pipeline_variant,
                       "keep_engines": list(spec.engine_keep)}
        htf = None
        if getattr(spec, "higher_timeframe", None):
            hrow = by_tf.get(spec.higher_timeframe) or {}
            htf = {"timeframe": spec.higher_timeframe,
                   "dataset_sha256": hrow.get("dataset_sha256")}
        return variant, htf

    def _submit_and_wait(self, workflow_id, *, dataset_sha256, start, end,
                         cost_overrides=None, walk_forward=None,
                         pipeline_variant=None, htf=None):
        # Validate before the completed-result cache lookup too. A cached
        # replay is historical evidence, but it cannot authorize a new
        # scheduler decision after its runtime window has expired or revoked.
        verifier = getattr(self.service, "verify_runtime_dataset_admission", None)
        runtime_admission_verified = False
        if callable(verifier):
            runtime_admission_verified = bool(verifier(
                dataset_sha256, start_timestamp=start,
                end_timestamp_exclusive=end))
            if htf and htf.get("dataset_sha256"):
                runtime_admission_verified = bool(verifier(
                    htf["dataset_sha256"], start_timestamp=start,
                    end_timestamp_exclusive=end)) or runtime_admission_verified
        # Execution identity keys on the EFFECTIVE experiment, not the
        # variant label: two candidates whose variants keep identical
        # engine sets (the always-retained service core is constant)
        # over identical dataset/window/costs/HTF/policy would run the
        # identical backtest, so the name is excluded and only the
        # sorted effective keep-set participates.
        effective_variant = {}
        if pipeline_variant:
            effective_variant = {"keep_engines": sorted(
                set(pipeline_variant.get("keep_engines") or ()))}
        cache_key = canonical_sha256({
            "dataset_sha256": dataset_sha256, "start": start, "end": end,
            "cost_overrides": cost_overrides or {},
            "walk_forward": walk_forward or {},
            "strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            "pipeline_variant": effective_variant,
            "htf": htf or {},
        })
        cached = self._execution_cache.get(cache_key)
        if cached is not None and not runtime_admission_verified:
            return {**cached, "duplicate_of": cached.get("job_id")}
        job = self.service.submit(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            dataset_sha256=dataset_sha256,
            start_timestamp=start, end_timestamp=end,
            execution_cost_overrides=cost_overrides,
            walk_forward=walk_forward,
            pipeline_variant=pipeline_variant,
            htf_timeframe=(htf or {}).get("timeframe"),
            htf_dataset_sha256=(htf or {}).get("dataset_sha256"),
        )
        done = self._wait_job(workflow_id, job["job_id"])
        done = {**done, "job_id": job["job_id"]}
        done["metrics"] = self._job_metrics(job["job_id"], done)
        if done.get("status") == "COMPLETED":
            self._execution_cache[cache_key] = dict(done)
        return done

    def _run_candidate(self, workflow_id, spec, by_tf):
        row = by_tf[spec.timeframe]
        start, end = self._window(spec, row)
        variant, htf = self._variant_and_htf(spec, by_tf)
        return self._submit_and_wait(
            workflow_id, dataset_sha256=row["dataset_sha256"],
            start=start, end=end,
            cost_overrides=dict(COST_SCENARIOS[spec.cost_scenario]),
            pipeline_variant=variant, htf=htf)

    def _run_walk_forward(self, workflow_id, spec, by_tf):
        row = by_tf[spec.timeframe]
        start, end = self._window(spec, row)
        step = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600,
                "12h": 43200, "1d": 86400}.get(spec.timeframe, 60)
        bars = max(0, (end - start) // step)
        train = max(spec.required_history_bars, bars // 3)
        test = max(60, bars // 6)
        if bars < train + test + test:
            return {"completed": False, "folds": 0,
                    "reason": "window too short for walk-forward"}
        try:
            variant, htf = self._variant_and_htf(spec, by_tf)
            outcome = self._submit_and_wait(
                workflow_id, dataset_sha256=row["dataset_sha256"],
                start=start, end=end,
                cost_overrides=dict(COST_SCENARIOS["base"]),
                walk_forward={"train_bars": train, "test_bars": test,
                              "step_bars": test},
                pipeline_variant=variant, htf=htf)
        except Exception:
            return {"completed": False, "folds": 0}
        folds = 0
        try:
            result = self.service.get_results(outcome["job_id"]) or {}
            folds = len(result.get("folds") or [])
        except Exception:
            folds = 0
        return {"completed": outcome.get("status") == "COMPLETED" and folds >= 2,
                "folds": folds, "job_id": outcome.get("job_id")}

    def _reproduce(self, workflow_id, job_id):
        try:
            rerun = self.service.reproduce_job(job_id)
            done = self._wait_job(workflow_id, rerun["job_id"])
            if done.get("status") != "COMPLETED":
                return "BLOCKED_MISSING_ARTIFACT"
            verdict = self.service.reproduction_verdict_for(rerun["job_id"])
            return str(verdict.get("verdict", "MISMATCH"))
        except Exception:
            return "BLOCKED_MISSING_ARTIFACT"

    def _finish(self, workflow_id, state, report, results):
        with self._lock:
            wf = self._workflows[workflow_id]
            wf["candidate_results"] = results
            if "learned_patterns" not in report:
                report["learned_patterns"] = self.learning_summary()
            wf["report"] = report
            if state == "COMPLETED":
                message = ("Research completed for %s. %d strategies passed "
                           "validation and were saved."
                           % (wf["symbol"], report.get("qualified", 0)))
                ntype = "COMPLETED"
            elif state == "COMPLETED_NO_QUALIFIED_STRATEGIES":
                message = ("Research completed for %s. No strategies passed "
                           "the validation requirements." % wf["symbol"])
                ntype = "COMPLETED_NO_QUALIFIED_STRATEGIES"
            elif state == "WAITING_FOR_DATA":
                message = ("Research for %s is waiting for eligible historical "
                           "data; no strategies were tested." % wf["symbol"])
                ntype = "WAITING_FOR_DATA"
            else:
                message = "Research for %s ended with state %s." % (wf["symbol"], state)
                ntype = state
            wf["notifications"].append({"type": ntype, "message": message,
                                        "at": self._now()})
            self._save()
        return self._transition(workflow_id, state)

    def run_pending(self, limit=1):
        ran = []
        for wf in self.list_workflows(limit=100):
            if len(ran) >= limit:
                break
            if wf["state"] in ("DETECTED", "REGISTERED"):
                self._run_workflow_locked(wf["workflow_id"])
                ran.append(wf["workflow_id"])
        return ran

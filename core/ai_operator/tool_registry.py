"""Typed, allowlisted AI Operator tool registry.

Every tool wraps an existing QuantEngine service (research backtest
service, strategy registry, market-data journals). There is no shell,
no code-execution, no credential, and no live-order tool — by
construction, not by prompt instruction.
"""
from __future__ import annotations

import json
import time as _time
from dataclasses import dataclass
from pathlib import Path

from core.ai_operator.safety_policy import TOOL_MIN_MODE
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

_TIMEFRAME_SECONDS = {"1m": 60, "3m": 180, "5m": 300, "15m": 900,
                      "30m": 1800, "1h": 3600, "2h": 7200, "4h": 14400,
                      "6h": 21600, "12h": 43200, "1d": 86400}


class ToolArgumentError(ValueError):
    pass


@dataclass
class ToolContext:
    backtest_service: object = None
    discovery_scheduler: object = None
    deliveries_journal: object = None
    normalized_journal: object = None
    clock: object = None
    task_id: str = ""
    prior_results: dict = None

    def now(self):
        return int(self.clock()) if self.clock else int(_time.time())

    def service(self):
        if self.backtest_service is None:
            raise ToolArgumentError("research backtest service is unavailable")
        return self.backtest_service

    def scheduler(self):
        if self.discovery_scheduler is None:
            raise ToolArgumentError("autonomous discovery scheduler is unavailable")
        return self.discovery_scheduler


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_schema: dict
    handler: object

    @property
    def min_mode(self):
        return TOOL_MIN_MODE[self.name]


def validate_args(spec: ToolSpec, args) -> dict:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolArgumentError("tool arguments must be an object")
    unknown = set(args) - set(spec.args_schema)
    if unknown:
        raise ToolArgumentError("unknown tool arguments: %s" % ", ".join(sorted(unknown)))
    for field, (kind, required) in spec.args_schema.items():
        if field not in args or args[field] is None:
            if required:
                raise ToolArgumentError("missing required argument: %s" % field)
            continue
        value = args[field]
        if kind == "str" and not isinstance(value, str):
            raise ToolArgumentError("%s must be a string" % field)
        if kind == "int" and (isinstance(value, bool) or not isinstance(value, int)):
            raise ToolArgumentError("%s must be an integer" % field)
        if kind == "dict" and not isinstance(value, dict):
            raise ToolArgumentError("%s must be an object" % field)
    return dict(args)


# -- handlers ---------------------------------------------------------------

def _inspect_system_health(ctx, args):
    service = ctx.service()
    queue = service.queue_status() if callable(getattr(service, "queue_status", None)) else {}
    recent = service.recent() if callable(getattr(service, "recent", None)) else []
    completed_ids = [job.get("job_id") for job in recent
                     if isinstance(job, dict) and job.get("status") == "COMPLETED"]
    failed = [job.get("job_id") for job in recent
              if isinstance(job, dict) and job.get("status") == "FAILED"]
    return {
        "queue_status": queue.get("status_counts", queue) if isinstance(queue, dict) else queue,
        "recent_job_count": len(recent),
        "completed_job_ids": completed_ids,
        "failed_job_ids": failed,
        "failed_count": len(failed),
    }


def _inspect_market_data_health(ctx, args):
    path = ctx.deliveries_journal
    if not path or not Path(path).exists():
        return {"verdict": "UNAVAILABLE", "problems": [
            "closed-candle delivery journal not found; feed health cannot be established"],
            "symbols": {}}
    per_symbol = {}
    stamps = {}
    lines = Path(path).read_text(encoding="utf-8").splitlines()[-20000:]
    now = ctx.now()
    for line in lines:
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            continue
        symbol = str(record.get("symbol", "") or "")
        stamp = record.get("candle_start_timestamp")
        observed = record.get("observed_at")
        if not symbol or not isinstance(stamp, int) or not isinstance(observed, int):
            continue
        resolution = str(record.get("resolution", "1m") or "1m")
        entry = per_symbol.setdefault(symbol, {
            "timeframe": resolution, "deliveries": 0,
            "last_candle_timestamp": stamp, "last_observed_at": observed,
            "missing_intervals_estimate": 0})
        entry["deliveries"] += 1
        if stamp not in stamps.setdefault(symbol, set()):
            stamps[symbol].add(stamp)
    problems = []
    for symbol, entry in per_symbol.items():
        step = _TIMEFRAME_SECONDS.get(entry["timeframe"], 60)
        ordered = sorted(stamps[symbol])
        missing = 0
        for earlier, later in zip(ordered, ordered[1:]):
            delta = later - earlier
            if delta > step:
                missing += delta // step - 1
        entry["missing_intervals_estimate"] = int(missing)
        age = now - entry["last_observed_at"]
        entry["last_delivery_age_seconds"] = int(age)
        if age > 300:
            problems.append("%s deliveries stale for %ss" % (symbol, int(age)))
        if missing:
            problems.append("%s has ~%d missing candle interval(s) in the retained journal window"
                            % (symbol, missing))
    if not per_symbol:
        return {"verdict": "UNAVAILABLE", "problems": [
            "delivery journal contains no usable records"], "symbols": {}}
    return {
        "verdict": "DEGRADED" if problems else "HEALTHY",
        "problems": problems,
        "symbols": per_symbol,
    }


def _read_service_dataset(ctx, sha):
    service = ctx.service()
    reader = getattr(service, "_read_dataset", None)
    if not callable(reader):
        raise ToolArgumentError("dataset reader unavailable")
    return reader(sha)


def _check_candle_integrity(ctx, args):
    dataset = _read_service_dataset(ctx, args["dataset_sha256"])
    from core.research.strategy_lab import classify_timing_class

    timestamps = dataset["timestamps"]
    step = _TIMEFRAME_SECONDS.get(dataset["timeframe"], 60)
    return {
        "status": "OK",
        "dataset_sha256": dataset["sha256"],
        "symbol": dataset["symbol"],
        "timeframe": dataset["timeframe"],
        "rows": len(timestamps),
        "first_timestamp": timestamps[0],
        "last_timestamp": timestamps[-1],
        "end_exclusive": timestamps[-1] + step,
        "gap_intervals": dataset.get("gap_interval_count", 0),
        "estimated_missing": dataset.get("estimated_missing_candles", 0),
        "misaligned": dataset.get("misaligned_timestamps", 0),
        "data_timing_class": classify_timing_class(
            dataset.get("timing_provenance") or {"source": "UNVERIFIED_LOCAL_CACHE"}),
    }


def _inspect_dataset_provenance(ctx, args):
    dataset = _read_service_dataset(ctx, args["dataset_sha256"])
    return {
        "dataset_sha256": dataset["sha256"],
        "symbol": dataset["symbol"],
        "timeframe": dataset["timeframe"],
        "source_order": dataset.get("source_order"),
        "timing_provenance": dataset.get("timing_provenance"),
        "status": "UNVERIFIED_LOCAL_CACHE",
    }


def _inspect_expiry_recorder(ctx, args):
    service = ctx.backtest_service
    if service is None or not callable(getattr(service, "expiry_squeeze_recorder_status", None)):
        return {"available": False, "reason": "research service unavailable"}
    status = service.expiry_squeeze_recorder_status()
    return {"available": True, "sessions": status.get("sessions", []),
            "unavailable": status.get("unavailable", []),
            "live_recording_possible": False,
            "capabilities": status.get("capabilities", {})}


def _inspect_nse_provider(ctx, args):
    service = ctx.backtest_service
    if service is None or not callable(getattr(service, "nse_provider_status", None)):
        return {"available": False, "reason": "research service unavailable",
                "data_use_state": "CAPABILITY_PROBE_ONLY"}
    return service.nse_provider_status()


def _inspect_accumulation(ctx, args):
    service = ctx.backtest_service
    if service is None or not callable(getattr(service, "accumulation_status", None)):
        return {"available": False, "reason": "research service unavailable"}
    return service.accumulation_status()


def _list_available_strategies(ctx, args):
    from core.research.strategy_lab import builtin_spec

    version = ""
    service = ctx.backtest_service
    if service is not None and callable(getattr(service, "available_strategies", None)):
        try:
            available = service.available_strategies() or []
            if available:
                version = str(available[0].get("strategy_version", "") or "")
        except Exception:
            version = ""
    return {"strategies": [builtin_spec(version).to_dict()]}


def _run_research_backtest(ctx, args):
    service = ctx.service()
    job = service.submit(
        strategy_id=args.get("strategy_id") or INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        dataset_sha256=args["dataset_sha256"],
        start_timestamp=args["start_timestamp"],
        end_timestamp=args["end_timestamp"],
        execution_cost_overrides=args.get("execution_cost_overrides"),
    )
    verified = service.get(job["job_id"]) if callable(getattr(service, "get", None)) else None
    return {"job_id": job["job_id"],
            "status": (verified or {}).get("status", job.get("status")),
            "verified": verified is not None}


def _reproduce_experiment(ctx, args):
    service = ctx.service()
    rerun = service.reproduce_job(args["job_id"])
    return {"job_id": rerun["job_id"], "reproduces": args["job_id"],
            "status": rerun.get("status")}


def _compare_experiments(ctx, args):
    service = ctx.service()
    def _one(job_id):
        job = service.get(job_id)
        if job is None:
            raise ToolArgumentError("experiment not found: %s" % job_id)
        return {"job_id": job.get("job_id"), "status": job.get("status"),
                "config_fingerprint": job.get("config_fingerprint"),
                "output_fingerprint": job.get("output_fingerprint"),
                "metrics": job.get("metrics")}

    first, second = _one(args["job_id_a"]), _one(args["job_id_b"])
    return {"a": first, "b": second,
            "same_config": first["config_fingerprint"] == second["config_fingerprint"]
            and first["config_fingerprint"] is not None,
            "same_output": first["output_fingerprint"] == second["output_fingerprint"]
            and first["output_fingerprint"] is not None}


def _inspect_risk_rejections(ctx, args):
    service = ctx.service()
    result = service.get_results(args["job_id"])
    if result is None:
        raise ToolArgumentError("completed result unavailable for job")
    ledger = result.get("decision_ledger") or {}
    samples = []
    for record in ledger.get("records", []):
        if str(record.get("terminal_outcome", "")) == "REJECTED":
            sample = {"setup_id": record.get("setup_id", "")}
            for section in ("setup", "order"):
                payload = record.get(section) or {}
                if isinstance(payload, dict):
                    for key, value in payload.items():
                        if "reason" in key.lower() and value:
                            sample[key] = value
            samples.append(sample)
        if len(samples) >= 5:
            break
    return {"outcome_counts": ledger.get("outcome_counts", {}),
            "rejection_samples": samples,
            "journal_identity": ledger.get("journal_content_identity")}


def _inspect_research_journal(ctx, args):
    service = ctx.backtest_service
    if service is None or not callable(getattr(service, "opportunity_archives", None)):
        return {"verdict": "UNAVAILABLE", "archives": 0}
    archives = service.opportunity_archives()
    count = len(archives) if isinstance(archives, (list, tuple)) else 0
    return {"verdict": "AVAILABLE", "archives": count,
            "detail": archives if count <= 20 else "truncated"}


def _get_job_status(ctx, args):
    service = ctx.service()
    job = service.get(args["job_id"]) if callable(getattr(service, "get", None)) else None
    if job is None:
        raise ToolArgumentError("job not found: %s" % args["job_id"])
    return {"job_id": job.get("job_id"), "status": job.get("status"),
            "progress_state": job.get("progress_state"),
            "progress_percent": job.get("progress_percent"),
            "failure_code": job.get("failure_code")}


def _cancel_research_job(ctx, args):
    service = ctx.service()
    cancelled = service.cancel_job(args["job_id"])
    return {"job_id": cancelled.get("job_id"), "status": cancelled.get("status")}


def _generate_diagnostic_report(ctx, args):
    prior = ctx.prior_results or {}
    return {"prior_steps_summarised": len(prior),
            "tools_used": sorted(prior)}


def _list_research_instruments(ctx, args):
    scheduler = ctx.scheduler()
    return {"workflows": scheduler.list_workflows(limit=50),
            "notifications": scheduler.notifications(limit=10)}


def _inspect_instrument_research_status(ctx, args):
    scheduler = ctx.scheduler()
    workflow = scheduler.latest_for_symbol(args["symbol"])
    if workflow is None:
        raise ToolArgumentError("no research workflow for %s" % args["symbol"])
    return workflow


def _discover_instrument_timeframes(ctx, args):
    from core.research.autonomous_discovery.timeframe_discovery import (
        assess_timeframes,
    )

    return {"symbol": args["symbol"],
            "timeframes": assess_timeframes(ctx.service(), args["symbol"])}


def _inspect_indicator_catalog(ctx, args):
    from core.research.autonomous_discovery.indicator_catalog import (
        indicator_catalog,
    )

    return indicator_catalog()


def _inspect_scanner_catalog(ctx, args):
    from core.research.autonomous_discovery.indicator_catalog import (
        scanner_catalog,
    )

    return scanner_catalog()


def _start_instrument_autonomous_research(ctx, args):
    scheduler = ctx.scheduler()
    workflow = scheduler.enqueue(args["symbol"], source="AI_OPERATOR_MANUAL")
    if workflow.get("state") in ("DETECTED", "REGISTERED"):
        workflow = scheduler.run_workflow(workflow["workflow_id"])
    return {"workflow_id": workflow["workflow_id"],
            "symbol": workflow.get("symbol"),
            "state": workflow.get("state"),
            "report": workflow.get("report")}


def _get_discovery_job_status(ctx, args):
    scheduler = ctx.scheduler()
    workflow = scheduler.get(args["workflow_id"])
    if workflow is None:
        raise ToolArgumentError("discovery workflow not found: %s" % args["workflow_id"])
    return {"workflow_id": workflow["workflow_id"], "symbol": workflow.get("symbol"),
            "state": workflow.get("state"), "progress_note": workflow.get("note", "")}


def _get_candidate_summary(ctx, args):
    scheduler = ctx.scheduler()
    workflow = scheduler.latest_for_symbol(args["symbol"])
    if workflow is None:
        return {"symbol": args["symbol"], "candidate_results": [],
                "note": "no research workflow for symbol"}
    return {"symbol": args["symbol"],
            "candidate_results": workflow.get("candidate_results", []),
            "report": workflow.get("report")}


def _library_entries(ctx, symbol=None):
    scheduler = ctx.scheduler()
    return scheduler.library.list_entries(symbol=symbol)


def _get_qualified_strategies(ctx, args):
    symbol = args.get("symbol") or None
    entries = _library_entries(ctx, symbol=symbol)
    return {"strategies": entries, "count": len(entries),
            "empty_message": None if entries else "NO STRATEGIES PASSED VALIDATION"}


def _compare_qualified_strategies(ctx, args):
    scheduler = ctx.scheduler()
    first = scheduler.library.get(args["library_id_a"])
    second = scheduler.library.get(args["library_id_b"])
    if first is None or second is None:
        raise ToolArgumentError("qualified strategy not found")
    return {"a": first, "b": second}


def _reproduce_qualified_strategy(ctx, args):
    scheduler = ctx.scheduler()
    entry = scheduler.library.get(args["library_id"])
    if entry is None:
        raise ToolArgumentError("qualified strategy not found: %s" % args["library_id"])
    job_id = entry.get("experiment_job_id")
    if not job_id:
        raise ToolArgumentError("qualified strategy has no experiment job")
    return _reproduce_experiment(ctx, {"job_id": job_id})


def _revalidate_strategy(ctx, args):
    scheduler = ctx.scheduler()
    entry = scheduler.library.get(args["library_id"])
    if entry is None:
        raise ToolArgumentError("qualified strategy not found: %s" % args["library_id"])
    candidate = entry.get("candidate") or {}
    symbol = candidate.get("symbol")
    if not symbol:
        raise ToolArgumentError("qualified strategy has no symbol")
    workflow = scheduler.enqueue(symbol, source="REVALIDATION")
    if workflow.get("state") in ("DETECTED", "REGISTERED"):
        workflow = scheduler.run_workflow(workflow["workflow_id"])
    return {"workflow_id": workflow["workflow_id"], "symbol": symbol,
            "state": workflow.get("state"), "report": workflow.get("report")}


def _get_instrument_research_report(ctx, args):
    scheduler = ctx.scheduler()
    workflow = scheduler.latest_for_symbol(args["symbol"])
    if workflow is None:
        return {"symbol": args["symbol"], "report": None,
                "note": "no research workflow for symbol"}
    return {"symbol": args["symbol"], "state": workflow.get("state"),
            "report": workflow.get("report"),
            "candidate_results": workflow.get("candidate_results", []),
            "notifications": workflow.get("notifications", [])}


def default_registry():
    specs = [
        ToolSpec("inspect_system_health", "Research queue and recent job outcomes",
                 {}, _inspect_system_health),
        ToolSpec("inspect_market_data_health", "Live candle-delivery journal health",
                 {}, _inspect_market_data_health),
        ToolSpec("check_candle_integrity", "Validate a dataset's candles, gaps and timing class",
                 {"dataset_sha256": ("str", True)}, _check_candle_integrity),
        ToolSpec("inspect_dataset_provenance", "Dataset provenance and timing evidence",
                 {"dataset_sha256": ("str", True)}, _inspect_dataset_provenance),
        ToolSpec("inspect_expiry_squeeze_recorder", "SENSEX expiry recorder sessions and provider capabilities",
                 {}, _inspect_expiry_recorder),
        ToolSpec("inspect_nse_provider_status", "NSE MCP provider reachability, tools and data-use state",
                 {}, _inspect_nse_provider),
        ToolSpec("inspect_accumulation_status", "Live accumulation sessions and per-symbol journal health",
                 {}, _inspect_accumulation),
        ToolSpec("list_available_strategies", "Registered executable strategies",
                 {}, _list_available_strategies),
        ToolSpec("inspect_risk_rejections", "Rejection outcomes from a completed job's ledger",
                 {"job_id": ("str", True)}, _inspect_risk_rejections),
        ToolSpec("inspect_research_journal", "Opportunity journal archive summary",
                 {}, _inspect_research_journal),
        ToolSpec("get_job_status", "Status and progress of a research job",
                 {"job_id": ("str", True)}, _get_job_status),
        ToolSpec("compare_experiments", "Compare two experiments by fingerprint and metrics",
                 {"job_id_a": ("str", True), "job_id_b": ("str", True)},
                 _compare_experiments),
        ToolSpec("generate_diagnostic_report", "Summarise prior step results into a report",
                 {}, _generate_diagnostic_report),
        ToolSpec("run_research_backtest", "Submit one diagnostic backtest job",
                 {"dataset_sha256": ("str", True), "start_timestamp": ("int", True),
                  "end_timestamp": ("int", True), "strategy_id": ("str", False),
                  "execution_cost_overrides": ("dict", False)},
                 _run_research_backtest),
        ToolSpec("reproduce_experiment", "Re-run a completed experiment from its snapshot",
                 {"job_id": ("str", True)}, _reproduce_experiment),
        ToolSpec("cancel_research_job", "Cancel a queued or running research job",
                 {"job_id": ("str", True)}, _cancel_research_job),
        ToolSpec("list_research_instruments", "Autonomous research workflows by instrument",
                 {}, _list_research_instruments),
        ToolSpec("inspect_instrument_research_status", "Latest research workflow for a symbol",
                 {"symbol": ("str", True)}, _inspect_instrument_research_status),
        ToolSpec("discover_instrument_timeframes", "Eligible timeframes and data readiness",
                 {"symbol": ("str", True)}, _discover_instrument_timeframes),
        ToolSpec("inspect_indicator_catalog", "Implemented indicator inventory",
                 {}, _inspect_indicator_catalog),
        ToolSpec("inspect_scanner_catalog", "Implemented scanner inventory",
                 {}, _inspect_scanner_catalog),
        ToolSpec("start_instrument_autonomous_research", "Run autonomous discovery for a symbol",
                 {"symbol": ("str", True)}, _start_instrument_autonomous_research),
        ToolSpec("get_discovery_job_status", "Discovery workflow state",
                 {"workflow_id": ("str", True)}, _get_discovery_job_status),
        ToolSpec("get_candidate_summary", "Candidate outcomes for a symbol",
                 {"symbol": ("str", True)}, _get_candidate_summary),
        ToolSpec("get_qualified_strategies", "Qualified-only strategy library entries",
                 {"symbol": ("str", False)}, _get_qualified_strategies),
        ToolSpec("reproduce_qualified_strategy", "Reproduce a qualified strategy's experiment",
                 {"library_id": ("str", True)}, _reproduce_qualified_strategy),
        ToolSpec("compare_qualified_strategies", "Compare two qualified library entries",
                 {"library_id_a": ("str", True), "library_id_b": ("str", True)},
                 _compare_qualified_strategies),
        ToolSpec("revalidate_strategy", "Re-run autonomous research for a qualified strategy's symbol",
                 {"library_id": ("str", True)}, _revalidate_strategy),
        ToolSpec("get_instrument_research_report", "Per-instrument research report",
                 {"symbol": ("str", True)}, _get_instrument_research_report),
    ]
    registry = {}
    for spec in specs:
        if spec.name not in TOOL_MIN_MODE:  # registry is allowlist-only
            raise AssertionError("unregistered tool in spec list: %s" % spec.name)
        registry[spec.name] = spec
    return registry

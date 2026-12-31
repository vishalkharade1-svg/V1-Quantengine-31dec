"""Rule-based objective planner (deterministic degraded mode).

No external model is required: intents are matched against the
registered tool vocabulary only. Unknown objectives produce a BLOCKED
plan with guidance instead of invented steps. Prohibited requests are
refused by the safety policy before planning.
"""
from __future__ import annotations

import re

from core.ai_operator.safety_policy import scan_objective

_SHA256 = re.compile(r"\b[0-9a-f]{64}\b")
_JOB_ID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")


def _step(tool, args=None):
    return {"tool": tool, "args": dict(args or {})}


def parse_objective(objective):
    """Return {steps, blocked_reasons, note} for a plain-English objective."""
    text = str(objective or "")
    reasons = scan_objective(text)
    if reasons:
        return {"steps": [], "blocked_reasons": reasons,
                "note": "Refused by safety policy; no tools were invoked."}
    lowered = text.lower()
    sha = _SHA256.search(lowered)
    job = _JOB_ID.search(lowered)
    symbol_match = re.search(r"\b([A-Z][A-Z0-9]{2,19})\b", text)
    symbol = symbol_match.group(1) if symbol_match else None

    if re.search(r"research\s+(every|all|newly)|research\s+new\s+instruments", lowered):
        return {"steps": [
            _step("list_research_instruments"),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Lists autonomous research coverage for every known instrument."}

    if re.search(r"successful\s+strateg|qualified\s+strateg|find.*strateg.*for", lowered) and symbol:
        return {"steps": [
            _step("get_qualified_strategies", {"symbol": symbol}),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Shows only fully qualified library strategies for %s." % symbol}

    if re.search(r"no\s+validated\s+strateg|without.*validated|which\s+instruments", lowered):
        return {"steps": [
            _step("list_research_instruments"),
            _step("get_qualified_strategies"),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Compares research coverage against the qualified library."}

    if re.search(r"enough\s+data|data\s+for\s+(strategy\s+)?discovery|discover.*timeframe", lowered) and symbol:
        return {"steps": [
            _step("discover_instrument_timeframes", {"symbol": symbol}),
            _step("inspect_instrument_research_status", {"symbol": symbol}),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Checks data coverage and eligible timeframes for %s." % symbol}

    if re.search(r"revalidat", lowered):
        return {"steps": [
            _step("get_qualified_strategies", {"symbol": symbol} if symbol else {}),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Lists qualified strategies; use Start research on a symbol to revalidate."}

    if re.search(r"research\s+[a-z]", lowered) and symbol and not re.search(r"backtest", lowered):
        return {"steps": [
            _step("inspect_instrument_research_status", {"symbol": symbol}),
            _step("start_instrument_autonomous_research", {"symbol": symbol}),
            _step("get_instrument_research_report", {"symbol": symbol}),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Runs autonomous discovery for %s (CONTROLLED_AUTONOMY required to start)." % symbol}


    if re.search(r"reproduc", lowered):
        steps = [_step("inspect_system_health")]
        if job:
            steps.append(_step("reproduce_experiment", {"job_id": job.group(0)}))
        else:
            steps.append(_step("reproduce_experiment",
                               {"job_id": "$0.completed_job_ids.0"}))
        steps.append(_step("generate_diagnostic_report"))
        return {"steps": steps, "blocked_reasons": [],
                "note": "Reproduces the latest completed experiment (or the named one) and compares fingerprints."}

    if re.search(r"backtest|run.*(strategy|experiment)", lowered):
        if not sha:
            return {"steps": [], "blocked_reasons": [
                "A backtest needs a dataset SHA-256; paste the 64-character dataset fingerprint from the Research Lab."],
                "note": "No dataset identified; nothing was run."}
        return {"steps": [
            _step("check_candle_integrity", {"dataset_sha256": sha.group(0)}),
            _step("run_research_backtest", {
                "dataset_sha256": sha.group(0),
                "start_timestamp": "$0.first_timestamp",
                "end_timestamp": "$0.end_exclusive",
            }),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Validates the dataset, then submits one diagnostic backtest (CONTROLLED_AUTONOMY required)."}

    if re.search(r"failed.*(job|research)|why.*fail", lowered):
        return {"steps": [
            _step("inspect_system_health"),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Summarises failed jobs and their recorded failure codes."}

    if re.search(r"market.?data|feed|candle|missing|stale|data is broken|data missing", lowered) \
            and not re.search(r"strategy|strategies", lowered):
        steps = [_step("inspect_market_data_health")]
        if sha:
            steps.append(_step("check_candle_integrity",
                               {"dataset_sha256": sha.group(0)}))
        steps.append(_step("generate_diagnostic_report"))
        return {"steps": steps, "blocked_reasons": [],
                "note": "Inspects live delivery journals (and a named dataset when given); never fabricates candles."}

    if re.search(r"strateg", lowered):
        return {"steps": [
            _step("list_available_strategies"),
            _step("inspect_system_health"),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Lists registered strategies and recent experiment outcomes. No strategy is promoted."}

    if re.search(r"daily\s+report|prepare.*report|today'?s\s+report|system\s+report", lowered):
        return {"steps": [
            _step("inspect_system_health"),
            _step("inspect_market_data_health"),
            _step("inspect_research_journal"),
            _step("generate_diagnostic_report"),
        ], "blocked_reasons": [],
            "note": "Daily system + market-data + research summary."}

    if re.search(r"check|health|working|everything|fine|status|problems", lowered):
        return {"steps": [
            _step("inspect_system_health"),
            _step("inspect_market_data_health"),
        ], "blocked_reasons": [],
            "note": "Read-only health inspection of research service and market-data delivery."}

    return {"steps": [], "blocked_reasons": [
        "I could not map that objective to a registered tool. "
        "Try: 'Check whether QuantEngine is working correctly', "
        "'Investigate why market data is missing', "
        "'Run reproducibility checks on completed experiments', or "
        "'Prepare a daily system and research report'."],
        "note": "Unknown objective; no tools were invoked."}

"""Plain-English reporting for AI Operator workflows."""
from __future__ import annotations


def _summarize_result(tool, result):
    if not isinstance(result, dict):
        return str(result)[:200]
    if tool == "inspect_system_health":
        return ("research queue: %s; recent jobs: %s"
                % (result.get("queue_status", "UNAVAILABLE"),
                   result.get("recent_job_count", "?")))
    if tool == "inspect_market_data_health":
        problems = result.get("problems") or []
        return ("market-data verdict %s; %d problem(s) found"
                % (result.get("verdict", "UNKNOWN"), len(problems)))
    if tool == "list_available_strategies":
        names = [s.get("name", "?") for s in result.get("strategies", [])]
        return "registered strategies: %s" % (", ".join(names) or "none")
    if tool in ("run_research_backtest", "reproduce_experiment"):
        return "job %s (%s)" % (result.get("job_id", "?"), result.get("status", "?"))
    if tool == "check_candle_integrity":
        return ("dataset %s: %s rows, %s gaps, timing %s"
                % (result.get("status", "?"), result.get("rows", "?"),
                   result.get("gap_intervals", "?"),
                   result.get("data_timing_class", "?")))
    return "completed"


def build_report(task):
    """Build the user-facing report from a workflow's step results."""
    checked, passed, failed, attention = [], [], [], []
    for index, step in enumerate(task.get("steps", [])):
        label = step.get("tool", "step")
        checked.append(label)
        if step.get("status") == "COMPLETED":
            passed.append("%s: %s" % (label, _summarize_result(label, step.get("result"))))
        elif step.get("status") == "FAILED":
            failed.append("%s failed: %s" % (label, step.get("error", "")))
        elif step.get("status") == "SKIPPED":
            attention.append("%s skipped: %s" % (label, step.get("error", "")))
    state = task.get("state", "")
    if state == "COMPLETED" and not failed:
        headline = "All checks completed successfully."
    elif state == "NEEDS_APPROVAL":
        headline = "Stopped: approval is required before continuing."
    elif state == "BLOCKED":
        headline = "Blocked: %s" % (task.get("note") or "prerequisites missing")
    elif state == "FAILED":
        headline = "Completed with failures — see details below."
    elif state == "CANCELLED":
        headline = "Cancelled by request."
    else:
        headline = "Workflow state: %s" % state
    return {
        "headline": headline,
        "objective": task.get("objective", ""),
        "checked": checked,
        "passed": passed,
        "failed": failed,
        "needs_attention": attention,
        "note": task.get("note", ""),
        "safety": "PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED",
    }

"""Research coverage inventory builder (V3).

Pure aggregation over persisted dataset-catalogue rows (the dicts
returned by ResearchBacktestService.list_datasets). No data is
invented: every field derives from catalogue metadata computed at
dataset-parse time (row counts, spans, gap/misalignment estimates,
timing class, fingerprints). Statuses distinguish catalogued ->
data-available -> validated -> research-eligible -> HTF-eligible,
with qualification-integrity eligibility kept separate (missing
candles block qualification but not discovery, per existing
governance).
"""
from __future__ import annotations

COVERAGE_SCHEMA = "research-coverage/v1"

TIMEFRAME_SECONDS = {
    "1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
    "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600,
    "12h": 43200, "1d": 86400,
}

MIN_RESEARCH_BARS = 200


def _row_statuses(row, eligible_steps_by_symbol):
    rows = int(row.get("rows") or 0)
    misaligned = int(row.get("misaligned_timestamps") or 0)
    missing = int(row.get("estimated_missing_candles") or 0)
    step = TIMEFRAME_SECONDS.get(row.get("timeframe"), 0)
    symbol = row.get("symbol") or ""
    data_available = rows > 0
    data_validated = data_available and misaligned == 0
    research_eligible = data_validated and rows >= MIN_RESEARCH_BARS
    runtime_class_a = row.get("data_timing_class") == "CLASS_A_POINT_IN_TIME_VERIFIED"
    runtime_admitted = (not runtime_class_a
                        or row.get("runtime_admission_status") == "ADMITTED_FOR_RESEARCH")
    research_eligible = research_eligible and runtime_admitted
    higher = [s for s in eligible_steps_by_symbol.get(symbol, ()) if s > step]
    htf_eligible = bool(research_eligible and higher)
    qualification_integrity_eligible = bool(
        research_eligible and missing == 0 and misaligned == 0)
    gaps = []
    if missing:
        gaps.append({"type": "MISSING_CANDLES", "count": missing,
                     "blocks": "QUALIFICATION_ONLY"})
    if misaligned:
        gaps.append({"type": "MISALIGNED_TIMESTAMPS", "count": misaligned,
                     "blocks": "RESEARCH_AND_QUALIFICATION"})
    if rows < MIN_RESEARCH_BARS:
        gaps.append({"type": "INSUFFICIENT_HISTORY", "rows": rows,
                     "minimum": MIN_RESEARCH_BARS,
                     "blocks": "RESEARCH_AND_QUALIFICATION"})
    if runtime_class_a and not runtime_admitted:
        gaps.append({
            "type": "RUNTIME_ADMISSION_REQUIRED",
            "status": row.get("runtime_admission_status", "MISSING"),
            "reason": row.get("runtime_admission_reason") or
                      "active runtime-window admission was not verified",
            "blocks": "RESEARCH_AND_QUALIFICATION",
        })
    if not htf_eligible:
        gaps.append({"type": "NO_HIGHER_TIMEFRAME_HTF", "blocks": "MTF_ONLY"})
    return {
        "catalogued": True,
        "data_available": data_available,
        "data_validated": data_validated,
        "research_eligible": research_eligible,
        "htf_eligible": htf_eligible,
        "qualification_integrity_eligible": qualification_integrity_eligible,
        "cost_model": "RESEARCH_SCENARIOS_ONLY",
        "gaps": gaps,
    }


def build_coverage(datasets, *, collections=None, admissions=None,
                   consumed_windows=None):
    """Aggregate catalogue rows into the coverage inventory dict.

    Each row gains an `untouched_classification` (core.research.untouched)
    computed against the consumed-window registry; `collections` and
    `admissions` are persisted-evidence lists recorded by the caller
    (collection sessions / admission decisions) and echoed verbatim.
    """
    from core.research.untouched import classify_window
    rows_in = [d for d in (datasets or []) if isinstance(d, dict)]
    eligible_steps_by_symbol = {}
    for row in rows_in:
        step = TIMEFRAME_SECONDS.get(row.get("timeframe"), 0)
        class_a_unadmitted = (
            row.get("data_timing_class") == "CLASS_A_POINT_IN_TIME_VERIFIED"
            and row.get("runtime_admission_status") != "ADMITTED_FOR_RESEARCH"
        )
        if step and int(row.get("rows") or 0) >= MIN_RESEARCH_BARS \
                and not int(row.get("misaligned_timestamps") or 0) \
                and not class_a_unadmitted:
            eligible_steps_by_symbol.setdefault(row.get("symbol") or "", set()).add(step)

    matrix = []
    instruments = {}
    for row in sorted(rows_in, key=lambda r: (str(r.get("symbol")), str(r.get("timeframe")))):
        statuses = _row_statuses(row, eligible_steps_by_symbol)
        entry = {
            "instrument": row.get("symbol"),
            "timeframe": row.get("timeframe"),
            "dataset_name": row.get("name"),
            "dataset_sha256": row.get("sha256"),
            "bars": int(row.get("rows") or 0),
            "first_timestamp": row.get("first_timestamp"),
            "last_timestamp": row.get("last_timestamp"),
            "gap_interval_count": int(row.get("gap_interval_count") or 0),
            "estimated_missing_candles": int(row.get("estimated_missing_candles") or 0),
            "misaligned_timestamps": int(row.get("misaligned_timestamps") or 0),
            "data_timing_class": row.get("data_timing_class"),
            "archive_reference": row.get("archive_reference"),
            "runtime_admission_id": row.get("runtime_admission_id"),
            "runtime_admission_status": row.get("runtime_admission_status"),
            "runtime_admission_reason": row.get("runtime_admission_reason"),
            "source_order": row.get("source_order"),
            **statuses,
        }
        step = TIMEFRAME_SECONDS.get(row.get("timeframe"), 60)
        first = row.get("first_timestamp")
        last = row.get("last_timestamp")
        if isinstance(first, (int, float)) and isinstance(last, (int, float)):
            classify_kwargs = {}
            if consumed_windows is not None:
                classify_kwargs["consumed_windows"] = consumed_windows
            novelty = classify_window(
                row.get("symbol") or "", row.get("timeframe") or "",
                int(first), int(last) + step,
                bars=int(row.get("rows") or 0),
                dataset_sha256=row.get("sha256"),
                **classify_kwargs,
            )["classification"]
            entry["novelty_classification"] = novelty
            entry["untouched_classification"] = (
                "NEW_UNTOUCHED_BUT_NOT_ADMITTED"
                if (novelty == "NEW_UNTOUCHED"
                    and row.get("data_timing_class") ==
                        "CLASS_A_POINT_IN_TIME_VERIFIED"
                    and row.get("runtime_admission_status") !=
                        "ADMITTED_FOR_RESEARCH")
                else novelty
            )
        else:
            entry["untouched_classification"] = "INSUFFICIENT_HISTORY"
            entry["novelty_classification"] = "INSUFFICIENT_HISTORY"
        entry["untouched_research_eligible"] = bool(
            entry["untouched_classification"] == "NEW_UNTOUCHED"
            and statuses["research_eligible"])
        matrix.append(entry)
        inst = instruments.setdefault(row.get("symbol") or "", {
            "instrument": row.get("symbol"),
            "timeframes": {},
            "any_research_eligible": False,
            "any_htf_eligible": False,
            "any_qualification_integrity_eligible": False,
        })
        inst["timeframes"][row.get("timeframe")] = entry
        inst["any_research_eligible"] |= statuses["research_eligible"]
        inst["any_htf_eligible"] |= statuses["htf_eligible"]
        inst["any_qualification_integrity_eligible"] |= statuses[
            "qualification_integrity_eligible"]

    gaps = []
    for entry in matrix:
        for gap in entry["gaps"]:
            gaps.append({"instrument": entry["instrument"],
                         "timeframe": entry["timeframe"],
                         "dataset_name": entry["dataset_name"], **gap})
    return {
        "schema": COVERAGE_SCHEMA,
        "source": "persisted dataset catalogue (ResearchBacktestService.list_datasets)",
        "dataset_count": len(matrix),
        "instruments": instruments,
        "matrix": matrix,
        "gaps": gaps,
        "collections": list(collections or []),
        "admissions": list(admissions or []),
    }

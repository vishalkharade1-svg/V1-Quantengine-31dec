"""Read-only, allowlisted summaries for selected historical research reports.

The archive is not a general file browser. Only named report artifacts with
explicit projections are eligible, and every response remains unverified,
diagnostic-only, and non-confirmatory.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import stat


MAX_SUMMARY_ARTIFACT_BYTES = 256 * 1024
PHASE33_EXPECTED_SHA256 = (
    "D5CB5F8B93E9A6E51279162B813DF82C5DDDA9EA2BECD38BCFE70C4B7C69E1C4"
).lower()

ARCHIVE_SUMMARY_PROFILES = {
    "phase17_oos_feasibility.json": "HISTORICAL_OOS_FEASIBILITY",
    "phase18_oos_validation.json": "HISTORICAL_OOS_VALIDATION",
    "phase19_oos_data_extension.json": "HISTORICAL_OOS_DATA_EXTENSION",
    "phase30_oos_evidence_accumulation.json": "HISTORICAL_OOS_EVIDENCE_ACCUMULATION",
    "phase33_oos_readiness_snapshot.json": "FROZEN_PHASE33_READINESS_SNAPSHOT",
}

_OVERVIEW_KEYS = (
    "phase", "name", "title", "status", "final_decision", "edge_status",
    "evidence_classification", "production_ready", "is_production_ready",
    "strategy_parameters_changed", "hypotheses_tested", "symbol", "timeframe",
    "venue", "tier", "completed_trades", "total_bars",
)
_AGGREGATE_KEYS = (
    "gross_pnl", "inconclusive", "losses", "survival_ratio", "survived",
    "tested_periods", "total_bars", "total_completed_trades", "total_fills",
    "total_orders", "total_periods", "unavailable", "wins", "completed_trades",
    "settled_periods", "orders", "fills", "breakeven",
)
_PERIOD_KEYS = (
    "period_id", "status", "start", "end", "bars", "observations",
    "orders", "fills", "completed_trades", "wins", "losses", "breakeven",
    "gross_pnl", "expectancy", "profit_factor", "max_drawdown", "expirations",
    "pending", "structural_invalidations",
)


def _archive_root():
    return Path(__file__).resolve().parents[2] / "research" / "results"


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(
        getattr(info, "st_file_attributes", 0) & reparse_flag
    )


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate object key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("non-finite JSON constant")


def _scalar(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 9_223_372_036_854_775_807 else None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and len(value) <= 160 and not any(
            ord(char) < 32 or ord(char) == 127 for char in value):
        return value
    return None


def _project_fields(source, allowed):
    if not isinstance(source, dict):
        return {}
    projected = {}
    for key in allowed:
        if key in source:
            value = _scalar(source[key])
            if value is not None:
                projected[key] = value
    return projected


def _project_periods(source):
    if not isinstance(source, list):
        return []
    return [
        _project_fields(row, _PERIOD_KEYS)
        for row in source[:12]
        if isinstance(row, dict)
    ]


def _build_summary(name, payload):
    overview = _project_fields(payload, _OVERVIEW_KEYS)
    summary = {"overview": overview}

    if name == "phase17_oos_feasibility.json":
        quality = payload.get("quality")
        if isinstance(quality, dict):
            summary["data_quality"] = {
                "coverage": _project_fields(
                    quality.get("coverage"), ("requested", "received", "actual_intervals",
                                               "expected_intervals", "coverage_pct")),
                "continuity": _project_fields(
                    quality.get("continuity"), ("gap_count", "max_gap_bars")),
                "integrity": _project_fields(
                    quality.get("integrity"), ("duplicates", "malformed_rows",
                                                "missing_intervals", "monotonic",
                                                "nonpositive_prices", "ohlc_violations")),
            }
    elif name == "phase18_oos_validation.json":
        summary["aggregate"] = _project_fields(
            payload.get("aggregate_results"), _AGGREGATE_KEYS
        )
        summary["periods"] = _project_periods(payload.get("per_period_results"))
    elif name == "phase19_oos_data_extension.json":
        summary["sample"] = _project_fields(
            payload.get("sample_adequacy"),
            ("required", "available", "completed_trades", "adequate"),
        )
        summary["span"] = _project_fields(
            payload.get("extended_span"), ("start", "end", "bars", "months"),
        )
    elif name == "phase30_oos_evidence_accumulation.json":
        summary["totals"] = _project_fields(payload.get("totals"), _AGGREGATE_KEYS)
        summary["periods"] = _project_periods(payload.get("periods"))
    elif name == "phase33_oos_readiness_snapshot.json":
        snapshot = payload.get("snapshot")
        summary["readiness"] = _project_fields(
            snapshot,
            ("overall_readiness", "deterministic_identity_status",
             "directional_metadata_status", "economics_status",
             "microstructure_status", "production_isolation_status",
             "production_isolation", "is_production_ready",
             "available_contiguous_bars", "required_contiguous_bars",
             "available_fills", "hypothesis_count", "fill_gap", "fresh_bar_gap"),
        )
        if isinstance(snapshot, dict) and isinstance(snapshot.get("blockers"), list):
            summary["readiness"]["blocker_count"] = len(snapshot["blockers"])

    return summary


def historical_research_summary(sha256: str, root=None):
    """Return a bounded projection for one allowlisted artifact hash.

    A hash is an identifier for the bytes currently observed, not provenance or
    an authenticity certificate. Unsupported names, stale hashes, malformed
    reports, reparse points, and oversized artifacts return ``None``.
    """
    if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        return None
    archive_root = Path(root) if root is not None else _archive_root()
    if _is_reparse_point(archive_root) or not archive_root.is_dir():
        return None
    try:
        resolved_root = archive_root.resolve(strict=True)
    except OSError:
        return None

    for name, report_type in ARCHIVE_SUMMARY_PROFILES.items():
        path = archive_root / name
        if _is_reparse_point(path):
            continue
        try:
            resolved = path.resolve(strict=True)
            if resolved.parent != resolved_root:
                continue
            before = path.stat()
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_SUMMARY_ARTIFACT_BYTES:
                continue
            raw = path.read_bytes()
            after = path.stat()
            if ((before.st_size, before.st_mtime_ns) !=
                    (after.st_size, after.st_mtime_ns) or len(raw) != after.st_size):
                continue
            observed_hash = hashlib.sha256(raw).hexdigest()
            if observed_hash != sha256:
                continue
            if (name == "phase33_oos_readiness_snapshot.json" and
                    observed_hash != PHASE33_EXPECTED_SHA256):
                continue
            payload = json.loads(
                raw.decode("utf-8"), object_pairs_hook=_strict_object,
                parse_constant=_reject_constant,
            )
            if not isinstance(payload, dict):
                continue
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            continue
        return {
            "artifact_name": name,
            "artifact_sha256": observed_hash,
            "artifact_status": "UNVERIFIED_ARCHIVE",
            "report_type": report_type,
            "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_ARCHIVE",
            "source_authenticity": "NOT_ESTABLISHED",
            "oos_independence": "NOT_ESTABLISHED",
            "trading_edge": "NOT_ESTABLISHED",
            "policy_interpretation": "HISTORICAL_ARTIFACT_AS_STORED; active policy was not reapplied",
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "summary": _build_summary(name, payload),
            "limitations": [
                "Only schema-allowlisted summary fields are exposed; raw artifact contents are not returned.",
                "The hash identifies observed bytes and does not establish source authenticity or tamper resistance.",
                "Historical outcomes are not re-evaluated under current policy and do not establish OOS independence or a trading edge.",
            ],
        }
    return None

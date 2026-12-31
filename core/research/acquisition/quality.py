"""
====================================================

QuantEngine -- Phase 17 dataset quality audit.

Research-only, deterministic, stdlib-only. Pure
functions over normalized OHLCV row dicts
({time,open,high,low,close,volume}). No strategy
logic, no thresholds, no execution, no I/O.

Flat / zero-volume bars are COUNTED, never classified:
their provenance (quiescence vs feed artifact) is
indistinguishable from OHLCV alone, so the audit
reports PROVENANCE_UNKNOWN and removes nothing.
====================================================
"""

from __future__ import annotations

import math

ROW_KEYS = ("close", "high", "low", "open", "time", "volume")


def _as_float(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def audit_quality(rows, step=60, requested=None):
    """Audit one normalized candle series.

    rows: sequence of {time,open,high,low,close,volume}.
    step: expected seconds between consecutive bars.
    requested: bars requested from the venue (None = unknown).
    """
    rows = list(rows)
    if isinstance(step, bool):
        raise ValueError("step must be finite and positive")
    try:
        step = float(step)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("step must be finite and positive") from None
    if not math.isfinite(step) or step <= 0:
        raise ValueError("step must be finite and positive")
    received = len(rows)
    malformed = 0
    clean = []
    for row in rows:
        if not isinstance(row, dict):
            malformed += 1
            continue
        if sorted(row.keys()) != sorted(ROW_KEYS):
            malformed += 1
            continue
        ts = row.get("time")
        if not isinstance(ts, int) or isinstance(ts, bool):
            malformed += 1
            continue
        clean.append(row)
    input_stamps = [r["time"] for r in clean]
    stamps = sorted(input_stamps)
    duplicates = len(stamps) - len(set(stamps))
    monotonic = all(b > a for a, b in zip(input_stamps, input_stamps[1:]))
    missing_intervals = 0
    irregular_intervals = 0
    gaps = []
    for a, b in zip(stamps, stamps[1:]):
        interval_count = (b - a) / step
        nearest_count = round(interval_count)
        if not math.isclose(interval_count, nearest_count, rel_tol=0.0,
                            abs_tol=1e-9):
            irregular_intervals += 1
            continue
        skipped = nearest_count - 1
        if skipped > 0:
            missing_intervals += skipped
            gaps.append({"gap_start": a, "gap_end": b,
                         "missing_bars": skipped})
    ohlc_violations = 0
    nonpositive_prices = 0
    invalid_volume = 0
    flat_bars = 0
    zero_volume_bars = 0
    for row in clean:
        o = _as_float(row["open"])
        h = _as_float(row["high"])
        l = _as_float(row["low"])
        c = _as_float(row["close"])
        v = _as_float(row["volume"])
        if None in (o, h, l, c, v):
            malformed += 1
            continue
        if v < 0:
            malformed += 1
            invalid_volume += 1
            continue
        if h < l or h < o or h < c or l > o or l > c:
            ohlc_violations += 1
        if o <= 0 or h <= 0 or l <= 0 or c <= 0:
            nonpositive_prices += 1
        if o == h == l == c:
            flat_bars += 1
        if v == 0:
            zero_volume_bars += 1
    if stamps:
        start, end = stamps[0], stamps[-1]
        span_bars = round((end - start) / step) + 1
    else:
        start, end, span_bars = None, None, 0
    coverage_pct = min(len(set(stamps)) / span_bars, 1.0) if span_bars else 0.0
    return {
        "coverage": {
            "requested": requested,
            "received": received,
            "expected_intervals": span_bars,
            "actual_intervals": len(set(stamps)),
            "coverage_pct": coverage_pct,
            "start": start,
            "end": end,
            "duration_bars": span_bars,
        },
        "integrity": {
            "duplicates": duplicates,
            "missing_intervals": missing_intervals,
            "irregular_intervals": irregular_intervals,
            "monotonic": monotonic,
            "ohlc_violations": ohlc_violations,
            "nonpositive_prices": nonpositive_prices,
            "invalid_volume": invalid_volume,
            "malformed_rows": malformed,
        },
        "activity": {
            "flat_bars": flat_bars,
            "zero_volume_bars": zero_volume_bars,
            "flat_pct": (flat_bars / received) if received else 0.0,
            "zero_volume_pct": (zero_volume_bars / received)
            if received else 0.0,
            "flat_provenance": "PROVENANCE_UNKNOWN",
        },
        "continuity": {
            "gaps": gaps,
            "gap_count": len(gaps),
            "max_gap_bars": max(
                (g["missing_bars"] for g in gaps), default=0),
        },
    }

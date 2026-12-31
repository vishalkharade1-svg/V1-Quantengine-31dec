"""Causal option/index observation synchronization (research-only).

As-of join: each option observation is paired with the latest index
observation whose timestamp is <= the option timestamp. Future index
data is never used. Stale or missing pairings are explicit statuses,
never silently treated as synchronized.
"""
from __future__ import annotations

import bisect
from datetime import datetime
from typing import Any, Mapping, Sequence


def _parse(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be timezone-aware ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field} must be timezone-aware ISO-8601") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed


def _event_time(event, field="exchange_timestamp_utc"):
    for key in (field, "exchange_timestamp", "timestamp"):
        if isinstance(event.get(key), str):
            return _parse(event[key], key)
    raise ValueError("event has no usable timestamp")


def synchronize_observations(option_events, index_events, *,
                             max_skew_seconds=120):
    """Pair each option event with the latest eligible index event.

    Returns {"pairs": [...], "counts": {...}}. Each pair records the
    reference (option) timestamp, paired index timestamp, skew in
    seconds, and status: SYNCED / STALE_INDEX / MISSING_INDEX.
    Duplicate or out-of-order index timestamps are rejected.
    """
    if isinstance(max_skew_seconds, bool) \
            or not isinstance(max_skew_seconds, (int, float)) \
            or max_skew_seconds < 0:
        raise ValueError("max_skew_seconds must be a non-negative number")
    indexed = []
    for event in index_events or []:
        if not isinstance(event, Mapping):
            raise ValueError("index events must be objects")
        indexed.append((_event_time(event), event))
    indexed.sort(key=lambda pair: pair[0])
    for earlier, later in zip(indexed, indexed[1:]):
        if later[0] <= earlier[0]:
            raise ValueError("index timestamps must be strictly increasing")
    index_times = [t for t, _ in indexed]

    pairs = []
    counts = {"SYNCED": 0, "STALE_INDEX": 0, "MISSING_INDEX": 0}
    for event in option_events or []:
        if not isinstance(event, Mapping):
            raise ValueError("option events must be objects")
        ref = _event_time(event)
        idx = bisect.bisect_right(index_times, ref) - 1
        if idx < 0:
            status, paired, skew = "MISSING_INDEX", None, None
        else:
            paired_time, paired = indexed[idx]
            skew = (ref - paired_time).total_seconds()
            status = "SYNCED" if skew <= max_skew_seconds else "STALE_INDEX"
        counts[status] += 1
        pairs.append({
            "reference_timestamp": ref.isoformat(),
            "option_event": dict(event),
            "index_event": dict(paired) if paired is not None else None,
            "index_timestamp": paired.get("exchange_timestamp_utc")
            if isinstance(paired, Mapping) else None,
            "skew_seconds": skew,
            "status": status,
        })
    return {"pairs": pairs, "counts": counts,
            "max_skew_seconds": float(max_skew_seconds)}

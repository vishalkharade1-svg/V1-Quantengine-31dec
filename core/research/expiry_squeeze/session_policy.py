"""Versioned SENSEX four-minute history boundary for research features.

Policy decision: retain the historical 101-completed-bar requirement and
allow explicitly tagged prior-session bars. This module validates only the
history window; it does not infer sessions, labels, signals, or outcomes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from collections.abc import Mapping, Sequence


POLICY_ID = "SENSEX_4M_CROSS_SESSION_101_COMPLETED_V1"
BAR_INTERVAL_SECONDS = 240
REQUIRED_COMPLETED_BARS = 101
MAX_HISTORY_AGE = timedelta(days=7)


class SessionHistoryError(ValueError):
    """History cannot satisfy the selected causal session policy."""


def _utc_timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise SessionHistoryError(field + " must be timezone-aware ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise SessionHistoryError(field + " must be timezone-aware ISO-8601") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SessionHistoryError(field + " must include a timezone")
    return parsed.astimezone(timezone.utc)


def select_completed_101_bar_window(bars: Sequence[Mapping], *, decision_timestamp: str):
    """Validate and return the last 101 causal four-minute bars.

    Each bar must contain a close timestamp, explicit exchange session ID,
    completion flag, and finite non-negative volume. Within a session, close
    timestamps must be exactly four minutes apart. Session transitions may
    contain exchange closures but must remain inside the seven-day history-age
    cap. Session IDs may not reappear after a later session.
    """
    decision_time = _utc_timestamp(decision_timestamp, "decision_timestamp")
    if not isinstance(bars, Sequence) or isinstance(bars, (str, bytes)):
        raise SessionHistoryError("four-minute bar history must be a sequence")
    normalized = []
    last_time = None
    for index, bar in enumerate(bars):
        if not isinstance(bar, Mapping):
            raise SessionHistoryError("bar %d is not an object" % index)
        timestamp = _utc_timestamp(bar.get("close_timestamp"),
                                   "bar %d close_timestamp" % index)
        session_id = bar.get("market_session_id")
        volume = bar.get("volume")
        if not isinstance(session_id, str) or not session_id.strip():
            raise SessionHistoryError("bar %d has no explicit market session ID" % index)
        if bar.get("complete") is not True:
            raise SessionHistoryError("bar %d is incomplete" % index)
        if (isinstance(volume, bool) or not isinstance(volume, (int, float))
                or not math.isfinite(float(volume)) or float(volume) < 0):
            raise SessionHistoryError("bar %d has invalid volume" % index)
        if timestamp > decision_time:
            raise SessionHistoryError("history contains a bar after the decision timestamp")
        if last_time is not None:
            if timestamp <= last_time:
                raise SessionHistoryError("bar timestamps are duplicate or out of order")
        normalized_bar = {
            "close_timestamp": timestamp.isoformat().replace("+00:00", "Z"),
            "market_session_id": session_id,
            "volume": float(volume),
        }
        # Keep deterministic aggregation evidence attached to the selected
        # window so downstream reports can trace bars to their source events.
        for field in (
            "open", "high", "low", "close", "instrument", "source_ids",
            "provenance_status", "source_event_hashes",
            "market_session_open_timestamp", "market_session_close_timestamp",
        ):
            if field in bar:
                normalized_bar[field] = bar[field]
        normalized.append(normalized_bar)
        last_time = timestamp
    if len(normalized) < REQUIRED_COMPLETED_BARS:
        raise SessionHistoryError("101 completed four-minute bars are required")
    selected = normalized[-REQUIRED_COMPLETED_BARS:]
    last_selected_time = None
    last_selected_session = None
    closed_sessions = set()
    for item in selected:
        timestamp = _utc_timestamp(item["close_timestamp"], "selected_bar_timestamp")
        session_id = item["market_session_id"]
        if last_selected_time is not None:
            if session_id == last_selected_session:
                if (timestamp - last_selected_time).total_seconds() != BAR_INTERVAL_SECONDS:
                    raise SessionHistoryError("a within-session four-minute bar is missing")
            else:
                closed_sessions.add(last_selected_session)
                if session_id in closed_sessions:
                    raise SessionHistoryError("market session IDs are not in chronological blocks")
        last_selected_time = timestamp
        last_selected_session = session_id
    oldest = _utc_timestamp(selected[0]["close_timestamp"], "oldest_bar_timestamp")
    newest = _utc_timestamp(selected[-1]["close_timestamp"], "newest_bar_timestamp")
    if newest - oldest > MAX_HISTORY_AGE:
        raise SessionHistoryError("101-bar history exceeds the seven-calendar-day age limit")
    return {
        "policy_id": POLICY_ID,
        "status": "HISTORY_WINDOW_VALID",
        "bar_interval_seconds": BAR_INTERVAL_SECONDS,
        "required_completed_bars": REQUIRED_COMPLETED_BARS,
        "selected_bar_count": len(selected),
        "oldest_bar_close_timestamp": selected[0]["close_timestamp"],
        "newest_bar_close_timestamp": selected[-1]["close_timestamp"],
        "session_ids": list(dict.fromkeys(item["market_session_id"] for item in selected)),
        "cross_session_history_allowed": True,
        "max_history_age_seconds": int(MAX_HISTORY_AGE.total_seconds()),
        "bars": selected,
        "limitations": [
            "Session IDs must be supplied by an independently verified exchange-aware source.",
            "This check does not verify the exchange calendar, provider provenance, or a volume feature formula.",
            "A valid history window does not imply candidate eligibility or strategy performance.",
        ],
    }

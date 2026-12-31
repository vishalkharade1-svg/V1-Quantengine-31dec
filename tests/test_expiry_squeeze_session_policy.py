from datetime import datetime, timedelta, timezone

import pytest

from core.research.expiry_squeeze import (
    SENSEX_SESSION_POLICY_ID,
    SessionHistoryError,
    select_completed_101_bar_window,
)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _bars():
    first = datetime(2026, 12, 23, 9, 19, tzinfo=timezone.utc)
    prior = [{"close_timestamp": _iso(first + timedelta(minutes=4 * index)),
              "market_session_id": "session-1", "complete": True, "volume": index + 1}
             for index in range(8)]
    current_start = datetime(2026, 12, 24, 3, 49, tzinfo=timezone.utc)
    current = [{"close_timestamp": _iso(current_start + timedelta(minutes=4 * index)),
                "market_session_id": "session-2", "complete": True, "volume": 10 + index}
               for index in range(93)]
    return prior + current


def test_two_explicit_sessions_can_supply_exact_101_bar_window():
    bars = _bars()
    report = select_completed_101_bar_window(
        bars, decision_timestamp=bars[-1]["close_timestamp"],
    )
    assert report["policy_id"] == SENSEX_SESSION_POLICY_ID
    assert report["selected_bar_count"] == 101
    assert report["session_ids"] == ["session-1", "session-2"]
    assert report["cross_session_history_allowed"] is True
    assert report["bars"][-1]["volume"] == bars[-1]["volume"]


def test_within_session_gaps_and_reappearing_session_ids_fail_closed():
    bars = _bars()
    for index in range(2, 8):
        bars[index]["close_timestamp"] = _iso(
            datetime.fromisoformat(bars[index]["close_timestamp"].replace("Z", "+00:00"))
            + timedelta(minutes=4)
        )
    with pytest.raises(SessionHistoryError, match="missing"):
        select_completed_101_bar_window(bars, decision_timestamp=bars[-1]["close_timestamp"])

    bars = _bars()
    bars.append({"close_timestamp": _iso(
                    datetime.fromisoformat(bars[-1]["close_timestamp"].replace("Z", "+00:00"))
                    + timedelta(minutes=4)),
                 "market_session_id": "session-1", "complete": True, "volume": 1})
    with pytest.raises(SessionHistoryError, match="chronological blocks"):
        select_completed_101_bar_window(bars, decision_timestamp=bars[-1]["close_timestamp"])


@pytest.mark.parametrize("change, message", [
    (lambda bars: bars[-1].update(complete=False), "incomplete"),
    (lambda bars: bars[-1].pop("market_session_id"), "session ID"),
    (lambda bars: bars[-1].update(volume=float("nan")), "invalid volume"),
])
def test_missing_or_invalid_bar_fields_fail_closed(change, message):
    bars = _bars()
    change(bars)
    with pytest.raises(SessionHistoryError, match=message):
        select_completed_101_bar_window(bars, decision_timestamp="2026-12-24T16:00:00Z")


def test_future_bars_insufficient_history_and_stale_cross_session_window_fail():
    bars = _bars()
    with pytest.raises(SessionHistoryError, match="after the decision"):
        select_completed_101_bar_window(bars, decision_timestamp="2026-12-24T03:50:00Z")
    with pytest.raises(SessionHistoryError, match="101 completed"):
        select_completed_101_bar_window(bars[-100:], decision_timestamp="2026-12-24T16:00:00Z")

    stale = [{"close_timestamp": _iso(datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
                                       + timedelta(minutes=4 * index)),
              "market_session_id": "old-session", "complete": True, "volume": 1}
             for index in range(100)]
    stale.append({"close_timestamp": "2026-12-10T10:00:00Z",
                  "market_session_id": "new-session", "complete": True, "volume": 1})
    with pytest.raises(SessionHistoryError, match="seven-calendar-day"):
        select_completed_101_bar_window(stale, decision_timestamp="2026-12-10T10:00:00Z")

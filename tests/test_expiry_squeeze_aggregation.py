from datetime import datetime, timedelta, timezone

import pytest

from core.research.expiry_squeeze import (
    CandleAggregationError,
    ExpirySqueezeRecorder,
    JournalReplaySource,
    aggregate_completed_4m_option_bars,
)


def _event(close_time, *, session_id="S1", session_open=None, session_close=None,
           complete=True, source="fixture"):
    opened = session_open or datetime(2026, 12, 23, 9, 15, tzinfo=timezone.utc)
    closed = session_close or datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc)
    return {
        "event_type": "OPTION_CANDLE_1M",
        "exchange_timestamp_utc": close_time.isoformat().replace("+00:00", "Z"),
        "event_hash": "%064x" % int(close_time.timestamp()),
        "instrument": {"exchange": "BSE", "underlying": "SENSEX", "provider_instrument_id": "fixture"},
        "payload": {
            "market_session_id": session_id,
            "market_session_open_timestamp_utc": opened.isoformat().replace("+00:00", "Z"),
            "market_session_close_timestamp_utc": closed.isoformat().replace("+00:00", "Z"),
            "source_id": source,
            "provenance_status": "UNVERIFIED",
            "complete": complete,
            "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 2.0,
        },
    }


def _events(count=8):
    opened = datetime(2026, 12, 23, 9, 15, tzinfo=timezone.utc)
    return [_event(opened + timedelta(minutes=index)) for index in range(1, count + 1)]


def test_aggregates_aligned_four_minute_ohlcv_and_preserves_provenance():
    report = aggregate_completed_4m_option_bars(_events())
    assert report["accepted_bar_count"] == 2
    first, second = report["bars"]
    assert first["close_timestamp"] == "2026-12-23T09:19:00Z"
    assert first["open"] == 10.0 and first["close"] == 10.5
    assert first["high"] == 11.0 and first["low"] == 9.0 and first["volume"] == 8.0
    assert first["provenance_status"] == "UNVERIFIED"
    assert len(first["source_event_hashes"]) == 4
    assert second["close_timestamp"] == "2026-12-23T09:23:00Z"


def test_incomplete_bucket_is_reported_and_not_synthesized():
    events = _events()
    del events[0]
    report = aggregate_completed_4m_option_bars(events)
    assert report["accepted_bar_count"] == 1
    assert report["status"] == "AGGREGATED_WITH_INCOMPLETE_BUCKETS"
    assert report["incomplete_buckets"][0]["observed_minute_count"] == 3


@pytest.mark.parametrize("mutate, message", [
    (lambda events: events[1].update(exchange_timestamp_utc=events[0]["exchange_timestamp_utc"]),
     "duplicate or out of order"),
    (lambda events: events[0].update(payload={**events[0]["payload"], "source_id": ""}),
     "no source identity"),
    (lambda events: events[0].update(payload={**events[0]["payload"], "complete": False}),
     "incomplete one-minute"),
    (lambda events: events[0].update(payload={**events[0]["payload"], "provenance_status": "CERTIFIED"}),
     "recognized provenance"),
    (lambda events: events[0].update(event_hash="missing"),
     "valid journal event hash"),
])
def test_bad_or_ambiguous_source_events_fail_closed(mutate, message):
    events = _events()
    mutate(events)
    with pytest.raises(CandleAggregationError, match=message):
        aggregate_completed_4m_option_bars(events)


def test_verified_journal_replay_builds_the_selected_causal_101_bar_window(tmp_path):
    first_open = datetime(2026, 12, 23, 9, 15, tzinfo=timezone.utc)
    first_close = datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc)
    second_open = datetime(2026, 12, 24, 9, 15, tzinfo=timezone.utc)
    second_close = datetime(2026, 12, 24, 15, 30, tzinfo=timezone.utc)
    events = [
        _event(first_open + timedelta(minutes=index), session_open=first_open,
               session_close=first_close)
        for index in range(1, 376)
    ]
    events.extend(
        _event(second_open + timedelta(minutes=index), session_id="S2",
               session_open=second_open, session_close=second_close)
        for index in range(1, 33)
    )
    journal_path = tmp_path / "two-session.jsonl"
    recorder = ExpirySqueezeRecorder(journal_path, "SENSEX-TWO-SESSION")
    for event in events:
        recorder.append(
            event["event_type"],
            exchange_timestamp=event["exchange_timestamp_utc"],
            received_timestamp=event["exchange_timestamp_utc"],
            instrument=event["instrument"],
            payload=event["payload"],
        )
    recorder.close()
    replay = JournalReplaySource(journal_path, "SENSEX-TWO-SESSION")
    result = replay.prepare_causal_101_bar_window(
        events[0]["instrument"],
        decision_timestamp=(second_open + timedelta(minutes=32)).isoformat().replace("+00:00", "Z"),
    )
    assert result["status"] == "CAUSAL_101_BAR_WINDOW_VALID"
    assert result["aggregation"]["accepted_bar_count"] == 101
    assert result["window"]["selected_bar_count"] == 101
    assert result["window"]["session_ids"] == ["S1", "S2"]
    assert result["provenance_statuses"] == ["UNVERIFIED"]
    evaluation = replay.evaluate_instrument_candidate(
        events[0]["instrument"],
        decision_timestamp=(second_open + timedelta(minutes=32)).isoformat().replace("+00:00", "Z"),
        research_config={
            "config_id": "test-config-v1", "max_30_bar_range_pct": 25,
            "max_volume_ratio": 2, "min_option_premium": 1,
            "max_option_premium": 20, "require_spread_gate": False,
            "max_spread_bps": None, "require_index_confirmation": False,
            "index_direction": "UNSPECIFIED",
        },
    )
    assert evaluation["candidate_state"] == "ELIGIBLE"
    assert evaluation["journal_session_id"] == "SENSEX-TWO-SESSION"


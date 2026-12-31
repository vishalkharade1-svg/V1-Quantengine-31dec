"""Research-only, deterministic offline replay tests."""
from __future__ import annotations

import ast
import hashlib
import math
from pathlib import Path

import pytest

from core.research.expiry_squeeze import (
    CorruptJournalError,
    ExpirySqueezeRecorder,
    JournalReplaySource,
    NormalizedEventSource,
    RecorderError,
    generate_future_path_labels,
    persist_elapsed_future_path_labels,
)


def _append(recorder: ExpirySqueezeRecorder, sequence: int) -> dict:
    minute = 15 + sequence
    timestamp = f"2026-11-12T09:{minute:02d}:00+05:30"
    return recorder.append(
        "OPTION_CANDLE_1M",
        exchange_timestamp=timestamp,
        received_timestamp=timestamp,
        instrument={
            "exchange": "BSE",
            "underlying": "SENSEX",
            "expiry": "2026-11-12",
            "strike": 71400,
            "right": "PE",
            "provider_instrument_id": "fixture-contract-1",
        },
        payload={"open": "8.80", "high": "9.10", "low": "8.70", "close": "8.90", "volume": 12},
    )


def test_replay_source_is_provider_neutral_and_preserves_event_order(tmp_path):
    path = tmp_path / "session.jsonl"
    recorder = ExpirySqueezeRecorder(path, "SENSEX-2026-11-12")
    expected = [_append(recorder, 0), _append(recorder, 1)]
    recorder.close()

    source = JournalReplaySource(path, "SENSEX-2026-11-12")
    assert isinstance(source, NormalizedEventSource)
    assert list(source.iter_events()) == expected


def test_corrupt_tail_fails_before_any_event_is_delivered(tmp_path):
    path = tmp_path / "session.jsonl"
    recorder = ExpirySqueezeRecorder(path, "SENSEX-2026-11-12")
    _append(recorder, 0)
    _append(recorder, 1)
    recorder.close()
    rows = path.read_bytes().splitlines(keepends=True)
    rows[-1] = rows[-1].replace(b'"close":"8.90"', b'"close":"9.90"')
    path.write_bytes(b"".join(rows))

    delivered = []
    with pytest.raises(CorruptJournalError):
        for event in JournalReplaySource(path, "SENSEX-2026-11-12").iter_events():
            delivered.append(event)
    assert delivered == []


def test_repeated_replay_is_deterministic_and_source_is_unchanged(tmp_path):
    path = tmp_path / "session.jsonl"
    recorder = ExpirySqueezeRecorder(path, "SENSEX-2026-11-12")
    _append(recorder, 0)
    _append(recorder, 1)
    recorder.close()
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    first = list(JournalReplaySource(path, "SENSEX-2026-11-12").iter_events())
    second = list(JournalReplaySource(path, "SENSEX-2026-11-12").iter_events())

    assert first == second
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_missing_journal_does_not_create_path_or_parent(tmp_path):
    path = tmp_path / "missing" / "session.jsonl"
    with pytest.raises(RecorderError):
        list(JournalReplaySource(path, "SENSEX-2026-11-12").iter_events())
    assert not path.exists()
    assert not path.parent.exists()


def test_wrong_session_fails_closed(tmp_path):
    path = tmp_path / "session.jsonl"
    recorder = ExpirySqueezeRecorder(path, "SENSEX-2026-11-12")
    _append(recorder, 0)
    recorder.close()

    with pytest.raises(CorruptJournalError, match="session identity"):
        list(JournalReplaySource(path, "SENSEX-2026-11-13").iter_events())


def test_replay_modules_have_no_execution_authority_imports():
    package = Path(__file__).resolve().parents[1] / "core" / "research" / "expiry_squeeze"
    prohibited = {"core.live", "core.execution", "core.risk", "core.backtesting"}
    for module_name in ("provider.py", "replay.py"):
        tree = ast.parse((package / module_name).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert not any(
            name == blocked or name.startswith(blocked + ".")
            for name in imported
            for blocked in prohibited
        )


def _label_events(tmp_path, *, missing_minute=None, later_high=12):
    path = tmp_path / "labels.jsonl"
    recorder = ExpirySqueezeRecorder(path, "SENSEX-LABELS")
    instrument = {
        "exchange": "BSE", "underlying": "SENSEX", "expiry": "2026-11-12",
        "strike": 71400, "right": "PE", "provider_instrument_id": "fixture-1",
    }
    recorder.record_candidate(
        decision_timestamp="2026-11-12T09:15:00+05:30", instrument=instrument,
        instrument_id="fixture-1", state="REJECTED", premium="10.00",
        reasons=("fixture rejection retained",), features={"fixture": True},
        received_timestamp="2026-11-12T09:15:00+05:30",
    )
    for minute in range(1, 31):
        if minute == missing_minute:
            continue
        timestamp = f"2026-11-12T09:{15 + minute:02d}:00+05:30"
        high = later_high if minute > 1 else 11
        recorder.append(
            "OPTION_CANDLE_1M", exchange_timestamp=timestamp,
            received_timestamp=timestamp, instrument=instrument,
            payload={"open": "10", "high": str(high), "low": "8", "close": "10.5"},
        )
    recorder.close()
    return list(JournalReplaySource(path, "SENSEX-LABELS").iter_events())


def test_future_labels_wait_for_horizon_and_preserve_candidate_state(tmp_path):
    events = _label_events(tmp_path)
    not_elapsed = generate_future_path_labels(
        events, as_of="2026-11-12T09:15:59+05:30",
    )
    assert not_elapsed == []

    labels = generate_future_path_labels(
        events, as_of="2026-11-12T09:45:00+05:30",
    )
    assert [row["horizon_minutes"] for row in labels] == [1, 3, 5, 10, 15, 30]
    assert all(row["candidate_state"] == "REJECTED" for row in labels)
    assert all(row["action_authorized"] is False for row in labels)
    one = labels[0]
    assert one["complete"] is True
    assert math.isclose(one["forward_return_pct"], 5.0)
    assert one["mae_price"] == 2.0
    assert one["mfe_price"] == 1.0
    assert one["time_to_mfe_minutes"] == 1.0
    assert one["risk_unit_r"] is None
    assert one["target_stop_touch"] == "NOT_DEFINED"
    assert one["source_event_hashes"] == [events[0]["event_hash"], events[1]["event_hash"]]
    assert one["label_generated_at_utc"].endswith("Z")


def test_future_labels_are_causal_and_missing_minutes_are_explicit(tmp_path):
    base = generate_future_path_labels(
        _label_events(tmp_path / "base", later_high=12),
        as_of="2026-11-12T09:45:00+05:30",
    )
    changed = generate_future_path_labels(
        _label_events(tmp_path / "changed", later_high=14),
        as_of="2026-11-12T09:45:00+05:30",
    )
    assert base[0] == changed[0]
    assert base[-1]["mfe_price"] != changed[-1]["mfe_price"]

    missing = generate_future_path_labels(
        _label_events(tmp_path / "missing", missing_minute=2),
        as_of="2026-11-12T09:45:00+05:30",
    )
    assert missing[0]["complete"] is True
    assert missing[1]["complete"] is False
    assert missing[1]["observed_candle_count"] == 2
    assert missing[1]["validity"] == "INCOMPLETE_MISSING_OR_GAPPED_CANDLES"


def test_completed_labels_can_be_appended_as_separate_journal_events(tmp_path):
    path = tmp_path / "persisted-labels.jsonl"
    recorder = ExpirySqueezeRecorder(path, "SENSEX-PERSISTED-LABELS")
    instrument = {
        "exchange": "BSE", "underlying": "SENSEX", "expiry": "2026-11-12",
        "strike": 71400, "right": "PE", "provider_instrument_id": "fixture-1",
    }
    candidate = recorder.record_candidate(
        decision_timestamp="2026-11-12T09:15:00+05:30", instrument=instrument,
        instrument_id="fixture-1", state="ELIGIBLE", premium="10",
    )
    candle = recorder.append(
        "OPTION_CANDLE_1M", exchange_timestamp="2026-11-12T09:16:00+05:30",
        instrument=instrument, payload={"high": 11, "low": 9, "close": 10.5},
        received_timestamp="2026-11-12T09:16:00+05:30",
    )
    first = persist_elapsed_future_path_labels(
        recorder, [candidate, candle], as_of="2026-11-12T09:16:00+05:30",
        horizons_minutes=(1,),
    )
    second = persist_elapsed_future_path_labels(
        recorder, [candidate, candle, *first], as_of="2026-11-12T09:16:00+05:30",
        horizons_minutes=(1,),
    )
    recorder.close()
    replayed = list(JournalReplaySource(path, "SENSEX-PERSISTED-LABELS").iter_events())
    assert len(first) == 1
    assert second == []
    assert replayed[-1] == first[0]
    assert replayed[-1]["event_type"] == "OUTCOME_LABEL"
    assert replayed[-1]["payload"]["label"]["candidate_id"] == candidate["payload"]["candidate_id"]
    assert replayed[-1]["payload"]["label"]["action_authorized"] is False

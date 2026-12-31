import hashlib
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from core.monitoring.research_backtest_service import (
    BacktestRequestError,
    ResearchBacktestService,
)
from core.research.expiry_squeeze import ExpirySqueezeRecorder, iter_verified_journal_events


def _journal(path, session_id="SENSEX-SERVICE"):
    recorder = ExpirySqueezeRecorder(path, session_id)
    recorder.append(
        "SESSION_MARKER", exchange_timestamp="2026-12-24T09:15:00+05:30",
        received_timestamp="2026-12-24T09:15:00+05:30",
        instrument={"exchange": "BSE", "underlying": "SENSEX"},
        payload={"provenance_status": "UNVERIFIED"},
    )
    recorder.close()
    return path.read_text(encoding="utf-8")


def test_service_imports_content_addressed_journal_and_lists_verified_chain(tmp_path):
    raw = _journal(tmp_path / "source.jsonl")
    service = ResearchBacktestService(state_root=tmp_path / "state", max_workers=1)
    try:
        imported = service.import_expiry_squeeze_journal(raw, "SENSEX-SERVICE")
        assert imported["journal_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
        assert imported["journal_integrity"] == "VERIFIED_HASH_CHAIN"
        assert imported["market_data_provenance"] == "UNVERIFIED_IMPORTED_SOURCE"
        catalog = service.expiry_squeeze_journals()
        assert catalog["journals"] == [{
            "journal_sha256": imported["journal_sha256"],
            "session_id": "SENSEX-SERVICE", "event_count": 1,
            "bytes": len(raw.encode()), "journal_integrity": "VERIFIED_HASH_CHAIN",
            "market_data_provenance": "UNVERIFIED_IMPORTED_SOURCE",
        }]
        assert catalog["unavailable"] == []
    finally:
        service.shutdown()


def test_service_refuses_corrupt_journal_and_changed_content_address(tmp_path):
    raw = _journal(tmp_path / "source.jsonl")
    service = ResearchBacktestService(state_root=tmp_path / "state", max_workers=1)
    try:
        corrupt = raw.replace('"underlying":"SENSEX"', '"underlying":"OTHER"')
        with pytest.raises(BacktestRequestError, match="integrity verification failed"):
            service.import_expiry_squeeze_journal(corrupt, "SENSEX-SERVICE")
        imported = service.import_expiry_squeeze_journal(raw, "SENSEX-SERVICE")
        path = service._expiry_squeeze_journals_root / (imported["journal_sha256"] + ".jsonl")
        path.write_text(raw + " ", encoding="utf-8")
        catalog = service.expiry_squeeze_journals()
        assert catalog["journals"] == []
        assert catalog["unavailable"][0]["reason"] == "CONTENT_DIGEST_MISMATCH"
        with pytest.raises(BacktestRequestError, match="changed after import"):
            service.evaluate_expiry_squeeze_journal(
                imported["journal_sha256"], {"exchange": "BSE"},
                decision_timestamp="2026-12-24T09:15:00Z",
                research_config={},
            )
    finally:
        service.shutdown()


def test_existing_unsafe_archive_roots_are_reported_not_shown_as_empty(tmp_path):
    service = ResearchBacktestService(state_root=tmp_path / "state", max_workers=1)
    try:
        assert service.expiry_squeeze_journals() == {"journals": [], "unavailable": []}
        assert service.expiry_squeeze_evaluations() == {"evaluations": [], "unavailable": []}
        service._expiry_squeeze_journals_root.mkdir()
        service._expiry_squeeze_evaluations_root.mkdir()
        with patch.object(service, "_safe_directory", return_value=False):
            source = service.expiry_squeeze_journals()
            derived = service.expiry_squeeze_evaluations()
        assert source["unavailable"][0]["reason"] == "ARCHIVE_ROOT_UNAVAILABLE"
        assert derived["unavailable"][0]["reason"] == "ARCHIVE_ROOT_UNAVAILABLE"
    finally:
        service.shutdown()


def test_configured_evaluation_persists_idempotent_lineage_separately(tmp_path):
    source_path = tmp_path / "two-session.jsonl"
    recorder = ExpirySqueezeRecorder(source_path, "SENSEX-TWO-SESSION-SERVICE")
    instrument = {"exchange": "BSE", "underlying": "SENSEX",
                  "expiry": "2026-12-24", "strike": 80000, "right": "CE",
                  "provider_instrument_id": "fixture-contract"}
    first_open = datetime(2026, 12, 23, 9, 15, tzinfo=timezone.utc)
    first_close = datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc)
    second_open = datetime(2026, 12, 24, 9, 15, tzinfo=timezone.utc)
    second_close = datetime(2026, 12, 24, 15, 30, tzinfo=timezone.utc)
    groups = [
        ("SESSION-1", first_open, first_close, range(1, 373)),
        ("SESSION-2", second_open, second_close, range(1, 33)),
    ]
    for session_id, opened, closed, minute_offsets in groups:
        for offset in minute_offsets:
            timestamp = opened + timedelta(minutes=offset)
            iso = timestamp.isoformat().replace("+00:00", "Z")
            recorder.append(
                "OPTION_CANDLE_1M", exchange_timestamp=iso, received_timestamp=iso,
                instrument=instrument,
                payload={"market_session_id": session_id,
                         "market_session_open_timestamp_utc": opened.isoformat().replace("+00:00", "Z"),
                         "market_session_close_timestamp_utc": closed.isoformat().replace("+00:00", "Z"),
                         "source_id": "fixture-source", "provenance_status": "UNVERIFIED",
                         "complete": True, "open": 10, "high": 10.2, "low": 9.8,
                         "close": 10, "volume": 10},
            )
    recorder.close()
    raw = source_path.read_text(encoding="utf-8")
    service = ResearchBacktestService(state_root=tmp_path / "state", max_workers=1)
    config = {"config_id": "service-config-v1", "max_30_bar_range_pct": 10,
              "max_volume_ratio": 1, "min_option_premium": 1,
              "max_option_premium": 20, "require_spread_gate": False,
              "max_spread_bps": None, "require_index_confirmation": False,
              "index_direction": "UNSPECIFIED"}
    try:
        imported = service.import_expiry_squeeze_journal(raw, "SENSEX-TWO-SESSION-SERVICE")
        arguments = {
            "decision_timestamp": "2026-12-24T09:47:00Z",
            "research_config": config,
        }
        first = service.evaluate_expiry_squeeze_journal(
            imported["journal_sha256"], instrument, **arguments,
        )
        second = service.evaluate_expiry_squeeze_journal(
            imported["journal_sha256"], instrument, **arguments,
        )
        assert first["candidate_state"] == "ELIGIBLE"
        assert first["evaluation_persistence"]["status"] == "PERSISTED"
        assert second["evaluation_persistence"]["status"] == "ALREADY_PERSISTED"
        assert first["evaluation_persistence"]["evaluation_event_hash"] == second["evaluation_persistence"]["evaluation_event_hash"]
        evaluation_path = (service._expiry_squeeze_evaluations_root /
                           (first["evaluation_persistence"]["evaluation_journal_session_id"] + ".jsonl"))
        records = list(iter_verified_journal_events(
            evaluation_path, first["evaluation_persistence"]["evaluation_journal_session_id"],
        ))
        assert len(records) == 1
        assert records[0]["payload"]["features"]["source_journal_sha256"] == imported["journal_sha256"]
        assert records[0]["payload"]["action_authorized"] is False
        listed = service.expiry_squeeze_evaluations()
        assert len(listed["evaluations"]) == 1
        assert listed["evaluations"][0]["source_journal_sha256"] == imported["journal_sha256"]
        assert listed["evaluations"][0]["evaluation_event_hash"] == first["evaluation_persistence"]["evaluation_event_hash"]
        assert listed["unavailable"] == []
    finally:
        service.shutdown()
    restarted = ResearchBacktestService(state_root=tmp_path / "state", max_workers=1)
    try:
        recovered = restarted.expiry_squeeze_evaluations()
        assert len(recovered["evaluations"]) == 1
        assert recovered["evaluations"][0]["source_journal_sha256"] == imported["journal_sha256"]
        assert recovered["evaluations"][0]["evaluation_event_hash"] == first["evaluation_persistence"]["evaluation_event_hash"]
        repeated = restarted.evaluate_expiry_squeeze_journal(
            imported["journal_sha256"], instrument, **arguments,
        )
        assert repeated["evaluation_persistence"]["status"] == "ALREADY_PERSISTED"
        evaluation_path = (restarted._expiry_squeeze_evaluations_root /
                           (recovered["evaluations"][0]["evaluation_journal_session_id"] + ".jsonl"))
        evaluation_path.write_text(evaluation_path.read_text(encoding="utf-8") + " ",
                                   encoding="utf-8")
        damaged = restarted.expiry_squeeze_evaluations()
        assert damaged["evaluations"] == []
        assert damaged["unavailable"][0]["reason"] == "INTEGRITY_VERIFICATION_FAILED"
    finally:
        restarted.shutdown()


def test_service_persists_elapsed_future_path_labels_idempotently(tmp_path):
    source_path = tmp_path / "labels-source.jsonl"
    recorder = ExpirySqueezeRecorder(source_path, "SENSEX-LABELS-SERVICE")
    instrument = {"exchange": "BSE", "underlying": "SENSEX",
                  "expiry": "2026-12-24", "strike": 80000, "right": "CE",
                  "provider_instrument_id": "fixture-contract"}
    recorder.record_candidate(
        decision_timestamp="2026-12-24T09:15:00Z", instrument=instrument,
        instrument_id="fixture-contract", state="OBSERVED", premium="10",
    )
    for minute in range(1, 6):
        iso = f"2026-12-24T09:{15 + minute:02d}:00Z"
        recorder.append(
            "OPTION_CANDLE_1M", exchange_timestamp=iso, received_timestamp=iso,
            instrument=instrument,
            payload={"market_session_id": "SESSION-1",
                     "market_session_open_timestamp_utc": "2026-12-24T09:15:00Z",
                     "market_session_close_timestamp_utc": "2026-12-24T15:30:00Z",
                     "source_id": "fixture-source", "provenance_status": "UNVERIFIED",
                     "complete": True, "open": 10, "high": 11, "low": 9,
                     "close": 10.5, "volume": 10},
        )
    recorder.close()
    raw = source_path.read_text(encoding="utf-8")
    service = ResearchBacktestService(state_root=tmp_path / "state", max_workers=1)
    try:
        imported = service.import_expiry_squeeze_journal(raw, "SENSEX-LABELS-SERVICE")
        first = service.persist_expiry_squeeze_labels(
            imported["journal_sha256"], as_of="2026-12-24T09:30:00Z",
            horizons_minutes=[1, 5],
        )
        assert first["status"] == "PERSISTED"
        assert first["appended_count"] == 2
        assert first["label_count"] == 2
        assert first["action_authorized"] is False
        assert {label["horizon_minutes"] for label in first["labels"]} == {1, 5}
        assert all(label["complete"] for label in first["labels"])
        assert first["by_expiry"]["2026-12-24"]["label_count"] == 2
        assert first["by_expiry"]["2026-12-24"]["complete_count"] == 2
        assert first["by_regime"] == {
            "UNAVAILABLE_INSUFFICIENT_TRAILING_BARS": {
                "label_count": 2, "complete_count": 2,
                "mean_mae_pct": 10.0, "mean_mfe_pct": 10.0}}
        second = service.persist_expiry_squeeze_labels(
            imported["journal_sha256"], as_of="2026-12-24T09:30:00Z",
            horizons_minutes=[1, 5],
        )
        assert second["status"] == "ALREADY_PERSISTED"
        assert second["appended_count"] == 0
        source_stored = (service._expiry_squeeze_journals_root
                         / (imported["journal_sha256"] + ".jsonl"))
        assert (hashlib.sha256(source_stored.read_bytes()).hexdigest()
                == imported["journal_sha256"])
        derived_path = (service._expiry_squeeze_evaluations_root /
                        (first["labels_journal_session_id"] + ".jsonl"))
        records = list(iter_verified_journal_events(
            derived_path, first["labels_journal_session_id"]))
        assert [r["event_type"] for r in records] == ["OUTCOME_LABEL", "OUTCOME_LABEL"]
    finally:
        service.shutdown()


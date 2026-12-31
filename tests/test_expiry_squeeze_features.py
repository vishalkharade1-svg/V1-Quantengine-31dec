from datetime import datetime, timedelta, timezone

import pytest

from core.research.expiry_squeeze import (
    ExpirySqueezeRecorder,
    FeatureEvaluationError,
    evaluate_expiry_squeeze_features,
    select_completed_101_bar_window,
)


CONFIG = {
    "config_id": "fixture-hypothesis-v1",
    "max_30_bar_range_pct": 10.0,
    "max_volume_ratio": 1.25,
    "min_option_premium": 1.0,
    "max_option_premium": 20.0,
    "require_spread_gate": True,
    "max_spread_bps": 500.0,
    "require_index_confirmation": True,
    "index_direction": "UP",
}


def _window():
    start = datetime(2026, 12, 23, 9, 19, tzinfo=timezone.utc)
    bars = []
    for index in range(101):
        timestamp = start + timedelta(minutes=4 * index)
        bars.append({
            "close_timestamp": timestamp.isoformat().replace("+00:00", "Z"),
            "market_session_id": "SESSION-%d" % (index // 90),
            "open": 10.0, "high": 10.2, "low": 9.8,
            "close": 10.0, "volume": 10.0 if index < 100 else 5.0,
            "complete": True,
            "instrument": {"exchange": "BSE", "underlying": "SENSEX",
                           "expiry": "2026-12-24", "strike": 80000,
                           "right": "CE", "provider_instrument_id": "fixture-contract"},
            "provenance_status": "UNVERIFIED",
            "source_event_hashes": ["a" * 64],
        })
    return select_completed_101_bar_window(
        bars, decision_timestamp=bars[-1]["close_timestamp"],
    )


def test_explicit_config_computes_causal_features_without_promoting_provenance():
    window = _window()
    result = evaluate_expiry_squeeze_features(
        window, CONFIG, bid=9.9, ask=10.1,
        index_bar={"close_timestamp": window["newest_bar_close_timestamp"],
                   "open": 100.0, "close": 101.0},
    )
    assert result["candidate_state"] == "ELIGIBLE"
    assert result["features"]["current_volume_over_previous_100_bar_mean"] == 0.5
    assert result["features"]["index_confirmation"] is True
    assert result["features"]["data_provenance"] == ["UNVERIFIED"]
    assert result["action_authorized"] is False
    assert result["classification"] == "CONFIGURED_RESEARCH_OBSERVATION_NOT_A_SIGNAL_OR_ORDER"


def test_missing_configured_spread_and_index_are_preserved_as_rejections():
    result = evaluate_expiry_squeeze_features(_window(), CONFIG)
    assert result["candidate_state"] == "REJECTED"
    assert "REQUIRED_BID_ASK_SPREAD_EVIDENCE_MISSING" in result["rejection_reasons"]
    assert "REQUIRED_SAME_TIMESTAMP_INDEX_CONFIRMATION_MISSING" in result["rejection_reasons"]


def test_config_identity_and_window_are_required_and_gate_failures_are_explicit():
    with pytest.raises(FeatureEvaluationError, match="fields are incomplete"):
        evaluate_expiry_squeeze_features(_window(), {"config_id": "incomplete"})
    config = {**CONFIG, "max_volume_ratio": 0.1}
    result = evaluate_expiry_squeeze_features(
        _window(), config, bid=9.0, ask=11.0,
        index_bar={"close_timestamp": _window()["newest_bar_close_timestamp"],
                   "open": 100.0, "close": 101.0},
    )
    assert result["candidate_state"] == "REJECTED"
    assert "CURRENT_VOLUME_EXCEEDS_CONFIGURED_DRYNESS_RATIO" in result["rejection_reasons"]
    assert result["research_config_sha256"] != evaluate_expiry_squeeze_features(
        _window(), CONFIG, bid=9.0, ask=11.0,
        index_bar={"close_timestamp": _window()["newest_bar_close_timestamp"],
                   "open": 100.0, "close": 101.0},
    )["research_config_sha256"]


def test_recorder_persists_eligible_and_rejected_feature_evidence(tmp_path):
    recorder = ExpirySqueezeRecorder(tmp_path / "features.jsonl", "SENSEX-FEATURES")
    window = _window()
    eligible = evaluate_expiry_squeeze_features(
        window, CONFIG, bid=9.9, ask=10.1,
        index_bar={"close_timestamp": window["newest_bar_close_timestamp"],
                   "open": 100, "close": 101},
    )
    rejected = evaluate_expiry_squeeze_features(window, CONFIG)
    first = recorder.record_feature_evaluation(eligible)
    second = recorder.record_feature_evaluation(rejected)
    recorder.close()
    assert first["payload"]["candidate_state"] == "ELIGIBLE"
    assert first["payload"]["action_authorized"] is False
    assert second["payload"]["candidate_state"] == "REJECTED"
    assert "REQUIRED_BID_ASK_SPREAD_EVIDENCE_MISSING" in second["payload"]["rejection_reasons"]


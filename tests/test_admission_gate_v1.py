"""Adversarial tests for the runtime accumulation admission gate.

Synthetic fixtures only -- these prove mechanism, not live evidence.
Live-journal verification is documented separately (ADMISSION_TEST_EVIDENCE).
"""
import threading

import pytest

from core.research.runtime_admission import (
    RuntimeAdmissionError,
    RuntimeAdmissionStore,
    measure_live_accumulation,
)

SUBJECT = {
    "session_id": "fixture-session",
    "provider": "DELTA_PUBLIC_REST",
    "symbol": "BTCUSDT",
    "timeframe": "1m",
    "dataset_sha256": "a" * 64,
    "start_timestamp": 60,
    "end_timestamp_exclusive": 300060,
    "evidence_source": "CANONICAL_RUNTIME_JOURNALS",
    "evidence_fingerprint": "b" * 64,
}
PASSING = {
    "unique_candles": 5000, "continuity_ratio": 1.0, "missing_pct": 0.0,
    "zero_volume_pct": 0.0, "invalid_ohlc": 0, "duplicate_timestamps": 0,
    "out_of_order_deliveries": 0, "misaligned_timestamps": 0,
    "provenance_complete": True, "market_type_verified": True,
    "freshness_ok": True, "cost_profile_compatible": True,
    "holdout_clear": True,
}


def _preview(store, measurements, **kw):
    kw.setdefault("usage_classification", "COLLECTION_VERIFIED")
    kw.setdefault("evidence_verified", True)
    return store.preview(SUBJECT, measurements, **kw)


def _rows(start=1800000000, n=5000, step=60, zero_vol=False, invalid=False):
    rows_by_ts = {}
    deliveries = []
    for i in range(n):
        ts = start + i * step
        close = 100.0 + i * 0.01
        row = {"open": close, "high": close + 1.0,
               "low": (close - 1.0) if not invalid else close + 5.0,
               "close": close, "volume": 0.0 if zero_vol else 10.0}
        rows_by_ts[ts] = row
        deliveries.append({"symbol": "BTCUSDT", "resolution": "1m",
                           "candle_start_timestamp": ts,
                           "observed_at": ts + step + 5,
                           "dispatch_allowed": True})
    return deliveries, rows_by_ts


def _measure(store_rows=None, **overrides):
    deliveries, rows_by_ts = store_rows or _rows()
    kw = dict(symbol="BTCUSDT", timeframe="1m", step_seconds=60,
              window_start=1800000000, session_id="live-fixture",
              deliveries=deliveries, rows_by_ts=rows_by_ts, venues={"DELTA"},
              profile_max_age_seconds=3600,
              now_ts=1800000000 + 5000 * 60 + 10)
    kw.update(overrides)
    return measure_live_accumulation(**kw)


@pytest.fixture()
def store(tmp_path):
    return RuntimeAdmissionStore(tmp_path / "admissions.sqlite3")


def test_adm01_fewer_than_minimum_not_admitted(store):
    result = _preview(store, dict(PASSING, unique_candles=4999))
    assert result["status"] == "BLOCKED"
    assert result["readiness"] == "INSUFFICIENT_HISTORY"


def test_adm02_exactly_minimum_admitted_when_all_else_passes(store):
    result = _preview(store, PASSING)
    assert result["status"] == "ADMITTED_FOR_RESEARCH"


def test_adm03_duplicate_deliveries_do_not_inflate_unique(store):
    deliveries, rows_by_ts = _rows(n=100)
    deliveries = deliveries + deliveries[:10]  # redelivered bars
    _subject, measurements = _measure((deliveries, rows_by_ts))
    assert measurements["unique_candles"] == 100
    assert measurements["duplicate_deliveries"] == 10


def test_adm04_missing_intervals_block(store):
    deliveries, rows_by_ts = _rows(n=5000)
    # drop a contiguous 600-bar block (12% of the window) of deliveries+rows
    gap_lo, gap_hi = 1800000000 + 1000 * 60, 1800000000 + 1600 * 60
    deliveries = [d for d in deliveries
                  if not (gap_lo <= d["candle_start_timestamp"] < gap_hi)]
    rows_by_ts = {t: r for t, r in rows_by_ts.items()
                  if not (gap_lo <= t < gap_hi)}
    _s, measurements = _measure((deliveries, rows_by_ts))
    assert measurements["missing_pct"] > 10.0 or measurements["continuity_ratio"] < 0.90
    result = _preview(store, dict(PASSING, **{
        "continuity_ratio": measurements["continuity_ratio"],
        "missing_pct": measurements["missing_pct"]}))
    assert result["readiness"] == "INSUFFICIENT_CONTINUITY"


def test_adm05_incomplete_current_candle_excluded():
    deliveries, rows_by_ts = _rows(n=100)
    # delivery for a bar with no persisted raw row (still incomplete)
    deliveries.append({"symbol": "BTCUSDT", "resolution": "1m",
                       "candle_start_timestamp": 1800000000 + 100 * 60,
                       "observed_at": 1800000000 + 101 * 60,
                       "dispatch_allowed": True})
    _s, measurements = _measure((deliveries, rows_by_ts))
    assert measurements["unique_candles"] == 100
    assert measurements["incomplete_completed_candles"] == 1


def test_adm06_invalid_ohlcv_rejected(store):
    result = _preview(store, dict(PASSING, invalid_ohlc=3))
    assert result["readiness"] == "DATA_INTEGRITY_FAILED"
    _s, measurements = _measure(_rows(invalid=True))
    assert measurements["invalid_ohlc"] == 5000


def test_adm07_stale_latest_candle_not_admitted(store):
    result = _preview(store, dict(PASSING, freshness_ok=False))
    assert result["readiness"] == "FRESHNESS_BLOCKED"
    _s, measurements = _measure(now_ts=1800000000 + 5000 * 60 + 10_000)
    assert measurements["freshness_ok"] is False


def test_adm08_unknown_provenance_not_admitted(store):
    result = _preview(store, dict(PASSING, provenance_complete=False,
                                  provenance_missing_fields=["provider/venue"]))
    assert result["readiness"] == "PROVENANCE_INCOMPLETE"


def test_adm09_mixed_sources_not_complete():
    _s, measurements = _measure(venues={"DELTA", "OTHER"})
    assert measurements["provenance_complete"] is False


def test_adm10_out_of_order_detected(store):
    deliveries, rows_by_ts = _rows(n=200)
    shuffled = deliveries[:100] + list(reversed(deliveries[100:]))
    _s, measurements = _measure((shuffled, rows_by_ts))
    assert measurements["out_of_order_deliveries"] > 0
    result = _preview(store, dict(PASSING, out_of_order_deliveries=1))
    assert result["readiness"] == "DATA_INTEGRITY_FAILED"


def test_adm11_restart_restores_current_decision(tmp_path):
    path = tmp_path / "admissions.sqlite3"
    first = RuntimeAdmissionStore(path)
    recorded = first.record_current(SUBJECT, PASSING,
                                    usage_classification="COLLECTION_VERIFIED",
                                    evidence_verified=True)
    reopened = RuntimeAdmissionStore(path)
    current = reopened.current_decisions()
    assert [c["admission_id"] for c in current] == [recorded["admission_id"]]


def test_adm12_replayed_evaluation_idempotent(store):
    first = store.record_current(SUBJECT, PASSING,
                                 usage_classification="COLLECTION_VERIFIED",
                                 evidence_verified=True)
    second = store.record_current(SUBJECT, PASSING,
                                  usage_classification="COLLECTION_VERIFIED",
                                  evidence_verified=True)
    assert second["admission_id"] == first["admission_id"]
    assert second["existing"] is True
    assert len(store.list_decisions()) == 1


def test_adm13_consumed_window_remains_consumed(store):
    result = _preview(store, dict(PASSING, holdout_clear=False))
    assert result["readiness"] == "USAGE_GOVERNANCE_BLOCKED"
    # EP1 window is registered consumed in the canonical registry.
    from core.research.untouched import classify_window
    cls = classify_window("BTCUSDT", "1m", 1787391900, 1788601500, bars=19935)
    assert cls["classification"] == "PREVIOUSLY_CONSUMED"


def test_adm14_contaminated_or_overlapping_not_clear():
    from core.research.untouched import classify_window
    cls = classify_window("BTCUSDT", "1m", 1788500000, 1788700000, bars=5000)
    assert cls["classification"] in ("PREVIOUSLY_CONSUMED", "OVERLAPPING_EXISTING")


def test_adm15_validator_failures_fail_closed(store):
    with pytest.raises(RuntimeAdmissionError):
        store.preview(SUBJECT, None, usage_classification="COLLECTION_VERIFIED")
    with pytest.raises(RuntimeAdmissionError):
        _measure(step_seconds=0)


def test_adm16_missing_cost_profile_blocked(store):
    result = _preview(store, dict(PASSING, cost_profile_compatible=False))
    assert result["readiness"] == "COST_PROFILE_BLOCKED"


def test_adm17_concurrent_recording_single_decision(store):
    results = []

    def record():
        results.append(store.record_current(
            SUBJECT, PASSING, usage_classification="COLLECTION_VERIFIED",
            evidence_verified=True))

    threads = [threading.Thread(target=record) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ids = {r["admission_id"] for r in results}
    assert len(ids) == 1
    assert len(store.list_decisions()) == 1


def test_adm18_revalidation_revokes_and_retains_history(store):
    admitted = store.record_current(SUBJECT, PASSING,
                                    usage_classification="COLLECTION_VERIFIED",
                                    evidence_verified=True)
    store.revoke(admitted["admission_id"], reason="corruption discovered")
    again = store.record_current(SUBJECT, PASSING,
                                 usage_classification="COLLECTION_VERIFIED",
                                 evidence_verified=True)
    assert again["status"] == "REVOKED"
    assert again["admission_id"] == admitted["admission_id"]
    # Changed (corrupted) evidence appends a new BLOCKED decision; history retained.
    corrupted = store.record_current(
        SUBJECT, dict(PASSING, freshness_ok=False),
        usage_classification="COLLECTION_VERIFIED", evidence_verified=True)
    assert corrupted["status"] == "BLOCKED"
    assert corrupted["admission_id"] != admitted["admission_id"]
    assert len(store.list_decisions()) == 2


def test_adm19_symbol_decisions_independent():
    _s1, m_healthy = _measure(_rows())
    _s2, m_degenerate = _measure(_rows(zero_vol=True))
    assert m_healthy["zero_volume_pct"] == 0.0
    assert m_degenerate["zero_volume_pct"] == 100.0


def test_adm20_timeframe_specific_intervals(store):
    # 1m-spaced rows evaluated on a 5m grid: intervals are misaligned/short.
    deliveries, rows_by_ts = _rows(n=600, step=60)
    _s, measurements = _measure((deliveries, rows_by_ts), timeframe="5m",
                                step_seconds=300)
    assert measurements["misaligned_timestamps"] > 0
    result = _preview(store, dict(PASSING, misaligned_timestamps=measurements["misaligned_timestamps"]))
    assert result["readiness"] == "DATA_INTEGRITY_FAILED"

"""Regression tests for accumulation-index repair attribution.

Historical delivery rows carry no session_id (written before session
stamping). The repair loop must attribute them by unambiguous session
window (or the explicit pre-session bucket) instead of skipping them,
which previously made dashboard health undercount the journal by orders
of magnitude (~14 vs ~3,700 unique BTC deliveries on the live journal).
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from core.monitoring.research_backtest_service import ResearchBacktestService
from core.research.accumulation import AccumulationIndex, SessionStore, new_session


def _row(ordinal, ts, observed, session_id=None):
    record = {
        "schema_version": 1, "ordinal": ordinal, "observed_at": observed,
        "symbol": "BTCUSDT", "resolution": "1m",
        "candle_start_timestamp": ts, "dispatch_allowed": True,
        "dispatch_reason": "MARKET_DATA_ACCEPTED", "callback_result": "TRUE",
    }
    if session_id:
        record["session_id"] = session_id
    return record


def _service(tmp_path):
    state_root = tmp_path / "QuantEngine" / "research" / "backtests"
    journal_dir = tmp_path / "QuantEngine" / "paper-lifecycle" / "market-data"
    state_root.mkdir(parents=True, exist_ok=True)
    journal_dir.mkdir(parents=True, exist_ok=True)
    service = object.__new__(ResearchBacktestService)
    service.state_root = state_root
    service._lock = threading.RLock()
    service._accumulation_repair_status = {"state": "IDLE"}
    return service, state_root, journal_dir


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def test_repair_attributes_historical_rows_and_is_idempotent(tmp_path):
    service, state_root, journal_dir = _service(tmp_path)
    t0 = 1800000000
    store = SessionStore(state_root / "accumulation-sessions.json")
    store.create(new_session(
        "S1", provider="DELTA_PUBLIC_REST", timeframe="1m",
        instruments=("BTCUSDT",), start_timestamp=_iso(t0 + 1000)))
    store.apply("S1", "RUNNING", timestamp=_iso(t0 + 1000))

    rows = [
        # Pre-session rows (no session_id, observed before S1 starts):
        _row(1, t0, t0 + 120),
        _row(2, t0 + 60, t0 + 180),
        # In-session rows without stamping (observed inside S1 window):
        _row(3, t0 + 1020, t0 + 1140),
        _row(4, t0 + 1080, t0 + 1200),
        # Properly stamped row:
        _row(5, t0 + 1140, t0 + 1260, session_id="S1"),
        # Duplicate delivery of row 3's candle (same ts, new ordinal):
        _row(6, t0 + 1020, t0 + 1210),
    ]
    (journal_dir / "closed-candle-deliveries.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    result = service._repair_accumulation_index()
    assert result["records_seen"] == 6
    assert result["records_repaired"] == 6
    assert result["records_attributed_by_window"] == 5
    assert result["records_without_session_identity"] == 0

    index = AccumulationIndex(state_root / "accumulation-index.sqlite3",
                              create=False)
    health = index.symbol_health(step_seconds=60)["BTCUSDT"]
    assert health["unique_candles"] == 5  # 2 pre-session + 3 in-session unique
    assert health["deliveries"] == 6

    again = service._repair_accumulation_index()
    assert again["records_repaired"] == 0
    assert again["records_already_indexed"] == 6
    health2 = index.symbol_health(step_seconds=60)["BTCUSDT"]
    assert health2 == health


def test_repair_skips_ambiguous_overlap_rows(tmp_path):
    service, state_root, journal_dir = _service(tmp_path)
    t0 = 1800000000
    store = SessionStore(state_root / "accumulation-sessions.json")
    for sid in ("SA", "SB"):
        store.create(new_session(
            sid, provider="DELTA_PUBLIC_REST", timeframe="1m",
            instruments=("BTCUSDT",), start_timestamp=_iso(t0)))
    rows = [_row(1, t0 + 60, t0 + 600)]  # inside both session windows
    (journal_dir / "closed-candle-deliveries.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    result = service._repair_accumulation_index()
    assert result["records_repaired"] == 0
    assert result["records_without_session_identity"] == 1
    index = AccumulationIndex(state_root / "accumulation-index.sqlite3",
                              create=False)
    assert index.symbol_health(step_seconds=60) == {}

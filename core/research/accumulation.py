"""Sustained accumulation sessions: contract, per-symbol health, reconciliation.

Pure functions over persisted journal records (closed-candle deliveries)
plus a small JSON session store. No ingestion happens here: the
canonical live pipeline remains the only collector. Metrics are always
derived from persisted journal lines, never transient counters alone.
"""
from __future__ import annotations

import json
import copy
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import os
import sqlite3
import tempfile
import threading

SESSION_SCHEMA = "accumulation-session/v1"
SESSION_STATES = (
    "INITIALIZING", "RUNNING", "INTERRUPTED", "RECOVERING",
    "COMPLETED", "COMPLETED_WITH_GAPS", "FAILED", "CANCELLED",
    "RECONCILIATION_REQUIRED",
)
TERMINAL_STATES = frozenset({"COMPLETED", "COMPLETED_WITH_GAPS", "FAILED", "CANCELLED"})

USAGE_COLLECTED_UNASSESSED = "COLLECTED_UNASSESSED"
USAGE_COLLECTION_VERIFIED = "COLLECTION_VERIFIED"
USAGE_UNTOUCHED_CANDIDATE = "UNTOUCHED_RESEARCH_CANDIDATE"
USAGE_DEVELOPMENT = "DEVELOPMENT_DATA"
USAGE_PARAMETER_SELECTION = "PARAMETER_SELECTION_DATA"
USAGE_VALIDATION = "VALIDATION_DATA"
USAGE_HOLDOUT = "HOLDOUT_DATA"
USAGE_QUARANTINED = "QUARANTINED"
USAGE_REJECTED = "REJECTED"
RUNTIME_ADMISSION_MIN_CLOSED_BARS = 5000
RUNTIME_ADMISSION_MAX_MISSING_PCT = 10.0
RUNTIME_ADMISSION_MAX_ZERO_VOLUME_PCT = 95.0

_ALLOWED_TRANSITIONS = {
    "INITIALIZING": {"RUNNING", "FAILED", "CANCELLED"},
    "RUNNING": {"INTERRUPTED", "COMPLETED", "COMPLETED_WITH_GAPS",
                "FAILED", "CANCELLED", "RECONCILIATION_REQUIRED"},
    "INTERRUPTED": {"RECOVERING", "FAILED", "CANCELLED"},
    "RECOVERING": {"RUNNING", "COMPLETED", "COMPLETED_WITH_GAPS",
                   "RECONCILIATION_REQUIRED", "FAILED"},
    "RECONCILIATION_REQUIRED": {"FAILED", "CANCELLED"},
    "COMPLETED": set(),
    "COMPLETED_WITH_GAPS": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}


class AccumulationError(ValueError):
    pass


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def transition(session, new_state, *, timestamp=None, reason=None):
    """Apply a persisted lifecycle transition with invariant checks."""
    current = session.get("status")
    if new_state not in SESSION_STATES:
        raise AccumulationError(f"unknown session state: {new_state}")
    if new_state not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise AccumulationError(f"illegal transition {current} -> {new_state}")
    if new_state in ("COMPLETED", "COMPLETED_WITH_GAPS") \
            and not session.get("reconciled"):
        raise AccumulationError(
            "COMPLETED requires final reconciliation (session invariant 1)")
    session["status"] = new_state
    session.setdefault("transitions", []).append({
        "state": new_state,
        "at": timestamp or _utc_now(),
        "reason": reason,
    })
    if new_state == "INTERRUPTED":
        session.setdefault("interruptions", []).append({
            "at": timestamp or _utc_now(), "reason": reason,
        })
    if new_state in TERMINAL_STATES or new_state == "INTERRUPTED":
        session["end_timestamp"] = timestamp or _utc_now()
    return session


def new_session(session_id, *, provider="DELTA_PUBLIC_REST", timeframe="1m",
                instruments=(), start_timestamp=None, usage=USAGE_COLLECTED_UNASSESSED):
    if not isinstance(session_id, str) or not session_id.strip():
        raise AccumulationError("session_id is required")
    return {
        "schema": SESSION_SCHEMA,
        "session_id": session_id,
        "status": "INITIALIZING",
        "provider": provider,
        "timeframe": timeframe,
        "instruments": list(instruments),
        "start_timestamp": start_timestamp or _utc_now(),
        "end_timestamp": None,
        "usage_classification": usage,
        "usage_history": [{"classification": usage, "at": start_timestamp or _utc_now(),
                           "reason": "session created"}],
        "baseline": {},
        "final": {},
        "reconciled": False,
        "interruptions": [],
        "transitions": [{"state": "INITIALIZING",
                         "at": start_timestamp or _utc_now(), "reason": "created"}],
    }


def set_usage(session, classification, *, reason, timestamp=None):
    """Auditable usage-classification transition (append-only history)."""
    allowed = {
        USAGE_COLLECTED_UNASSESSED, USAGE_COLLECTION_VERIFIED,
        USAGE_UNTOUCHED_CANDIDATE, USAGE_DEVELOPMENT,
        USAGE_PARAMETER_SELECTION, USAGE_VALIDATION, USAGE_HOLDOUT,
        USAGE_QUARANTINED, USAGE_REJECTED,
    }
    if classification not in allowed:
        raise AccumulationError(f"unknown usage classification: {classification}")
    if not isinstance(reason, str) or not reason.strip():
        raise AccumulationError("usage transition requires a reason")
    session["usage_classification"] = classification
    session.setdefault("usage_history", []).append({
        "classification": classification, "at": timestamp or _utc_now(),
        "reason": reason})
    return session


def compute_symbol_health(deliveries, *, step_seconds=60):
    """Per-symbol health from delivery dicts (symbol, candle_start_timestamp,
    observed_at). Duplicates/missing/lag derived deterministically."""
    if isinstance(step_seconds, bool) or not isinstance(step_seconds, int) or step_seconds <= 0:
        raise AccumulationError("step_seconds must be a positive integer")
    by_symbol = {}
    for row in deliveries or []:
        if not isinstance(row, dict):
            continue
        sym = row.get("symbol")
        ts = row.get("candle_start_timestamp")
        if (not isinstance(sym, str) or not sym
                or isinstance(ts, bool) or not isinstance(ts, (int, float))):
            continue
        entry = by_symbol.setdefault(sym, {
            "stamps": [], "deliveries": 0, "lags": [],
            "out_of_order_deliveries": 0, "max_seen": None,
            "misaligned_deliveries": 0,
        })
        entry["deliveries"] += 1
        stamp = int(ts)
        entry["stamps"].append(stamp)
        if stamp % step_seconds:
            entry["misaligned_deliveries"] += 1
        if entry["max_seen"] is not None and stamp < entry["max_seen"]:
            entry["out_of_order_deliveries"] += 1
        entry["max_seen"] = stamp if entry["max_seen"] is None else max(entry["max_seen"], stamp)
        observed = row.get("observed_at")
        if isinstance(observed, (int, float)):
            entry["lags"].append(float(observed) - (float(ts) + step_seconds))
    health = {}
    for sym, entry in by_symbol.items():
        unique = sorted(set(entry["stamps"]))
        span = (unique[-1] - unique[0]) // step_seconds + 1 if unique else 0
        missing = max(0, span - len(unique)) if unique else 0
        lags = entry["lags"]
        health[sym] = {
            "deliveries": entry["deliveries"],
            "unique_candles": len(unique),
            "duplicate_deliveries": entry["deliveries"] - len(unique),
            "out_of_order_deliveries": entry["out_of_order_deliveries"],
            "misaligned_deliveries": entry["misaligned_deliveries"],
            "first_candle": unique[0] if unique else None,
            "last_candle": unique[-1] if unique else None,
            "estimated_missing": missing,
            "continuity_ratio": round(len(unique) / span, 4) if span else None,
            "max_delivery_lag_seconds": round(max(lags), 1) if lags else None,
            "mean_delivery_lag_seconds": round(sum(lags) / len(lags), 1) if lags else None,
        }
    return health


def reconcile(delivery_rows, *, baseline_counts=None, timeframe_seconds=60):
    """Deterministic reconciliation of journal vs recorded counts.

    Returns counts, per-symbol health, mismatches, and a stable
    fingerprint over (symbol, first,last,unique_count) tuples.
    Running twice on identical inputs yields identical output.
    """
    import hashlib

    health = compute_symbol_health(delivery_rows, step_seconds=timeframe_seconds)
    mismatches = []
    baseline_counts = baseline_counts or {}
    for sym, h in health.items():
        expected = baseline_counts.get(sym)
        if expected is not None and int(expected) != h["unique_candles"]:
            mismatches.append({
                "symbol": sym, "type": "COUNT_MISMATCH",
                "inventory_unique": int(expected),
                "journal_unique": h["unique_candles"]})
        if h["duplicate_deliveries"]:
            mismatches.append({
                "symbol": sym, "type": "DUPLICATE_DELIVERIES",
                "count": h["duplicate_deliveries"]})
        if h["out_of_order_deliveries"]:
            mismatches.append({
                "symbol": sym, "type": "OUT_OF_ORDER_DELIVERIES",
                "count": h["out_of_order_deliveries"]})
        if h["misaligned_deliveries"]:
            mismatches.append({
                "symbol": sym, "type": "MISALIGNED_DELIVERIES",
                "count": h["misaligned_deliveries"]})
    fingerprint_src = [
        [sym, h["first_candle"], h["last_candle"], h["unique_candles"]]
        for sym, h in sorted(health.items())
    ]
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_src, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "symbols": health,
        "mismatches": mismatches,
        "observation_fingerprint": fingerprint,
        "total_unique": sum(h["unique_candles"] for h in health.values()),
        "total_deliveries": sum(h["deliveries"] for h in health.values()),
    }


def assess_readiness(measurements, *, usage_classification):
    """Evaluation-scale readiness without shortcuts (no QUALIFIED here)."""
    m = measurements or {}
    if usage_classification in (USAGE_HOLDOUT,):
        return {"readiness": "USAGE_GOVERNANCE_BLOCKED",
                "reason": "holdout-classified data is not evaluation input here"}
    if usage_classification != USAGE_COLLECTION_VERIFIED \
            and usage_classification != USAGE_UNTOUCHED_CANDIDATE:
        return {"readiness": "USAGE_GOVERNANCE_BLOCKED",
                "reason": f"usage classification is {usage_classification}, not verified/candidate"}
    if m.get("holdout_clear") is not True:
        return {"readiness": "USAGE_GOVERNANCE_BLOCKED",
                "reason": "window is consumed, overlapping, contaminated, or unverified"}
    if m.get("invalid_ohlc"):
        return {"readiness": "DATA_INTEGRITY_FAILED",
                "reason": f"{m['invalid_ohlc']} invalid observations"}
    if m.get("duplicate_timestamps"):
        return {"readiness": "DATA_INTEGRITY_FAILED",
                "reason": f"{m['duplicate_timestamps']} duplicate timestamps"}
    if m.get("out_of_order_deliveries"):
        return {"readiness": "DATA_INTEGRITY_FAILED",
                "reason": f"{m['out_of_order_deliveries']} out-of-order deliveries"}
    if m.get("misaligned_timestamps"):
        return {"readiness": "DATA_INTEGRITY_FAILED",
                "reason": f"{m['misaligned_timestamps']} timestamps are off the timeframe grid"}
    if (m.get("unique_candles") or 0) < RUNTIME_ADMISSION_MIN_CLOSED_BARS:
        return {"readiness": "INSUFFICIENT_HISTORY",
                "reason": "fewer than 5000 unique closed candles"}
    continuity = m.get("continuity_ratio")
    if continuity is None or continuity < 0.90:
        return {"readiness": "INSUFFICIENT_CONTINUITY",
                "reason": f"continuity is unavailable or below 0.90 ({continuity})"}
    missing_pct = m.get("missing_pct")
    if missing_pct is None or missing_pct > RUNTIME_ADMISSION_MAX_MISSING_PCT:
        return {"readiness": "INSUFFICIENT_CONTINUITY",
                "reason": ("missing_pct is unavailable or exceeds the "
                           f"{RUNTIME_ADMISSION_MAX_MISSING_PCT:.1f}% limit")}
    zero_volume_pct = m.get("zero_volume_pct")
    if zero_volume_pct is None or zero_volume_pct > RUNTIME_ADMISSION_MAX_ZERO_VOLUME_PCT:
        return {"readiness": "DATA_INTEGRITY_FAILED",
                "reason": ("zero_volume_pct is unavailable or exceeds the "
                           f"{RUNTIME_ADMISSION_MAX_ZERO_VOLUME_PCT:.1f}% limit")}
    if not m.get("provenance_complete"):
        missing = m.get("provenance_missing_fields")
        if isinstance(missing, list) and missing:
            return {"readiness": "PROVENANCE_INCOMPLETE",
                    "reason": "required provenance missing or unverified: "
                    + ", ".join(str(item) for item in missing)}
        return {"readiness": "PROVENANCE_INCOMPLETE",
                "reason": "source fingerprint/provenance missing"}
    if m.get("market_type_verified") is not True:
        return {"readiness": "PROVENANCE_INCOMPLETE",
                "reason": "market type is not verified"}
    if m.get("freshness_ok") is not True:
        return {"readiness": "FRESHNESS_BLOCKED",
                "reason": "current runtime freshness evidence is missing or failed"}
    if m.get("cost_profile_compatible") is not True:
        return {"readiness": "COST_PROFILE_BLOCKED",
                "reason": "explicit compatible execution-cost profile is missing"}
    return {"readiness": "ADMISSION_READY",
            "reason": "mechanical data, provenance, freshness, holdout, and cost checks pass"}


class SessionStore:
    """JSON-backed session registry preserving identity across restarts."""

    _registry_locks = {}
    _registry_locks_guard = threading.Lock()

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_key = os.path.normcase(str(self.path.resolve(strict=False)))
        with self._registry_locks_guard:
            self._lock = self._registry_locks.setdefault(
                lock_key, threading.RLock())
        self._sessions = {}
        with self._lock:
            self._reload()

    def _reload(self):
        """Refresh this view under the path lock before every operation."""
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or any(
                        not isinstance(k, str) or not isinstance(v, dict)
                        for k, v in data.items()):
                    raise AccumulationError("session registry has an invalid shape")
                self._sessions = data
            except (OSError, ValueError) as exc:
                raise AccumulationError("session registry is unreadable; refusing empty state") from exc
        else:
            self._sessions = {}

    def _save(self):
        payload = json.dumps(self._sessions, indent=1, sort_keys=True)
        fd, temporary = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp",
                                         dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def get(self, session_id):
        with self._lock:
            self._reload()
            value = self._sessions.get(session_id)
            return copy.deepcopy(value) if value is not None else None

    def active(self):
        with self._lock:
            self._reload()
            return copy.deepcopy([
                s for s in self._sessions.values()
                if s.get("status") not in TERMINAL_STATES
            ])

    def list_sessions(self):
        with self._lock:
            self._reload()
            return copy.deepcopy(self._sessions)

    def create(self, session):
        if not isinstance(session, dict) or not isinstance(session.get("session_id"), str):
            raise AccumulationError("session identity is invalid")
        sid = session["session_id"]
        with self._lock:
            self._reload()
            existing = self._sessions.get(sid)
            if existing is not None and existing.get("status") not in TERMINAL_STATES:
                raise AccumulationError(f"session {sid} is already active")
            if existing is not None and existing.get("status") in TERMINAL_STATES:
                raise AccumulationError(f"session {sid} already exists (terminal)")
            self._sessions[sid] = copy.deepcopy(session)
            self._save()
            return copy.deepcopy(session)

    def apply(self, session_id, new_state, *, timestamp=None, reason=None):
        with self._lock:
            self._reload()
            session = self._sessions.get(session_id)
            if session is None:
                raise AccumulationError("unknown session")
            transition(session, new_state, timestamp=timestamp, reason=reason)
            self._save()
            return copy.deepcopy(session)

    def set_usage(self, session_id, classification, *, reason, timestamp=None):
        with self._lock:
            self._reload()
            session = self._sessions.get(session_id)
            if session is None:
                raise AccumulationError("unknown session")
            set_usage(session, classification, reason=reason, timestamp=timestamp)
            self._save()
            return copy.deepcopy(session)

    def finalize_reconciliation(self, session_id, final, *, has_gaps,
                                timestamp=None):
        """Persist journal-derived final counts and a terminal session state."""
        if not isinstance(final, dict) or not isinstance(has_gaps, bool):
            raise AccumulationError("reconciliation result is invalid")
        with self._lock:
            self._reload()
            session = self._sessions.get(session_id)
            if session is None:
                raise AccumulationError("unknown session")
            if session.get("status") not in ("INTERRUPTED", "RECOVERING"):
                raise AccumulationError("session must be interrupted before reconciliation")
            at = timestamp or _utc_now()
            if session.get("status") == "INTERRUPTED":
                transition(session, "RECOVERING", timestamp=at,
                           reason="journal reconciliation started")
            collection_end = session.get("end_timestamp")
            session["final"] = copy.deepcopy(final)
            session["reconciled"] = True
            transition(
                session,
                "COMPLETED_WITH_GAPS" if has_gaps else "COMPLETED",
                timestamp=at,
                reason="journal reconciliation completed",
            )
            session["reconciled_at"] = at
            if collection_end is not None:
                session["end_timestamp"] = collection_end
            self._save()
            return copy.deepcopy(session)

    def interrupt_active(self, *, timestamp=None, reason="process_interruption"):
        """Mark every non-terminal session INTERRUPTED (restart recovery)."""
        with self._lock:
            self._reload()
            interrupted = []
            for session in self._sessions.values():
                if session.get("status") in ("RUNNING", "INITIALIZING", "RECOVERING"):
                    try:
                        transition(session, "INTERRUPTED", timestamp=timestamp, reason=reason)
                        interrupted.append(session["session_id"])
                    except AccumulationError:
                        pass
            if interrupted:
                self._save()
            return interrupted


class AccumulationIndex:
    """Incremental, idempotent counts over canonical delivery-journal records."""

    def __init__(self, path, *, create=True):
        self.path = Path(path)
        self.create = bool(create)
        if not self.create:
            if not self.path.is_file():
                raise AccumulationError("accumulation index is unavailable")
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("""CREATE TABLE IF NOT EXISTS delivery_evidence (
                    session_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    candle_start_timestamp INTEGER NOT NULL,
                    observed_at INTEGER NOT NULL,
                    dispatch_allowed INTEGER NOT NULL,
                    callback_result TEXT NOT NULL,
                    PRIMARY KEY (session_id, ordinal)
                )""")
                db.execute("""CREATE INDEX IF NOT EXISTS delivery_evidence_window
                    ON delivery_evidence (session_id, symbol, timeframe,
                                          candle_start_timestamp)""")
                db.execute("""CREATE TABLE IF NOT EXISTS delivery_order_state (
                    session_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    latest_arrival_timestamp INTEGER NOT NULL,
                    out_of_order_count INTEGER NOT NULL,
                    PRIMARY KEY (session_id, symbol, timeframe)
                )""")
                db.commit()
            except Exception:
                db.rollback()
                raise

    def _connect(self):
        if self.create:
            db = sqlite3.connect(str(self.path), timeout=10.0)
        else:
            db = sqlite3.connect(
                self.path.resolve(strict=True).as_uri() + "?mode=ro",
                uri=True, timeout=10.0,
            )
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _field(record, name):
        if isinstance(record, dict):
            return record.get(name)
        return getattr(record, name, None)

    def record(self, session_id, record):
        """Record once by canonical journal ordinal; duplicate calls are no-ops."""
        if not self.create:
            raise AccumulationError("read-only accumulation index cannot record")
        values = (
            session_id,
            self._field(record, "ordinal"),
            self._field(record, "symbol"),
            self._field(record, "resolution"),
            self._field(record, "candle_start_timestamp"),
            self._field(record, "observed_at"),
            self._field(record, "dispatch_allowed"),
            self._field(record, "callback_result"),
        )
        sid, ordinal, symbol, timeframe, stamp, observed, allowed, callback = values
        if (not isinstance(sid, str) or not sid
                or isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal <= 0
                or not isinstance(symbol, str) or not symbol
                or not isinstance(timeframe, str) or not timeframe
                or isinstance(stamp, bool) or not isinstance(stamp, int) or stamp <= 0
                or isinstance(observed, bool) or not isinstance(observed, int) or observed <= 0
                or not isinstance(allowed, bool)
                or not isinstance(callback, str)):
            raise AccumulationError("delivery index record is invalid")
        with closing(self._connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                prior = db.execute(
                    "SELECT 1 FROM delivery_evidence WHERE session_id=? AND ordinal=?",
                    (sid, ordinal),
                ).fetchone()
                if prior is not None:
                    db.rollback()
                    return False
                order = db.execute(
                    "SELECT latest_arrival_timestamp, out_of_order_count "
                    "FROM delivery_order_state WHERE session_id=? AND symbol=? AND timeframe=?",
                    (sid, symbol, timeframe),
                ).fetchone()
                out_of_order = bool(order is not None and stamp < order["latest_arrival_timestamp"])
                db.execute(
                    "INSERT INTO delivery_evidence VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (sid, ordinal, symbol, timeframe, stamp, observed,
                     int(allowed), callback),
                )
                if order is None:
                    db.execute(
                        "INSERT INTO delivery_order_state VALUES (?, ?, ?, ?, ?)",
                        (sid, symbol, timeframe, stamp, 0),
                    )
                else:
                    db.execute(
                        "UPDATE delivery_order_state SET latest_arrival_timestamp=?, "
                        "out_of_order_count=? WHERE session_id=? AND symbol=? AND timeframe=?",
                        (max(stamp, order["latest_arrival_timestamp"]),
                         order["out_of_order_count"] + int(out_of_order),
                         sid, symbol, timeframe),
                    )
                db.commit()
                return True
            except Exception:
                db.rollback()
                raise

    def snapshot(self, session_id=None):
        """Return bounded SQL aggregates, never scan journal text on refresh."""
        where = " WHERE e.session_id=?" if session_id is not None else ""
        parameters = (session_id,) if session_id is not None else ()
        query = """SELECT e.session_id, e.symbol, e.timeframe,
            COUNT(*) AS delivery_records,
            SUM(CASE WHEN e.dispatch_allowed=1 AND e.callback_result='TRUE'
                     THEN 1 ELSE 0 END) AS successful_delivery_records,
            COUNT(DISTINCT e.candle_start_timestamp) AS unique_timestamps,
            COUNT(DISTINCT CASE WHEN e.dispatch_allowed=1 AND e.callback_result='TRUE'
                                THEN e.candle_start_timestamp END) AS unique_successful_candles,
            MAX(e.observed_at) AS last_ingestion_timestamp,
            MAX(CASE WHEN e.dispatch_allowed=1 AND e.callback_result='TRUE'
                     THEN e.candle_start_timestamp END) AS latest_completed_candle
            FROM delivery_evidence e""" + where + " GROUP BY e.session_id, e.symbol, e.timeframe"
        with closing(self._connect()) as db:
            rows = db.execute(query, parameters).fetchall()
            results = []
            for row in rows:
                order = db.execute(
                    "SELECT out_of_order_count FROM delivery_order_state "
                    "WHERE session_id=? AND symbol=? AND timeframe=?",
                    (row["session_id"], row["symbol"], row["timeframe"]),
                ).fetchone()
                results.append({
                    "session_id": row["session_id"], "symbol": row["symbol"],
                    "timeframe": row["timeframe"],
                    "delivery_records": row["delivery_records"],
                    "successful_delivery_records": row["successful_delivery_records"] or 0,
                    "unique_timestamps": row["unique_timestamps"],
                    "unique_successful_candles": row["unique_successful_candles"] or 0,
                    "duplicate_records": row["delivery_records"] - row["unique_timestamps"],
                    "out_of_order_records": (order["out_of_order_count"]
                                              if order else 0),
                    "last_ingestion_timestamp": row["last_ingestion_timestamp"],
                    "latest_completed_candle": row["latest_completed_candle"],
                })
        return results

    def symbol_health(self, *, step_seconds=60):
        """Return dashboard health from SQL aggregates without reading the journal."""
        if (isinstance(step_seconds, bool) or not isinstance(step_seconds, int)
                or step_seconds <= 0):
            raise AccumulationError("step_seconds must be a positive integer")
        query = """SELECT symbol,
            COUNT(*) AS deliveries,
            COUNT(DISTINCT candle_start_timestamp) AS unique_candles,
            MIN(candle_start_timestamp) AS first_candle,
            MAX(candle_start_timestamp) AS last_candle,
            SUM(CASE WHEN candle_start_timestamp % ? != 0 THEN 1 ELSE 0 END)
                AS misaligned_deliveries,
            MAX(observed_at - candle_start_timestamp - ?) AS max_lag,
            AVG(observed_at - candle_start_timestamp - ?) AS mean_lag
            FROM delivery_evidence GROUP BY symbol"""
        with closing(self._connect()) as db:
            rows = db.execute(query, (step_seconds, step_seconds, step_seconds)).fetchall()
            order_rows = db.execute(
                "SELECT symbol, SUM(out_of_order_count) AS total "
                "FROM delivery_order_state GROUP BY symbol"
            ).fetchall()
            out_of_order_by_symbol = {
                row["symbol"]: int(row["total"] or 0) for row in order_rows
            }
            results = {}
            for row in rows:
                span = ((row["last_candle"] - row["first_candle"]) // step_seconds + 1
                        if row["first_candle"] is not None else 0)
                unique = int(row["unique_candles"] or 0)
                results[row["symbol"]] = {
                    "deliveries": int(row["deliveries"] or 0),
                    "unique_candles": unique,
                    "duplicate_deliveries": int(row["deliveries"] or 0) - unique,
                    "out_of_order_deliveries": out_of_order_by_symbol.get(row["symbol"], 0),
                    "misaligned_deliveries": int(row["misaligned_deliveries"] or 0),
                    "first_candle": row["first_candle"],
                    "last_candle": row["last_candle"],
                    "estimated_missing": max(0, span - unique),
                    "continuity_ratio": round(unique / span, 4) if span else None,
                    "max_delivery_lag_seconds": (
                        round(float(row["max_lag"]), 1) if row["max_lag"] is not None else None
                    ),
                    "mean_delivery_lag_seconds": (
                        round(float(row["mean_lag"]), 1) if row["mean_lag"] is not None else None
                    ),
                }
        return results

"""Persistent, fail-closed admission decisions for runtime-derived windows.

Admission is a research-data usability check. It does not qualify a strategy,
authorize PAPER entries, or establish an edge. Decisions bind to immutable data
identity and are revoked through a separate append-only record.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from core.research.accumulation import assess_readiness


ADMISSION_SCHEMA = "runtime-window-admission/v1"
ADMISSION_RULES_VERSION = "runtime-admission-rules/v1"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


class RuntimeAdmissionError(ValueError):
    pass


class RuntimeAdmissionStore:
    """SQLite registry for immutable assessments and append-only revocations."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("""CREATE TABLE IF NOT EXISTS decisions (
                admission_id TEXT PRIMARY KEY,
                subject_sha256 TEXT NOT NULL,
                subject_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS revocations (
                admission_id TEXT NOT NULL,
                revoked_at TEXT NOT NULL,
                reason TEXT NOT NULL
            )""")

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=10.0)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _validate_subject(subject):
        if not isinstance(subject, dict):
            raise RuntimeAdmissionError("admission subject must be an object")
        required = ("session_id", "provider", "symbol", "timeframe",
                    "dataset_sha256", "start_timestamp", "end_timestamp_exclusive")
        if any(subject.get(key) in (None, "") for key in required):
            raise RuntimeAdmissionError("admission subject is incomplete")
        digest = subject["dataset_sha256"]
        if not isinstance(digest, str) or len(digest) != 64 \
                or any(ch not in "0123456789abcdef" for ch in digest.lower()):
            raise RuntimeAdmissionError("dataset_sha256 must be a full SHA-256")
        if (isinstance(subject["start_timestamp"], bool)
                or not isinstance(subject["start_timestamp"], int)
                or isinstance(subject["end_timestamp_exclusive"], bool)
                or not isinstance(subject["end_timestamp_exclusive"], int)
                or subject["start_timestamp"] <= 0
                or subject["end_timestamp_exclusive"] <= subject["start_timestamp"]):
            raise RuntimeAdmissionError("admission window bounds are invalid")
        if subject.get("evidence_source") != "CANONICAL_RUNTIME_JOURNALS":
            raise RuntimeAdmissionError("runtime journal provenance is required")

    def preview(self, subject, measurements, *, usage_classification,
                evidence_verified=False):
        """Evaluate current evidence without writing a decision record."""
        self._validate_subject(subject)
        if not isinstance(measurements, dict):
            raise RuntimeAdmissionError("admission measurements are required")
        mechanical = assess_readiness(
            measurements, usage_classification=usage_classification)
        admitted = (mechanical.get("readiness") == "ADMISSION_READY"
                    and evidence_verified is True)
        valid_until_timestamp = None
        freshness_limit = measurements.get("freshness_limit_seconds")
        if (admitted and isinstance(freshness_limit, (int, float))
                and not isinstance(freshness_limit, bool)
                and math.isfinite(float(freshness_limit))
                and freshness_limit >= 0):
            valid_until_timestamp = (
                subject["end_timestamp_exclusive"] + int(freshness_limit))
        result = {
            "schema": ADMISSION_SCHEMA,
            "validation_rule_version": ADMISSION_RULES_VERSION,
            "status": "ADMITTED_FOR_RESEARCH" if admitted else (
                "REVIEW_REQUIRED" if mechanical.get("readiness") == "ADMISSION_READY"
                else "BLOCKED"),
            "readiness": mechanical["readiness"],
            "reasons": (["canonical journal evidence verification required"] if not admitted and
                        mechanical.get("readiness") == "ADMISSION_READY"
                        else [mechanical.get("reason", "")]
                        if mechanical.get("reason") else []),
            "measurements": measurements,
            "usage_classification": usage_classification,
            "evidence_verified": evidence_verified is True,
            "valid_until_timestamp": valid_until_timestamp,
        }
        subject_json = _canonical(subject)
        digest = hashlib.sha256(subject_json.encode("utf-8")).hexdigest()
        return {"subject_sha256": digest, **result}

    def assess_and_record(self, subject, measurements, *, usage_classification,
                          evidence_verified=False):
        """Persist assessment; admission requires a caller's journal verification."""
        assessed = self.preview(
            subject, measurements,
            usage_classification=usage_classification,
            evidence_verified=evidence_verified,
        )
        subject_json = _canonical(subject)
        digest = assessed["subject_sha256"]
        admission_id = str(uuid4())
        created_at = _now()
        with closing(self._connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO decisions VALUES (?, ?, ?, ?, ?)",
                           (admission_id, digest, subject_json,
                            _canonical({key: value for key, value in assessed.items()
                                        if key != "subject_sha256"}), created_at))
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"admission_id": admission_id, "created_at": created_at, **assessed}

    def revoke(self, admission_id, *, reason):
        if not isinstance(reason, str) or not reason.strip():
            raise RuntimeAdmissionError("revocation reason is required")
        with closing(self._connect()) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM decisions WHERE admission_id = ?",
                              (admission_id,)).fetchone() is None:
                    raise RuntimeAdmissionError("unknown admission reference")
                db.execute("INSERT INTO revocations VALUES (?, ?, ?)",
                           (admission_id, _now(), reason.strip()))
                db.commit()
            except Exception:
                db.rollback()
                raise

    def verify(self, admission_id, *, dataset_sha256, symbol, timeframe,
               start_timestamp, end_timestamp_exclusive):
        if not isinstance(admission_id, str) or not admission_id:
            return {"valid": False, "reason": "admission reference is missing"}
        with closing(self._connect()) as db:
            row = db.execute("SELECT subject_json, result_json FROM decisions "
                             "WHERE admission_id = ?", (admission_id,)).fetchone()
            revoked = db.execute("SELECT revoked_at, reason FROM revocations "
                                 "WHERE admission_id = ? ORDER BY rowid DESC LIMIT 1",
                                 (admission_id,)).fetchone()
        if row is None:
            return {"valid": False, "reason": "admission reference is unknown"}
        subject = json.loads(row["subject_json"])
        result = json.loads(row["result_json"])
        if revoked is not None:
            return {"valid": False, "reason": "admission was revoked",
                    "revoked_at": revoked["revoked_at"], "revocation_reason": revoked["reason"]}
        if result.get("status") != "ADMITTED_FOR_RESEARCH":
            return {"valid": False, "reason": "admission decision is not approved"}
        valid_until = result.get("valid_until_timestamp")
        if (isinstance(valid_until, int) and not isinstance(valid_until, bool)
                and int(datetime.now(timezone.utc).timestamp()) > valid_until):
            return {"valid": False, "reason": "admission has expired",
                    "valid_until_timestamp": valid_until}
        expected = {"dataset_sha256": dataset_sha256, "symbol": symbol,
                    "timeframe": timeframe, "start_timestamp": start_timestamp,
                    "end_timestamp_exclusive": end_timestamp_exclusive}
        mismatch = any(subject.get(key) != value for key, value in expected.items()
                       if key not in ("start_timestamp", "end_timestamp_exclusive"))
        mismatch |= (start_timestamp < subject.get("start_timestamp", 0)
                     or end_timestamp_exclusive > subject.get("end_timestamp_exclusive", 0))
        if mismatch:
            return {"valid": False, "reason": "admission does not match the selected data window"}
        return {"valid": True, "admission_id": admission_id,
                "subject_sha256": hashlib.sha256(row["subject_json"].encode("utf-8")).hexdigest(),
                "session_id": subject.get("session_id"),
                "evidence_fingerprint": subject.get("evidence_fingerprint")}

    def record_current(self, subject, measurements, *, usage_classification,
                       evidence_verified=False):
        """Idempotent recording for live (still-accumulating) windows.

        Identical evidence (same subject + same evaluated result) returns
        the existing current decision without appending history. Changed
        evidence appends a new decision; the prior record stays in
        history (revocation remains the explicit invalidation path).
        A revoked latest decision is returned as-is, never resurrected
        by re-recording identical evidence.
        """
        assessed = self.preview(
            subject, measurements,
            usage_classification=usage_classification,
            evidence_verified=evidence_verified,
        )
        digest = assessed["subject_sha256"]
        result_json = _canonical({key: value for key, value in assessed.items()
                                  if key != "subject_sha256"})
        with closing(self._connect()) as db:
            try:
                # Serialize dedup-check + insert so concurrent identical
                # evaluations cannot both create decision rows.
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT admission_id, result_json, created_at FROM decisions "
                    "WHERE subject_sha256 = ? ORDER BY rowid DESC LIMIT 1",
                    (digest,)).fetchone()
                if row is not None and row["result_json"] == result_json:
                    revoked = db.execute(
                        "SELECT 1 FROM revocations WHERE admission_id = ? LIMIT 1",
                        (row["admission_id"],)).fetchone()
                    db.execute("ROLLBACK")
                    prior = json.loads(row["result_json"])
                    if revoked is not None:
                        return {**prior, "admission_id": row["admission_id"],
                                "created_at": row["created_at"], "existing": True,
                                "status": "REVOKED"}
                    return {"admission_id": row["admission_id"],
                            "created_at": row["created_at"], "existing": True,
                            **prior}
                admission_id = str(uuid4())
                created_at = _now()
                subject_json = _canonical(subject)
                db.execute("INSERT INTO decisions VALUES (?, ?, ?, ?, ?)",
                           (admission_id, digest, subject_json, result_json,
                            created_at))
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"admission_id": admission_id, "created_at": created_at,
                "existing": False, **assessed}

    def current_decisions(self):
        """Latest decision per (session, symbol, timeframe) subject group."""
        latest = {}
        for decision in self.list_decisions(limit=1000):
            key = (decision.get("session_id"), decision.get("symbol"),
                   decision.get("timeframe"))
            # list_decisions is newest-first; keep first seen per group,
            # but a newer window snapshot for the same group supersedes.
            if key not in latest:
                latest[key] = decision
        return list(latest.values())

    def list_decisions(self, *, limit=100, offset=0):
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise RuntimeAdmissionError("limit must be between 1 and 1000")
        if (isinstance(offset, bool) or not isinstance(offset, int)
                or not 0 <= offset <= 1_000_000):
            raise RuntimeAdmissionError("offset must be between 0 and 1000000")
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT admission_id, subject_sha256, subject_json, result_json, created_at "
                "FROM decisions ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (limit, offset)).fetchall()
            result = []
            for row in rows:
                subject = json.loads(row["subject_json"])
                assessment = json.loads(row["result_json"])
                measurements = assessment.get("measurements") or {}
                revocation = db.execute(
                    "SELECT revoked_at, reason FROM revocations WHERE admission_id = ? "
                    "ORDER BY rowid DESC LIMIT 1", (row["admission_id"],)).fetchone()
                valid_until = assessment.get("valid_until_timestamp")
                expired = (isinstance(valid_until, int)
                           and not isinstance(valid_until, bool)
                           and int(datetime.now(timezone.utc).timestamp()) > valid_until)
                reasons = list(assessment.get("reasons", []))
                if expired and "admission has expired" not in reasons:
                    reasons.append("admission has expired")
                result.append({
                    "admission_id": row["admission_id"],
                    "subject_sha256": row["subject_sha256"],
                    "session_id": subject.get("session_id"),
                    "window_id": subject.get("window_id"),
                    "provider": subject.get("provider"),
                    "exchange": subject.get("exchange"),
                    "market_type": subject.get("market_type"),
                    "symbol": subject.get("symbol"),
                    "timeframe": subject.get("timeframe"),
                    "dataset_sha256": subject.get("dataset_sha256"),
                    "start_timestamp": subject.get("start_timestamp"),
                    "end_timestamp_exclusive": subject.get("end_timestamp_exclusive"),
                    "status": ("REVOKED" if revocation else
                               "EXPIRED" if expired
                               else assessment.get("status")),
                    "readiness": assessment.get("readiness"),
                    "reasons": reasons,
                    "validation_rule_version": assessment.get(
                        "validation_rule_version"),
                    "unique_candles": measurements.get("unique_candles"),
                    "continuity_ratio": measurements.get("continuity_ratio"),
                    "missing_pct": measurements.get("missing_pct"),
                    "zero_volume_pct": measurements.get("zero_volume_pct"),
                    "created_at": row["created_at"],
                    "valid_until_timestamp": assessment.get("valid_until_timestamp"),
                    "revoked_at": revocation["revoked_at"] if revocation else None,
                    "revocation_reason": revocation["reason"] if revocation else None,
                })
        return result


def measure_live_accumulation(*, symbol, timeframe, step_seconds, window_start,
                              session_id, deliveries, rows_by_ts,
                              conflicting_duplicates=0, venues=None,
                              provider="DELTA_PUBLIC_REST",
                              profile_max_age_seconds=None, now_ts=None,
                              cost_profile_compatible=True, completed_ts=None):
    """Measure a still-accumulating window from canonical journal evidence.

    ``deliveries`` are completed-candle delivery records for one symbol;
    ``rows_by_ts`` maps candle timestamps to latest retrieved raw rows.
    Only candles present in BOTH (completed deliveries with a persisted
    row) count. Returns (subject, measurements) for
    ``RuntimeAdmissionStore.preview``/``record_current``. Fail-closed:
    missing deliveries/rows yield zero-count measurements, never a pass.
    """
    from core.research.accumulation import compute_symbol_health
    from core.research.untouched import classify_window, measure_rows

    if isinstance(step_seconds, bool) or not isinstance(step_seconds, int) \
            or step_seconds <= 0:
        raise RuntimeAdmissionError("step_seconds must be a positive integer")
    if now_ts is None:
        now_ts = int(datetime.now(timezone.utc).timestamp())
    if completed_ts is not None:
        # Canonical completed-bar evidence: bars with a post-close
        # finalized raw row. Delivery records are dispatch events and
        # legitimately skip intermediate bars between runtime polls;
        # counting only deliveries would fabricate missing intervals.
        completed = sorted({
            int(ts) for ts in completed_ts
            if isinstance(ts, (int, float)) and not isinstance(ts, bool)
            and int(ts) >= int(window_start)
        })
    else:
        completed = sorted({
            int(r["candle_start_timestamp"]) for r in (deliveries or [])
            if isinstance(r, dict)
            and isinstance(r.get("candle_start_timestamp"), (int, float))
            and not isinstance(r.get("candle_start_timestamp"), bool)
            and int(r["candle_start_timestamp"]) >= int(window_start)
        })
    rows = []
    incomplete_completed = 0
    for ts in completed:
        row = rows_by_ts.get(ts)
        if row is None:
            incomplete_completed += 1
            continue
        rows.append({"time": ts, "open": row.get("open"), "high": row.get("high"),
                     "low": row.get("low"), "close": row.get("close"),
                     "volume": row.get("volume")})
    measured = measure_rows(rows, step_seconds)
    health = {}
    try:
        health = compute_symbol_health(deliveries or [],
                                       step_seconds=step_seconds).get(symbol, {})
    except Exception:
        health = {}
    unique = int(measured.get("unique_timestamps") or 0)
    first_ts = int(measured["first_timestamp"]) if measured.get("first_timestamp") else int(window_start)
    last_ts = int(measured["last_timestamp"]) if measured.get("last_timestamp") else int(window_start)
    end_exclusive = last_ts + step_seconds if unique else int(window_start)
    classification = classify_window(
        symbol, timeframe, first_ts, end_exclusive, bars=unique)
    venue_set = {str(v) for v in (venues or []) if v}
    provenance_complete = bool(
        venue_set == {"DELTA"} and provider and unique > 0)
    freshness_limit = profile_max_age_seconds
    if isinstance(freshness_limit, bool) or not isinstance(freshness_limit, (int, float)):
        freshness_limit = None
    age_seconds = int(now_ts) - end_exclusive if unique else None
    freshness_ok = bool(
        freshness_limit is not None and age_seconds is not None
        and 0 <= age_seconds <= float(freshness_limit))
    missing_pct = measured.get("missing_pct")
    continuity = (
        round(unique / (unique + int(measured.get("estimated_missing") or 0)), 6)
        if unique + int(measured.get("estimated_missing") or 0) else None)
    measurements = {
        "window_id": f"{session_id}:{symbol}:{timeframe}:{first_ts}:{end_exclusive}",
        "expected_bars": max(0, (end_exclusive - first_ts) // step_seconds) if unique else 0,
        "observed_bars": len(rows),
        "unique_candles": unique,
        "unique_timestamps": unique,
        "duplicate_timestamps": int(conflicting_duplicates or 0),
        "duplicate_deliveries": int(health.get("duplicate_deliveries") or 0),
        "out_of_order_deliveries": int(health.get("out_of_order_deliveries") or 0),
        "misaligned_timestamps": int(health.get("misaligned_deliveries") or 0),
        "invalid_ohlc": int(measured.get("invalid_ohlc") or 0),
        "incomplete_completed_candles": incomplete_completed,
        "continuity_ratio": continuity,
        "missing_pct": missing_pct,
        "estimated_missing": measured.get("estimated_missing"),
        "zero_volume_pct": measured.get("zero_volume_pct"),
        "provenance_complete": provenance_complete,
        "provenance_missing_fields": ([] if provenance_complete
                                       else ["provider/venue"] if not venue_set
                                       else ["market_type"]),
        "market_type_verified": False,
        "freshness_ok": freshness_ok,
        "freshness_limit_seconds": freshness_limit,
        "freshness_age_seconds": age_seconds,
        "cost_profile_compatible": bool(cost_profile_compatible),
        "holdout_clear": classification["classification"] == "NEW_UNTOUCHED",
        "window_classification": classification["classification"],
        "latest_candle_close_timestamp": end_exclusive if unique else None,
        "first_timestamp": first_ts if unique else None,
        "last_timestamp": last_ts if unique else None,
    }
    rows_digest = hashlib.sha256(_canonical(rows).encode("utf-8")).hexdigest()
    delivery_lines = [
        _canonical(r) for r in (deliveries or [])
        if isinstance(r, dict)
        and isinstance(r.get("candle_start_timestamp"), (int, float))
        and int(r["candle_start_timestamp"]) >= int(window_start)
    ]
    subject = {
        "window_id": measurements["window_id"],
        "session_id": session_id,
        "provider": provider,
        "exchange": "DELTA" if venue_set == {"DELTA"} else "UNKNOWN_NOT_VERIFIED",
        "market_type": "UNKNOWN_NOT_VERIFIED",
        "symbol": symbol,
        "timeframe": timeframe,
        "dataset_sha256": rows_digest,
        "start_timestamp": first_ts,
        "end_timestamp_exclusive": end_exclusive,
        "evidence_source": "CANONICAL_RUNTIME_JOURNALS",
        "evidence_fingerprint": hashlib.sha256(
            _canonical({"rows": rows_digest, "deliveries": delivery_lines,
                        "freshness_limit": freshness_limit}).encode("utf-8")
        ).hexdigest(),
    }
    return subject, measurements


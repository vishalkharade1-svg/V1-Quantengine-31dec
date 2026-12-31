"""Expiry-session lifecycle and dynamic option-universe selection.

Wraps the existing append-only ExpirySqueezeRecorder with explicit
session states and deterministic universe discovery from a parsed
contract master. No provider connection, no orders, no signals:
this module manages recording sessions and journals only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .recorder import ExpirySqueezeRecorder, RecorderError
from .replay import iter_verified_journal_events

SESSION_STATES = (
    "CREATED", "WAITING_FOR_SESSION", "INITIALIZING", "RECORDING",
    "DEGRADED", "RECOVERING", "FINALIZING", "COMPLETED", "FAILED",
    "CANCELLED",
)
TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
SESSION_MANAGER_VERSION = "expiry-session-manager/v1"


def _ts(value, field="timestamp"):
    if not isinstance(value, str) or not value.strip():
        raise RecorderError(f"{field} must be timezone-aware ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise RecorderError(f"{field} must be timezone-aware ISO-8601") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RecorderError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def select_option_universe(contracts, spot, *, strikes_each_side=10,
                           premium_band=(0.5, 15.0), premiums=None):
    """Deterministic ATM-centred universe selection.

    contracts: mappings with instrument_id, strike, right (CE/PE), expiry.
    spot: current underlying level (finite positive).
    premiums: optional {instrument_id: premium} latest observed prices;
    band filtering is recorded per contract, never silently dropping
    previously-selected contracts from the returned record.
    """
    if isinstance(spot, bool) or not isinstance(spot, (int, float)) or not spot > 0:
        raise RecorderError("spot must be a finite positive number")
    if isinstance(strikes_each_side, bool) or not isinstance(strikes_each_side, int) \
            or not 0 <= strikes_each_side <= 50:
        raise RecorderError("strikes_each_side must be an integer in [0, 50]")
    lo_band, hi_band = float(premium_band[0]), float(premium_band[1])
    by_strike = {}
    for contract in contracts or []:
        if not isinstance(contract, Mapping):
            continue
        try:
            strike = float(contract.get("strike"))
        except (TypeError, ValueError):
            continue
        by_strike.setdefault(strike, []).append(contract)
    strikes = sorted(by_strike)
    if not strikes:
        return {"atm_strike": None, "selected": [], "excluded_count": 0,
                "spot": float(spot), "strikes_each_side": strikes_each_side}
    atm = min(strikes, key=lambda s: (abs(s - spot), s))
    atm_index = strikes.index(atm)
    lo = max(0, atm_index - strikes_each_side)
    hi = min(len(strikes), atm_index + strikes_each_side + 1)
    chosen_strikes = set(strikes[lo:hi])
    selected = []
    for strike in strikes:
        if strike not in chosen_strikes:
            continue
        for contract in by_strike[strike]:
            item = dict(contract)
            premium = None
            if premiums is not None:
                premium = premiums.get(item.get("instrument_id"))
            if premium is None:
                item["premium_eligibility"] = "PREMIUM_UNKNOWN"
            elif lo_band <= float(premium) <= hi_band:
                item["premium_eligibility"] = "PREMIUM_ELIGIBLE"
            else:
                item["premium_eligibility"] = "PREMIUM_OUT_OF_BAND"
            item["distance_from_atm_strikes"] = strikes.index(strike) - atm_index
            selected.append(item)
    selected.sort(key=lambda c: (float(c["strike"]), str(c.get("right", "")),
                                 str(c.get("instrument_id", ""))))
    return {
        "atm_strike": atm,
        "spot": float(spot),
        "strikes_each_side": strikes_each_side,
        "premium_band": [lo_band, hi_band],
        "selected": selected,
        "selected_count": len(selected),
        "excluded_count": sum(len(v) for s, v in by_strike.items()
                              if s not in chosen_strikes),
    }


class ExpirySessionManager:
    """Lifecycle wrapper around one session's append-only journal."""

    def __init__(self, journal_path, session_id, expiry, *, underlying="SENSEX"):
        self.recorder = ExpirySqueezeRecorder(journal_path, session_id)
        self.path = Path(journal_path)
        self.session_id = session_id
        self.expiry = str(expiry)
        self.underlying = str(underlying or "SENSEX")
        self._state = "CREATED"
        self._last_exchange_ts = None
        self._derive_state()

    def _instrument(self):
        return {"underlying": self.underlying, "expiry": self.expiry}

    def _derive_state(self):
        if self.recorder.event_count == 0:
            return
        last_state = None
        last_ts = None
        try:
            for event in iter_verified_journal_events(self.path, self.session_id):
                last_ts = event.get("exchange_timestamp_utc") or last_ts
                if event.get("event_type") == "SESSION_MARKER":
                    state = (event.get("payload") or {}).get("session_state")
                    if state in SESSION_STATES:
                        last_state = state
        except Exception:
            self._state = "FAILED"
            return
        self._last_exchange_ts = last_ts
        if last_state is None:
            self._state = "CREATED"
        elif last_state in ("RECORDING", "DEGRADED", "INITIALIZING"):
            # Journal exists but no terminal marker: previous process
            # ended mid-session. Recorded as RECOVERING on next start.
            self._state = "RECOVERING"
            self._interrupted = True
        else:
            self._state = last_state

    @property
    def state(self):
        return self._state

    def _marker(self, state, timestamp, extra=None):
        payload = {"session_state": state, "session_manager_version": SESSION_MANAGER_VERSION}
        if extra:
            payload.update(extra)
        event = self.recorder.append(
            "SESSION_MARKER", exchange_timestamp=timestamp,
            instrument=self._instrument(), payload=payload)
        self._state = state
        self._last_exchange_ts = event.get("exchange_timestamp_utc")
        return event

    def start(self, timestamp, universe=None):
        if self._state in TERMINAL_STATES:
            raise RecorderError(f"session is terminal ({self._state})")
        if self._state == "RECORDING":
            raise RecorderError("session is already recording")
        extra = {}
        if universe is not None:
            extra["universe_count"] = int(universe.get("selected_count", 0))
            extra["atm_strike"] = universe.get("atm_strike")
        if self._state == "RECOVERING":
            extra["recovered_from_interruption"] = True
        return self._marker("RECORDING", timestamp, extra)

    def record(self, event_type, timestamp, instrument, payload):
        if self._state not in ("RECORDING", "DEGRADED"):
            raise RecorderError(f"cannot record while session is {self._state}")
        event = self.recorder.append(
            event_type, exchange_timestamp=timestamp,
            instrument=instrument, payload=payload)
        self._last_exchange_ts = event.get("exchange_timestamp_utc")
        return event

    def mark_stale(self, now_timestamp, *, stale_after_seconds=180):
        if self._state != "RECORDING":
            return None
        now = _ts(now_timestamp, "now_timestamp")
        last = _ts(self._last_exchange_ts, "last_exchange_timestamp") \
            if self._last_exchange_ts else None
        if last is None or (now - last).total_seconds() > stale_after_seconds:
            return self._marker("DEGRADED", now_timestamp,
                                {"reason": "STALE_FEED", "stale_after_seconds": stale_after_seconds})
        return None

    def resume(self, timestamp):
        if self._state not in ("DEGRADED", "RECOVERING"):
            raise RecorderError(f"cannot resume from {self._state}")
        return self._marker("RECORDING", timestamp, {"resumed": True})

    def finalize(self, timestamp, reason="session_complete"):
        if self._state in TERMINAL_STATES:
            raise RecorderError(f"session already terminal ({self._state})")
        self._marker("FINALIZING", timestamp, {"reason": str(reason)})
        summary = self.integrity_summary()
        self._marker("COMPLETED", timestamp, {"reason": str(reason), "integrity": summary})
        return summary

    def cancel(self, timestamp, reason="cancelled_by_operator"):
        if self._state in TERMINAL_STATES:
            raise RecorderError(f"session already terminal ({self._state})")
        return self._marker("CANCELLED", timestamp, {"reason": str(reason)})

    def integrity_summary(self):
        counts = {}
        total = 0
        if self.recorder.event_count:
            for event in iter_verified_journal_events(self.path, self.session_id):
                total += 1
                counts[event.get("event_type")] = counts.get(event.get("event_type"), 0) + 1
        return {
            "event_count": total,
            "events_by_type": counts,
            "journal_verified": True,
            "last_event_hash": self.recorder.last_event_hash,
        }

    def status(self):
        return {
            "session_id": self.session_id,
            "expiry": self.expiry,
            "underlying": self.underlying,
            "state": self._state,
            "event_count": self.recorder.event_count,
            "last_event_hash": self.recorder.last_event_hash,
            "last_exchange_timestamp": self._last_exchange_ts,
            "session_manager_version": SESSION_MANAGER_VERSION,
        }

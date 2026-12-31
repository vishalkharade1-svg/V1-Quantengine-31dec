"""Deterministic OHLCV aggregation for explicitly anchored option candles.

Input timestamps are the one-minute candle close timestamps used by the
expiry-squeeze journal contract. Session identity, open anchor, source identity,
and provenance are supplied by the adapter and retained without promotion.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import math
import json


_MINUTE_SECONDS = 60
_FOUR_MINUTES_SECONDS = 240
_PROVENANCE = frozenset({"VERIFIED", "DERIVED", "UNVERIFIED", "SYNTHETIC", "MISSING"})


class CandleAggregationError(ValueError):
    """One-minute candle inputs cannot be aggregated deterministically."""


def _timestamp(value, name):
    if not isinstance(value, str) or not value.strip():
        raise CandleAggregationError(name + " must be timezone-aware ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise CandleAggregationError(name + " must be timezone-aware ISO-8601") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CandleAggregationError(name + " must include a timezone")
    return parsed.astimezone(timezone.utc)


def _finite_number(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CandleAggregationError(name + " must be numeric")
    number = float(value)
    if not math.isfinite(number) or (number <= 0 if positive else number < 0):
        raise CandleAggregationError(name + " is outside its valid range")
    return number


def _instrument_key(value):
    try:
        return json.dumps(dict(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise CandleAggregationError("instrument identity must be strict JSON") from None


def aggregate_completed_4m_option_bars(events: Sequence[Mapping]):
    """Aggregate one instrument's one-minute journal events into complete bars.

    Each payload must explicitly provide ``market_session_id``,
    ``market_session_open_timestamp_utc``, ``market_session_close_timestamp_utc``,
    ``source_id``, ``provenance_status``
    and ``complete=True``. Minute timestamps denote candle closes. The session
    open is the first minute's open; a four-minute bar closes at open + 240s.
    Partial groups are reported and omitted, not padded. Gaps between resulting
    bars remain visible to the 101-bar session-policy validator.
    """
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        raise CandleAggregationError("events must be a sequence")
    groups = {}
    previous_timestamp = None
    instrument_key = None
    instrument = None
    for index, event in enumerate(events):
        if not isinstance(event, Mapping) or event.get("event_type") != "OPTION_CANDLE_1M":
            raise CandleAggregationError("event %d is not an OPTION_CANDLE_1M" % index)
        current_instrument = event.get("instrument")
        if not isinstance(current_instrument, Mapping) or not current_instrument:
            raise CandleAggregationError("event %d has no instrument identity" % index)
        current_key = _instrument_key(current_instrument)
        if instrument_key is None:
            instrument_key, instrument = current_key, dict(current_instrument)
        elif current_key != instrument_key:
            raise CandleAggregationError("one instrument is required per aggregation")
        timestamp = _timestamp(event.get("exchange_timestamp_utc"),
                               "event %d exchange_timestamp_utc" % index)
        if previous_timestamp is not None and timestamp <= previous_timestamp:
            raise CandleAggregationError("one-minute candles are duplicate or out of order")
        previous_timestamp = timestamp
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            raise CandleAggregationError("event %d payload is not an object" % index)
        session_id = payload.get("market_session_id")
        source_id = payload.get("source_id")
        provenance = payload.get("provenance_status")
        if not isinstance(session_id, str) or not session_id.strip():
            raise CandleAggregationError("event %d has no explicit market session ID" % index)
        if not isinstance(source_id, str) or not source_id.strip():
            raise CandleAggregationError("event %d has no source identity" % index)
        if provenance not in _PROVENANCE:
            raise CandleAggregationError("event %d has no recognized provenance status" % index)
        event_hash = event.get("event_hash")
        if (not isinstance(event_hash, str) or len(event_hash) != 64
                or any(char not in "0123456789abcdef" for char in event_hash)):
            raise CandleAggregationError("event %d has no valid journal event hash" % index)
        if payload.get("complete") is not True:
            raise CandleAggregationError("event %d is an incomplete one-minute candle" % index)
        session_open = _timestamp(payload.get("market_session_open_timestamp_utc"),
                                  "event %d market_session_open_timestamp_utc" % index)
        session_close = _timestamp(payload.get("market_session_close_timestamp_utc"),
                                   "event %d market_session_close_timestamp_utc" % index)
        if session_close <= session_open or timestamp > session_close:
            raise CandleAggregationError("one-minute candle falls outside its supplied market session")
        elapsed = (timestamp - session_open).total_seconds()
        if elapsed <= 0 or elapsed % _MINUTE_SECONDS != 0:
            raise CandleAggregationError("one-minute close is not aligned to the supplied session open")
        bucket_index = int((elapsed - 1) // _FOUR_MINUTES_SECONDS)
        expected_minute = bucket_index * 4 + (int((elapsed - 1) % 240) // 60) + 1
        if int(elapsed // 60) != expected_minute:
            raise CandleAggregationError("one-minute close is not aligned to a four-minute session bucket")
        values = {
            name: _finite_number(payload.get(name), "event %d %s" % (index, name),
                                 positive=name != "volume")
            for name in ("open", "high", "low", "close", "volume")
        }
        if values["low"] > min(values["open"], values["close"]) or values["high"] < max(values["open"], values["close"]):
            raise CandleAggregationError("event %d has invalid OHLC geometry" % index)
        if values["low"] > values["high"]:
            raise CandleAggregationError("event %d has invalid OHLC geometry" % index)
        key = (session_id, session_open, session_close, bucket_index)
        bucket = groups.setdefault(key, {
            "session_id": session_id, "session_open": session_open,
            "session_close": session_close,
            "bucket_index": bucket_index, "rows": [], "source_ids": set(),
            "provenance": set(),
        })
        if bucket["rows"] and timestamp - bucket["rows"][-1]["timestamp"] != timedelta(minutes=1):
            raise CandleAggregationError("duplicate or missing minute within four-minute bucket")
        if bucket["source_ids"] and (source_id not in bucket["source_ids"]
                                      or provenance not in bucket["provenance"]):
            raise CandleAggregationError("source and provenance must be stable within a four-minute bucket")
        bucket["rows"].append({"timestamp": timestamp, **values,
                               "event_hash": event_hash})
        bucket["source_ids"].add(source_id)
        bucket["provenance"].add(provenance)

    bars = []
    incomplete = []
    for key in sorted(groups, key=lambda item: (item[1], item[3], item[0])):
        group = groups[key]
        expected_close = group["session_open"] + timedelta(seconds=(group["bucket_index"] + 1) * _FOUR_MINUTES_SECONDS)
        if len(group["rows"]) != 4 or group["rows"][-1]["timestamp"] != expected_close:
            incomplete.append({
                "market_session_id": group["session_id"],
                "expected_close_timestamp": expected_close.isoformat().replace("+00:00", "Z"),
                "observed_minute_count": len(group["rows"]),
                "source_event_hashes": [row["event_hash"] for row in group["rows"]],
                "reason": "INCOMPLETE_FOUR_MINUTE_BUCKET",
            })
            continue
        rows = group["rows"]
        bars.append({
            "close_timestamp": expected_close.isoformat().replace("+00:00", "Z"),
            "market_session_id": group["session_id"],
            "market_session_open_timestamp": group["session_open"].isoformat().replace("+00:00", "Z"),
            "market_session_close_timestamp": group["session_close"].isoformat().replace("+00:00", "Z"),
            "open": rows[0]["open"], "high": max(row["high"] for row in rows),
            "low": min(row["low"] for row in rows), "close": rows[-1]["close"],
            "volume": sum(row["volume"] for row in rows),
            "complete": True,
            "instrument": instrument,
            "source_ids": sorted(group["source_ids"]),
            "provenance_status": (
                next(iter(group["provenance"])) if len(group["provenance"]) == 1 else "MIXED"
            ),
            "source_event_hashes": [row["event_hash"] for row in rows],
        })
    return {
        "status": "AGGREGATED_WITH_INCOMPLETE_BUCKETS" if incomplete else "AGGREGATED",
        "interval_seconds": _FOUR_MINUTES_SECONDS,
        "input_event_count": len(events),
        "accepted_bar_count": len(bars),
        "incomplete_buckets": incomplete,
        "bars": bars,
        "limitations": [
            "Source identity and provenance labels are carried from inputs, not independently authenticated.",
            "Missing four-minute buckets are not synthesized; downstream session-policy checks reject in-window gaps.",
            "No expiry-squeeze features, candidates, signals, or performance results are computed.",
        ],
    }


def build_causal_101_bar_window(events: Sequence[Mapping], *, decision_timestamp: str):
    """Aggregate one-minute journal events and enforce the selected 101-bar rule."""
    from .session_policy import select_completed_101_bar_window

    aggregation = aggregate_completed_4m_option_bars(events)
    window = select_completed_101_bar_window(
        aggregation["bars"], decision_timestamp=decision_timestamp,
    )
    return {
        "status": "CAUSAL_101_BAR_WINDOW_VALID",
        "aggregation": aggregation,
        "window": window,
        "provenance_statuses": sorted({bar["provenance_status"] for bar in window["bars"]}),
    }

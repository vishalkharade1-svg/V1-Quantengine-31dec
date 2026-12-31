"""Causal, research-only future-path labels for recorded option candidates.

Labels are a separate post-horizon product. Callers provide an explicit
``as_of`` timestamp; a horizon is never emitted until that instant has passed.
The function does not mutate a journal or expose labels to candidate logic.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
from collections.abc import Iterable, Mapping
from typing import Any


DEFAULT_HORIZONS_MINUTES = (1, 3, 5, 10, 15, 30)


def _timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + " must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(name + " must be a timezone-aware ISO-8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(name + " must be a timezone-aware ISO-8601 timestamp")
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _positive_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(name + " must be finite and positive")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be finite and positive") from None
    if not math.isfinite(result) or result <= 0:
        raise ValueError(name + " must be finite and positive")
    return result


def generate_future_path_labels(
    events: Iterable[Mapping[str, Any]], *, as_of: str,
    horizons_minutes: Iterable[int] = DEFAULT_HORIZONS_MINUTES,
) -> list[dict[str, Any]]:
    """Build completed or explicitly incomplete labels from journal events.

    Labels use the candidate premium as the reference price and describe the
    long-option path only. They do not define a stop, target, risk unit, trade,
    or strategy outcome. Candles must match the complete instrument identity.
    Duplicate/out-of-order candles for one identity fail closed.
    """
    as_of_dt = _timestamp(as_of, "as_of")
    horizons = tuple(horizons_minutes)
    if (not horizons or len(set(horizons)) != len(horizons)
            or any(isinstance(item, bool) or not isinstance(item, int)
                   or not 1 <= item <= 10_080 for item in horizons)):
        raise ValueError("horizons must be unique integer minutes in [1, 10080]")
    materialized = list(events)
    candidates = []
    candles_by_identity: dict[
        str, list[tuple[datetime, Mapping[str, Any], str | None]]
    ] = {}
    for event in materialized:
        if not isinstance(event, Mapping):
            raise ValueError("normalized events must be mappings")
        if event.get("event_type") == "CANDIDATE":
            payload = event.get("payload")
            instrument = event.get("instrument")
            if not isinstance(payload, Mapping) or not isinstance(instrument, Mapping):
                raise ValueError("candidate event is missing payload or instrument identity")
            candidate_id = payload.get("candidate_id")
            if not isinstance(candidate_id, str) or not candidate_id:
                raise ValueError("candidate event has no stable candidate_id")
            candidate_hash = event.get("event_hash")
            if candidate_hash is not None and (
                    not isinstance(candidate_hash, str) or len(candidate_hash) != 64
                    or any(char not in "0123456789abcdef" for char in candidate_hash)):
                raise ValueError("candidate event_hash is malformed")
            candidates.append((candidate_id, _timestamp(
                event.get("exchange_timestamp_utc"), "candidate timestamp"),
                instrument, payload, candidate_hash))
        elif event.get("event_type") == "OPTION_CANDLE_1M":
            instrument = event.get("instrument")
            payload = event.get("payload")
            if not isinstance(instrument, Mapping) or not isinstance(payload, Mapping):
                raise ValueError("option candle is missing payload or instrument identity")
            identity = json.dumps(
                dict(instrument), sort_keys=True, separators=(",", ":"), allow_nan=False,
            )
            timestamp = _timestamp(event.get("exchange_timestamp_utc"), "candle timestamp")
            bucket = candles_by_identity.setdefault(identity, [])
            if bucket and timestamp <= bucket[-1][0]:
                raise ValueError("option candles are duplicate or out of timestamp order")
            event_hash = event.get("event_hash")
            if event_hash is not None and (
                    not isinstance(event_hash, str) or len(event_hash) != 64
                    or any(char not in "0123456789abcdef" for char in event_hash)):
                raise ValueError("option candle event_hash is malformed")
            bucket.append((timestamp, payload, event_hash))

    candidate_ids = [item[0] for item in candidates]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError("candidate_id values must be unique in one label run")
    labels: list[dict[str, Any]] = []
    for candidate_id, decision, instrument, payload, candidate_hash in candidates:
        premium = _positive_number(payload.get("premium"), "candidate premium")
        identity = json.dumps(
            dict(instrument), sort_keys=True, separators=(",", ":"), allow_nan=False,
        )
        matching = candles_by_identity.get(identity, [])
        for horizon in horizons:
            end = decision + timedelta(minutes=horizon)
            if as_of_dt < end:
                continue
            window = [(timestamp, values, event_hash)
                      for timestamp, values, event_hash in matching
                      if decision < timestamp <= end]
            parsed = []
            for timestamp, values, event_hash in window:
                high = _positive_number(values.get("high"), "candle high")
                low = _positive_number(values.get("low"), "candle low")
                close = _positive_number(values.get("close"), "candle close")
                if low > min(high, close) or high < max(low, close):
                    raise ValueError("option candle OHLC geometry is invalid")
                parsed.append((timestamp, high, low, close, event_hash))
            expected_times = [decision + timedelta(minutes=index)
                              for index in range(1, horizon + 1)]
            observed_times = [row[0] for row in parsed]
            complete = observed_times == expected_times
            if parsed:
                max_high = max(row[1] for row in parsed)
                min_low = min(row[2] for row in parsed)
                max_at = next(row[0] for row in parsed if row[1] == max_high)
                min_at = next(row[0] for row in parsed if row[2] == min_low)
            else:
                max_high = min_low = None
                max_at = min_at = None
            endpoint = next((row for row in parsed if row[0] == end), None)
            end_close = endpoint[3] if endpoint else None
            source_hashes = [candidate_hash] if candidate_hash is not None else []
            source_hashes.extend(row[4] for row in parsed if row[4] is not None)
            labels.append({
                "candidate_id": candidate_id,
                "candidate_state": payload.get("candidate_state", "UNKNOWN"),
                "instrument": dict(instrument),
                "decision_timestamp_utc": _iso(decision),
                "label_generated_at_utc": _iso(as_of_dt),
                "horizon_minutes": horizon,
                "horizon_end_timestamp_utc": _iso(end),
                "premium_reference": premium,
                "end_close": end_close,
                "forward_return_pct": (
                    (end_close / premium - 1.0) * 100.0 if end_close is not None else None
                ),
                "maximum_premium_multiple": max_high / premium if max_high is not None else None,
                "mae_price": premium - min_low if min_low is not None else None,
                "mfe_price": max_high - premium if max_high is not None else None,
                "mae_pct": (premium - min_low) / premium * 100.0 if min_low is not None else None,
                "mfe_pct": (max_high - premium) / premium * 100.0 if max_high is not None else None,
                "time_to_mae_minutes": (
                    (min_at - decision).total_seconds() / 60.0 if min_at else None
                ),
                "time_to_mfe_minutes": (
                    (max_at - decision).total_seconds() / 60.0 if max_at else None
                ),
                "expected_candle_count": horizon,
                "observed_candle_count": len(parsed),
                "source_event_hashes": source_hashes,
                "complete": complete,
                "validity": "VALID_COMPLETE" if complete else "INCOMPLETE_MISSING_OR_GAPPED_CANDLES",
                "risk_unit_r": None,
                "target_stop_touch": "NOT_DEFINED",
                "action_authorized": False,
            })
    return labels


def persist_elapsed_future_path_labels(
    recorder: Any, events: Iterable[Mapping[str, Any]], *, as_of: str,
    horizons_minutes: Iterable[int] = DEFAULT_HORIZONS_MINUTES,
) -> list[dict[str, Any]]:
    """Append newly completed labels as separate hash-chained journal events.

    Existing ``OUTCOME_LABEL`` identities are not appended twice. Source
    observations are materialized before appending, and only candidate and
    option-candle events are read by the calculator.
    """
    from .recorder import ExpirySqueezeRecorder

    if not isinstance(recorder, ExpirySqueezeRecorder):
        raise ValueError("recorder must be an ExpirySqueezeRecorder")
    materialized = list(events)
    if any(isinstance(event, Mapping)
           and event.get("session_id") != recorder.session_id for event in materialized):
        raise ValueError("label source events must belong to the recorder session")
    existing = set()
    for event in materialized:
        if not isinstance(event, Mapping) or event.get("event_type") != "OUTCOME_LABEL":
            continue
        payload = event.get("payload")
        label = payload.get("label") if isinstance(payload, Mapping) else None
        if (isinstance(payload, Mapping) and payload.get("label_version") == "future-path-v1"
                and isinstance(label, Mapping)):
            existing.add((label.get("candidate_id"), label.get("horizon_minutes")))
    labels = generate_future_path_labels(
        materialized, as_of=as_of, horizons_minutes=horizons_minutes,
    )
    generated_at = _timestamp(as_of, "as_of")
    appended = []
    for label in labels:
        key = (label["candidate_id"], label["horizon_minutes"])
        if key in existing:
            continue
        persisted = recorder.append(
            "OUTCOME_LABEL", exchange_timestamp=_iso(generated_at),
            instrument=label["instrument"],
            payload={"label_version": "future-path-v1", "label": label},
        )
        appended.append(persisted)
        existing.add(key)
    return appended

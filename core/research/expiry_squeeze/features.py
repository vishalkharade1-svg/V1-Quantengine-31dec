"""Causal, configuration-bound SENSEX option research feature evaluation.

This evaluator makes no default thresholds or strategy decisions. Every gate
is supplied by an immutable research configuration and its identity is carried
in the result. Outputs are observations for review, never trading authority.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math


FEATURE_VERSION = "SENSEX_EXPIRY_SQUEEZE_CAUSAL_FEATURES_V1"
_REQUIRED_CONFIG = {
    "config_id", "max_30_bar_range_pct", "max_volume_ratio",
    "min_option_premium", "max_option_premium", "require_spread_gate",
    "max_spread_bps", "require_index_confirmation", "index_direction",
}


class FeatureEvaluationError(ValueError):
    """A feature request lacks explicit or causal research inputs."""


def _number(value, field, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FeatureEvaluationError(field + " must be numeric")
    result = float(value)
    if not math.isfinite(result) or (result <= 0 if positive else result < 0):
        raise FeatureEvaluationError(field + " is outside its valid range")
    return result


def _parse_time(value, field):
    if not isinstance(value, str) or not value.strip():
        raise FeatureEvaluationError(field + " must be timezone-aware ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise FeatureEvaluationError(field + " must be timezone-aware ISO-8601") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise FeatureEvaluationError(field + " must include a timezone")
    return parsed.astimezone(timezone.utc)


def _ema(values, period):
    alpha = 2.0 / (period + 1.0)
    value = sum(values[:period]) / period
    for current in values[period:]:
        value = alpha * current + (1.0 - alpha) * value
    return value


def _config(config):
    if not isinstance(config, Mapping) or set(config) != _REQUIRED_CONFIG:
        raise FeatureEvaluationError("research configuration fields are incomplete or unsupported")
    if not isinstance(config["config_id"], str) or not config["config_id"].strip():
        raise FeatureEvaluationError("config_id is required")
    for field in ("max_30_bar_range_pct", "max_volume_ratio", "min_option_premium",
                  "max_option_premium"):
        _number(config[field], field, positive=True)
    if config["min_option_premium"] > config["max_option_premium"]:
        raise FeatureEvaluationError("option premium bounds are reversed")
    for field in ("require_spread_gate", "require_index_confirmation"):
        if not isinstance(config[field], bool):
            raise FeatureEvaluationError(field + " must be boolean")
    if config["require_spread_gate"]:
        _number(config["max_spread_bps"], "max_spread_bps", positive=True)
    elif config["max_spread_bps"] is not None:
        _number(config["max_spread_bps"], "max_spread_bps", positive=True)
    direction = config["index_direction"]
    if direction not in {"UP", "DOWN", "UNSPECIFIED"}:
        raise FeatureEvaluationError("index_direction must be UP, DOWN, or UNSPECIFIED")
    if config["require_index_confirmation"] and direction == "UNSPECIFIED":
        raise FeatureEvaluationError("index direction is required when confirmation is enabled")
    encoded = json.dumps(dict(config), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def evaluate_expiry_squeeze_features(window, config, *, bid=None, ask=None,
                                     index_bar=None):
    """Evaluate explicit premium, 30-bar compression and 100-bar volume gates.

    EMA20/44 are descriptive features, not gates unless a later, separately
    versioned configuration defines such a rule. Required spread/index inputs
    missing at decision time generate preserved rejection reasons.
    """
    config_sha256 = _config(config)
    bars = window.get("bars") if isinstance(window, Mapping) else None
    if (not isinstance(window, Mapping)
            or window.get("policy_id") != "SENSEX_4M_CROSS_SESSION_101_COMPLETED_V1"
            or not isinstance(bars, list) or len(bars) != 101):
        raise FeatureEvaluationError("a policy-validated 101-bar window is required")
    times = [_parse_time(bar.get("close_timestamp"), "bar close timestamp")
             for bar in bars if isinstance(bar, Mapping)]
    if len(times) != 101 or any(right <= left for left, right in zip(times, times[1:])):
        raise FeatureEvaluationError("window bars must be complete and chronologically ordered")
    if times[-1] > _parse_time(window["newest_bar_close_timestamp"], "window newest timestamp"):
        raise FeatureEvaluationError("bar timestamp exceeds the validated window")
    closes = [_number(bar.get("close"), "bar close", positive=True) for bar in bars]
    highs = [_number(bar.get("high"), "bar high", positive=True) for bar in bars]
    lows = [_number(bar.get("low"), "bar low", positive=True) for bar in bars]
    volumes = [_number(bar.get("volume"), "bar volume") for bar in bars]
    opens = [_number(bar.get("open"), "bar open", positive=True) for bar in bars]
    if any(low > min(open_, close) or high < max(open_, close) or low > high
           for low, high, open_, close in zip(lows, highs, opens, closes)):
        raise FeatureEvaluationError("bar OHLC geometry is invalid")
    compression_high, compression_low = max(highs[-30:]), min(lows[-30:])
    mean_close = sum(closes[-30:]) / 30.0
    compression_pct = (compression_high - compression_low) / mean_close * 100.0
    prior_volume_mean = sum(volumes[-101:-1]) / 100.0
    volume_ratio = volumes[-1] / prior_volume_mean if prior_volume_mean > 0 else None
    premium = closes[-1]
    spread_bps = None
    if bid is not None or ask is not None:
        bid_value = _number(bid, "bid", positive=True)
        ask_value = _number(ask, "ask", positive=True)
        if ask_value < bid_value:
            raise FeatureEvaluationError("ask is below bid")
        spread_bps = (ask_value - bid_value) / ((ask_value + bid_value) / 2.0) * 10_000.0
    index_confirmation = None
    if index_bar is not None:
        if not isinstance(index_bar, Mapping):
            raise FeatureEvaluationError("index_bar must be an object")
        index_time = _parse_time(index_bar.get("close_timestamp"), "index close timestamp")
        if index_time != times[-1]:
            raise FeatureEvaluationError("index confirmation timestamp must match option decision bar")
        index_open = _number(index_bar.get("open"), "index open", positive=True)
        index_close = _number(index_bar.get("close"), "index close", positive=True)
        index_confirmation = (index_close > index_open if config["index_direction"] == "UP"
                              else index_close < index_open if config["index_direction"] == "DOWN"
                              else None)

    reasons = []
    if not config["min_option_premium"] <= premium <= config["max_option_premium"]:
        reasons.append("OPTION_PREMIUM_OUTSIDE_CONFIGURED_BAND")
    if compression_pct > config["max_30_bar_range_pct"]:
        reasons.append("30_BAR_COMPRESSION_RANGE_EXCEEDS_CONFIGURED_MAX")
    if volume_ratio is None:
        reasons.append("PREVIOUS_100_BAR_VOLUME_BASELINE_IS_ZERO")
    elif volume_ratio > config["max_volume_ratio"]:
        reasons.append("CURRENT_VOLUME_EXCEEDS_CONFIGURED_DRYNESS_RATIO")
    if config["require_spread_gate"]:
        if spread_bps is None:
            reasons.append("REQUIRED_BID_ASK_SPREAD_EVIDENCE_MISSING")
        elif spread_bps > config["max_spread_bps"]:
            reasons.append("SPREAD_EXCEEDS_CONFIGURED_MAX")
    if config["require_index_confirmation"]:
        if index_confirmation is None:
            reasons.append("REQUIRED_SAME_TIMESTAMP_INDEX_CONFIRMATION_MISSING")
        elif not index_confirmation:
            reasons.append("INDEX_CONFIRMATION_FAILED")
    return {
        "feature_version": FEATURE_VERSION,
        "research_config_id": config["config_id"],
        "research_config_sha256": config_sha256,
        "candidate_state": "REJECTED" if reasons else "ELIGIBLE",
        "rejection_reasons": reasons,
        "decision_timestamp": bars[-1]["close_timestamp"],
        "instrument": bars[-1].get("instrument"),
        "premium_close": premium,
        "features": {
            "compression_30_bar_high_low_pct_of_mean_close": compression_pct,
            "current_volume_over_previous_100_bar_mean": volume_ratio,
            "ema20_close": _ema(closes, 20),
            "ema44_close": _ema(closes, 44),
            "spread_bps": spread_bps,
            "index_confirmation": index_confirmation,
            "source_event_hashes": [digest for bar in bars
                                    for digest in bar.get("source_event_hashes", [])],
            "data_provenance": sorted({bar.get("provenance_status", "MISSING") for bar in bars}),
        },
        "action_authorized": False,
        "classification": "CONFIGURED_RESEARCH_OBSERVATION_NOT_A_SIGNAL_OR_ORDER",
    }

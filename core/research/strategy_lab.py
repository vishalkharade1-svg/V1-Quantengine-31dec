"""Strategy Lab canonical contracts: strategy specs, hashes, timing classes.

This module is the connective tissue between the registered builtin
strategy, immutable experiment manifests, and reproduction verdicts.
It never executes trades, never reads exchange credentials, and never
mutates runtime policy; it only declares and fingerprints research
inputs so a completed experiment can be independently reproduced.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from core.research.strategy_identity import (
    RUNTIME_INFRA_FILES,
    STRATEGY_CORE_FILES,
    compute_composite_digest,
)
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

STRATEGY_LAB_SCHEMA = "quantengine.strategy-lab.v1"
ENGINE_VERSION = "diagnostic-canonical-backtester/1"

# Point-in-time dataset classes (see docs/research/STRATEGY_LAB_ARCHITECTURE.md).
CLASS_A = "CLASS_A_POINT_IN_TIME_VERIFIED"
CLASS_B = "CLASS_B_HISTORICAL_FINALIZED"
CLASS_C = "CLASS_C_RESEARCH_DERIVED"
CLASS_D = "CLASS_D_SYNTHETIC_TEST"
CLASS_UNKNOWN = "UNKNOWN_UNVERIFIED"

_VOLATILE_KEYS = frozenset({
    "job_id", "created_at", "updated_at", "capture_id", "event_id",
    "retry_of", "retry_count", "progress_percent", "progress_state",
    "heartbeat", "worker_id",
})


class StrategyLabError(ValueError):
    """An invalid strategy specification or experiment configuration."""


def _finite(payload):
    if isinstance(payload, float):
        if not math.isfinite(payload):
            raise StrategyLabError("non-finite value in canonical payload")
        return payload
    if isinstance(payload, dict):
        return {key: _finite(value) for key, value in payload.items()}
    if isinstance(payload, (list, tuple)):
        return [_finite(value) for value in payload]
    return payload


def canonical_sha256(payload) -> str:
    """SHA-256 over canonical JSON (sorted keys, compact, finite-only)."""
    encoded = json.dumps(
        _finite(payload), sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False, default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def strip_volatile(payload):
    """Recursively drop nondeterministic identity fields from a payload."""
    if isinstance(payload, dict):
        return {
            key: strip_volatile(value)
            for key, value in payload.items() if key not in _VOLATILE_KEYS
        }
    if isinstance(payload, (list, tuple)):
        return [strip_volatile(value) for value in payload]
    return payload


def config_fingerprint(payload) -> str:
    """Deterministic fingerprint of a volatile-free experiment config."""
    return canonical_sha256(strip_volatile(payload))


def output_fingerprint(result) -> str:
    """Fingerprint of research outputs, excluding volatile identity fields.

    Covers metrics, ledgers and curves; deliberately excludes
    ``run_configuration`` (embeds job_id/created_at) so an exact rerun
    of the same experiment can match.
    """
    subset = {
        key: result.get(key)
        for key in (
            "metrics", "trades", "equity_curve", "folds", "outcomes",
            "decision_ledger", "analysis_type", "experiment_id",
            "variation_fingerprint",
        )
        if key in result
    }
    return canonical_sha256(strip_volatile(subset))


def classify_timing_class(provenance) -> str:
    """Classify a dataset by point-in-time evidence strength.

    Conservative by construction: Class A is only returned with an
    explicit publication-evidence flag, which no current local dataset
    carries. Provider archives (including unverified local caches) are
    Class B: content/finality are verified, original observation
    times are not proven.
    """
    if not isinstance(provenance, dict):
        return CLASS_UNKNOWN
    source = str(provenance.get("source", "") or "").upper()
    if source == "SYNTHETIC_TEST":
        return CLASS_D
    if provenance.get("publication_evidence") is True:
        return CLASS_A
    if provenance.get("derived_from"):
        return CLASS_C
    if source or provenance.get("provider"):
        return CLASS_B
    return CLASS_UNKNOWN


@dataclass(frozen=True)
class StrategySpec:
    """Versioned, hashable description of one executable research strategy."""

    strategy_id: str
    name: str
    version: str
    description: str
    required_history_bars: int
    required_indicators: tuple
    supported_timeframes: tuple
    config_schema: dict = field(default_factory=dict)
    implementation_files: tuple = ()
    engine_version: str = ENGINE_VERSION

    def implementation_hash(self, root=None) -> str:
        files = tuple(dict.fromkeys(
            tuple(self.implementation_files)
            + tuple(STRATEGY_CORE_FILES)
            + tuple(RUNTIME_INFRA_FILES)
        ))
        digest, _per_file = compute_composite_digest(
            Path(root) if root else _repo_root(), list(files)
        )
        return digest

    def to_dict(self, root=None):
        try:
            impl_hash = self.implementation_hash(root)
        except Exception:
            impl_hash = None
        return {
            "schema": STRATEGY_LAB_SCHEMA,
            "strategy_id": self.strategy_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "required_history_bars": self.required_history_bars,
            "required_indicators": [dict(item) for item in self.required_indicators],
            "supported_timeframes": list(self.supported_timeframes),
            "config_schema": dict(self.config_schema),
            "implementation_sha256": impl_hash,
            "implementation_files": list(dict.fromkeys(
                tuple(self.implementation_files)
                + tuple(STRATEGY_CORE_FILES)
                + tuple(RUNTIME_INFRA_FILES)
            )),
            "engine_version": self.engine_version,
        }


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


# The builtin InstitutionalPipeline registers EMA(20/50/200), ATR(14),
# ADX(14), RSI(14) in its constructor; warm-up is bounded by EMA_200.
_BUILTIN_REQUIRED_INDICATORS = (
    {"id": "ema", "parameters": {"periods": [20, 50, 200]}},
    {"id": "atr", "parameters": {"period": 14}},
    {"id": "adx", "parameters": {"period": 14}},
    {"id": "rsi", "parameters": {"period": 14}},
)

# The builtin strategy takes no free-form parameters: its risk target is
# owned by the TradingPolicy snapshot captured per experiment. Any
# other config key is rejected rather than silently ignored.
_BUILTIN_CONFIG_SCHEMA = {
    "type": "object",
    "additional_properties": False,
    "properties": {},
}


def builtin_spec(strategy_version: str = "") -> StrategySpec:
    return StrategySpec(
        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        name="InstitutionalPipeline (builtin diagnostic)",
        version=str(strategy_version or ""),
        description=(
            "Canonical InstitutionalPipeline replayed through the "
            "canonical Backtester. Diagnostic only; the TradingPolicy "
            "snapshot captured per experiment owns the risk target."
        ),
        required_history_bars=200,
        required_indicators=_BUILTIN_REQUIRED_INDICATORS,
        supported_timeframes=("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"),
        config_schema=dict(_BUILTIN_CONFIG_SCHEMA),
        implementation_files=(),
    )


def validate_strategy_config(spec: StrategySpec, config, *, timeframe=None) -> dict:
    """Validate a strategy configuration against its declared schema.

    Rejects non-mapping configs, undeclared keys, and unsupported
    timeframes. Returns a normalized (copied) config dict.
    """
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise StrategyLabError("strategy configuration must be an object")
    allowed = set((spec.config_schema.get("properties") or {}).keys())
    unknown = set(config) - allowed
    if unknown:
        raise StrategyLabError(
            "unsupported strategy configuration keys: " + ", ".join(sorted(unknown))
        )
    if timeframe is not None and spec.supported_timeframes \
            and timeframe not in spec.supported_timeframes:
        raise StrategyLabError("unsupported timeframe for strategy: %s" % timeframe)
    return dict(config)


def create_pipeline(spec: StrategySpec, context):
    """Create the executable pipeline for a registered spec (isolated)."""
    if spec.strategy_id != INSTITUTIONAL_PIPELINE_STRATEGY_ID:
        raise StrategyLabError("strategy is not executable in the research engine")
    from core.pipeline.institutional_pipeline import InstitutionalPipeline

    return InstitutionalPipeline(context)


def build_class_a_dataset(deliveries_path, normalized_path, *, symbol,
                          timeframe, provider="DELTA", venue="DELTA",
                          max_receipt_delay_seconds=600):
    """Build a Class A dataset from live delivery + receipt evidence.

    Finality/availability evidence comes from the closed-candle
    delivery journal (``observed_at`` per dispatched bucket); candle
    values come from the latest normalized event for that bucket with
    ``receipt_timestamp <= observed_at`` (point-in-time correct).
    Only deliveries with ``observed_at`` in
    ``[close_time, close_time + max_receipt_delay_seconds]`` are
    accepted; every other bucket is counted as rejected, never
    repaired or interpolated. Availability is evidenced to within the
    documented bound — the strongest claim this builder makes.
    """
    from data.candle_builder import TIMEFRAME_SECONDS
    from data.market_terminal import merge_candles, normalize_candle

    if timeframe not in TIMEFRAME_SECONDS:
        raise StrategyLabError("unsupported timeframe: %s" % timeframe)
    if isinstance(max_receipt_delay_seconds, bool) \
            or not isinstance(max_receipt_delay_seconds, int) \
            or max_receipt_delay_seconds < 0:
        raise StrategyLabError("max_receipt_delay_seconds must be a non-negative integer")
    step = TIMEFRAME_SECONDS[timeframe]

    # Latest normalized observation per bucket.
    latest_event = {}
    norm_rejected = 0
    for line in Path(normalized_path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            norm_rejected += 1
            continue
        event = record.get("event") if isinstance(record, dict) else None
        if not isinstance(event, dict):
            continue
        provenance = event.get("provenance") or {}
        if str(provenance.get("instrument", "")) != symbol \
                or str(event.get("resolution", "")) != timeframe \
                or str(provenance.get("venue", "")) != venue:
            continue
        stamp = event.get("candle_start_timestamp")
        receipt = provenance.get("receipt_timestamp")
        if isinstance(stamp, bool) or not isinstance(stamp, int) \
                or isinstance(receipt, bool) or not isinstance(receipt, int) \
                or str(provenance.get("normalization_status", "")) != "VALID" \
                or str(event.get("price_basis", "")) != "TRADED_PRICE":
            norm_rejected += 1
            continue
        previous = latest_event.get(stamp)
        if previous is None or receipt >= previous[0]:
            latest_event[stamp] = (receipt, event)

    accepted = []
    rejected = 0
    scanned = 0
    max_delay_observed = 0
    delivery_lines = Path(deliveries_path).read_text(encoding="utf-8").splitlines()
    delivery_counts = {}
    for line in delivery_lines:
        try:
            candidate = json.loads(line.strip())
        except (TypeError, ValueError):
            continue
        if (not isinstance(candidate, dict)
                or str(candidate.get("symbol", "")) != symbol
                or str(candidate.get("resolution", "")) != timeframe):
            continue
        candidate_stamp = candidate.get("candle_start_timestamp")
        if (isinstance(candidate_stamp, int) and not isinstance(candidate_stamp, bool)
                and candidate_stamp > 0):
            delivery_counts[candidate_stamp] = delivery_counts.get(candidate_stamp, 0) + 1
    duplicate_delivery_timestamps = {
        stamp for stamp, count in delivery_counts.items() if count > 1
    }
    for line in delivery_lines:
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            rejected += 1
            continue
        if not isinstance(record, dict) \
                or str(record.get("symbol", "")) != symbol \
                or str(record.get("resolution", "")) != timeframe:
            continue
        scanned += 1
        stamp = record.get("candle_start_timestamp")
        observed = record.get("observed_at")
        if isinstance(stamp, bool) or not isinstance(stamp, int) \
                or isinstance(observed, bool) or not isinstance(observed, int) \
                or record.get("dispatch_allowed") is not True \
                or str(record.get("callback_result", "")) != "TRUE":
            rejected += 1
            continue
        # A repeated callback record makes this bucket's delivery evidence
        # ambiguous, even when both records point at identical normalized
        # values. Exclude the whole bucket instead of letting merge_candles
        # collapse duplicate evidence into an apparently unique dataset row.
        if stamp in duplicate_delivery_timestamps:
            rejected += 1
            continue
        delay = observed - (stamp + step)
        if delay < 0 or delay > max_receipt_delay_seconds:
            rejected += 1
            continue
        chosen = latest_event.get(stamp)
        if chosen is None or chosen[0] > observed:
            rejected += 1
            continue
        event = chosen[1]
        try:
            candle = normalize_candle(
                {"timestamp": stamp, "open": event.get("open"),
                 "high": event.get("high"), "low": event.get("low"),
                 "close": event.get("close"), "volume": event.get("volume")},
                symbol=symbol, timeframe=timeframe, source="LIVE_PROVIDER",
                provider=provider, received_at=observed, closed=True,
            )
        except (ValueError, TypeError):
            rejected += 1
            continue
        accepted.append(candle)
        max_delay_observed = max(max_delay_observed, delay)
    candles = merge_candles(accepted) if accepted else ()
    zero_volume = sum(1 for c in candles if not c.volume)
    return {
        "candles": candles,
        "timing_class": CLASS_A if candles else CLASS_UNKNOWN,
        "evidence": {
            "deliveries_path": str(deliveries_path),
            "normalized_path": str(normalized_path),
            "symbol": symbol,
            "timeframe": timeframe,
            "scanned_deliveries": scanned,
            "accepted_candles": len(candles),
            "zero_volume_bars": zero_volume,
            "volume_quality": (
                "DEGENERATE_ZERO_VOLUME" if candles and zero_volume > len(candles) // 2
                else "REPORTED"),
            "rejected_deliveries": rejected,
            "duplicate_delivery_timestamps": len(duplicate_delivery_timestamps),
            "rejected_normalized_events": norm_rejected,
            "max_receipt_delay_observed_seconds": max_delay_observed,
            "max_receipt_delay_bound_seconds": max_receipt_delay_seconds,
            "availability_rule": (
                "dispatched closed delivery with observed_at in "
                "[close_time, close_time+bound]; values from latest "
                "normalized event received by observed_at"
            ),
        },
    }


def archive_class_a_dataset(directory, deliveries_path, normalized_path, **kwargs):
    """Build a Class A dataset and persist it as an immutable archive."""
    from data.market_terminal import write_dataset_archive

    built = build_class_a_dataset(deliveries_path, normalized_path, **kwargs)
    if not built["candles"]:
        raise StrategyLabError("no receipt-evidenced closed candles in journals")
    reference = write_dataset_archive(directory, built["candles"])
    return {
        "dataset_reference": reference,
        "timing_class": built["timing_class"],
        "evidence": built["evidence"],
    }


_SIGNATURE_FIELDS = frozenset({
    "package_sha256", "package_signature",
    "signature_algorithm", "signature_key_id", "signed_at",
})

SIGNATURE_ALGORITHM = "HMAC-SHA256"
_SIGNING_KEY_ENV = "QE_EXPORT_SIGNING_KEY"
_SIGNING_KEY_ID_ENV = "QE_EXPORT_SIGNING_KEY_ID"


def export_checksum(package) -> str:
    """SHA-256 over the export package excluding checksum/signature fields.

    Excluding the signature fields keeps checksum verification working
    on signed packages; tampering with those fields is detected by
    ``verify_export_signature`` instead.
    """
    body = {key: value for key, value in package.items()
            if key not in _SIGNATURE_FIELDS}
    return canonical_sha256(body)


def verify_export_package(package) -> bool:
    """True when an exported research package matches its checksum."""
    if not isinstance(package, dict):
        return False
    expected = package.get("package_sha256")
    if not isinstance(expected, str) or not expected:
        return False
    try:
        return export_checksum(package) == expected
    except (StrategyLabError, TypeError, ValueError):
        return False


def _resolve_signing_key(key):
    """Return signing key bytes from an explicit arg or the environment.

    The key is read from ``QE_EXPORT_SIGNING_KEY`` when no explicit key
    is given. Keys are never logged or returned inside packages.
    """
    raw = key if key is not None else os.environ.get(_SIGNING_KEY_ENV)
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    elif isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw)
    else:
        raise StrategyLabError("export signing key must be str or bytes")
    return raw or None


def _signature_hex(package, key_bytes) -> str:
    body = {key: value for key, value in package.items()
            if key != "package_signature"}
    encoded = json.dumps(
        _finite(body), sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False, default=str,
    ).encode("utf-8")
    return hmac.new(key_bytes, encoded, hashlib.sha256).hexdigest()


def _utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def sign_export_package(package, key=None, *, key_id=None, signed_at=None):
    """Add an HMAC-SHA256 signature when a signing key is configured.

    The package checksum is computed first when absent. With no key
    available (no explicit key and no ``QE_EXPORT_SIGNING_KEY`` env)
    the package is returned with only its checksum ensured, preserving
    legacy unsigned exports. The key value itself never enters the
    package; ``signature_key_id`` is a non-secret identifier only.
    HMAC is symmetric: it proves integrity to holders of the key, it
    is not a third-party-verifiable asymmetric signature.
    """
    if not isinstance(package, dict):
        raise StrategyLabError("export package must be a dict")
    if not verify_export_package(package):
        package["package_sha256"] = export_checksum(package)
    key_bytes = _resolve_signing_key(key)
    if key_bytes is None:
        return package
    package["signature_algorithm"] = SIGNATURE_ALGORITHM
    package["signature_key_id"] = (
        key_id or os.environ.get(_SIGNING_KEY_ID_ENV)
        or "env:" + _SIGNING_KEY_ENV)
    package["signed_at"] = signed_at or _utc_now_iso()
    package["package_signature"] = "hmac-sha256:" + _signature_hex(package, key_bytes)
    return package


def verify_export_signature(package, key=None, *, keyring=None) -> bool:
    """True when an export package carries a valid HMAC signature.

    Key resolution order: explicit ``key`` argument, then
    ``keyring[signature_key_id]`` when a keyring mapping is supplied
    (key rotation: retain retired keys in the ring so historical
    signatures still verify; unknown key IDs are rejected), then the
    ``QE_EXPORT_SIGNING_KEY`` environment key (only when no key ID is
    configured in env, or it matches the package's key ID). Returns
    False for unsigned packages, missing/unconfigured keys, unknown
    key IDs, malformed signatures, and any tampering with signed
    content (including checksum, key ID, and signing timestamp).
    """
    if not isinstance(package, dict):
        return False
    signature = package.get("package_signature")
    if not isinstance(signature, str) or not signature.startswith("hmac-sha256:"):
        return False
    if package.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        return False
    try:
        raw = key
        if raw is None and keyring is not None:
            key_id = package.get("signature_key_id")
            if not isinstance(key_id, str) or key_id not in keyring:
                return False
            raw = keyring[key_id]
        if raw is None:
            env_key_id = os.environ.get(_SIGNING_KEY_ID_ENV)
            if env_key_id and package.get("signature_key_id") != env_key_id:
                return False
        key_bytes = _resolve_signing_key(raw)
        if key_bytes is None:
            return False
        expected = "hmac-sha256:" + _signature_hex(package, key_bytes)
    except (StrategyLabError, TypeError, ValueError):
        return False
    return hmac.compare_digest(signature, expected)


def reproduction_verdict(original, rerun) -> dict:
    """Compare an original experiment with its rerun (job-record dicts)."""
    def _block(reason):
        return {
            "verdict": reason,
            "original_job_id": (original or {}).get("job_id"),
            "rerun_job_id": (rerun or {}).get("job_id"),
            "config_fingerprint": (original or {}).get("config_fingerprint"),
            "original_output_fingerprint": (original or {}).get("output_fingerprint"),
            "rerun_output_fingerprint": (rerun or {}).get("output_fingerprint"),
        }

    if not original or not rerun:
        return _block("BLOCKED_MISSING_ARTIFACT")
    if original.get("status") != "COMPLETED" or rerun.get("status") != "COMPLETED":
        return _block("BLOCKED_MISSING_ARTIFACT")
    if original.get("config_fingerprint") != rerun.get("config_fingerprint"):
        return _block("BLOCKED_VERSION_MISMATCH")
    env_a = (original.get("software_environment") or {}).get("replay_source_sha256")
    env_b = (rerun.get("software_environment") or {}).get("replay_source_sha256")
    if env_a != env_b:
        return _block("BLOCKED_VERSION_MISMATCH")
    if original.get("output_fingerprint") and \
            original.get("output_fingerprint") == rerun.get("output_fingerprint"):
        verdict = _block("EXACT_MATCH")
        return verdict
    # Within-tolerance fallback: metrics equal to 1e-9 relative tolerance.
    metrics_a = original.get("metrics") or {}
    metrics_b = rerun.get("metrics") or {}
    def _close(a, b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
                and not isinstance(a, bool) and not isinstance(b, bool):
            return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
        return a == b
    if metrics_a and set(metrics_a) == set(metrics_b) and all(
            _close(metrics_a[key], metrics_b[key]) for key in metrics_a):
        return _block("MATCH_WITHIN_TOLERANCE")
    return _block("MISMATCH")

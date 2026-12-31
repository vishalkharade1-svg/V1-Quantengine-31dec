"""Validated local PAPER public-market-data startup profile.

The profile contains no credentials. It is applied only by the local PAPER
launcher and controls the next process start; it never mutates a running
engine. The default is disabled and REST admission requires an operator-set
finite candle-age limit.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import threading


PROFILE_SCHEMA_V1 = "quantengine.local-market-data-profile.v1"
PROFILE_SCHEMA = "quantengine.local-market-data-profile.v2"
TRANSPORT_DISABLED = "DISABLED"
TRANSPORT_DELTA_PUBLIC_REST = "DELTA_PUBLIC_REST"
TRANSPORT_DELTA_INDIA_PUBLIC_SOCKET = "DELTA_INDIA_PUBLIC_SOCKET"
_UNCHANGED = object()


class LocalMarketDataProfileError(ValueError):
    """The saved local PAPER market-data profile is invalid or unavailable."""


def _default_profile():
    return {
        "schema": PROFILE_SCHEMA,
        "configured": False,
        "transport": TRANSPORT_DISABLED,
        "max_age_seconds": None,
        "symbols": None,
        "updated_at": None,
        "apply_timing": "NEXT_LAUNCH",
    }


def _validate(transport, max_age_seconds):
    if transport == TRANSPORT_DISABLED:
        if max_age_seconds is not None:
            raise LocalMarketDataProfileError(
                "disabled market-data profile must not include a freshness limit"
            )
        return transport, None
    if transport not in (TRANSPORT_DELTA_PUBLIC_REST, TRANSPORT_DELTA_INDIA_PUBLIC_SOCKET):
        raise LocalMarketDataProfileError("unsupported local PAPER market-data transport")
    if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, (int, float)):
        raise LocalMarketDataProfileError(
            "enabled transport requires an operator-selected numeric candle-age limit"
        )
    try:
        value = float(max_age_seconds)
    except (OverflowError, TypeError, ValueError) as exc:
        raise LocalMarketDataProfileError("candle-age limit must be finite and non-negative") from exc
    if not math.isfinite(value) or value < 0:
        raise LocalMarketDataProfileError("candle-age limit must be finite and non-negative")
    return transport, value


def _validate_symbols(symbols):
    """Validate an optional next-launch Delta symbol override.

    A syntactically valid symbol is only a requested market symbol; this
    function does not establish that Delta lists it or that its contract
    economics are verified.
    """
    if symbols is None:
        return None
    if not isinstance(symbols, list) or not symbols:
        raise LocalMarketDataProfileError(
            "symbols must be null or a non-empty list of Delta symbols"
        )
    normalized = []
    seen = set()
    for symbol in symbols:
        if not isinstance(symbol, str):
            raise LocalMarketDataProfileError("each symbol must be text")
        value = symbol.strip().upper()
        if not value or len(value) > 32 or not all(
                char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-"
                for char in value):
            raise LocalMarketDataProfileError("a Delta symbol is malformed")
        if value in seen:
            raise LocalMarketDataProfileError("symbols must not contain duplicates")
        seen.add(value)
        normalized.append(value)
    if len(normalized) > 20:
        raise LocalMarketDataProfileError("at most 20 Delta symbols may be selected")
    return normalized


class LocalMarketDataProfileStore:
    """Atomic JSON store for one non-secret local PAPER startup profile."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self):
        with self._lock:
            if not self.path.exists():
                return _default_profile()
            if self.path.is_symlink() or not self.path.is_file():
                raise LocalMarketDataProfileError("market-data profile path is not a regular file")
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise LocalMarketDataProfileError("saved market-data profile cannot be read") from exc
            if not isinstance(raw, dict):
                raise LocalMarketDataProfileError("saved market-data profile has an invalid shape")
            schema = raw.get("schema")
            if schema == PROFILE_SCHEMA_V1:
                expected = {"schema", "transport", "max_age_seconds", "updated_at"}
                symbols = None
            elif schema == PROFILE_SCHEMA:
                expected = {"schema", "transport", "max_age_seconds", "symbols", "updated_at"}
                symbols = _validate_symbols(raw.get("symbols"))
            else:
                raise LocalMarketDataProfileError("saved market-data profile schema is unsupported")
            if set(raw) != expected:
                raise LocalMarketDataProfileError("saved market-data profile has an invalid shape")
            updated_at = raw.get("updated_at")
            if not isinstance(updated_at, str):
                raise LocalMarketDataProfileError("saved market-data profile timestamp is invalid")
            try:
                parsed = datetime.fromisoformat(updated_at)
            except ValueError as exc:
                raise LocalMarketDataProfileError("saved market-data profile timestamp is invalid") from exc
            if parsed.tzinfo is None:
                raise LocalMarketDataProfileError("saved market-data profile timestamp must include a timezone")
            transport, max_age = _validate(
                raw.get("transport"), raw.get("max_age_seconds")
            )
            return {
                "schema": PROFILE_SCHEMA,
                "configured": True,
                "transport": transport,
                "max_age_seconds": max_age,
                "symbols": symbols,
                "updated_at": updated_at,
                "apply_timing": "NEXT_LAUNCH",
            }

    def save(self, transport, max_age_seconds, symbols=_UNCHANGED):
        transport, max_age = _validate(transport, max_age_seconds)
        if symbols is _UNCHANGED:
            previous = self.load()
            selected_symbols = previous.get("symbols")
        else:
            selected_symbols = _validate_symbols(symbols)
        if transport != TRANSPORT_DISABLED and not selected_symbols:
            raise LocalMarketDataProfileError(
                "enabled market data requires an explicit symbol selection; "
                "repository defaults are not used for an enabled local profile"
            )
        updated_at = datetime.now(timezone.utc).isoformat()
        stored = {
            "schema": PROFILE_SCHEMA,
            "transport": transport,
            "max_age_seconds": max_age,
            "symbols": selected_symbols,
            "updated_at": updated_at,
        }
        payload = json.dumps(stored, sort_keys=True, separators=(",", ":")) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_symlink():
                raise LocalMarketDataProfileError("refusing to replace a linked market-data profile")
            fd, temp_name = tempfile.mkstemp(
                prefix="market-data-profile-", suffix=".tmp", dir=str(self.path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(payload)
                    stream.flush()
                os.replace(temp_name, self.path)
            except BaseException:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
                raise
        return self.load()


def apply_local_market_data_profile(local_app_data, environ=None):
    """Set transport env from the saved profile; absent profile means disabled."""
    target = os.environ if environ is None else environ
    profile_path = (
        Path(local_app_data) / "QuantEngine" / "local-platform" /
        "market-data-profile.json"
    )
    profile = LocalMarketDataProfileStore(profile_path).load()
    if (profile["transport"] != TRANSPORT_DISABLED
            and not profile.get("symbols")):
        raise LocalMarketDataProfileError(
            "saved Delta public REST profile has no explicit symbol selection; "
            "review and save catalog-listed symbols in the authenticated dashboard"
        )
    # The local saved profile is authoritative for this launcher. A stale
    # shell variable must not silently enable or replace its selected mode.
    target.pop("QE_PAPER_VERIFIED_TRANSPORT", None)
    target.pop("QE_PAPER_VERIFIED_REST_TRANSPORT", None)
    target.pop("QE_PAPER_VERIFIED_INDIA_SOCKET", None)
    target.pop("QE_PAPER_DELTA_INDIA_EVIDENCE_DIR", None)
    target.pop("QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS", None)
    target.pop("PAPER_MARKET_DATA_DIR", None)
    target.pop("QE_PAPER_PUBLIC_PRODUCT_UNIVERSE", None)
    if profile["transport"] == TRANSPORT_DELTA_PUBLIC_REST:
        target["QE_PAPER_VERIFIED_REST_TRANSPORT"] = "True"
        # A selected public candle symbol must resolve to the provider's real
        # product classification in the local PAPER runtime. This flag opts
        # only the local launcher into read-only product-catalog discovery;
        # it does not supply verified sizing facts or authorize entries.
        target["QE_PAPER_PUBLIC_PRODUCT_UNIVERSE"] = "True"
        target["QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS"] = str(
            profile["max_age_seconds"]
        )
        target["PAPER_MARKET_DATA_DIR"] = str(
            Path(local_app_data) / "QuantEngine" / "paper-lifecycle" / "market-data"
        )
    elif profile["transport"] == TRANSPORT_DELTA_INDIA_PUBLIC_SOCKET:
        target["QE_PAPER_VERIFIED_INDIA_SOCKET"] = "True"
        target["QE_PAPER_PUBLIC_PRODUCT_UNIVERSE"] = "True"
        target["QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS"] = str(profile["max_age_seconds"])
        target["QE_PAPER_DELTA_INDIA_EVIDENCE_DIR"] = str(
            Path(local_app_data) / "QuantEngine" / "local-platform" / "delta-india-public-evidence"
        )
        target["PAPER_MARKET_DATA_DIR"] = str(
            Path(local_app_data) / "QuantEngine" / "paper-lifecycle" / "market-data"
        )
    # Never inherit a shell-specific universe into the local launcher.
    # An explicit dashboard selection is applied for the next process only;
    # otherwise config/settings.py retains its existing repository defaults.
    target.pop("SYMBOLS", None)
    if profile.get("symbols"):
        target["SYMBOLS"] = ",".join(profile["symbols"])
    return profile

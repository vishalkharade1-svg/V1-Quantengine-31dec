"""Explicit next-launch starting capital for local PAPER runtime accounts.

The realtime engine owns separate per-instrument accounts. This profile only
supplies the initial balance for a newly created account; an existing fenced
lifecycle store remains authoritative and is never overwritten by the profile.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading


PROFILE_SCHEMA = "quantengine.local-paper-account-profile.v1"


class LocalPaperAccountProfileError(ValueError):
    """The explicit local PAPER starting-capital profile is invalid."""


def _amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise LocalPaperAccountProfileError(
            "starting virtual capital must be a positive finite number"
        )
    try:
        decimal_value = Decimal(str(value))
        numeric_value = float(decimal_value)
    except (InvalidOperation, OverflowError, TypeError, ValueError) as exc:
        raise LocalPaperAccountProfileError(
            "starting virtual capital must be a positive finite number"
        ) from exc
    if (not decimal_value.is_finite() or decimal_value <= 0
            or not math.isfinite(numeric_value) or numeric_value <= 0):
        raise LocalPaperAccountProfileError(
            "starting virtual capital must be a positive finite number"
        )
    # The existing Account implementation stores balances as binary floats.
    # Refuse a positive decimal that would silently underflow in that model.
    normalized = format(decimal_value.normalize(), "f")
    if len(normalized) > 128:
        raise LocalPaperAccountProfileError(
            "starting virtual capital representation is too large"
        )
    return normalized, numeric_value


def _instrument_id(value):
    if (not isinstance(value, str) or not value.strip()
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value.strip())):
        raise LocalPaperAccountProfileError("canonical instrument ID is invalid")
    return value.strip()


def canonical_paper_account_instrument_id(exchange, instrument_id):
    """Profile key is the runtime's exchange namespace plus instrument ID."""
    exchange = _instrument_id(exchange).upper()
    instrument_id = _instrument_id(instrument_id)
    return _instrument_id(exchange + ":" + instrument_id)


class LocalPaperAccountProfileStore:
    """Atomic local profile store; values apply only to a future process."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self):
        with self._lock:
            if not self.path.exists():
                return {
                    "schema": PROFILE_SCHEMA,
                    "configured_instrument_ids": [],
                    "starting_balances": {},
                    "starting_balances_decimal": {},
                    "updated_at": None,
                    "apply_timing": "NEXT_LAUNCH",
                }
            if self.path.is_symlink() or not self.path.is_file():
                raise LocalPaperAccountProfileError(
                    "PAPER account profile path is not a regular file"
                )
            try:
                if self.path.stat().st_size > 65536:
                    raise LocalPaperAccountProfileError(
                        "saved PAPER account profile is too large"
                    )
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except LocalPaperAccountProfileError:
                raise
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile cannot be read"
                ) from exc
            if not isinstance(raw, dict) or set(raw) != {
                    "schema", "starting_balances", "updated_at"}:
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile has an invalid shape"
                )
            if raw.get("schema") != PROFILE_SCHEMA:
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile schema is unsupported"
                )
            updated_at = raw.get("updated_at")
            if not isinstance(updated_at, str):
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile timestamp is invalid"
                )
            try:
                parsed = datetime.fromisoformat(updated_at)
            except ValueError as exc:
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile timestamp is invalid"
                ) from exc
            if parsed.tzinfo is None:
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile timestamp must include a timezone"
                )
            stored_accounts = raw.get("starting_balances")
            if not isinstance(stored_accounts, dict):
                raise LocalPaperAccountProfileError(
                    "saved PAPER account profile account map is invalid"
                )
            accounts = {}
            decimals = {}
            for supplied_id, supplied_amount in stored_accounts.items():
                instrument_id = _instrument_id(supplied_id)
                if instrument_id != supplied_id:
                    raise LocalPaperAccountProfileError(
                        "saved PAPER account profile instrument ID is not canonical"
                    )
                if not isinstance(supplied_amount, str):
                    raise LocalPaperAccountProfileError(
                        "saved PAPER account profile amount is invalid"
                    )
                try:
                    stored_decimal = Decimal(supplied_amount)
                except (InvalidOperation, TypeError, ValueError) as exc:
                    raise LocalPaperAccountProfileError(
                        "saved PAPER account profile amount is invalid"
                    ) from exc
                normalized, numeric = _amount(stored_decimal)
                if normalized != supplied_amount:
                    raise LocalPaperAccountProfileError(
                        "saved PAPER account profile amount is not canonical"
                    )
                accounts[instrument_id] = numeric
                decimals[instrument_id] = normalized
            return {
                "schema": PROFILE_SCHEMA,
                "configured_instrument_ids": sorted(accounts),
                "starting_balances": accounts,
                "starting_balances_decimal": decimals,
                "updated_at": updated_at,
                "apply_timing": "NEXT_LAUNCH",
            }

    def save(self, instrument_id, starting_balance):
        instrument_id = _instrument_id(instrument_id)
        normalized, numeric = _amount(starting_balance)
        del numeric
        with self._lock:
            current = self.load()
            decimals = dict(current["starting_balances_decimal"])
            decimals[instrument_id] = normalized
            stored = {
                "schema": PROFILE_SCHEMA,
                "starting_balances": decimals,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            payload = json.dumps(stored, sort_keys=True, separators=(",", ":")) + "\n"
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_symlink():
                raise LocalPaperAccountProfileError(
                    "refusing to replace a linked PAPER account profile"
                )
            fd, temp_name = tempfile.mkstemp(
                prefix="paper-account-profile-", suffix=".tmp",
                dir=str(self.path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp_name, self.path)
            except BaseException:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
                raise
        return self.load()


def apply_local_paper_account_profile(local_app_data, environ=None):
    """Select the saved local seed or explicitly mark the profile unconfigured."""
    target = os.environ if environ is None else environ
    path = (
        Path(local_app_data) / "QuantEngine" / "local-platform" /
        "paper-account-profile.json"
    )
    profile = LocalPaperAccountProfileStore(path).load()
    target["QE_PAPER_STARTING_BALANCES_JSON"] = json.dumps(
        profile["starting_balances_decimal"], sort_keys=True,
        separators=(",", ":"),
    )
    target["QE_PAPER_STARTING_BALANCE_PROFILE_ENABLED"] = "True"
    return profile

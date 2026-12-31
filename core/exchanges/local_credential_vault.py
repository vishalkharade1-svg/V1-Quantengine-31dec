"""Local-only encrypted storage for operator-supplied exchange credentials.

This vault is deliberately separate from the PAPER execution environment.
It accepts only Delta read-only profile records, never returns secret material
from its metadata API, and requires Windows DPAPI plus a user-scoped ACL in
the local workstation deployment. Network access is implemented by a separate
explicit connection-check operation; this module never contacts an exchange.
"""

from __future__ import annotations

from datetime import datetime, timezone
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sqlite3
import threading

from cryptography.fernet import Fernet, InvalidToken


class CredentialVaultError(RuntimeError):
    """Credential data could not be safely stored or retrieved."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


class _WindowsDpapi:
    """Current-Windows-user DPAPI wrapper for the Fernet data key."""

    _CRYPTPROTECT_UI_FORBIDDEN = 0x1

    @staticmethod
    def _input_blob(data: bytes):
        buffer = ctypes.create_string_buffer(data, len(data))
        blob = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
        return buffer, blob

    @staticmethod
    def _output_bytes(blob: _DataBlob) -> bytes:
        if not blob.cbData or not blob.pbData:
            raise CredentialVaultError("Windows credential protection returned no data")
        return ctypes.string_at(blob.pbData, blob.cbData)

    @staticmethod
    def _free(blob: _DataBlob) -> None:
        if blob.pbData:
            ctypes.WinDLL("kernel32", use_last_error=True).LocalFree(
                ctypes.cast(blob.pbData, ctypes.c_void_p)
            )

    def protect(self, data: bytes) -> bytes:
        if os.name != "nt":
            raise CredentialVaultError("local credential vault requires Windows DPAPI")
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        source_buffer, source = self._input_blob(data)
        result = _DataBlob()
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        if not crypt32.CryptProtectData(
                ctypes.byref(source), "QuantEngine local exchange credential key",
                None, None, None, self._CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
            raise CredentialVaultError("Windows could not protect the local credential key")
        try:
            return self._output_bytes(result)
        finally:
            self._free(result)

    def unprotect(self, data: bytes) -> bytes:
        if os.name != "nt":
            raise CredentialVaultError("local credential vault requires Windows DPAPI")
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        source_buffer, source = self._input_blob(data)
        result = _DataBlob()
        description = wintypes.LPWSTR()
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        if not crypt32.CryptUnprotectData(
                ctypes.byref(source), ctypes.byref(description), None, None, None,
                self._CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
            raise CredentialVaultError("Windows could not unlock the local credential key")
        try:
            return self._output_bytes(result)
        finally:
            self._free(result)
            if description:
                ctypes.WinDLL("kernel32", use_last_error=True).LocalFree(
                    ctypes.cast(description, ctypes.c_void_p)
                )


class LocalExchangeCredentialVault:
    """Store Delta credential pairs encrypted under a local user identity.

    ``protector`` is injectable only to support isolated unit tests. Normal
    Windows construction uses DPAPI and verifies/provisions a user-only ACL
    before SQLite is opened. The database contains encrypted payloads only.
    """

    _SUPPORTED_ENVIRONMENTS = frozenset({"PRODUCTION", "SANDBOX", "DELTA_INDIA_PRODUCTION", "DELTA_TESTNET"})

    def __init__(self, database_path: str | Path, *, protector=None,
                 owner_sid: str | None = None,
                 allowed_sids: tuple[str, ...] | None = None):
        self.path = Path(database_path).expanduser().absolute()
        self._lock = threading.RLock()
        self._protector = protector or _WindowsDpapi()
        self._local_development = protector is not None
        if protector is None:
            self._prepare_windows_path(owner_sid=owner_sid, allowed_sids=allowed_sids)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fernet = Fernet(self._load_or_create_key())
        self._db = sqlite3.connect(str(self.path), timeout=10.0,
                                   isolation_level=None, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=DELETE")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS exchange_credentials ("
            "exchange TEXT NOT NULL, environment TEXT NOT NULL, "
            "encrypted_payload BLOB NOT NULL, created_at TEXT NOT NULL, "
            "updated_at TEXT NOT NULL, PRIMARY KEY(exchange, environment))"
        )

    def _prepare_windows_path(self, *, owner_sid, allowed_sids):
        if os.name != "nt":
            raise CredentialVaultError("local exchange credential storage is Windows-only")
        from core.paper_trading.operator_acl import (
            current_process_sid, provision_auth_directory, verify_auth_database_path,
        )

        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if not local_app_data:
            raise CredentialVaultError("LOCALAPPDATA is required for local credential storage")
        root = Path(local_app_data).resolve(strict=True)
        target = self.path.resolve(strict=False)
        if root not in target.parents:
            raise CredentialVaultError("local credential database must remain under LOCALAPPDATA")
        sid = owner_sid or current_process_sid()
        allowed = allowed_sids or (sid,)
        directory = target.parent
        directory.parent.mkdir(parents=True, exist_ok=True)
        if not directory.exists():
            provision_auth_directory(directory, owner_sid=sid, allowed_sids=allowed)
        try:
            verify_auth_database_path(
                target, owner_sid=sid, allowed_sids=allowed, create_database=True,
            )
        except Exception as exc:
            raise CredentialVaultError("local credential database ACL verification failed") from exc

    @property
    def _key_path(self) -> Path:
        return self.path.with_name(self.path.name + ".dpapi-key")

    def _load_or_create_key(self) -> bytes:
        key_path = self._key_path
        if key_path.exists():
            try:
                key = self._protector.unprotect(key_path.read_bytes())
                Fernet(key)
                return key
            except Exception as exc:
                raise CredentialVaultError(
                    "local credential key is unavailable or invalid; stored credentials were not changed"
                ) from exc
        key = Fernet.generate_key()
        protected = self._protector.protect(key)
        try:
            with key_path.open("xb") as stream:
                stream.write(protected)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            try:
                existing = self._protector.unprotect(key_path.read_bytes())
                Fernet(existing)
                return existing
            except Exception as exc:
                raise CredentialVaultError("local credential key initialization conflicted") from exc
        except OSError as exc:
            raise CredentialVaultError("local credential key could not be stored") from exc
        return key

    @classmethod
    def _normalize_environment(cls, environment: object) -> str:
        if not isinstance(environment, str):
            raise CredentialVaultError("exchange environment is invalid")
        value = environment.strip().upper()
        if value not in cls._SUPPORTED_ENVIRONMENTS:
            raise CredentialVaultError("exchange environment is unsupported")
        return value

    @staticmethod
    def _validate_credential(value: object, field: str) -> str:
        if not isinstance(value, str):
            raise CredentialVaultError(field + " must be text")
        normalized = value.strip()
        if not normalized or len(normalized) > 1024 or any(ord(c) < 32 or ord(c) == 127 for c in normalized):
            raise CredentialVaultError(field + " is invalid")
        return normalized

    def save_delta(self, environment: str, api_key: str, api_secret: str) -> dict:
        normalized = self._normalize_environment(environment)
        key = self._validate_credential(api_key, "API key")
        secret = self._validate_credential(api_secret, "API secret")
        payload = json.dumps({"api_key": key, "api_secret": secret},
                             separators=(",", ":")).encode("utf-8")
        encrypted = self._fernet.encrypt(payload)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute(
                    "INSERT INTO exchange_credentials "
                    "(exchange, environment, encrypted_payload, created_at, updated_at) "
                    "VALUES ('DELTA', ?, ?, ?, ?) "
                    "ON CONFLICT(exchange, environment) DO UPDATE SET "
                    "encrypted_payload=excluded.encrypted_payload, updated_at=excluded.updated_at",
                    (normalized, encrypted, now, now),
                )
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise CredentialVaultError("credential update was not committed")
        return self.metadata(normalized)

    def load_delta(self, environment: str) -> dict | None:
        normalized = self._normalize_environment(environment)
        with self._lock:
            row = self._db.execute(
                "SELECT encrypted_payload FROM exchange_credentials "
                "WHERE exchange='DELTA' AND environment=?", (normalized,),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(self._fernet.decrypt(bytes(row[0])).decode("utf-8"))
        except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise CredentialVaultError("stored credential record failed integrity validation") from exc
        if (not isinstance(value, dict) or set(value) != {"api_key", "api_secret"}
                or not all(isinstance(value[name], str) for name in ("api_key", "api_secret"))):
            raise CredentialVaultError("stored credential record has an invalid shape")
        return value

    def metadata(self, environment: str) -> dict:
        normalized = self._normalize_environment(environment)
        with self._lock:
            row = self._db.execute(
                "SELECT created_at, updated_at FROM exchange_credentials "
                "WHERE exchange='DELTA' AND environment=?", (normalized,),
            ).fetchone()
        return {
            "exchange": "DELTA",
            "environment": normalized,
            "configured": row is not None,
            "created_at": row[0] if row else None,
            "updated_at": row[1] if row else None,
            "provider_permissions": "NOT_VERIFIED",
        }

    def delete_delta(self, environment: str) -> bool:
        normalized = self._normalize_environment(environment)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._db.execute(
                    "DELETE FROM exchange_credentials WHERE exchange='DELTA' AND environment=?",
                    (normalized,),
                )
                self._db.execute("COMMIT")
            except Exception as exc:
                self._db.execute("ROLLBACK")
                raise CredentialVaultError("credential deletion was not committed") from exc
        return cursor.rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._db.close()

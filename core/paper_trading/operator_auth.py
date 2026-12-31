"""Local PAPER-only operator authentication and authorization.

This module never authenticates exchange or broker access. Passwords are
stored as salted scrypt verifiers; session secrets are returned once and only
their SHA-256 digests are persisted. A verified principal is issued only after
the persisted session is checked and must be revalidated at each protected
operation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
from uuid import uuid4

from core.paper_trading.operator_acl import (
    OperatorAclError,
    verify_auth_database_path,
)


ROLE_RESOLVER = "PAPER_RESOLVER"
ROLE_ADMIN = "PAPER_ADMIN"
_ROLES = frozenset((ROLE_RESOLVER, ROLE_ADMIN))
_SCRYPT_N = 1 << 15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_MAX_PASSWORD_BYTES = 1024
_MAX_FAILED_LOGINS = 5
_LOCKOUT = timedelta(minutes=15)
LOCAL_ADMIN_RECOVERY_CONFIRMATION = "RECOVER LOCAL PAPER ADMIN"


class OperatorAuthError(RuntimeError):
    """Authentication, authorization, or local account-store refusal."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _parse_stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise OperatorAuthError("operator authentication record has invalid time")
    return parsed.astimezone(timezone.utc)


def _username(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("username must be text")
    normalized = value.strip().casefold()
    if not normalized or len(normalized) > 128 or any(ord(c) < 32 for c in normalized):
        raise ValueError("username is invalid")
    return normalized


def _password_bytes(value: str) -> bytes:
    if not isinstance(value, str):
        raise ValueError("password must be text")
    encoded = value.encode("utf-8")
    if len(encoded) < 12 or len(encoded) > _MAX_PASSWORD_BYTES:
        raise ValueError("password must contain 12 to 1024 UTF-8 bytes")
    return encoded


def _derive(password: bytes, salt: bytes, *, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P) -> bytes:
    return hashlib.scrypt(password, salt=salt, n=n, r=r, p=p,
                          dklen=_SCRYPT_DKLEN, maxmem=64 * 1024 * 1024)


@dataclass(frozen=True, slots=True)
class OperatorPrincipal:
    """Verified in-process identity; callers cannot authenticate by naming an actor."""

    operator_id: str
    role: str
    session_id: str
    expires_at: str
    _proof: bytes = field(repr=False, compare=False)


class PaperOperatorAuth:
    """SQLite-backed local account and session authority for PAPER resolution."""

    def __init__(self, path: str | Path, *, clock=_utc_now,
                 windows_owner_sid: str | None = None,
                 windows_allowed_sids: str | tuple[str, ...] | list[str] | None = None):
        if path is None:
            raise ValueError("operator authentication database path is required")
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()
        self._proof_key = secrets.token_bytes(32)
        if os.name == "nt":
            owner_sid = windows_owner_sid or os.environ.get(
                "PAPER_OPERATOR_AUTH_OWNER_SID", ""
            )
            allowed_sids = windows_allowed_sids or os.environ.get(
                "PAPER_OPERATOR_AUTH_ALLOWED_SIDS", ""
            )
            try:
                self.path = verify_auth_database_path(
                    self.path, owner_sid=owner_sid, allowed_sids=allowed_sids,
                    create_database=True,
                )
            except (OperatorAclError, OSError, ValueError) as exc:
                raise OperatorAuthError(
                    "Windows PAPER operator database ACL policy is missing or unsafe"
                ) from exc
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), isolation_level=None,
                                   check_same_thread=False, timeout=10)
        self._db.row_factory = sqlite3.Row
        try:
            if os.name != "nt":
                os.chmod(self.path, 0o600)
            else:
                # Re-check after open as well. The pre-open check protects
                # SQLite creation; this detects unexpected file substitution.
                verify_auth_database_path(
                    self.path,
                    owner_sid=windows_owner_sid or os.environ.get(
                        "PAPER_OPERATOR_AUTH_OWNER_SID", ""
                    ),
                    allowed_sids=windows_allowed_sids or os.environ.get(
                        "PAPER_OPERATOR_AUTH_ALLOWED_SIDS", ""
                    ),
                )
            self._initialize()
        except BaseException:
            self._db.close()
            raise

    def close(self):
        with self._lock:
            self._db.close()

    def _initialize(self):
        with self._lock:
            self._db.execute("PRAGMA foreign_keys=ON")
            version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
            if version not in (0, 1):
                raise OperatorAuthError("unsupported operator authentication schema")
            if version == 1:
                return
            try:
                self._db.executescript("""
                    BEGIN IMMEDIATE;
                    CREATE TABLE operators (
                        operator_id TEXT PRIMARY KEY,
                        username TEXT NOT NULL UNIQUE,
                        password_salt BLOB NOT NULL,
                        password_hash BLOB NOT NULL,
                        scrypt_n INTEGER NOT NULL,
                        scrypt_r INTEGER NOT NULL,
                        scrypt_p INTEGER NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('PAPER_RESOLVER','PAPER_ADMIN')),
                        active INTEGER NOT NULL CHECK(active IN (0,1)),
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE sessions (
                        session_id TEXT PRIMARY KEY,
                        token_hash BLOB NOT NULL UNIQUE,
                        operator_id TEXT NOT NULL REFERENCES operators(operator_id),
                        role_at_issue TEXT NOT NULL CHECK(role_at_issue IN ('PAPER_RESOLVER','PAPER_ADMIN')),
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        revoked_at TEXT
                    );
                    CREATE TABLE login_failures (
                        username TEXT PRIMARY KEY,
                        window_started_at TEXT NOT NULL,
                        failures INTEGER NOT NULL,
                        locked_until TEXT
                    );
                    CREATE TABLE auth_events (
                        event_id TEXT PRIMARY KEY,
                        operator_id TEXT,
                        event_type TEXT NOT NULL,
                        role TEXT,
                        occurred_at TEXT NOT NULL,
                        details_json TEXT NOT NULL DEFAULT '{}'
                    );
                    PRAGMA user_version=1;
                    COMMIT;
                """)
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _event(self, event_type: str, *, operator_id=None, role=None, details="{}"):
        self._db.execute(
            "INSERT INTO auth_events(event_id,operator_id,event_type,role,occurred_at,details_json) "
            "VALUES(?,?,?,?,?,?)",
            (str(uuid4()), operator_id, event_type, role, _stamp(self._clock()), details),
        )

    def bootstrap_first_admin(self, username: str, password: str) -> str:
        """Create the first administrator through an explicit local setup flow."""
        user = _username(username)
        secret = _password_bytes(password)
        salt = secrets.token_bytes(16)
        verifier = _derive(secret, salt)
        now = _stamp(self._clock())
        operator_id = str(uuid4())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                count = int(self._db.execute("SELECT count(*) FROM operators").fetchone()[0])
                if count:
                    raise OperatorAuthError("first administrator is already provisioned")
                self._db.execute(
                    "INSERT INTO operators(operator_id,username,password_salt,password_hash,"
                    "scrypt_n,scrypt_r,scrypt_p,role,active,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                    (operator_id, user, salt, verifier, _SCRYPT_N, _SCRYPT_R,
                     _SCRYPT_P, ROLE_ADMIN, now, now),
                )
                self._event("INITIAL_ADMIN_PROVISIONED", operator_id=operator_id,
                            role=ROLE_ADMIN)
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        return operator_id

    def initial_admin_required(self) -> bool:
        """Expose only whether one-time local setup is still required."""
        with self._lock:
            return int(self._db.execute(
                "SELECT count(*) FROM operators"
            ).fetchone()[0]) == 0

    def _provision_local_recovery_admin(self, username: str, password: str,
                                        *, confirmation: str) -> str:
        """Add a separate administrator during explicit offline local recovery.

        The recovery CLI is the only supported caller. It requires the
        LocalAppData ACL to validate for the current Windows user, a stopped
        application, a verified database backup, and an interactive typed
        confirmation before reaching this method. This leaves all existing
        operators and sessions intact and records an unattributed recovery
        audit event rather than claiming an existing operator performed it.
        """
        if confirmation != LOCAL_ADMIN_RECOVERY_CONFIRMATION:
            raise OperatorAuthError("explicit local administrator recovery confirmation is required")
        user = _username(username)
        secret = _password_bytes(password)
        salt = secrets.token_bytes(16)
        verifier = _derive(secret, salt)
        now = _stamp(self._clock())
        operator_id = str(uuid4())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                admins = int(self._db.execute(
                    "SELECT count(*) FROM operators WHERE active=1 AND role=?",
                    (ROLE_ADMIN,),
                ).fetchone()[0])
                if admins <= 0:
                    raise OperatorAuthError(
                        "no active administrator exists; use the browser first-run setup"
                    )
                self._db.execute(
                    "INSERT INTO operators(operator_id,username,password_salt,password_hash,"
                    "scrypt_n,scrypt_r,scrypt_p,role,active,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                    (operator_id, user, salt, verifier, _SCRYPT_N, _SCRYPT_R,
                     _SCRYPT_P, ROLE_ADMIN, now, now),
                )
                self._event(
                    "LOCAL_ADMIN_RECOVERY_PROVISIONED", role=ROLE_ADMIN,
                    details=json.dumps({
                        "target_operator_id": operator_id,
                        "source": "offline_local_console",
                    }, sort_keys=True, separators=(",", ":")),
                )
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        return operator_id

    def provision_operator(self, principal: OperatorPrincipal, username: str,
                           password: str, *, role: str = ROLE_RESOLVER) -> str:
        user = _username(username)
        secret = _password_bytes(password)
        if role not in _ROLES:
            raise ValueError("unsupported operator role")
        self.require(principal, ROLE_ADMIN)
        salt = secrets.token_bytes(16)
        verifier = _derive(secret, salt)
        now = _stamp(self._clock())
        operator_id = str(uuid4())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_in_transaction(principal, ROLE_ADMIN)
                self._db.execute(
                    "INSERT INTO operators(operator_id,username,password_salt,password_hash,"
                    "scrypt_n,scrypt_r,scrypt_p,role,active,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                    (operator_id, user, salt, verifier, _SCRYPT_N, _SCRYPT_R,
                     _SCRYPT_P, role, now, now),
                )
                self._event("OPERATOR_PROVISIONED", operator_id=principal.operator_id,
                            role=principal.role,
                            details='{"target_operator_id":"%s","target_role":"%s"}' %
                            (operator_id, role))
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        return operator_id

    def set_operator_role(self, principal: OperatorPrincipal, operator_id: str,
                          role: str):
        self.require(principal, ROLE_ADMIN)
        if role not in _ROLES:
            raise ValueError("unsupported operator role")
        now = _stamp(self._clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_in_transaction(principal, ROLE_ADMIN)
                row = self._db.execute(
                    "SELECT role FROM operators WHERE operator_id=? AND active=1",
                    (str(operator_id),),
                ).fetchone()
                if not row:
                    raise OperatorAuthError("operator account is unavailable")
                if str(operator_id) == principal.operator_id and role != ROLE_ADMIN:
                    admins = int(self._db.execute(
                        "SELECT count(*) FROM operators WHERE active=1 AND role=?", (ROLE_ADMIN,)
                    ).fetchone()[0])
                    if admins <= 1:
                        raise OperatorAuthError("last active administrator cannot remove its own role")
                self._db.execute("UPDATE operators SET role=?,updated_at=? WHERE operator_id=?",
                                 (role, now, str(operator_id)))
                self._db.execute("UPDATE sessions SET revoked_at=? WHERE operator_id=? AND revoked_at IS NULL",
                                 (now, str(operator_id)))
                self._event("OPERATOR_ROLE_CHANGED", operator_id=principal.operator_id,
                            role=principal.role,
                            details='{"target_operator_id":"%s","old_role":"%s","new_role":"%s"}' %
                            (operator_id, row["role"], role))
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def disable_operator(self, principal: OperatorPrincipal, operator_id: str):
        self.require(principal, ROLE_ADMIN)
        now = _stamp(self._clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_in_transaction(principal, ROLE_ADMIN)
                row = self._db.execute(
                    "SELECT role FROM operators WHERE operator_id=? AND active=1",
                    (str(operator_id),),
                ).fetchone()
                if not row:
                    raise OperatorAuthError("operator account is unavailable")
                if str(operator_id) == principal.operator_id:
                    admins = int(self._db.execute(
                        "SELECT count(*) FROM operators WHERE active=1 AND role=?", (ROLE_ADMIN,)
                    ).fetchone()[0])
                    if admins <= 1:
                        raise OperatorAuthError("last active administrator cannot disable itself")
                self._db.execute("UPDATE operators SET active=0,updated_at=? WHERE operator_id=?",
                                 (now, str(operator_id)))
                self._db.execute("UPDATE sessions SET revoked_at=? WHERE operator_id=? AND revoked_at IS NULL",
                                 (now, str(operator_id)))
                self._event("OPERATOR_DISABLED", operator_id=principal.operator_id,
                            role=principal.role,
                            details='{"target_operator_id":"%s"}' % operator_id)
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def reset_password(self, principal: OperatorPrincipal, operator_id: str,
                       new_password: str):
        self.require(principal, ROLE_ADMIN)
        secret = _password_bytes(new_password)
        salt = secrets.token_bytes(16)
        verifier = _derive(secret, salt)
        now = _stamp(self._clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_in_transaction(principal, ROLE_ADMIN)
                changed = self._db.execute(
                    "UPDATE operators SET password_salt=?,password_hash=?,scrypt_n=?,scrypt_r=?,"
                    "scrypt_p=?,updated_at=? WHERE operator_id=? AND active=1",
                    (salt, verifier, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P, now, str(operator_id)),
                ).rowcount
                if not changed:
                    raise OperatorAuthError("operator account is unavailable")
                self._db.execute("UPDATE sessions SET revoked_at=? WHERE operator_id=? AND revoked_at IS NULL",
                                 (now, str(operator_id)))
                self._event("OPERATOR_PASSWORD_RESET", operator_id=principal.operator_id,
                            role=principal.role,
                            details='{"target_operator_id":"%s"}' % operator_id)
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def authenticate(self, username: str, password: str, *, lifetime=timedelta(minutes=15)):
        user = _username(username)
        if not isinstance(lifetime, timedelta) or lifetime <= timedelta(0) or lifetime > timedelta(hours=12):
            raise ValueError("session lifetime must be positive and no longer than 12 hours")
        now = self._clock()
        now_text = _stamp(now)
        with self._lock:
            failure = self._db.execute(
                "SELECT window_started_at,failures,locked_until FROM login_failures WHERE username=?",
                (user,),
            ).fetchone()
            if failure and failure["locked_until"] and _parse_stamp(failure["locked_until"]) > now:
                raise OperatorAuthError("authentication unavailable; try again later")
            row = self._db.execute("SELECT * FROM operators WHERE username=? AND active=1", (user,)).fetchone()
            supplied = password.encode("utf-8", errors="replace") if isinstance(password, str) else b""
            password_length_valid = 12 <= len(supplied) <= _MAX_PASSWORD_BYTES
            supplied_for_hash = supplied[:_MAX_PASSWORD_BYTES] or b"invalid"
            if row:
                expected = _derive(supplied_for_hash, bytes(row["password_salt"]),
                                   n=int(row["scrypt_n"]), r=int(row["scrypt_r"]),
                                   p=int(row["scrypt_p"]))
                valid = password_length_valid and hmac.compare_digest(
                    expected, bytes(row["password_hash"])
                )
            else:
                # Perform a comparable expensive operation to reduce username enumeration.
                _derive(supplied_for_hash, b"\x00" * 16)
                valid = False
            if not valid:
                self._db.execute("BEGIN IMMEDIATE")
                try:
                    # Re-read while holding the write reservation so concurrent
                    # failures cannot overwrite one another's rate-limit count.
                    current_failure = self._db.execute(
                        "SELECT window_started_at,failures,locked_until "
                        "FROM login_failures WHERE username=?", (user,),
                    ).fetchone()
                    self._record_failure(user, current_failure, now)
                    self._event("LOGIN_FAILED")
                    self._db.execute("COMMIT")
                except BaseException:
                    if self._db.in_transaction:
                        self._db.execute("ROLLBACK")
                    raise
                raise OperatorAuthError("invalid credentials")
            token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(token.encode("ascii")).digest()
            session_id = str(uuid4())
            expires = now + lifetime
            self._db.execute("BEGIN IMMEDIATE")
            try:
                current = self._db.execute(
                    "SELECT active,role,password_salt,password_hash FROM operators WHERE operator_id=?",
                    (row["operator_id"],),
                ).fetchone()
                if (not current or not current["active"] or current["role"] != row["role"]
                        or not hmac.compare_digest(bytes(current["password_salt"]), bytes(row["password_salt"]))
                        or not hmac.compare_digest(bytes(current["password_hash"]), bytes(row["password_hash"]))):
                    raise OperatorAuthError("invalid credentials")
                self._db.execute("DELETE FROM login_failures WHERE username=?", (user,))
                self._db.execute(
                    "INSERT INTO sessions(session_id,token_hash,operator_id,role_at_issue,created_at,expires_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (session_id, token_hash, row["operator_id"], row["role"], now_text, _stamp(expires)),
                )
                self._event("LOGIN_SUCCEEDED", operator_id=row["operator_id"], role=row["role"])
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
            principal = self._principal(row["operator_id"], row["role"], session_id, _stamp(expires))
            return token, principal

    def _record_failure(self, user, prior, now):
        if prior and now - _parse_stamp(prior["window_started_at"]) <= _LOCKOUT:
            failures = int(prior["failures"]) + 1
            start = prior["window_started_at"]
        else:
            failures = 1
            start = _stamp(now)
        locked = _stamp(now + _LOCKOUT) if failures >= _MAX_FAILED_LOGINS else None
        self._db.execute(
            "INSERT INTO login_failures(username,window_started_at,failures,locked_until) VALUES(?,?,?,?) "
            "ON CONFLICT(username) DO UPDATE SET window_started_at=excluded.window_started_at,"
            "failures=excluded.failures,locked_until=excluded.locked_until",
            (user, start, failures, locked),
        )

    def _principal(self, operator_id, role, session_id, expires_at):
        payload = "\0".join((operator_id, role, session_id, expires_at)).encode("utf-8")
        proof = hmac.new(self._proof_key, payload, hashlib.sha256).digest()
        return OperatorPrincipal(operator_id, role, session_id, expires_at, proof)

    def authenticate_session(self, token: str) -> OperatorPrincipal:
        if not isinstance(token, str) or not token or len(token) > 256:
            raise OperatorAuthError("valid PAPER operator session is required")
        token_hash = hashlib.sha256(token.encode("ascii", errors="ignore")).digest()
        now = self._clock()
        with self._lock:
            row = self._db.execute(
                "SELECT s.session_id,s.operator_id,s.role_at_issue,s.expires_at,s.revoked_at,o.active,o.role "
                "FROM sessions s JOIN operators o USING(operator_id) WHERE s.token_hash=?",
                (token_hash,),
            ).fetchone()
            if not row or row["revoked_at"] is not None or not row["active"]:
                raise OperatorAuthError("valid PAPER operator session is required")
            if _parse_stamp(row["expires_at"]) <= now:
                raise OperatorAuthError("PAPER operator session has expired")
            # Role changes invalidate existing sessions rather than silently raising authority.
            if row["role"] != row["role_at_issue"]:
                raise OperatorAuthError("PAPER operator session is no longer valid")
            return self._principal(row["operator_id"], row["role_at_issue"],
                                   row["session_id"], row["expires_at"])

    def verify_principal(self, principal: OperatorPrincipal) -> OperatorPrincipal:
        if not isinstance(principal, OperatorPrincipal):
            raise OperatorAuthError("verified PAPER operator principal is required")
        self._verify_principal_proof(principal)
        with self._lock:
            self._verify_principal_row(principal)
        return principal

    def _verify_principal_proof(self, principal):
        expected = self._principal(principal.operator_id, principal.role,
                                   principal.session_id, principal.expires_at)._proof
        if not isinstance(principal._proof, bytes) or not hmac.compare_digest(
                expected, principal._proof):
            raise OperatorAuthError("PAPER operator principal verification failed")

    def _verify_principal_row(self, principal):
        row = self._db.execute(
            "SELECT s.expires_at,s.revoked_at,s.role_at_issue,o.active,o.role "
            "FROM sessions s JOIN operators o USING(operator_id) "
            "WHERE s.session_id=? AND s.operator_id=?",
            (principal.session_id, principal.operator_id),
        ).fetchone()
        if (not row or row["revoked_at"] is not None or not row["active"]
                or row["role"] != principal.role or row["role_at_issue"] != principal.role
                or _parse_stamp(row["expires_at"]) <= self._clock()):
            raise OperatorAuthError("PAPER operator session is expired or revoked")

    def _verify_principal_in_transaction(self, principal, required_role):
        self._verify_principal_proof(principal)
        self._verify_principal_row(principal)
        allowed = ((ROLE_RESOLVER, ROLE_ADMIN) if required_role == ROLE_RESOLVER
                   else (ROLE_ADMIN,) if required_role == ROLE_ADMIN else ())
        if principal.role not in allowed:
            raise OperatorAuthError("PAPER operator role is not authorized")

    def require(self, principal: OperatorPrincipal, required_role: str) -> OperatorPrincipal:
        self.verify_principal(principal)
        allowed = ((ROLE_RESOLVER, ROLE_ADMIN) if required_role == ROLE_RESOLVER
                   else (ROLE_ADMIN,) if required_role == ROLE_ADMIN else ())
        if principal.role not in allowed:
            raise OperatorAuthError("PAPER operator role is not authorized")
        return principal

    def logout(self, principal: OperatorPrincipal):
        self._verify_principal_proof(principal)
        now = _stamp(self._clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_row(principal)
                changed = self._db.execute(
                    "UPDATE sessions SET revoked_at=? "
                    "WHERE session_id=? AND revoked_at IS NULL",
                    (now, principal.session_id),
                ).rowcount
                if not changed:
                    raise OperatorAuthError("PAPER operator session is already revoked")
                self._event("LOGOUT", operator_id=principal.operator_id,
                            role=principal.role)
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def revoke_session(self, principal: OperatorPrincipal, session_id: str):
        self.require(principal, ROLE_ADMIN)
        now = _stamp(self._clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_in_transaction(principal, ROLE_ADMIN)
                row = self._db.execute("SELECT operator_id FROM sessions WHERE session_id=?",
                                       (str(session_id),)).fetchone()
                if not row:
                    self._db.execute("COMMIT")
                    return False
                changed = self._db.execute(
                    "UPDATE sessions SET revoked_at=? WHERE session_id=? AND revoked_at IS NULL",
                    (now, str(session_id)),
                ).rowcount
                if changed:
                    self._event("SESSION_REVOKED", operator_id=principal.operator_id,
                                role=principal.role,
                                details='{"target_operator_id":"%s"}' % row["operator_id"])
                self._db.execute("COMMIT")
                return bool(changed)
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def audit_events(self):
        with self._lock:
            return tuple(dict(row) for row in self._db.execute(
                "SELECT event_id,operator_id,event_type,role,occurred_at,details_json "
                "FROM auth_events ORDER BY occurred_at,event_id"))

    def record_action(self, principal: OperatorPrincipal, event_type: str,
                      *, details: dict | None = None,
                      required_role: str = ROLE_RESOLVER):
        """Persist an authenticated local PAPER action without caller identity input."""
        if not isinstance(event_type, str) or not event_type.startswith("PAPER_"):
            raise ValueError("PAPER action event type is invalid")
        if details is None:
            details = {}
        if not isinstance(details, dict):
            raise ValueError("PAPER action details must be an object")
        try:
            encoded = json.dumps(details, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ValueError("PAPER action details are not JSON serializable") from exc
        if len(encoded.encode("utf-8")) > 4096:
            raise ValueError("PAPER action details exceed the audit limit")
        self.require(principal, required_role)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._verify_principal_in_transaction(principal, required_role)
                self._event(event_type, operator_id=principal.operator_id,
                            role=principal.role, details=encoded)
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        return True

    def record_security_event(self, event_type: str, *,
                              principal: OperatorPrincipal | None = None,
                              details: dict | None = None):
        """Append an allowlisted workstation-API security event.

        Unauthenticated events have no operator attribution. Details are
        intentionally restricted to short, non-secret scalar diagnostics.
        """
        allowed_events = {
            "PAPER_APP_API_INVALID_SESSION",
            "PAPER_APP_API_PERMISSION_DENIED",
            "PAPER_APP_API_INVALID_ORIGIN",
            "PAPER_APP_API_UNSUPPORTED_METHOD",
            "PAPER_APP_API_INVALID_REQUEST",
            "PAPER_APP_API_SERVICE_FAILURE",
            "PAPER_PUBLIC_PRODUCT_CATALOG_FAILURE",
            "PAPER_RESEARCH_ARCHIVE_SUMMARY_FAILURE",
        }
        if event_type not in allowed_events:
            raise ValueError("workstation security event type is not allowed")
        if details is None:
            details = {}
        if not isinstance(details, dict) or set(details) - {
                "route", "permission", "reason", "request_id", "method"}:
            raise ValueError("workstation security event details are invalid")
        safe_details = {}
        for key, value in details.items():
            if not isinstance(value, str) or len(value) > 160:
                raise ValueError("workstation security event detail is invalid")
            safe_details[key] = value
        encoded = json.dumps(safe_details, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 1024:
            raise ValueError("workstation security event details exceed the audit limit")
        if principal is not None:
            self.verify_principal(principal)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                if principal is not None:
                    self._verify_principal_proof(principal)
                    self._verify_principal_row(principal)
                self._event(
                    event_type,
                    operator_id=principal.operator_id if principal else None,
                    role=principal.role if principal else None,
                    details=encoded,
                )
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise
        return True

    def operator_summaries(self):
        """List account metadata without returning verifier material."""
        with self._lock:
            return tuple(dict(row) for row in self._db.execute(
                "SELECT operator_id,username,role,active,created_at,updated_at "
                "FROM operators ORDER BY username"))

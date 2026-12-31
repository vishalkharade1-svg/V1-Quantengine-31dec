"""Offline recovery for a local PAPER workstation administrator.

This command is deliberately separate from the browser API. It can only add a
second administrator to an existing, valid LocalAppData store after the local
QuantEngine instance lock is acquired and its loopback services are confirmed
stopped. Existing operators and sessions are never reset or removed.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
from uuid import uuid4

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core.paper_trading.operator_acl import (  # noqa: E402
    OperatorAclError,
    current_process_sid,
    verify_auth_database_path,
)
from core.paper_trading.operator_auth import (  # noqa: E402
    LOCAL_ADMIN_RECOVERY_CONFIRMATION,
    ROLE_ADMIN,
    OperatorAuthError,
    PaperOperatorAuth,
)


_REQUIRED_TABLES = frozenset({
    "operators", "sessions", "login_failures", "auth_events",
})
_SERVICE_PORTS = (8788, 8789)


class RecoveryRefused(RuntimeError):
    """Local recovery preconditions were not met."""


def _database_path(local_app_data: str | Path) -> Path:
    """Return the single supported local-development operator database path."""
    root = Path(local_app_data).resolve(strict=True)
    app_root = root / "QuantEngine"
    if app_root.is_symlink() or (hasattr(app_root, "is_junction") and app_root.is_junction()):
        raise RecoveryRefused("LocalAppData QuantEngine directory is a reparse point")
    path = app_root / "operator-auth" / "operators.sqlite3"
    if not path.is_file() or path.is_symlink():
        raise RecoveryRefused("existing local operator database was not found")
    return path


def _acquire_instance_lock(local_app_data: str | Path):
    """Hold the launcher's lock so it cannot start during recovery."""
    if os.name != "nt":
        raise RecoveryRefused("offline local administrator recovery is Windows-only")
    root = Path(local_app_data).resolve(strict=True)
    app_root = root / "QuantEngine"
    app_root.mkdir(parents=True, exist_ok=True)
    if app_root.is_symlink() or (hasattr(app_root, "is_junction") and app_root.is_junction()):
        raise RecoveryRefused("LocalAppData QuantEngine directory is a reparse point")
    directory = app_root / "local-platform"
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or (hasattr(directory, "is_junction") and directory.is_junction()):
        raise RecoveryRefused("local platform state directory is a reparse point")
    lock_path = directory / "instance.lock"
    handle = lock_path.open("a+b")
    try:
        if lock_path.stat().st_size == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        handle.close()
        raise RecoveryRefused("QuantEngine is running or its instance lock is unavailable") from exc
    return handle


def _assert_stopped(local_app_data: str | Path) -> None:
    directory = Path(local_app_data).resolve(strict=True) / "QuantEngine" / "local-platform"
    record_path = directory / "instance.json"
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        record = None
    except (OSError, ValueError) as exc:
        raise RecoveryRefused("local instance record cannot be safely checked") from exc
    if record is not None:
        if not isinstance(record, dict) or not isinstance(record.get("pid"), int):
            raise RecoveryRefused("local instance record is malformed; recovery is blocked")
        try:
            os.kill(record["pid"], 0)
        except ProcessLookupError:
            pass
        except PermissionError:
            raise RecoveryRefused("recorded QuantEngine process may still be running")
        except OSError as exc:
            if getattr(exc, "winerror", None) != 87:
                raise RecoveryRefused("recorded QuantEngine process state is unknown") from exc
        else:
            raise RecoveryRefused("recorded QuantEngine process is still running")
    for port in _SERVICE_PORTS:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            try:
                probe.connect(("127.0.0.1", port))
            except OSError:
                continue
            raise RecoveryRefused("a local QuantEngine service is still listening")


def _readonly_connection(path: Path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)


def _validate_existing_database(path: Path) -> None:
    """Validate schema, integrity, and an active admin without schema writes."""
    try:
        with closing(_readonly_connection(path)) as db:
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            tables = frozenset(row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ))
            active_admins = int(db.execute(
                "SELECT count(*) FROM operators WHERE active=1 AND role=?",
                (ROLE_ADMIN,),
            ).fetchone()[0]) if "operators" in tables else 0
    except sqlite3.DatabaseError as exc:
        raise RecoveryRefused("operator database is unreadable or has an unsupported schema") from exc
    if integrity != "ok" or version != 1 or not _REQUIRED_TABLES.issubset(tables):
        raise RecoveryRefused("operator database integrity or schema validation failed")
    if active_admins < 1:
        raise RecoveryRefused("no active administrator exists; use browser first-run setup")


def _protected_backup(source: Path, *, owner_sid: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = source.parent / ("operators.recovery-" + stamp + "-" + uuid4().hex + ".sqlite3")
    verify_auth_database_path(
        backup, owner_sid=owner_sid, allowed_sids=(owner_sid,), create_database=True,
    )
    try:
        with closing(_readonly_connection(source)) as src:
            destination = sqlite3.connect(str(backup), isolation_level=None, timeout=5)
            try:
                src.backup(destination)
                integrity = destination.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise RecoveryRefused("protected database backup failed integrity validation")
            finally:
                destination.close()
        verify_auth_database_path(
            backup, owner_sid=owner_sid, allowed_sids=(owner_sid,),
        )
    except BaseException:
        # Keep any partial backup for inspection; never delete evidence here.
        raise
    return backup


def recover(local_app_data: str | Path, *, username: str, password: str,
            confirmation: str) -> tuple[str, Path]:
    """Perform guarded recovery; exposed for isolated tests, not browser use."""
    if os.name != "nt":
        raise RecoveryRefused("offline local administrator recovery is Windows-only")
    if confirmation != LOCAL_ADMIN_RECOVERY_CONFIRMATION:
        raise RecoveryRefused("explicit local administrator recovery confirmation is required")
    lock = _acquire_instance_lock(local_app_data)
    try:
        _assert_stopped(local_app_data)
        path = _database_path(local_app_data)
        configured_path = os.environ.get("PAPER_OPERATOR_AUTH_DB", "").strip()
        if configured_path and Path(configured_path).resolve() != path.resolve():
            raise RecoveryRefused(
                "configured operator database differs from the supported LocalAppData store"
            )
        owner_sid = current_process_sid()
        verify_auth_database_path(path, owner_sid=owner_sid,
                                  allowed_sids=(owner_sid,))
        _validate_existing_database(path)
        backup = _protected_backup(path, owner_sid=owner_sid)
        auth = PaperOperatorAuth(
            path, windows_owner_sid=owner_sid,
            windows_allowed_sids=(owner_sid,),
        )
        try:
            operator_id = auth._provision_local_recovery_admin(
                username, password, confirmation=confirmation,
            )
        finally:
            auth.close()
        return operator_id, backup
    finally:
        try:
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            lock.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Add a separate local PAPER administrator after the "
                    "QuantEngine process is stopped.",
        epilog="This tool preserves existing operator accounts and sessions. "
               "It does not connect to an exchange.",
    )
    parser.parse_args()
    if not sys.stdin.isatty():
        print("Recovery requires an interactive local PowerShell terminal.", file=sys.stderr)
        return 2
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app_data:
        print("LOCALAPPDATA is unavailable; no recovery was attempted.", file=sys.stderr)
        return 2
    print("Offline local PAPER admin recovery. The QuantEngine application must be stopped.")
    print("This adds a separate administrator; existing accounts and sessions are preserved.")
    typed = input("Type %s to continue: " % LOCAL_ADMIN_RECOVERY_CONFIRMATION)
    username = input("New administrator username: ")
    password = getpass("New administrator password (12+ characters): ")
    confirm_password = getpass("Confirm new administrator password: ")
    if password != confirm_password:
        print("Recovery refused: password entries do not match.", file=sys.stderr)
        return 2
    try:
        operator_id, backup = recover(
            local_app_data, username=username, password=password,
            confirmation=typed,
        )
    except (OperatorAclError, OperatorAuthError, RecoveryRefused,
            OSError, ValueError, sqlite3.Error) as exc:
        print("Recovery refused: %s" % exc, file=sys.stderr)
        return 2
    print("A separate PAPER administrator was added: %s" % operator_id)
    print("Protected pre-change database backup: %s" % backup)
    print("Start QuantEngine normally and sign in with the new local account.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

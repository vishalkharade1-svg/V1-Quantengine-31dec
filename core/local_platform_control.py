"""Single-instance and graceful-stop coordination for the local PAPER launcher."""

from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import threading
import time
from datetime import datetime, timezone


class LocalPlatformAlreadyRunning(RuntimeError):
    """Raised when another local QuantEngine process owns the run lock."""


class LocalPlatformControl:
    """Hold a per-user lock and consume an authenticated local stop request."""

    def __init__(self, local_app_data: str | Path, repo_root: str | Path,
                 *, interrupt_main=True):
        root = Path(local_app_data).resolve(strict=True)
        app_root = root / "QuantEngine"
        if app_root.is_symlink() or (hasattr(app_root, "is_junction") and app_root.is_junction()):
            raise RuntimeError("local application-data directory may not be a reparse point")
        self.directory = app_root / "local-platform"
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.directory.is_symlink() or (hasattr(self.directory, "is_junction") and
                                           self.directory.is_junction()):
            raise RuntimeError("local platform state directory may not be a reparse point")
        self.lock_path = self.directory / "instance.lock"
        self.instance_path = self.directory / "instance.json"
        self.stop_path = self.directory / "stop-request.json"
        self._lock_file = self.lock_path.open("a+b")
        if self.lock_path.stat().st_size == 0:
            self._lock_file.write(b"\0")
            self._lock_file.flush()
        self._lock_file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as exc:
            self._lock_file.close()
            raise LocalPlatformAlreadyRunning(
                "A QuantEngine local PAPER instance is already running."
            ) from exc

        self.repo_root = str(Path(repo_root).resolve(strict=True))
        self.pid = os.getpid()
        self.started_at_unix = time.time()
        self.started_at_utc = datetime.fromtimestamp(
            self.started_at_unix, timezone.utc
        ).isoformat()
        self.nonce = secrets.token_urlsafe(32)
        self._stop = threading.Event()
        self._interrupt_main = bool(interrupt_main)
        self._write_instance()
        self._watcher = threading.Thread(
            target=self._watch_stop, name="QuantEngineLocalStopWatcher", daemon=True,
        )
        self._watcher.start()

    def _write_instance(self):
        record = {
            "pid": self.pid,
            "repo_root": self.repo_root,
            "nonce": self.nonce,
            "started_at_unix": self.started_at_unix,
            "started_at_utc": self.started_at_utc,
        }
        temporary = self.directory / ("instance-" + secrets.token_hex(8) + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump(record, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.instance_path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _watch_stop(self):
        while not self._stop.wait(0.35):
            try:
                request = json.loads(self.stop_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, OSError, ValueError):
                continue
            if not isinstance(request, dict) or request.get("nonce") != self.nonce:
                continue
            try:
                self.stop_path.unlink()
            except FileNotFoundError:
                pass
            self._stop.set()
            # The local runner registers this event with the PAPER service,
            # which stops EngineLifecycle on its owning thread. Keep the
            # interrupt option for standalone callers without that service
            # integration, where the existing Ctrl+C path is still useful.
            if self._interrupt_main:
                import _thread
                _thread.interrupt_main()
            return

    @property
    def stop_event(self):
        """Event set only after a nonce-authenticated local stop request."""
        return self._stop

    def close(self):
        self._stop.set()
        if self._watcher.is_alive():
            self._watcher.join(timeout=1.0)
        try:
            current = json.loads(self.instance_path.read_text(encoding="utf-8"))
            if isinstance(current, dict) and current.get("nonce") == self.nonce:
                self.instance_path.unlink()
        except (FileNotFoundError, OSError, ValueError):
            pass
        try:
            if os.name == "nt":
                import msvcrt
                self._lock_file.seek(0)
                msvcrt.locking(self._lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            self._lock_file.close()


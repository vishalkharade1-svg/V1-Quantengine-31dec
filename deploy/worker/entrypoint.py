"""Persistent worker entrypoint: lease, heartbeat, server supervision.

Replaces the bash entrypoint (unverifiable in the Windows dev env):
acquires the single-writer lease, spawns the canonical PAPER backend,
heartbeats the lease from a thread, forwards termination signals to
the child, releases the lease, and exits with the child's status.
PAPER/RESEARCH ONLY — no live execution path is added.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.research.worker_lease import LeaseHeldError, WorkerLease  # noqa: E402


def main():
    home = Path(os.environ.get("QUANTENGINE_HOME") or os.environ.get("LOCALAPPDATA") or "/data")
    lease_path = home / "worker-lease.json"
    owner = f"{os.environ.get('FLY_ALLOC_ID') or 'worker'}-{os.getpid()}"
    ttl = float(os.environ.get("QE_LEASE_TTL_SECONDS", "300"))
    lease = WorkerLease(lease_path, owner, ttl_seconds=ttl)
    try:
        lease.acquire()
    except LeaseHeldError as exc:
        print(f"worker lease held by another owner: {exc}", flush=True)
        return 3
    print("worker lease acquired", flush=True)

    server_cmd = os.environ.get("QE_SERVER_CMD")
    if server_cmd:
        import shlex

        cmd = []
        for token in shlex.split(server_cmd, posix=False):
            if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
                token = token[1:-1]
            cmd.append(token)
    else:
        cmd = [sys.executable, str(ROOT / "scripts" / "run_local_paper.py")]
    try:
        child = subprocess.Popen(cmd, cwd=str(ROOT))
    except OSError as exc:
        print(f"failed to start server ({type(exc).__name__}): {exc}", flush=True)
        lease.release()
        return 1

    stop = threading.Event()

    def heartbeat_loop():
        while not stop.wait(60):
            try:
                lease.heartbeat()
            except LeaseHeldError:
                return

    thread = threading.Thread(target=heartbeat_loop, daemon=True)
    thread.start()

    def on_signal(signum, frame):  # noqa: ARG001
        stop.set()
        if child.poll() is None:
            child.terminate()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        code = child.wait()
    finally:
        stop.set()
        try:
            lease.release()
        except Exception:
            pass
    print(f"worker server exited ({code}); lease released", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())

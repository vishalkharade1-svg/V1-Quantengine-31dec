"""Worker lease + migration tooling tests (tmp dirs only)."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.research.worker_lease import LeaseHeldError, WorkerLease
from core.research.migration_tool import build_manifest, export_staging, verify_staging


class WorkerLeaseTests(unittest.TestCase):
    def test_acquire_hold_heartbeat_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lease.json"
            now = datetime.now(timezone.utc)
            a = WorkerLease(path, "worker-a", ttl_seconds=300)
            a.acquire(now=now)
            b = WorkerLease(path, "worker-b", ttl_seconds=300)
            with self.assertRaises(LeaseHeldError):
                b.acquire(now=now)
            a.heartbeat(now=now + timedelta(seconds=60))
            status = a.status()
            self.assertEqual(status["owner_id"], "worker-a")
            self.assertTrue(a.release())
            self.assertIsNone(a.status())
            b.acquire(now=now + timedelta(seconds=70))

    def test_expired_lease_recoverable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lease.json"
            now = datetime.now(timezone.utc)
            WorkerLease(path, "worker-a", ttl_seconds=60).acquire(now=now)
            later = now + timedelta(seconds=120)
            record = WorkerLease(path, "worker-b", ttl_seconds=60).acquire(now=later)
            self.assertTrue(record["recovered_from_expired"])


class MigrationToolTests(unittest.TestCase):
    def test_dry_run_export_verify_non_destructive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            (src / "sessions.json").write_text('{"s1": {"status": "RUNNING"}}', encoding="utf-8")
            (src / "deliveries.jsonl").write_text('{"a": 1}\n{"a": 2}\n', encoding="utf-8")
            before = {p.name: p.read_bytes() for p in src.iterdir()}
            manifest = build_manifest([
                ("sessions", src / "sessions.json"),
                ("journals", src / "deliveries.jsonl"),
                ("missing", src / "absent.json"),
            ])
            self.assertEqual(manifest["mode"], "DRY_RUN")
            self.assertEqual(manifest["total_files"], 2)
            staging = root / "staging"
            result = export_staging(manifest, staging)
            self.assertEqual(len(result["copied"]), 2)
            verified = verify_staging(staging)
            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["checked_files"], 2)
            # Source untouched.
            after = {p.name: p.read_bytes() for p in src.iterdir()}
            self.assertEqual(before, after)
            # Tamper detection.
            target = staging / "journals" / "deliveries.jsonl"
            target.write_text('{"a": 999}\n', encoding="utf-8")
            tampered = verify_staging(staging)
            self.assertFalse(tampered["ok"])
            self.assertTrue(any(m["type"] == "SHA256_MISMATCH"
                                for m in tampered["mismatches"]))


class SupervisorEntrypointTests(unittest.TestCase):
    def test_lease_lifecycle_with_fake_server(self):
        import os
        import subprocess
        import sys
        import time
        from pathlib import Path as _P

        repo = _P(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            pidfile = home / "child.pid"
            fake = home / "fake_server.py"
            fake.write_text(
                "import os, time, pathlib\n"
                f"pathlib.Path(r'{pidfile}').write_text(str(os.getpid()))\n"
                "time.sleep(120)\n", encoding="utf-8")
            env = dict(os.environ)
            env["QUANTENGINE_HOME"] = str(home)
            env["QE_LEASE_TTL_SECONDS"] = "30"
            env["QE_SERVER_CMD"] = f"{sys.executable} {fake}"
            proc = subprocess.Popen(
                [sys.executable, str(repo / "deploy/worker/entrypoint.py")],
                cwd=str(repo), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                deadline = time.time() + 30
                while time.time() < deadline and not pidfile.exists():
                    time.sleep(0.5)
                self.assertTrue(pidfile.exists(), "fake server never started")
                self.assertTrue((home / "worker-lease.json").exists())
                # Second supervisor must refuse while lease held.
                second = subprocess.run(
                    [sys.executable, str(repo / "deploy/worker/entrypoint.py")],
                    cwd=str(repo), env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(second.returncode, 3)
                # Killing the child ends the supervisor and releases the lease.
                child_pid = int(pidfile.read_text().strip())
                subprocess.run(["taskkill", "/PID", str(child_pid), "/F"],
                               capture_output=True, timeout=30)
                proc.communicate(timeout=60)
                self.assertFalse((home / "worker-lease.json").exists())
            finally:
                if proc.poll() is None:
                    proc.kill()


if __name__ == "__main__":
    unittest.main()

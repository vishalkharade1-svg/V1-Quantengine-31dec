from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

from core.local_platform_backup import (
    LocalPlatformArchiveError,
    assert_no_restore_in_progress,
    create_backup,
    restore_backup,
    verify_backup,
)
from core.local_paper_account_profile import LocalPaperAccountProfileStore
import core.local_platform_backup as backup_module


class LocalPlatformBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source_local = self.root / "source-local"
        self.source_app = self.source_local / "QuantEngine"
        self.archive = self.root / "exports" / "quantengine-paper.qebak"
        (self.source_app / "paper-lifecycle" / "market-data").mkdir(parents=True)
        (self.source_app / "research" / "backtests" / "results").mkdir(parents=True)
        (self.source_app / "local-platform").mkdir(parents=True)
        (self.source_app / "operator-auth").mkdir()
        (self.source_app / "exchange-credentials").mkdir()

        db_path = self.source_app / "paper-lifecycle" / "paper.sqlite3"
        db = sqlite3.connect(db_path)
        try:
            db.execute("CREATE TABLE evidence(value TEXT NOT NULL)")
            db.execute("INSERT INTO evidence VALUES('paper-record')")
            db.commit()
        finally:
            db.close()
        (self.source_app / "paper-lifecycle" / "market-data" / "candles.jsonl").write_text(
            '{"type":"local-candle-journal"}\n', encoding="utf-8",
        )
        (self.source_app / "research" / "backtests" / "diagnostic-backtests.json").write_text(
            '{"schema":"test","jobs":[]}', encoding="utf-8",
        )
        (self.source_app / "research" / "backtests" / "results" / "run-a.json").write_text(
            '{"classification":"DIAGNOSTIC_ONLY"}', encoding="utf-8",
        )
        (self.source_app / "local-platform" / "market-data-profile.json").write_text(
            '{"schema":"quantengine.local-market-data-profile.v1",'
            '"transport":"DISABLED","max_age_seconds":null,'
            '"updated_at":"2026-12-02T12:00:00+00:00"}', encoding="utf-8",
        )
        LocalPaperAccountProfileStore(
            self.source_app / "local-platform" / "paper-account-profile.json",
        ).save("DELTA:BTC-TEST-1", 2500)
        (self.source_app / "operator-auth" / "operators.sqlite3").write_bytes(b"auth-must-not-export")
        (self.source_app / "exchange-credentials" / "credentials.sqlite3").write_bytes(
            b"vault-must-not-export",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_backup_verify_and_restore_portable_nonsecret_state(self):
        created = create_backup(self.source_local, self.archive)
        self.assertEqual(created["file_count"], 6)
        self.assertTrue(verify_backup(self.archive)["verified"])
        with zipfile.ZipFile(self.archive) as archive:
            names = set(archive.namelist())
        self.assertIn("local-platform/paper-account-profile.json", names)
        self.assertFalse(any("operator-auth" in name for name in names))
        self.assertFalse(any("exchange-credentials" in name for name in names))

        target_local = self.root / "destination-local"
        target_local.mkdir()
        restored = restore_backup(target_local, self.archive)
        self.assertTrue(restored["restored"])
        target_app = target_local / "QuantEngine"
        db = sqlite3.connect(target_app / "paper-lifecycle" / "paper.sqlite3")
        try:
            self.assertEqual(db.execute("SELECT value FROM evidence").fetchone()[0], "paper-record")
        finally:
            db.close()
        self.assertEqual(
            (target_app / "local-platform" / "market-data-profile.json").read_text(encoding="utf-8"),
            (self.source_app / "local-platform" / "market-data-profile.json").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            LocalPaperAccountProfileStore(
                target_app / "local-platform" / "paper-account-profile.json",
            ).load()["starting_balances_decimal"],
            {"DELTA:BTC-TEST-1": "2500"},
        )
        self.assertFalse((target_app / "operator-auth").exists())
        self.assertFalse((target_app / "exchange-credentials").exists())
        assert_no_restore_in_progress(target_local)

    def test_legacy_archive_without_capital_profile_remains_restorable(self):
        (self.source_app / "local-platform" / "paper-account-profile.json").unlink()
        self.assertEqual(create_backup(self.source_local, self.archive)["file_count"], 5)
        destination = self.root / "legacy-destination"
        destination.mkdir()
        self.assertTrue(restore_backup(destination, self.archive)["restored"])
        self.assertFalse((destination / "QuantEngine" / "local-platform" /
                          "paper-account-profile.json").exists())

    def test_invalid_capital_profile_blocks_backup_without_replacing_evidence(self):
        profile_path = self.source_app / "local-platform" / "paper-account-profile.json"
        original = b'{"invalid":"profile"}\n'
        profile_path.write_bytes(original)
        with self.assertRaisesRegex(LocalPlatformArchiveError, "profile failed validation"):
            create_backup(self.source_local, self.archive)
        self.assertEqual(profile_path.read_bytes(), original)
        self.assertFalse(self.archive.exists())

    def test_dangling_capital_profile_reparse_point_blocks_backup(self):
        profile_path = self.source_app / "local-platform" / "paper-account-profile.json"
        profile_path.unlink()
        real_is_reparse = backup_module._is_reparse

        def is_reparse(path):
            return Path(path) == profile_path or real_is_reparse(path)

        with mock.patch.object(backup_module, "_is_reparse", side_effect=is_reparse):
            with self.assertRaisesRegex(LocalPlatformArchiveError, "not a regular file"):
                create_backup(self.source_local, self.archive)
        self.assertFalse(self.archive.exists())

    def test_conflicting_capital_profile_refuses_restore_before_other_groups(self):
        create_backup(self.source_local, self.archive)
        destination = self.root / "profile-conflict-destination"
        destination.mkdir()
        profile_path = destination / "QuantEngine" / "local-platform" / "paper-account-profile.json"
        profile_store = LocalPaperAccountProfileStore(profile_path)
        profile_store.save("DELTA:BTC-TEST-1", 3000)
        original_profile = profile_path.read_bytes()

        with self.assertRaisesRegex(
                LocalPlatformArchiveError,
                "local-platform/paper-account-profile.json"):
            restore_backup(destination, self.archive)

        self.assertEqual(profile_path.read_bytes(), original_profile)
        self.assertFalse((destination / "QuantEngine" / "paper-lifecycle").exists())
        self.assertFalse((destination / "QuantEngine" / "local-platform" /
                          "restore-in-progress.json").exists())

    def test_backup_refuses_overwrite_and_restore_refuses_conflicting_state(self):
        create_backup(self.source_local, self.archive)
        with self.assertRaises(LocalPlatformArchiveError):
            create_backup(self.source_local, self.archive)
        target_local = self.root / "conflicting-local"
        conflict = target_local / "QuantEngine" / "paper-lifecycle"
        conflict.mkdir(parents=True)
        marker = conflict / "owner-data.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaises(LocalPlatformArchiveError):
            restore_backup(target_local, self.archive)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
        self.assertFalse((target_local / "QuantEngine" / "local-platform" /
                          "restore-in-progress.json").exists())

    def test_backup_refuses_while_launcher_lock_is_held_by_another_process(self):
        ready = self.root / "lock-held.txt"
        code = (
            "from pathlib import Path\n"
            "import sys, time\n"
            "from core.local_platform_backup import _exclusive_platform_lock\n"
            "with _exclusive_platform_lock(Path(sys.argv[1])):\n"
            " Path(sys.argv[2]).write_text('LOCKED')\n"
            " time.sleep(15)\n"
        )
        process = subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(self.source_app), str(ready)],
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(ready.exists(), "child process acquired the shared launcher lock")
            with self.assertRaises(LocalPlatformArchiveError):
                create_backup(self.source_local, self.root / "while-running.qebak")
            self.assertFalse((self.root / "while-running.qebak").exists())
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)

    def test_interrupted_restore_blocks_startup_and_same_archive_resumes(self):
        create_backup(self.source_local, self.archive)
        real_replace = backup_module.os.replace

        def fail_before_research_install(source, destination):
            if Path(source).name == "backtests" and Path(destination).name == "backtests":
                raise OSError("injected install interruption")
            return real_replace(source, destination)

        target_local = self.root / "interrupted-local"
        target_local.mkdir()
        with mock.patch.object(backup_module.os, "replace", side_effect=fail_before_research_install):
            with self.assertRaises(OSError):
                restore_backup(target_local, self.archive)
        with self.assertRaises(LocalPlatformArchiveError):
            assert_no_restore_in_progress(target_local)
        with self.assertRaises(LocalPlatformArchiveError):
            create_backup(target_local, self.root / "blocked-during-restore.qebak")
        resumed = restore_backup(target_local, self.archive)
        self.assertTrue(resumed["restored"])
        self.assertTrue(restore_backup(target_local, self.archive)["restored"])
        assert_no_restore_in_progress(target_local)
        self.assertTrue((target_local / "QuantEngine" / "research" / "backtests" /
                         "diagnostic-backtests.json").is_file())

    def test_tampered_member_fails_hash_verification(self):
        create_backup(self.source_local, self.archive)
        tampered = self.root / "tampered.qebak"
        with zipfile.ZipFile(self.archive, "r") as source, zipfile.ZipFile(tampered, "w") as target:
            for name in source.namelist():
                data = source.read(name)
                if name.endswith("candles.jsonl"):
                    data += b"tamper"
                target.writestr(name, data)
        with self.assertRaises(LocalPlatformArchiveError):
            verify_backup(tampered)

    def test_local_runner_refuses_start_while_restore_marker_exists(self):
        local_app = self.root / "blocked-runner-local"
        marker = local_app / "QuantEngine" / "local-platform" / "restore-in-progress.json"
        marker.parent.mkdir(parents=True)
        marker.write_text('{"archive_sha256":"pending"}', encoding="utf-8")
        environment = dict(os.environ)
        environment["LOCALAPPDATA"] = str(local_app)
        runner = Path(__file__).resolve().parents[1] / "scripts" / "run_local_paper.py"
        result = subprocess.run(
            [sys.executable, "-B", str(runner)], cwd=runner.parents[1],
            env=environment, capture_output=True, text=True, timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Local PAPER startup blocked", result.stderr)
        self.assertIn("restore is incomplete", result.stderr)
        self.assertTrue(marker.is_file())


if __name__ == "__main__":
    unittest.main()


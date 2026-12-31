"""Isolated tests for offline local PAPER administrator recovery semantics."""

from __future__ import annotations

import json
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.paper_trading.operator_auth import (
    LOCAL_ADMIN_RECOVERY_CONFIRMATION,
    PaperOperatorAuth,
    OperatorAuthError,
)
from scripts import recover_local_paper_admin


class LocalAdminRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="qe-local-admin-recovery-test-")
        root = Path(self.temp.name)
        kwargs = {}
        if os.name == "nt":
            from core.paper_trading.operator_acl import (
                current_process_sid, provision_auth_directory,
            )
            sid = current_process_sid()
            directory = root / "protected-auth"
            provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
            path = directory / "operators.sqlite3"
            kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
        else:
            path = root / "operators.sqlite3"
        self.auth = PaperOperatorAuth(path, **kwargs)

    def tearDown(self):
        self.auth.close()
        self.temp.cleanup()

    def test_help_exits_before_interactive_recovery(self):
        output = io.StringIO()
        with redirect_stdout(output), patch("sys.argv", ["recover_local_paper_admin.py", "--help"]):
            with self.assertRaises(SystemExit) as raised:
                recover_local_paper_admin.main()
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("Add a separate local PAPER administrator", output.getvalue())
        self.assertNotIn("Type RECOVER LOCAL PAPER ADMIN", output.getvalue())

    def test_recovery_adds_separate_admin_and_preserves_existing_session(self):
        original_id = self.auth.bootstrap_first_admin(
            "original-admin", "original-password-123"
        )
        token, _principal = self.auth.authenticate(
            "original-admin", "original-password-123"
        )

        recovered_id = self.auth._provision_local_recovery_admin(
            "recovery-admin", "recovery-password-456",
            confirmation=LOCAL_ADMIN_RECOVERY_CONFIRMATION,
        )

        self.assertNotEqual(recovered_id, original_id)
        self.assertEqual(self.auth.authenticate_session(token).operator_id, original_id)
        _new_token, recovered = self.auth.authenticate(
            "recovery-admin", "recovery-password-456"
        )
        self.assertEqual(recovered.operator_id, recovered_id)
        self.assertEqual(recovered.role, "PAPER_ADMIN")
        self.assertEqual(
            self.auth._db.execute("SELECT count(*) FROM operators").fetchone()[0], 2
        )
        event = next(
            row for row in self.auth.audit_events()
            if row["event_type"] == "LOCAL_ADMIN_RECOVERY_PROVISIONED"
        )
        self.assertIsNone(event["operator_id"])
        self.assertEqual(json.loads(event["details_json"]), {
            "source": "offline_local_console", "target_operator_id": recovered_id,
        })

    def test_recovery_refuses_without_typed_confirmation_or_existing_admin(self):
        with self.assertRaisesRegex(OperatorAuthError, "confirmation"):
            self.auth._provision_local_recovery_admin(
                "recovery-admin", "recovery-password-456", confirmation=""
            )
        with self.assertRaisesRegex(OperatorAuthError, "no active administrator"):
            self.auth._provision_local_recovery_admin(
                "recovery-admin", "recovery-password-456",
                confirmation=LOCAL_ADMIN_RECOVERY_CONFIRMATION,
            )
        self.assertEqual(
            self.auth._db.execute("SELECT count(*) FROM operators").fetchone()[0], 0
        )

    @unittest.skipUnless(os.name == "nt", "requires the Windows ACL implementation")
    def test_offline_recovery_creates_verified_prechange_backup_in_isolated_store(self):
        from core.paper_trading.operator_acl import (
            current_process_sid, provision_auth_directory,
        )

        root = Path(self.temp.name) / "isolated-localappdata"
        auth_dir = root / "QuantEngine" / "operator-auth"
        auth_dir.parent.mkdir(parents=True)
        sid = current_process_sid()
        provision_auth_directory(auth_dir, owner_sid=sid, allowed_sids=(sid,))
        db_path = auth_dir / "operators.sqlite3"
        original = PaperOperatorAuth(
            db_path, windows_owner_sid=sid, windows_allowed_sids=(sid,),
        )
        original.bootstrap_first_admin("original-admin", "original-password-123")
        _original_token, original_principal = original.authenticate(
            "original-admin", "original-password-123"
        )
        original_session_id = original_principal.session_id
        original.close()

        with (patch.object(recover_local_paper_admin, "_assert_stopped"),
              patch.dict(os.environ, {"PAPER_OPERATOR_AUTH_DB": str(db_path)})):
            recovered_id, backup = recover_local_paper_admin.recover(
                root, username="recovery-admin",
                password="recovery-password-456",
                confirmation=LOCAL_ADMIN_RECOVERY_CONFIRMATION,
            )

        self.assertTrue(backup.is_file())
        backup_auth = PaperOperatorAuth(
            backup, windows_owner_sid=sid, windows_allowed_sids=(sid,),
        )
        try:
            self.assertEqual(
                backup_auth._db.execute("SELECT count(*) FROM operators").fetchone()[0], 1
            )
            self.assertEqual(
                backup_auth._db.execute("SELECT count(*) FROM auth_events WHERE "
                                         "event_type='LOCAL_ADMIN_RECOVERY_PROVISIONED'")
                .fetchone()[0], 0
            )
        finally:
            backup_auth.close()

        recovered = PaperOperatorAuth(
            db_path, windows_owner_sid=sid, windows_allowed_sids=(sid,),
        )
        try:
            self.assertEqual(
                recovered.authenticate("original-admin", "original-password-123")[1]
                .role,
                "PAPER_ADMIN",
            )
            self.assertEqual(
                recovered.authenticate("recovery-admin", "recovery-password-456")[1]
                .operator_id,
                recovered_id,
            )
            self.assertEqual(
                recovered._db.execute("SELECT count(*) FROM sessions WHERE revoked_at IS NULL")
                .fetchone()[0], 3,
            )
            self.assertIsNone(recovered._db.execute(
                "SELECT revoked_at FROM sessions WHERE session_id=?",
                (original_session_id,),
            ).fetchone()[0])
        finally:
            recovered.close()


if __name__ == "__main__":
    unittest.main()

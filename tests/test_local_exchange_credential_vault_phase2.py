"""Isolated tests for encrypted local exchange credential storage."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.exchanges.local_credential_vault import (
    CredentialVaultError,
    LocalExchangeCredentialVault,
)


class _TestProtector:
    """Test-only key wrapper; production uses the Windows DPAPI wrapper."""

    _PREFIX = b"test-protected:"

    def protect(self, value: bytes) -> bytes:
        return self._PREFIX + value

    def unprotect(self, value: bytes) -> bytes:
        if not value.startswith(self._PREFIX):
            raise ValueError("invalid test key")
        return value[len(self._PREFIX):]


class TestLocalExchangeCredentialVault(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "credentials.sqlite3"
        self.vault = LocalExchangeCredentialVault(
            self.path, protector=_TestProtector(),
        )

    def tearDown(self):
        if self.vault is not None:
            self.vault.close()
        self.temp.cleanup()

    def test_save_load_and_metadata_never_returns_secret_values(self):
        metadata = self.vault.save_delta("PRODUCTION", "read-key-123", "secret-value-456")
        self.assertTrue(metadata["configured"])
        self.assertEqual(metadata["provider_permissions"], "NOT_VERIFIED")
        self.assertNotIn("api_key", metadata)
        self.assertNotIn("api_secret", metadata)
        self.assertEqual(self.vault.load_delta("PRODUCTION"), {
            "api_key": "read-key-123", "api_secret": "secret-value-456",
        })
        database_bytes = self.path.read_bytes()
        self.assertNotIn(b"read-key-123", database_bytes)
        self.assertNotIn(b"secret-value-456", database_bytes)

    def test_environments_are_isolated_and_rotation_replaces_only_one(self):
        self.vault.save_delta("PRODUCTION", "prod-key", "prod-secret")
        self.vault.save_delta("SANDBOX", "sandbox-key", "sandbox-secret")
        self.vault.save_delta("PRODUCTION", "rotated-key", "rotated-secret")
        self.assertEqual(self.vault.load_delta("PRODUCTION")["api_key"], "rotated-key")
        self.assertEqual(self.vault.load_delta("SANDBOX")["api_key"], "sandbox-key")

    def test_delete_removes_only_the_selected_environment(self):
        self.vault.save_delta("PRODUCTION", "prod-key", "prod-secret")
        self.vault.save_delta("SANDBOX", "sandbox-key", "sandbox-secret")
        self.assertTrue(self.vault.delete_delta("PRODUCTION"))
        self.assertFalse(self.vault.delete_delta("PRODUCTION"))
        self.assertIsNone(self.vault.load_delta("PRODUCTION"))
        self.assertEqual(self.vault.load_delta("SANDBOX")["api_key"], "sandbox-key")

    def test_invalid_environment_and_credential_values_fail_closed(self):
        for environment in ("", "UNKNOWN", "LIVE", None):
            with self.subTest(environment=environment):
                with self.assertRaises(CredentialVaultError):
                    self.vault.save_delta(environment, "key", "secret")
        for value in ("", "  ", "bad\nkey", "x" * 1025, None, 4):
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(CredentialVaultError):
                    self.vault.save_delta("PRODUCTION", value, "secret")
        self.assertFalse(self.vault.metadata("PRODUCTION")["configured"])

    def test_ciphertext_tampering_is_rejected(self):
        self.vault.save_delta("PRODUCTION", "read-key", "read-secret")
        self.vault._db.execute(
            "UPDATE exchange_credentials SET encrypted_payload=? "
            "WHERE exchange='DELTA' AND environment='PRODUCTION'", (b"tampered",),
        )
        with self.assertRaises(CredentialVaultError):
            self.vault.load_delta("PRODUCTION")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI and ACL integration only")
    def test_windows_dpapi_and_user_acl_preserve_ciphertext_across_reopen(self):
        self.vault.close()
        self.vault = None
        with tempfile.TemporaryDirectory(prefix="qe-vault-dpapi-") as local_app_data:
            path = Path(local_app_data) / "QuantEngine" / "exchange-credentials" / "credentials.sqlite3"
            with patch.dict(os.environ, {"LOCALAPPDATA": local_app_data}):
                vault = LocalExchangeCredentialVault(path)
                try:
                    vault.save_delta("PRODUCTION", "isolated-key", "isolated-secret")
                finally:
                    vault.close()
                database_bytes = path.read_bytes()
                self.assertNotIn(b"isolated-key", database_bytes)
                self.assertNotIn(b"isolated-secret", database_bytes)
                reopened = LocalExchangeCredentialVault(path)
                try:
                    self.assertEqual(reopened.load_delta("PRODUCTION"), {
                        "api_key": "isolated-key", "api_secret": "isolated-secret",
                    })
                finally:
                    reopened.close()


if __name__ == "__main__":
    unittest.main()

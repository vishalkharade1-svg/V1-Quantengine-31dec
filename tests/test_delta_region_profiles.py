"""Focused tests for explicit Delta endpoint profiles and signed auth checks.

All HTTP is mocked; no real credentials or live endpoints are used.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.exchanges.delta.delta_auth import build_prehash, sign
from core.exchanges.delta.delta_environments import (
    DELTA_GLOBAL_PRODUCTION,
    DELTA_INDIA_PRODUCTION,
    DELTA_TESTNET,
    EnvironmentError,
    resolve_delta_profile,
)
from core.exchanges.local_credential_vault import (
    CredentialVaultError,
    LocalExchangeCredentialVault,
)
from core.monitoring.workstation_application_api import (
    _delta_credential_auth_check,
    _sanitized_delta_auth_status,
)


class _TestProtector:
    _PREFIX = b"test-protected:"

    def protect(self, value: bytes) -> bytes:
        return self._PREFIX + value

    def unprotect(self, value: bytes) -> bytes:
        if not value.startswith(self._PREFIX):
            raise ValueError("invalid test key")
        return value[len(self._PREFIX):]


class _FakeVault:
    def __init__(self, stored=None):
        self.stored = stored or {}

    def load_delta(self, environment):
        value = self.stored.get(environment)
        if value is None:
            return None
        return {"api_key": value[0], "api_secret": value[1]}

    def metadata(self, environment):
        return {
            "environment": environment,
            "configured": environment in self.stored,
            "provider_permissions": "NOT_VERIFIED",
        }


class _FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


class _FakeHTTPError(Exception):
    def __init__(self, status_code, body):
        super().__init__("fake http error")
        self.response = _FakeResponse(status_code, body)


class _FakeSignedREST:
    instances = []
    scenario = "success"

    def __init__(self, api_key="", api_secret="", base_url=None, **kwargs):
        self.base_url = base_url
        self.calls = []
        _FakeSignedREST.instances.append(self)

    def get_with_policy(self, path, params=None, **kwargs):
        self.calls.append(path)
        scenario = _FakeSignedREST.scenario
        if scenario == "success":
            return ({"success": True, "result": {}}, 0, 200)
        if scenario == "wallet_success":
            return ({"success": True, "result": [
                {"asset_symbol": "USD", "balance": "10.5"},
            ]}, 0, 200)
        if scenario == "invalid_key":
            raise _FakeHTTPError(401, {"success": False,
                                       "error": {"code": "invalid_api_key"}})
        if scenario == "signature_mismatch":
            raise _FakeHTTPError(401, {"success": False,
                                       "error": {"code": "Signature Mismatch"}})
        if scenario == "expired":
            raise _FakeHTTPError(401, {"error": "SignatureExpired",
                                       "message": "your signature has expired"})
        if scenario == "forbidden":
            raise _FakeHTTPError(403, {"error": "UnauthorizedApiAccess",
                                       "message": "Api Key not authorised to access this endpoint"})
        if scenario == "rate":
            raise _FakeHTTPError(429, {"success": False,
                                       "error": {"code": "rate_limit_exceeded"}})
        if scenario == "network":
            raise ConnectionError("refused")
        raise AssertionError(scenario)


class TestDeltaProfiles(unittest.TestCase):
    def test_profile_routing_exact_hosts(self):
        india = resolve_delta_profile("DELTA_INDIA_PRODUCTION")
        self.assertEqual(india["rest_url"], "https://api.india.delta.exchange")
        self.assertEqual(india["storage_environment"], "DELTA_INDIA_PRODUCTION")
        self.assertEqual(india["ws_public_url"],
                         "wss://public-socket.india.delta.exchange")

        glob = resolve_delta_profile("DELTA_GLOBAL_PRODUCTION")
        self.assertEqual(glob["rest_url"], "https://api.delta.exchange")
        self.assertEqual(glob["storage_environment"], "PRODUCTION")

        testnet = resolve_delta_profile("DELTA_TESTNET")
        self.assertEqual(testnet["rest_url"], "https://cdn-ind.testnet.deltaex.org")
        self.assertEqual(testnet["storage_environment"], "DELTA_TESTNET")

    def test_legacy_aliases_and_unknown_fail_closed(self):
        self.assertEqual(resolve_delta_profile("PRODUCTION")["profile_id"],
                         DELTA_GLOBAL_PRODUCTION)
        self.assertEqual(resolve_delta_profile("SANDBOX")["profile_id"],
                         "LEGACY_SANDBOX")
        with self.assertRaises(EnvironmentError):
            resolve_delta_profile("DELTA_MARS")
        with self.assertRaises(EnvironmentError):
            resolve_delta_profile(None)

    def test_signature_construction_matches_manual_hmac(self):
        # Official docs algorithm: signature_data =
        # method + timestamp + path + query_string + payload, HMAC-SHA256 hex.
        # (The docs page's printed sample digest does not reproduce from its
        # stated inputs, so this pins construction against stdlib HMAC.)
        import hashlib, hmac
        secret = "7b6f39dcf660ec1c7c664f612c60410a2bd0c258416b498bf0311f94228f"
        expected = hmac.new(
            secret.encode(),
            b"GET1542110948/v2/orders?product_id=1&state=open",
            hashlib.sha256).hexdigest()
        prehash = build_prehash("GET", "1542110948",
                                "/v2/orders?product_id=1&state=open", "")
        self.assertEqual(prehash,
                         "GET1542110948/v2/orders?product_id=1&state=open")
        self.assertEqual(sign(secret, prehash), expected)

    def test_sanitized_status_mapping(self):
        self.assertEqual(_sanitized_delta_auth_status("INVALID_API_KEY", 401),
                         "INVALID_API_KEY")
        self.assertEqual(_sanitized_delta_auth_status("TIMESTAMP_ERROR", 401),
                         "INVALID_SIGNATURE")
        self.assertEqual(_sanitized_delta_auth_status("PERMISSION_DENIED", 403),
                         "PERMISSION_DENIED")
        self.assertEqual(_sanitized_delta_auth_status("AUTHENTICATION_FAILED", 429),
                         "RATE_LIMITED")
        self.assertEqual(_sanitized_delta_auth_status("AUTHENTICATION_FAILED", None),
                         "NETWORK_ERROR")
        self.assertEqual(_sanitized_delta_auth_status("AUTHENTICATION_FAILED", 500),
                         "UNKNOWN_PROVIDER_ERROR")


class TestDeltaAuthCheckRouting(unittest.TestCase):
    def setUp(self):
        _FakeSignedREST.instances = []
        _FakeSignedREST.scenario = "success"

    def _check(self, vault, environment):
        with patch("core.exchanges.delta.delta_auth.DeltaSignedREST",
                   _FakeSignedREST):
            return _delta_credential_auth_check(vault, environment)

    def test_india_key_routed_to_india_endpoint(self):
        vault = _FakeVault({"DELTA_INDIA_PRODUCTION": ("india-key", "india-secret")})
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "AUTHENTICATED")
        self.assertEqual(result["endpoint_host"], "api.india.delta.exchange")
        self.assertEqual(_FakeSignedREST.instances[0].base_url,
                         "https://api.india.delta.exchange")
        self.assertEqual(_FakeSignedREST.instances[0].calls,
                         ["/v2/users/trading_preferences"])

    def test_global_key_routed_to_global_endpoint(self):
        vault = _FakeVault({"PRODUCTION": ("global-key", "global-secret")})
        result = self._check(vault, "DELTA_GLOBAL_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "AUTHENTICATED")
        self.assertEqual(_FakeSignedREST.instances[0].base_url,
                         "https://api.delta.exchange")
        legacy = self._check(vault, "PRODUCTION")
        self.assertEqual(legacy["credential_authentication"], "AUTHENTICATED")

    def test_testnet_key_routed_to_testnet_endpoint(self):
        vault = _FakeVault({"DELTA_TESTNET": ("demo-key", "demo-secret")})
        result = self._check(vault, "DELTA_TESTNET")
        self.assertEqual(result["credential_authentication"], "AUTHENTICATED")
        self.assertEqual(_FakeSignedREST.instances[0].base_url,
                         "https://cdn-ind.testnet.deltaex.org")

    def test_wrong_region_credential_rejected_without_http(self):
        vault = _FakeVault({"PRODUCTION": ("global-key", "global-secret")})
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "WRONG_ENVIRONMENT")
        self.assertEqual(_FakeSignedREST.instances, [])

    def test_no_credential_anywhere_is_not_configured(self):
        result = self._check(_FakeVault(), "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "NOT_CONFIGURED")
        self.assertEqual(_FakeSignedREST.instances, [])

    def test_invalid_key_and_signature_distinguished(self):
        vault = _FakeVault({"DELTA_INDIA_PRODUCTION": ("k", "s")})
        _FakeSignedREST.scenario = "invalid_key"
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "INVALID_API_KEY")
        self.assertEqual(result["provider_permissions"], "NOT_VERIFIED")

        _FakeSignedREST.scenario = "signature_mismatch"
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "INVALID_SIGNATURE")

        _FakeSignedREST.scenario = "expired"
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "INVALID_SIGNATURE")

    def test_permission_rate_and_network_statuses(self):
        vault = _FakeVault({"DELTA_INDIA_PRODUCTION": ("k", "s")})
        _FakeSignedREST.scenario = "forbidden"
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "PERMISSION_DENIED")

        _FakeSignedREST.scenario = "rate"
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "RATE_LIMITED")

        _FakeSignedREST.scenario = "network"
        result = self._check(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["credential_authentication"], "NETWORK_ERROR")


class TestVaultRegionalEnvironments(unittest.TestCase):
    def test_india_and_testnet_storage_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = LocalExchangeCredentialVault(
                Path(directory) / "credentials.sqlite3",
                protector=_TestProtector())
            try:
                vault.save_delta("DELTA_INDIA_PRODUCTION", "india-key", "india-secret")
                vault.save_delta("DELTA_TESTNET", "demo-key", "demo-secret")
                self.assertEqual(
                    vault.load_delta("DELTA_INDIA_PRODUCTION")["api_key"], "india-key")
                self.assertEqual(
                    vault.load_delta("DELTA_TESTNET")["api_secret"], "demo-secret")
                self.assertTrue(vault.metadata("DELTA_INDIA_PRODUCTION")["configured"])
                with self.assertRaises(CredentialVaultError):
                    vault.save_delta("DELTA_MARS", "k", "s")
            finally:
                vault.close()


if __name__ == "__main__":
    unittest.main()

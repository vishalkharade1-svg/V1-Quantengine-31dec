"""API contract tests for local-only Delta credential management."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.monitoring.workstation_application_api import (
    API_PREFIX,
    WorkstationApplicationApiServer,
    _delta_credential_auth_check,
    _delta_public_candle_check,
)
from core.local_market_data_profile import LocalMarketDataProfileStore
from core.paper_trading.operator_auth import ROLE_ADMIN, ROLE_RESOLVER, PaperOperatorAuth


def _auth_store(root: Path):
    path = root / "operator-auth.sqlite3"
    kwargs = {}
    if os.name == "nt":
        from core.paper_trading.operator_acl import current_process_sid, provision_auth_directory
        sid = current_process_sid()
        directory = root / "protected-auth"
        provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
        path = directory / "operator-auth.sqlite3"
        kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
    return PaperOperatorAuth(path, **kwargs)


class _Engine:
    _runtimes = {}


class _Lifecycle:
    pass


class _Vault:
    def __init__(self):
        self.values = {}

    def metadata(self, environment):
        value = self.values.get(environment)
        return {"exchange": "DELTA", "environment": environment,
                "configured": value is not None,
                "provider_permissions": "NOT_VERIFIED"}

    def save_delta(self, environment, api_key, api_secret):
        if environment not in {"PRODUCTION", "SANDBOX"}:
            raise ValueError("unsupported")
        self.values[environment] = (api_key, api_secret)
        return self.metadata(environment)

    def delete_delta(self, environment):
        return self.values.pop(environment, None) is not None

    def load_delta(self, environment):
        value = self.values.get(environment)
        if value is None:
            return None
        return {"api_key": value[0], "api_secret": value[1]}


class TestExchangeWorkstationPhase2(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.auth = _auth_store(root)
        self.auth.bootstrap_first_admin("exchange-admin", "good-password-12345")
        self.admin_token, _ = self.auth.authenticate("exchange-admin", "good-password-12345")
        principal = self.auth.authenticate_session(self.admin_token)
        self.auth.provision_operator(principal, "exchange-reader", "reader-password-12345",
                                     role=ROLE_RESOLVER)
        self.reader_token, _ = self.auth.authenticate("exchange-reader", "reader-password-12345")
        self.vault = _Vault()
        self.test_calls = []
        self.credential_test_calls = []
        self.candle_calls = []

        def public_tester(environment):
            self.test_calls.append(environment)
            return {"environment": environment, "endpoint_host": "api.delta.exchange",
                    "public_api_state": "REACHABLE", "http_status": 200,
                    "retry_count": 0, "credential_authentication": "NOT_TESTED",
                    "provider_permissions": "NOT_VERIFIED",
                    "api_secret": "must-not-escape"}

        def candle_tester(symbol):
            self.candle_calls.append(symbol)
            return {
                "symbol": symbol, "resolution": "1m",
                "endpoint_host": "api.delta.exchange",
                "public_api_state": "REACHABLE", "candle_state": "ROWS_AVAILABLE",
                "row_count": 2, "valid_ohlc_rows": 2, "invalid_ohlc_rows": 0,
                "timestamps_ordered": True, "duplicate_timestamps": False,
                "internal_gap_intervals": 0,
                "latest_timestamp": 1_700_000_060, "credentials_used": False,
                "candle_finality": "NOT_ESTABLISHED",
                "provider_permissions": "NOT_VERIFIED",
                "api_secret": "must-not-escape",
            }

        def credential_tester(environment):
            self.credential_test_calls.append(environment)
            return {
                "environment": environment,
                "endpoint_host": "api.delta.exchange",
                "credential_authentication": "AUTHENTICATED",
                "read_only_check": "GET_TRADING_PREFERENCES",
                "http_status": 200,
                "retry_count": 0,
                "profile": {"email": "must-not-escape@example.invalid"},
                "api_secret": "must-not-escape",
                "provider_permissions": "VERIFIED",
            }

        self.origin = "http://127.0.0.1:8788"
        self.server = WorkstationApplicationApiServer(
            _Engine(), _Lifecycle(), self.auth, port=0, ui_origin=self.origin,
            allow_initial_admin_setup=True, credential_vault=self.vault,
            delta_connection_tester=public_tester,
            delta_credential_tester=credential_tester,
            delta_candle_tester=candle_tester,
            market_data_profile_store=LocalMarketDataProfileStore(
                root / "market-data-profile.json"
            ),
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)

    def tearDown(self):
        self.server.shutdown()
        self.auth.close()
        self.temp.cleanup()

    def test_credential_auth_check_uses_one_signed_read_and_discards_preferences(self):
        vault = _Vault()
        vault.save_delta("PRODUCTION", "test-key", "test-secret")
        calls = []

        class _Transport:
            def close(self):
                calls.append(("close",))

        class _Rest:
            def __init__(self, *, api_key, api_secret, base_url):
                calls.append(("init", api_key, api_secret, base_url))
                self.client = _Transport()

            def get_with_policy(self, path, **kwargs):
                calls.append(("get", path, kwargs))
                return ({"success": True, "result": {"email": "private@example.invalid"}}, 0, 200)

        with patch("core.exchanges.delta.delta_auth.DeltaSignedREST", _Rest):
            result = _delta_credential_auth_check(vault, "PRODUCTION")
        self.assertEqual(result["credential_authentication"], "AUTHENTICATED")
        self.assertEqual(result["read_only_check"], "GET_TRADING_PREFERENCES")
        self.assertEqual(result["provider_permissions"], "NOT_VERIFIED")
        self.assertNotIn("private@example.invalid", json.dumps(result))
        self.assertEqual(calls[1][1], "/v2/users/trading_preferences")
        self.assertEqual(calls[1][2], {"timeout_seconds": 8, "retry_budget": 0})
        self.assertEqual([call[1] for call in calls if call[0] == "get"],
                         ["/v2/users/trading_preferences"])
        self.assertEqual(calls[0][3], "https://api.delta.exchange")
        self.assertEqual(calls[-1], ("close",))

    def test_credential_auth_check_uses_selected_sandbox_endpoint(self):
        vault = _Vault()
        vault.save_delta("SANDBOX", "test-key", "test-secret")

        class _Transport:
            def close(self):
                return None

        class _Rest:
            def __init__(self, *, api_key, api_secret, base_url):
                self.base_url = base_url
                self.client = _Transport()

            def get_with_policy(self, path, **kwargs):
                self.path = path
                self.kwargs = kwargs
                return ({"success": True, "result": {"id": 1}}, 0, 200)

        with patch("core.exchanges.delta.delta_auth.DeltaSignedREST", _Rest):
            result = _delta_credential_auth_check(vault, "SANDBOX")
        self.assertEqual(result["environment"], "SANDBOX")
        self.assertEqual(result["endpoint_host"], "testnet-api.delta.exchange")
        self.assertEqual(result["credential_authentication"], "AUTHENTICATED")
        self.assertEqual(result["provider_permissions"], "NOT_VERIFIED")

    def test_credential_auth_check_does_not_construct_client_without_saved_key(self):
        class _NoCredentialVault:
            @staticmethod
            def load_delta(_environment):
                return None

        with patch("core.exchanges.delta.delta_auth.DeltaSignedREST") as rest:
            result = _delta_credential_auth_check(_NoCredentialVault(), "PRODUCTION")
        self.assertEqual(result["credential_authentication"], "NOT_CONFIGURED")
        rest.assert_not_called()

    def _request(self, route, *, method="GET", token=None, body=None):
        headers = {"Origin": self.origin}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = None if body is None else json.dumps(body).encode("utf-8")
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self.base + route, data=data, headers=headers, method=method)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_admin_can_save_and_delete_without_secret_in_response(self):
        status, payload = self._request(
            "/exchanges/delta/credentials/save", method="POST", token=self.admin_token,
            body={"environment": "PRODUCTION", "api_key": "fake-key-value",
                  "api_secret": "fake-secret-value", "read_only_confirmed": True,
                  "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertNotIn("fake-key-value", json.dumps(payload))
        self.assertNotIn("fake-secret-value", json.dumps(payload))
        self.assertEqual(payload["data"]["credential"]["provider_permissions"], "NOT_VERIFIED")
        events = self.auth.audit_events()
        self.assertTrue(any(event["event_type"] == "PAPER_LOCAL_DELTA_CREDENTIAL_SAVE_REQUEST"
                            for event in events))
        self.assertNotIn("fake-secret-value", json.dumps(events))

        status, payload = self._request(
            "/exchanges/delta/credentials/delete", method="POST", token=self.admin_token,
            body={"environment": "PRODUCTION", "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["data"]["deleted"])
        self.assertFalse(payload["data"]["credential"]["configured"])

    def test_missing_attestation_and_non_admin_are_rejected(self):
        body = {"environment": "PRODUCTION", "api_key": "fake-key",
                "api_secret": "fake-secret", "confirm": True}
        status, _ = self._request("/exchanges/delta/credentials/save", method="POST",
                                  token=self.admin_token, body=body)
        self.assertEqual(status, 400)
        status, _ = self._request(
            "/exchanges/delta/credentials/save", method="POST", token=self.reader_token,
            body={**body, "read_only_confirmed": True},
        )
        self.assertEqual(status, 403)
        self.assertFalse(self.vault.values)

    def test_public_connectivity_result_is_separate_from_key_and_permission_status(self):
        status, payload = self._request(
            "/exchanges/delta/public-test", method="POST", token=self.admin_token,
            body={"environment": "PRODUCTION", "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.test_calls, ["PRODUCTION"])
        data = payload["data"]
        self.assertEqual(data["public_api_state"], "REACHABLE")
        self.assertEqual(data["credential_authentication"], "NOT_TESTED")
        self.assertEqual(data["provider_permissions"], "NOT_VERIFIED")
        self.assertNotIn("api_secret", data)

    def test_public_connectivity_check_does_not_require_credential_vault(self):
        calls = []

        def public_tester(environment):
            calls.append(environment)
            return {"environment": environment, "public_api_state": "REACHABLE",
                    "endpoint_host": "api.delta.exchange", "http_status": 200,
                    "credential_authentication": "NOT_TESTED",
                    "provider_permissions": "NOT_VERIFIED"}

        server = WorkstationApplicationApiServer(
            _Engine(), _Lifecycle(), self.auth, port=0, ui_origin=self.origin,
            allow_initial_admin_setup=True, credential_vault=None,
            delta_connection_tester=public_tester,
        )
        server.serve_forever_threaded()
        try:
            base = "http://127.0.0.1:%d%s" % (server.port, API_PREFIX)

            def request(route, body, token=None):
                payload = json.dumps(body).encode("utf-8")
                req = Request(
                    base + route, data=payload, method="POST",
                    headers={"Origin": self.origin,
                             "Authorization": "Bearer " + (token or self.admin_token),
                             "Content-Type": "application/json"},
                )
                try:
                    response = urlopen(req, timeout=5)
                except HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode("utf-8"))
                with response:
                    return response.status, json.loads(response.read().decode("utf-8"))

            status, payload = request(
                "/exchanges/delta/public-test",
                {"environment": "PRODUCTION", "confirm": True},
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["public_api_state"], "REACHABLE")
            self.assertEqual(payload["data"]["credential_authentication"], "NOT_TESTED")
            self.assertEqual(payload["data"]["provider_permissions"], "NOT_VERIFIED")
            self.assertEqual(calls, ["PRODUCTION"])

            status, _ = request(
                "/exchanges/delta/public-test",
                {"environment": "OTHER", "confirm": True},
            )
            self.assertEqual(status, 400)
            status, _ = request(
                "/exchanges/delta/public-test",
                {"environment": "PRODUCTION", "confirm": True},
                token=self.reader_token,
            )
            self.assertEqual(status, 403)
            self.assertEqual(calls, ["PRODUCTION"])

            status, _ = request(
                "/exchanges/delta/credentials/test",
                {"environment": "PRODUCTION", "confirm": True},
            )
            self.assertEqual(status, 403)
            self.assertEqual(calls, ["PRODUCTION"])
        finally:
            server.shutdown()

    def test_saved_credential_check_is_authenticated_read_only_and_redacted(self):
        self.vault.save_delta("PRODUCTION", "fake-key-value", "fake-secret-value")
        status, payload = self._request(
            "/exchanges/delta/credentials/test", method="POST",
            token=self.admin_token,
            body={"environment": "PRODUCTION", "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.credential_test_calls, ["PRODUCTION"])
        data = payload["data"]
        self.assertEqual(data["credential_authentication"], "AUTHENTICATED")
        self.assertEqual(data["read_only_check"], "GET_TRADING_PREFERENCES")
        self.assertEqual(data["provider_permissions"], "NOT_VERIFIED")
        self.assertNotIn("fake-key-value", json.dumps(payload))
        self.assertNotIn("fake-secret-value", json.dumps(payload))
        self.assertNotIn("must-not-escape", json.dumps(payload))
        self.assertNotIn("example.invalid", json.dumps(payload))
        self.assertTrue(any(event["event_type"] ==
                            "PAPER_LOCAL_DELTA_CREDENTIAL_TEST_REQUEST"
                            for event in self.auth.audit_events()))

        status, _ = self._request(
            "/exchanges/delta/credentials/test", method="POST",
            token=self.reader_token,
            body={"environment": "PRODUCTION", "confirm": True},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.credential_test_calls, ["PRODUCTION"])

    def test_saved_credential_check_rejects_invalid_environment(self):
        status, _ = self._request(
            "/exchanges/delta/credentials/test", method="POST",
            token=self.admin_token,
            body={"environment": "OTHER", "confirm": True},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.credential_test_calls, [])

    def test_admin_public_candle_check_is_bounded_redacted_and_diagnostic_only(self):
        status, payload = self._request(
            "/market-data/public-candle-check", method="POST",
            token=self.admin_token,
            body={"symbol": "btcusdt", "confirm": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.candle_calls, ["BTCUSDT"])
        data = payload["data"]
        self.assertEqual(data["symbol"], "BTCUSDT")
        self.assertEqual(data["resolution"], "1m")
        self.assertEqual(data["candle_state"], "ROWS_AVAILABLE")
        self.assertEqual(data["row_count"], 2)
        self.assertEqual(data["internal_gap_intervals"], 0)
        self.assertEqual(data["credentials_used"], False)
        self.assertEqual(data["candle_finality"], "NOT_ESTABLISHED")
        self.assertEqual(data["provider_permissions"], "NOT_VERIFIED")
        self.assertEqual(payload["verification_state"], "DIAGNOSTIC_ONLY")
        self.assertNotIn("api_secret", json.dumps(payload))
        self.assertTrue(any(event["event_type"] ==
                            "PAPER_LOCAL_PUBLIC_CANDLE_CHECK_REQUEST"
                            for event in self.auth.audit_events()))

    def test_public_candle_check_rejects_invalid_input_and_read_only_role(self):
        status, _ = self._request(
            "/market-data/public-candle-check", method="POST",
            token=self.admin_token,
            body={"symbol": "BTCUSDT;https://example.invalid", "confirm": True},
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.candle_calls, [])
        status, _ = self._request(
            "/market-data/public-candle-check", method="POST",
            token=self.reader_token,
            body={"symbol": "BTCUSDT", "confirm": True},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.candle_calls, [])

    def test_capability_snapshot_reflects_admin_scope_without_granting_reader_access(self):
        status, admin_payload = self._request(
            "/capabilities", token=self.admin_token,
        )
        self.assertEqual(status, 200)
        admin_rows = admin_payload["data"]["data"]
        admin_vault = next(row for row in admin_rows
                           if row["name"] == "Local Delta credential vault")
        self.assertEqual(admin_vault["status"], "IMPLEMENTED_LIMITED")

        status, reader_payload = self._request(
            "/capabilities", token=self.reader_token,
        )
        self.assertEqual(status, 200)
        reader_rows = reader_payload["data"]["data"]
        reader_vault = next(row for row in reader_rows
                            if row["name"] == "Local Delta credential vault")
        self.assertEqual(reader_vault["status"], "BLOCKED")

    def test_credentials_route_is_absent_outside_local_development(self):
        with self.assertRaises(ValueError):
            WorkstationApplicationApiServer(
                _Engine(), _Lifecycle(), self.auth, port=0, ui_origin=self.origin,
                credential_vault=self.vault,
            )

    def test_public_candle_helper_validates_shape_and_closes_public_client(self):
        class _Client:
            closed = False

            def close(self):
                self.closed = True

        class _Rest:
            BASE_URL = "https://api.delta.exchange"

            def __init__(self, *, max_retries):
                self.max_retries = max_retries
                self.client = _Client()
                self.calls = []

            def get(self, endpoint, *, params, headers=None):
                self.calls.append((endpoint, dict(params), headers))
                return {"result": [
                    {"time": 1_700_000_100, "open": "11", "high": "13",
                     "low": "10", "close": "12"},
                    {"time": 1_700_000_040, "open": "10", "high": "12",
                     "low": "9", "close": "11"},
                    {"time": 1_700_000_220, "open": "11", "high": "9",
                     "low": "10", "close": "12"},
                ]}

        rest_holder = []

        def _make_rest(*, max_retries):
            rest = _Rest(max_retries=max_retries)
            rest_holder.append(rest)
            return rest

        with patch("core.exchanges.delta.delta_rest.DeltaREST",
                   side_effect=_make_rest) as rest_factory:
            rest_factory.BASE_URL = _Rest.BASE_URL
            result = _delta_public_candle_check("BTCUSDT")

        rest_factory.assert_called_once_with(max_retries=0)
        rest = rest_holder[0]
        self.assertEqual(len(rest.calls), 1)
        self.assertEqual(rest.calls[0][0], "/v2/history/candles")
        self.assertEqual(rest.calls[0][1]["symbol"], "BTCUSDT")
        self.assertEqual(result["public_api_state"], "REACHABLE")
        self.assertEqual(result["row_count"], 3)
        self.assertEqual(result["valid_ohlc_rows"], 2)
        self.assertEqual(result["invalid_ohlc_rows"], 1)
        self.assertFalse(result["timestamps_ordered"])
        self.assertFalse(result["duplicate_timestamps"])
        self.assertEqual(result["internal_gap_intervals"], 1)
        self.assertEqual(result["candle_finality"], "NOT_ESTABLISHED")
        self.assertFalse(result["credentials_used"])
        self.assertTrue(rest.client.closed)


if __name__ == "__main__":
    unittest.main()

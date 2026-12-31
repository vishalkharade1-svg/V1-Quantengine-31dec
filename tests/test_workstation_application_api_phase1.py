"""Focused tests for the separate authenticated workstation application API."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from core.monitoring.workstation_application_api import (
    API_PREFIX,
    WorkstationApplicationApiServer,
    _delta_wallet_balance_snapshot,
    _local_runtime_source_freshness,
)
from core.paper_trading.operator_auth import (
    ROLE_ADMIN,
    ROLE_RESOLVER,
    PaperOperatorAuth,
)
from core.local_market_data_profile import LocalMarketDataProfileStore
from core.local_paper_account_profile import LocalPaperAccountProfileStore


def _auth_store(root: Path):
    path = root / "operator-auth.sqlite3"
    kwargs = {}
    if os.name == "nt":
        from core.paper_trading.operator_acl import (
            current_process_sid,
            provision_auth_directory,
        )
        sid = current_process_sid()
        directory = root / "operator-auth-protected"
        provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
        path = directory / "operator-auth.sqlite3"
        kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
    return PaperOperatorAuth(path, **kwargs)


class _Engine:
    _runtimes = {}
    runtimes = {}
    _instruments = {}
    subscriptions = None
    refresh_scheduler = None
    started = False
    timeframe = "1m"
    universe_mode = "explicit"

    def statuses(self):
        return {}


class _Lifecycle:
    def health(self):
        return {"lifecycle_state": "STOPPED", "engine_started": False}


class TestWorkstationApplicationApi(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.auth = _auth_store(Path(self.temp.name))
        self.admin_id = self.auth.bootstrap_first_admin(
            "workstation-admin", "adequate-password-123"
        )
        self.admin_token, _ = self.auth.authenticate(
            "workstation-admin", "adequate-password-123"
        )
        self.resolver_id = self.auth.provision_operator(
            self.auth.authenticate_session(self.admin_token),
            "workstation-reader", "another-password-123", role=ROLE_RESOLVER,
        )
        self.resolver_token, _ = self.auth.authenticate(
            "workstation-reader", "another-password-123"
        )
        self.ui_origin = "http://127.0.0.1:8788"
        self.engine = _Engine()
        self.server = WorkstationApplicationApiServer(
            self.engine, _Lifecycle(), self.auth, port=0,
            ui_origin=self.ui_origin,
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)

    def tearDown(self):
        self.server.shutdown()
        self.auth.close()
        self.temp.cleanup()

    def _request(self, route, *, method="GET", token=None, body=None,
                 origin=None, content_type="application/json"):
        headers = {}
        if token:
            headers["Authorization"] = "Bearer " + token
        if origin is not None:
            headers["Origin"] = origin
        data = None if body is None else json.dumps(body).encode("utf-8")
        if data is not None and content_type:
            headers["Content-Type"] = content_type
        request = Request(self.base + route, data=data,
                          headers=headers, method=method)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8")), exc.headers
        with response:
            payload = json.loads(response.read().decode("utf-8")) if response.status != 204 else {}
            return response.status, payload, response.headers

    def _login(self, username="workstation-admin", password="adequate-password-123"):
        status, payload, _headers = self._request(
            "/session/login", method="POST",
            body={"username": username, "password": password},
            origin=self.ui_origin,
        )
        self.assertEqual(status, 200)
        return payload["data"]["session_token"]

    def test_local_runtime_freshness_fails_closed_without_matching_launch_record(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {"LOCALAPPDATA": directory}):
            result = _local_runtime_source_freshness()
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason"], "FileNotFoundError")

    def test_delta_wallet_snapshot_is_bounded_allowlisted_and_closes_transport(self):
        class Vault:
            def load_delta(self, environment):
                self.environment = environment
                return {"api_key": "test-key", "api_secret": "test-secret"}

        class Transport:
            closed = False

            def close(self):
                self.closed = True

        transport = Transport()

        class Client:
            def __init__(self, **kwargs):
                self.client = transport

            def get_with_policy(self, path, **kwargs):
                self.request = (path, kwargs)
                return ({"success": True, "result": [{
                    "asset_symbol": "USDT", "asset_id": 5,
                    "balance": "100.00", "available_balance": "90.00",
                    "position_margin": "10.00", "private_email": "must-not-leak",
                    "unrealized_pnl": float("inf"),
                }]}, 0, 200)

        with patch("core.exchanges.delta.delta_auth.DeltaSignedREST", Client):
            vault = Vault()
            result = _delta_wallet_balance_snapshot(vault, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(vault.environment, "DELTA_INDIA_PRODUCTION")
        self.assertEqual(result["status"], "AVAILABLE")
        self.assertEqual(result["read_only_operation"], "GET_WALLET_BALANCES")
        self.assertEqual(result["provider_permissions"], "NOT_VERIFIED")
        self.assertEqual(result["balances"], [{
            "asset_symbol": "USDT", "asset_id": 5,
            "balance": "100.00", "available_balance": "90.00",
            "position_margin": "10.00",
        }])
        self.assertTrue(transport.closed)

    def test_delta_wallet_account_read_is_authenticated_and_unavailable_to_non_admin(self):
        self.server.shutdown()
        self.server = WorkstationApplicationApiServer(
            self.engine, _Lifecycle(), self.auth, port=0,
            ui_origin=self.ui_origin, allow_initial_admin_setup=True,
            credential_vault=object(),
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)
        token = self._login()
        expected = {"environment": "DELTA_INDIA_PRODUCTION", "profile_id": "DELTA_INDIA_PRODUCTION",
                    "endpoint_host": "api.india.delta.exchange", "status": "AVAILABLE",
                    "read_only_operation": "GET_WALLET_BALANCES",
                    "provider_permissions": "NOT_VERIFIED", "balances": []}
        with patch("core.monitoring.workstation_application_api._delta_wallet_balance_snapshot",
                   return_value=expected) as reader:
            status, payload, _ = self._request(
                "/exchanges/delta/account/read", method="POST", token=token,
                body={"environment": "DELTA_INDIA_PRODUCTION", "confirm": True},
                origin=self.ui_origin,
            )
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"], expected)
        reader.assert_called_once()

        status, denied, _ = self._request(
            "/exchanges/delta/account/read", method="POST", token=token,
            body={"environment": "DELTA_INDIA_PRODUCTION", "confirm": False},
            origin=self.ui_origin,
        )
        self.assertEqual(status, 400)
        self.assertEqual(denied["data"]["error"], "invalid_account_read_request")

        status, denied, _ = self._request(
            "/exchanges/delta/account/read", method="POST",
            token=self.resolver_token,
            body={"environment": "DELTA_INDIA_PRODUCTION", "confirm": True},
            origin=self.ui_origin,
        )
        self.assertEqual(status, 403)
        self.assertEqual(denied["data"]["error"], "operation_unavailable")

    def test_local_runtime_freshness_rejects_record_for_another_process(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {"LOCALAPPDATA": directory}):
            instance_dir = Path(directory) / "QuantEngine" / "local-platform"
            instance_dir.mkdir(parents=True)
            (instance_dir / "instance.json").write_text(json.dumps({
                "pid": os.getpid() + 1,
                "repo_root": str(Path(__file__).resolve().parents[1]),
                "started_at_unix": 1.0,
                "started_at_utc": "1970-01-01T00:00:01+00:00",
            }), encoding="utf-8")
            result = _local_runtime_source_freshness()
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason"], "ValueError")

    def test_local_runtime_freshness_reports_restart_when_source_is_newer(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {"LOCALAPPDATA": directory}):
            instance_dir = Path(directory) / "QuantEngine" / "local-platform"
            instance_dir.mkdir(parents=True)
            (instance_dir / "instance.json").write_text(json.dumps({
                "pid": os.getpid(),
                "repo_root": str(Path(__file__).resolve().parents[1]),
                "started_at_unix": 1.0,
                "started_at_utc": "1970-01-01T00:00:01+00:00",
            }), encoding="utf-8")
            result = _local_runtime_source_freshness()
        self.assertEqual(result["status"], "RESTART_REQUIRED")
        self.assertIn("core/monitoring/dashboard.html", result["changed_files"])

    def test_local_runtime_freshness_reports_current_when_files_postdate_launch(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, {"LOCALAPPDATA": directory}):
            instance_dir = Path(directory) / "QuantEngine" / "local-platform"
            instance_dir.mkdir(parents=True)
            started = time.time()
            (instance_dir / "instance.json").write_text(json.dumps({
                "pid": os.getpid(),
                "repo_root": str(Path(__file__).resolve().parents[1]),
                "started_at_unix": started,
                "started_at_utc": "test",
            }), encoding="utf-8")
            result = _local_runtime_source_freshness()
        self.assertEqual(result["status"], "CURRENT")
        self.assertEqual(result["changed_files"], [])

    def test_unauthenticated_and_expired_or_revoked_sessions_are_denied(self):
        status, payload, _ = self._request("/session", origin=self.ui_origin)
        self.assertEqual(status, 401)
        self.assertEqual(payload["data"]["error"], "authentication_required")

        token = self._login()
        status, _payload, _ = self._request(
            "/session/logout", method="POST", token=token, body={},
            origin=self.ui_origin,
        )
        self.assertEqual(status, 200)
        status, _payload, _ = self._request("/session", token=token,
                                             origin=self.ui_origin)
        self.assertEqual(status, 401)

    def test_session_identity_and_permissions_come_from_server_side_role(self):
        token = self._login()
        status, session, _ = self._request("/session", token=token,
                                           origin=self.ui_origin)
        self.assertEqual(status, 200)
        self.assertEqual(session["data"]["operator_id"], self.admin_id)
        self.assertEqual(session["data"]["source_role"], ROLE_ADMIN)
        self.assertEqual(session["data"]["application_role"], "RESOLVER_ADMIN")

        status, permissions, _ = self._request("/permissions", token=token,
                                               origin=self.ui_origin)
        self.assertEqual(status, 200)
        grants = set(permissions["data"]["granted"])
        self.assertIn("research.read", grants)
        self.assertNotIn("paper_order.submit", grants)
        self.assertNotIn("live_order.submit", grants)
        self.assertTrue(all(item["default"] == "DENY"
                            for item in permissions["data"]["catalog"]))
        self.assertTrue(all(item["availability"] == "DISABLED"
                            for item in permissions["data"]["catalog"]
                            if item["permission"].startswith("paper_order.")
                            or item["permission"] == "live_order.submit"))
        status, security, _ = self._request("/security", token=token,
                                            origin=self.ui_origin)
        self.assertEqual(status, 200)
        self.assertTrue(security["data"]["events"])
        self.assertNotIn("details_json", security["data"]["events"][0])
        status, overview, _ = self._request("/overview", token=token,
                                            origin=self.ui_origin)
        self.assertEqual(status, 200)
        capabilities = overview["data"]["workspaces"]["capabilities"]["data"]
        auth_audit = next(row for row in capabilities
                          if row["name"] == "Operator authentication audit")
        self.assertEqual(auth_audit["status"], "IMPLEMENTED_LIMITED")

    def test_read_only_resolver_gets_only_mapped_scope_and_cannot_read_research(self):
        status, login, _ = self._request(
            "/session/login", method="POST",
            body={"username": "workstation-reader",
                  "password": "another-password-123"},
            origin=self.ui_origin,
        )
        self.assertEqual(status, 200)
        token = login["data"]["session_token"]
        status, session, _ = self._request("/session", token=token,
                                           origin=self.ui_origin)
        self.assertEqual(session["data"]["operator_id"], self.resolver_id)
        self.assertEqual(session["data"]["application_role"], "READ_ONLY_OPERATOR")
        status, overview, _ = self._request("/overview", token=token,
                                            origin=self.ui_origin)
        self.assertEqual(status, 200)
        self.assertEqual(overview["data"]["workspaces"]["research"]["availability"],
                         "BLOCKED")
        self.assertEqual(overview["data"]["workspaces"]["lifecycle"]["availability"],
                         "UNAVAILABLE")
        capabilities = overview["data"]["workspaces"]["capabilities"]["data"]
        auth_audit = next(row for row in capabilities
                          if row["name"] == "Operator authentication audit")
        self.assertNotEqual(auth_audit["status"], "IMPLEMENTED_LIMITED")

        status, denied, _ = self._request("/research/archive", token=token,
                                          origin=self.ui_origin)
        self.assertEqual(status, 403)
        self.assertEqual(denied["data"]["error"], "permission_denied")

    def test_authenticated_resolver_can_only_confirm_no_effect_without_actor_input(self):
        from core.runtime.paper_lifecycle_coordinator import PaperRuntimeLifecycle

        coordinator = PaperRuntimeLifecycle(
            store_path=Path(self.temp.name) / "resolution-lifecycle.sqlite",
            symbol="TEST", timeframe="1m", exchange="TESTEX",
            instrument_id="test-instrument",
        )
        try:
            store = coordinator._store
            prior_candle = store.begin_candle(
                bar_key="resolution-prior-checkpoint",
                policy_state={"test": "synthetic"},
                execution_gate={"paper_mode": True},
                decision_context={"test": "synthetic"},
            )
            store.finish_candle(
                candle_id=prior_candle, total_bars=1,
                account={"balance": 100.0}, open_trade=None, closed_trades=[],
            )
            candle_id = store.begin_candle(
                bar_key="resolution-test-candle",
                policy_state={"test": "synthetic"},
                execution_gate={"paper_mode": True},
                decision_context={"test": "synthetic"},
            )
            decision_id = store.begin_order(
                candle_id=candle_id, order_id="resolution-test-order",
                setup_id="resolution-test-setup",
            )
            store.finish_order(decision_id=decision_id, status="UNRESOLVED",
                               reason="synthetic ambiguity")
            coordinator._candle_id = candle_id
            coordinator._halted = "synthetic ambiguity"
            self.engine._runtimes = {
                "test": SimpleNamespace(
                    _paper_lifecycle=coordinator,
                    lifecycle_resolution_state=lambda: {
                        "account": {"balance": 100.0}, "trade": None,
                    },
                ),
            }
            body = {
                "candle_id": candle_id,
                "disposition": "CONFIRM_NO_EFFECT",
                "reason": "Independent evidence confirms no effect.",
                "evidence_references": ["synthetic-audit:case-1"],
            }
            status, _payload, _ = self._request(
                "/paper/lifecycle/resolve", method="POST", body=body,
                origin=self.ui_origin,
            )
            self.assertEqual(status, 401)

            token = self._login("workstation-reader", "another-password-123")
            forged = dict(body, operator_id="admin")
            status, _payload, _ = self._request(
                "/paper/lifecycle/resolve", method="POST", token=token,
                body=forged, origin=self.ui_origin,
            )
            self.assertEqual(status, 400)

            blocked = dict(body, disposition="CONFIRM_EXISTING_EFFECT")
            status, blocked_payload, _ = self._request(
                "/paper/lifecycle/resolve", method="POST", token=token,
                body=blocked, origin=self.ui_origin,
            )
            self.assertEqual(status, 409)
            self.assertEqual(
                blocked_payload["data"]["error"],
                "existing_effect_resolution_not_supported",
            )
            self.assertIsNone(store.diagnostics_snapshot()["unresolved_candles"][0][
                "resulting_state"])

            status, payload, _ = self._request(
                "/paper/lifecycle/resolve", method="POST", token=token,
                body=body, origin=self.ui_origin,
            )
            self.assertEqual(status, 200)
            self.assertEqual(payload["data"]["resulting_state"], "RESOLVED_NO_EFFECT")
            self.assertEqual(payload["data"]["operator_id"], self.resolver_id)
            self.assertEqual(payload["data"]["operator_role"], ROLE_RESOLVER)

            self.assertEqual(store.diagnostics_snapshot()["unresolved_candles"][0][
                "resulting_state"], "RESOLVED_NO_EFFECT")
        finally:
            self.engine._runtimes = {}
            coordinator.close()

    def test_signal_snapshot_route_is_read_only_and_explicitly_unavailable_without_runtime(self):
        token = self._login("workstation-reader", "another-password-123")
        status, payload, _ = self._request(
            "/signals", token=token, origin=self.ui_origin,
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["availability"], "UNAVAILABLE")
        self.assertEqual(payload["data"]["availability"], "UNAVAILABLE")
        self.assertEqual(payload["data"]["reason"],
                         "No PAPER strategy runtime is currently active.")
        status, account, _ = self._request("/paper/account", token=token,
                                           origin=self.ui_origin)
        self.assertEqual(status, 403)
        self.assertEqual(account["data"]["error"], "permission_denied")
        status, security, _ = self._request("/security", token=token,
                                            origin=self.ui_origin)
        self.assertEqual(status, 403)
        self.assertEqual(security["data"]["error"], "permission_denied")

    def test_paper_ledger_page_uses_canonical_instrument_and_account_read_permission(self):
        calls = []
        coordinator = SimpleNamespace(
            exchange="DELTA", instrument_id="BTCUSDT",
            account_ledger_page=lambda **kwargs: calls.append(kwargs) or {
                "availability": "AVAILABLE",
                "coverage_status": "COMPLETE_FROM_INITIAL_CAPITAL",
                "entry_count": 402,
                "entries": [{"sequence": 201, "entry_type": "REALIZED_TRADE_PNL",
                             "amount": 1.5, "balance_after": 1001.5}],
                "has_older_entries": True,
                "next_before_sequence": 201,
            },
        )
        self.engine._runtimes = {
            "btc": SimpleNamespace(symbol="BTCUSDT", _paper_lifecycle=coordinator),
        }
        token = self._login()
        status, payload, _ = self._request(
            "/paper/account/ledger/DELTA%3ABTCUSDT/202", token=token,
            origin=self.ui_origin,
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["instrument_id"], "DELTA:BTCUSDT")
        self.assertEqual(payload["data"]["entries"][0]["sequence"], 201)
        self.assertEqual(calls, [{"before_sequence": 202, "limit": 200}])

        reader_token = self._login("workstation-reader", "another-password-123")
        denied, result, _ = self._request(
            "/paper/account/ledger/DELTA%3ABTCUSDT/202", token=reader_token,
            origin=self.ui_origin,
        )
        self.assertEqual(denied, 403)
        self.assertEqual(result["data"]["error"], "permission_denied")

        invalid, result, _ = self._request(
            "/paper/account/ledger/DELTA%3ABTCUSDT/0", token=token,
            origin=self.ui_origin,
        )
        self.assertEqual(invalid, 400)

    def test_read_only_snapshot_contract_and_research_archive_scope(self):
        token = self._login()
        status, overview, headers = self._request("/overview", token=token,
                                                  origin=self.ui_origin)
        self.assertEqual(status, 200)
        self.assertEqual(overview["api_version"], "1")
        self.assertTrue(overview["correlation_id"])
        self.assertEqual(headers.get("X-Request-ID"), overview["correlation_id"])
        self.assertEqual(overview["data"]["mode"], "PAPER_READ_ONLY")
        self.assertIn(overview["data"]["runtime_freshness"]["status"],
                      {"CURRENT", "RESTART_REQUIRED", "UNKNOWN"})
        self.assertEqual(overview["data"]["workspaces"]["research"]["availability"],
                         "AVAILABLE")
        operations = overview["data"]["workspaces"]["operations"]["data"]
        self.assertEqual(operations["workers"]["coverage"],
                         "KNOWN_COMPONENTS_ONLY")
        self.assertEqual(operations["workers"]["workers"][0]["component"],
                         "engine_lifecycle_poll_loop")

        status, archive, _ = self._request("/research/archive", token=token,
                                            origin=self.ui_origin)
        self.assertEqual(status, 200)
        item = archive["data"]["data"]["artifacts"][0]
        self.assertEqual(item["status"], "UNVERIFIED_ARCHIVE")
        self.assertNotIn("content", item)
        self.assertNotIn("result", item)
        self.assertEqual(archive["verification_state"], "LIMITED")

    def test_historical_archive_summary_is_allowlisted_and_permission_checked(self):
        from core.monitoring import research_archive_summary

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "phase18_oos_validation.json"
            artifact.write_text(json.dumps({
                "phase": "18", "aggregate_results": {"completed_trades": 8},
                "unapproved_field": "never exposed",
            }), encoding="utf-8")
            fingerprint = __import__("hashlib").sha256(
                artifact.read_bytes()).hexdigest()
            with patch.object(research_archive_summary, "_archive_root",
                              return_value=root):
                token = self._login()
                status, response, _ = self._request(
                    "/research/archive/" + fingerprint, token=token,
                    origin=self.ui_origin,
                )
                self.assertEqual(status, 200)
                self.assertEqual(response["verification_state"], "UNVERIFIED_ARCHIVE")
                self.assertEqual(response["data"]["summary"]["aggregate"][
                    "completed_trades"], 8)
                self.assertNotIn("never exposed", json.dumps(response))
                denied, payload, _ = self._request(
                    "/research/archive/" + fingerprint,
                    token=self.resolver_token, origin=self.ui_origin,
                )
                self.assertEqual(denied, 403)
                self.assertEqual(payload["data"]["error"], "permission_denied")
                invalid, _payload, _ = self._request(
                    "/research/archive/not-a-fingerprint", token=token,
                    origin=self.ui_origin,
                )
                self.assertEqual(invalid, 400)

    def test_local_market_data_profile_is_admin_only_and_next_launch_only(self):
        store = LocalMarketDataProfileStore(
            Path(self.temp.name) / "local-platform" / "market-data-profile.json"
        )
        server = WorkstationApplicationApiServer(
            _Engine(), _Lifecycle(), self.auth, port=0,
            ui_origin=self.ui_origin, allow_initial_admin_setup=True,
            market_data_profile_store=store,
        )
        server.serve_forever_threaded()
        base = self.base
        self.base = "http://127.0.0.1:%d%s" % (server.port, API_PREFIX)
        try:
            admin = self._login()
            status, initial, _ = self._request(
                "/market-data/profile", token=admin, origin=self.ui_origin
            )
            self.assertEqual(status, 200)
            self.assertEqual(initial["data"]["transport"], "DISABLED")
            self.assertEqual(initial["data"]["apply_timing"], "NEXT_LAUNCH")
            status, _missing_symbols, _ = self._request(
                "/market-data/profile", method="POST", token=admin,
                origin=self.ui_origin,
                body={"transport": "DELTA_PUBLIC_REST",
                      "max_age_seconds": 90, "confirm": True},
            )
            self.assertEqual(status, 400,
                             "REST cannot fall back to repository-default symbols")
            self.assertEqual(store.load()["transport"], "DISABLED",
                             "a refused profile is not persisted")
            status, saved, _ = self._request(
                "/market-data/profile", method="POST", token=admin,
                origin=self.ui_origin,
                body={"transport": "DELTA_PUBLIC_REST",
                      "max_age_seconds": 90,
                      "symbols": ["BTCUSDT", "ETHUSDT"], "confirm": True},
            )
            self.assertEqual(status, 200)
            self.assertEqual(saved["data"]["max_age_seconds"], 90.0)
            self.assertEqual(saved["data"]["apply_timing"], "NEXT_LAUNCH")
            self.assertEqual(saved["data"]["symbols"], ["BTCUSDT", "ETHUSDT"])
            status, _invalid, _ = self._request(
                "/market-data/profile", method="POST", token=admin,
                origin=self.ui_origin,
                body={"transport": "DELTA_PUBLIC_REST",
                      "max_age_seconds": True, "symbols": ["BTCUSDT"],
                      "confirm": True},
            )
            self.assertEqual(status, 400)
            status, _denied, _ = self._request(
                "/market-data/profile", method="POST", token=self.resolver_token,
                origin=self.ui_origin,
                body={"transport": "DISABLED", "max_age_seconds": None,
                      "confirm": True},
            )
            self.assertEqual(status, 403)
            self.assertEqual(store.load()["transport"], "DELTA_PUBLIC_REST")
            self.assertEqual(store.load()["symbols"], ["BTCUSDT", "ETHUSDT"])
        finally:
            self.base = base
            server.shutdown()

    def test_delta_product_catalog_is_authenticated_and_never_certifies_contracts(self):
        server = WorkstationApplicationApiServer(
            self.engine, _Lifecycle(), self.auth, port=0,
            ui_origin=self.ui_origin, allow_initial_admin_setup=True,
        )
        server.serve_forever_threaded()
        base = self.base
        self.base = "http://127.0.0.1:%d%s" % (server.port, API_PREFIX)
        try:
            with patch(
                "core.monitoring.workstation_application_api._delta_public_product_catalog",
                return_value=[{
                    "symbol": "BTCUSDT", "product_id": 139,
                    "product_type": "perpetual_futures", "state": "live",
                    "trading_status": "operational",
                    "provider_reported_contract_terms": {
                        "contract_value": "0.001", "notional_type": "inverse",
                    },
                    "contract_terms_verified": False,
                }],
            ):
                status, _unauthenticated, _ = self._request(
                    "/market-data/products", origin=self.ui_origin,
                )
                self.assertEqual(status, 401)
                status, catalog, _ = self._request(
                    "/market-data/products", token=self.admin_token,
                    origin=self.ui_origin,
                )
                self.assertEqual(status, 200)
                self.assertEqual(catalog["data"]["exchange"], "DELTA_GLOBAL")
                self.assertEqual(catalog["verification_state"], "CATALOG_ONLY_UNVERIFIED")
                self.assertEqual(
                    catalog["data"]["contract_verification"],
                    "NOT_ESTABLISHED_BY_CATALOG",
                )
                self.assertFalse(catalog["data"]["products"][0]["contract_terms_verified"])
                self.assertEqual(
                    catalog["data"]["products"][0]["provider_reported_contract_terms"],
                    {"contract_value": "0.001", "notional_type": "inverse"},
                )
        finally:
            self.base = base
            server.shutdown()

    def test_public_provider_history_is_separate_from_processed_chart_cache(self):
        from types import SimpleNamespace
        from data.realtime.verified_rest_candle_transport import VerifiedRestCandleTransport

        class FakeHistory:
            rest = SimpleNamespace(base_url="https://api.delta.exchange")

            def candle_rows(self, symbol, resolution, *, days, end=None):
                self.request = (symbol, resolution, days, end)
                return ({"time": 900, "open": 100, "high": 102,
                         "low": 99, "close": 101, "volume": 7},)

        with tempfile.TemporaryDirectory() as data_dir:
            history = FakeHistory()
            transport = VerifiedRestCandleTransport(
                data_dir=data_dir, history=history, clock=lambda: 1000,
            )
            transport._consume_new_rows(
                "BTCUSDT", [history.candle_rows("BTCUSDT", "1m", days=2)[0]],
                lambda _candle: None,
            )
            self.engine.subscriptions = SimpleNamespace(transport=transport)
            try:
                status, result, _ = self._request(
                    "/market-data/provider-history/BTCUSDT",
                    token=self.admin_token, origin=self.ui_origin,
                )
                self.assertEqual(status, 200)
                self.assertEqual(result["verification_state"],
                                 "PROVIDER_CANDLES_NOT_PAPER_PROCESSED")
                self.assertEqual(result["data"]["source"],
                                 "Delta public REST historical candles")
                self.assertEqual(result["data"]["rows"][0]["timestamp"], 900)
                self.assertTrue(result["data"]["rows"][0]["closed"])
                self.assertFalse(result["data"]["stale"])
                self.assertEqual(history.request, ("BTCUSDT", "1m", 2, 1000))
                self.assertTrue(result["data"]["incomplete_history"])
                self.assertGreater(result["data"]["coverage"]["missing_closed_buckets"], 0)
            finally:
                transport.close()

    def test_delta_catalog_exposes_bounded_provider_terms_without_verifying_them(self):
        from core.monitoring.workstation_application_api import _delta_public_product_catalog

        class FakeClient:
            def close(self):
                pass

        class FakeRest:
            def __init__(self, *, max_retries):
                self.client = FakeClient()
                self.calls = 0
                self.max_retries = max_retries

            def get(self, path, params):
                self.calls += 1
                self.assertions = (path, params)
                return {
                    "success": True,
                    "result": [{
                        "id": 139, "symbol": "BTCUSDT",
                        "contract_type": "perpetual_futures",
                        "state": "live", "trading_status": "operational",
                        "underlying_asset": {"symbol": "BTC"},
                        "quoting_asset": {"symbol": "USDT"},
                        "settling_asset": {"symbol": "BTC"},
                        "contract_value": "0.001",
                        "contract_value_precision": "0.001",
                        "minimum_order_size": "1", "tick_size": "0.5",
                        "contract_unit_currency": "BTC",
                        "notional_type": "inverse", "is_quanto": False,
                        "secret_like_payload": {"key": "must-not-pass"},
                    }],
                    "meta": {},
                }

        with patch("core.exchanges.delta.delta_rest.DeltaREST", FakeRest):
            products = _delta_public_product_catalog()

        self.assertEqual(len(products), 1)
        product = products[0]
        self.assertFalse(product["contract_terms_verified"])
        self.assertEqual(product["provider_reported_contract_terms"], {
            "contract_value": "0.001",
            "contract_value_precision": "0.001",
            "minimum_order_size": "1",
            "quantity_step": None,
            "tick_size": "0.5",
            "contract_unit_currency": "BTC",
            "notional_type": "inverse",
            "is_quanto": False,
        })
        self.assertNotIn("secret_like_payload", product)

    def test_public_catalog_scalar_rejects_unsafe_values(self):
        from core.monitoring.workstation_application_api import _public_catalog_scalar

        self.assertIsNone(_public_catalog_scalar(float("nan")))
        self.assertIsNone(_public_catalog_scalar(float("inf")))
        self.assertIsNone(_public_catalog_scalar("\nsecret"))
        self.assertIsNone(_public_catalog_scalar("x" * 81))
        self.assertIsNone(_public_catalog_scalar({"nested": "value"}))
        self.assertEqual(_public_catalog_scalar(False), False)
        self.assertEqual(_public_catalog_scalar(" 0.001 "), "0.001")

    def test_local_paper_starting_capital_is_admin_only_scoped_and_next_launch(self):
        class Lifecycle:
            exchange = "DELTA"
            instrument_id = "BTCUSDT"
            _verified_contract_available = True
            _verified_contract_reason = ""
            _halted = None

            class Store:
                state = None

                def load_state(self):
                    return self.state

            _store = Store()

        class Runtime:
            symbol = "BTCUSDT"
            starting_balance_explicit = False
            _paper_lifecycle = Lifecycle()
            _engine = type("Broker", (), {"dry_run": True})()
            _pipeline = type("Pipeline", (), {
                "context": type("Context", (), {
                    "strategy_id": "quantengine.institutional_pipeline",
                })(),
            })()

        class Engine(_Engine):
            def __init__(self):
                from core.runtime.paper_entry_gate import PaperEntryGate
                self._runtimes = {"btc": Runtime()}
                self.paper_entry_gate = PaperEntryGate()
                self.local_account_seed_profile_enabled = True

        store = LocalPaperAccountProfileStore(
            Path(self.temp.name) / "local-platform" / "paper-account-profile.json"
        )
        engine = Engine()
        from core.monitoring.workstation_application_api import (
            _paper_entry_runtime_status,
        )
        entry_state = _paper_entry_runtime_status(
            engine, "quantengine.institutional_pipeline",
        )
        self.assertTrue(entry_state["available"])
        self.assertTrue(entry_state["verified_contracts_available"])
        self.assertFalse(entry_state["starting_capital_available"])
        engine._runtimes["btc"].starting_balance_explicit = True
        self.assertTrue(_paper_entry_runtime_status(
            engine, "quantengine.institutional_pipeline",
        )["starting_capital_available"])
        engine._runtimes["btc"].starting_balance_explicit = False
        server = WorkstationApplicationApiServer(
            engine, _Lifecycle(), self.auth, port=0,
            ui_origin=self.ui_origin, allow_initial_admin_setup=True,
            paper_account_profile_store=store,
        )
        server.serve_forever_threaded()
        base = self.base
        self.base = "http://127.0.0.1:%d%s" % (server.port, API_PREFIX)
        old_local_app_data = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = self.temp.name
        try:
            admin = self._login()
            status, initial, _ = self._request(
                "/paper/account/starting-capital", token=admin,
                origin=self.ui_origin,
            )
            self.assertEqual(status, 200)
            self.assertFalse(initial["data"]["starting_balances"])
            self.assertTrue(initial["data"]["active_instruments"][0]["new_seed_allowed"])
            status, saved, _ = self._request(
                "/paper/account/starting-capital", method="POST", token=admin,
                origin=self.ui_origin,
                body={"instrument_id": "DELTA:BTCUSDT",
                      "starting_balance": 2500.5, "confirm": True},
            )
            self.assertEqual(status, 200)
            self.assertEqual(saved["data"]["starting_balances"]["DELTA:BTCUSDT"], 2500.5)
            prior = store.path.read_bytes()
            Runtime._paper_lifecycle._store.state = {"account": {}}
            status, _refused, _ = self._request(
                "/paper/account/starting-capital", method="POST", token=admin,
                origin=self.ui_origin,
                body={"instrument_id": "DELTA:BTCUSDT",
                      "starting_balance": 3000, "confirm": True},
            )
            self.assertEqual(status, 400)
            self.assertEqual(store.path.read_bytes(), prior)
            status, _denied, _ = self._request(
                "/paper/account/starting-capital", method="POST",
                token=self.resolver_token, origin=self.ui_origin,
                body={"instrument_id": "DELTA:BTCUSDT",
                      "starting_balance": 3000, "confirm": True},
            )
            self.assertEqual(status, 403)
        finally:
            self.base = base
            if old_local_app_data is None:
                os.environ.pop("LOCALAPPDATA", None)
            else:
                os.environ["LOCALAPPDATA"] = old_local_app_data
            server.shutdown()

    def test_client_identity_cannot_be_supplied_and_economic_methods_are_denied(self):
        status, payload, _ = self._request(
            "/session/login", method="POST",
            body={"username": "workstation-admin",
                  "password": "adequate-password-123",
                  "operator_id": "forged"},
            origin=self.ui_origin,
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["data"]["error"], "invalid_request")

        token = self._login()
        status, payload, _ = self._request("/paper/orders", method="PUT",
                                           token=token, body={},
                                           origin=self.ui_origin)
        self.assertEqual(status, 405)
        self.assertEqual(payload["data"]["error"], "operation_not_supported")
        self.assertTrue(any(event["event_type"] ==
                            "PAPER_APP_API_UNSUPPORTED_METHOD"
                            for event in self.auth.audit_events()))

    def test_strict_origin_and_preflight(self):
        status, payload, _ = self._request(
            "/session/login", method="POST",
            body={"username": "workstation-admin",
                  "password": "adequate-password-123"},
            origin="http://evil.example",
        )
        self.assertEqual(status, 403)
        self.assertEqual(payload["data"]["error"], "origin_rejected")

        request = Request(
            self.base + "/session/login",
            headers={"Origin": self.ui_origin,
                     "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "content-type"},
            method="OPTIONS",
        )
        with urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 204)
            self.assertEqual(response.headers.get("Access-Control-Allow-Origin"),
                             self.ui_origin)
            self.assertIsNone(response.headers.get("Access-Control-Allow-Credentials"))

    def test_invalid_request_shapes_and_query_identity_are_rejected(self):
        status, query, _ = self._request("/session?operator_id=%s" % self.admin_id,
                                         token=self.admin_token,
                                         origin=self.ui_origin)
        self.assertEqual(status, 400)
        self.assertEqual(query["data"]["error"], "query_parameters_not_supported")

        status, media, _ = self._request(
            "/session/login", method="POST", body={"username": "x", "password": "y"},
            origin=self.ui_origin, content_type="text/plain",
        )
        self.assertEqual(status, 415)
        self.assertEqual(media["data"]["error"], "unsupported_media_type")

        request = Request(
            self.base + "/session/login", data=b"x" * 5000,
            headers={"Origin": self.ui_origin, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urlopen(request, timeout=5)
        except HTTPError as exc:
            self.assertEqual(exc.code, 413)
            payload = json.loads(exc.read().decode("utf-8"))
        else:
            self.fail("oversized request was accepted")
        self.assertEqual(payload["data"]["error"], "request_too_large")

    def test_settings_startup_is_opt_in_and_uses_provisioned_store(self):
        from config.settings import settings
        from core.monitoring.workstation_application_api import (
            start_from_settings,
            stop,
        )
        names = (
            "PAPER_WORKSTATION_APP_API_ENABLED",
            "PAPER_WORKSTATION_APP_API_PORT",
            "PAPER_OPERATOR_AUTH_DB",
            "PAPER_OPERATOR_AUTH_OWNER_SID",
            "PAPER_OPERATOR_AUTH_ALLOWED_SIDS",
        )
        saved = {name: getattr(settings, name) for name in names}
        store = None
        server = None
        try:
            settings.PAPER_WORKSTATION_APP_API_ENABLED = False
            self.assertIsNone(start_from_settings(_Engine(), _Lifecycle()))

            secondary_root = Path(self.temp.name) / "configured"
            secondary_root.mkdir()
            store = _auth_store(secondary_root)
            db_path = str(store.path)
            store.close()
            store = None
            settings.PAPER_OPERATOR_AUTH_DB = db_path
            settings.PAPER_WORKSTATION_APP_API_PORT = 0
            if os.name == "nt":
                from core.paper_trading.operator_acl import current_process_sid
                sid = current_process_sid()
                settings.PAPER_OPERATOR_AUTH_OWNER_SID = sid
                settings.PAPER_OPERATOR_AUTH_ALLOWED_SIDS = sid
            settings.PAPER_WORKSTATION_APP_API_ENABLED = True
            server = start_from_settings(
                _Engine(), _Lifecycle(), ui_origin=self.ui_origin
            )
            self.assertTrue(server.running())
            self.assertEqual(server.host, "127.0.0.1")
            self.assertEqual(server.auth.operator_summaries(), ())
        finally:
            if server is not None:
                stop(server)
            if store is not None:
                store.close()
            for name, value in saved.items():
                setattr(settings, name, value)


if __name__ == "__main__":
    unittest.main()

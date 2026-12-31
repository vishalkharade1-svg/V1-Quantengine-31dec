"""Operator-controlled strategy registration and target configuration API."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from core.monitoring.workstation_application_api import (
    API_PREFIX, WorkstationApplicationApiServer,
)
from core.paper_trading.operator_auth import (
    ROLE_ADMIN, ROLE_RESOLVER, PaperOperatorAuth,
)
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
from core.risk.trading_policy import TradingPolicyManager


def _auth_store(root: Path):
    path = root / "operator-auth.sqlite3"
    kwargs = {}
    if os.name == "nt":
        from core.paper_trading.operator_acl import (
            current_process_sid, provision_auth_directory,
        )
        sid = current_process_sid()
        directory = root / "operator-auth-protected"
        provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
        path = directory / "operator-auth.sqlite3"
        kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
    return PaperOperatorAuth(path, **kwargs)


class _TradeRegistry:
    def __init__(self, trades=()):
        self.trades = list(trades)

    def all(self):
        return tuple(self.trades)


class _Broker:
    dry_run = True

    def __init__(self, trades=()):
        self._registry = _TradeRegistry(trades)


class _Pipeline:
    timeframe = "1m"

    def __init__(self):
        self.context = SimpleNamespace(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            market=SimpleNamespace(timeframe="1m"),
        )


class _Runtime:
    symbol = "BTCUSDT"

    def __init__(self, trades=()):
        from core.registry.instrument import Instrument
        self._pipeline = _Pipeline()
        self._engine = _Broker(trades)
        self._paper_lifecycle = SimpleNamespace(
            _halted=None, _verified_contract_available=True,
            _verified_contract_reason="verified contract specification",
            instrument_id="BTC")
        self.instrument = Instrument(
            instrument_id="BTC", symbol="BTCUSDT", exchange="DELTA",
            product_type="LINEAR_PERPETUAL", tick_size=0.5,
            quantity_step=1.0, minimum_quantity=1.0,
            trading_enabled=True,
            metadata={
                "verified_contract_kind": "LINEAR",
                "verified_contract_multiplier": "0.001",
                "verified_venue_source": "test fixture",
                "verified_venue_verified_at": "2026-12-09",
            },
        )


class _Engine:
    timeframe = "1m"
    started = True

    def __init__(self, trades=()):
        self._runtimes = {"runtime-1": _Runtime(trades)}
        from core.runtime.paper_entry_gate import PaperEntryGate
        from core.runtime.paper_entry_gate import PaperStrategyEvaluationGate
        self.paper_entry_gate = PaperEntryGate()
        self.paper_evaluation_gate = PaperStrategyEvaluationGate()

    @property
    def runtimes(self):
        return self._runtimes


class _Lifecycle:
    def health(self):
        return {"lifecycle_state": "STOPPED", "engine_started": False}


class TestStrategyConfigurationWorkstationApi(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.auth = _auth_store(root)
        self.auth.bootstrap_first_admin("operator-admin", "adequate-password-123")
        self.admin_token, _ = self.auth.authenticate(
            "operator-admin", "adequate-password-123")
        self.reader_id = self.auth.provision_operator(
            self.auth.authenticate_session(self.admin_token),
            "reader", "another-password-123", role=ROLE_RESOLVER)
        self.reader_token, _ = self.auth.authenticate("reader", "another-password-123")
        self.manager = TradingPolicyManager(root / "risk-policy.json")
        self.engine = _Engine()
        self.origin = "http://127.0.0.1:8788"
        self._manager_patch = patch("core.risk.trading_policy._manager", self.manager)
        self._manager_patch.start()
        self.server = WorkstationApplicationApiServer(
            self.engine, _Lifecycle(), self.auth, port=0, ui_origin=self.origin)
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)

    def tearDown(self):
        self.server.shutdown()
        self._manager_patch.stop()
        self.auth.close()
        self.temp.cleanup()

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

    def test_explicit_registration_then_target_save_never_activates(self):
        status, preview = self._request(
            "/strategies/configuration", token=self.admin_token)
        self.assertEqual(status, 200)
        item = preview["data"]["builtin_preview"]
        self.assertFalse(item["registered"])
        self.assertTrue(item["registration_safe"])
        self.assertEqual(item["strategy_id"], INSTITUTIONAL_PIPELINE_STRATEGY_ID)

        status, registered = self._request(
            "/strategies/builtin/register", method="POST", token=self.admin_token,
            body={"strategy_version": "1.0.0", "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(registered["data"]["status"], "CONFIGURATION_REQUIRED")
        self.assertFalse(registered["data"]["activation_available"])
        definition = self.manager.definition_for(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        self.assertEqual(definition.status, "CONFIGURATION_REQUIRED")
        self.assertEqual(definition.policy_version, 1)

        status, saved = self._request(
            "/strategies/policy", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "denominator": 5, "expected_policy_version": 1,
                  "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(saved["data"]["selected_rr"], "0.5:5")
        self.assertEqual(saved["data"]["status"], "CONFIGURATION_REQUIRED")
        self.assertFalse(saved["data"]["activation_available"])
        self.assertEqual(self.manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID).rr_denominator, 5)
        with self.assertRaisesRegex(ValueError, "not PAPER_READY"):
            self.manager.capture(INSTITUTIONAL_PIPELINE_STRATEGY_ID, "BTCUSDT", "1m")

        self.manager.transition_status(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID, "REGISTERED",
            expected_metadata_version=1, source="test-only",
        )
        status, refused = self._request(
            "/strategies/policy", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "denominator": 6, "expected_policy_version": 2,
                  "confirm": True})
        self.assertEqual(status, 409)
        self.assertEqual(refused["data"]["error"], "strategy_not_awaiting_configuration")
        self.assertEqual(self.manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID).rr_denominator, 5)

        events = self.auth.audit_events()
        self.assertTrue(any(e["event_type"] == "PAPER_STRATEGY_BUILTIN_REGISTER_REQUEST"
                            for e in events))
        self.assertTrue(any(e["event_type"] == "PAPER_STRATEGY_POLICY_UPDATE_REQUEST"
                            for e in events))

    def test_registered_strategy_targets_are_independent_and_do_not_activate(self):
        first = "strat_11111111111111111111111111111111"
        second = "strat_22222222222222222222222222222222"
        for strategy_id, name in ((first, "FirstStrategy"), (second, "SecondStrategy")):
            self.manager.register_definition(
                strategy_id=strategy_id, name=name, strategy_version="1.0.0",
                symbols=["BTCUSDT"], timeframes=["1m"],
                status="CONFIGURATION_REQUIRED",
            )

        status, saved = self._request(
            "/strategies/policy", method="POST", token=self.admin_token,
            body={"strategy_id": first, "denominator": 7,
                  "expected_policy_version": 1, "confirm": True})
        self.assertEqual(status, 200)
        self.assertEqual(saved["data"]["selected_rr"], "0.5:7")
        self.assertEqual(saved["data"]["status"], "CONFIGURATION_REQUIRED")
        self.assertEqual(self.manager.get(first).rr_denominator, 7)
        self.assertEqual(self.manager.get(second).rr_denominator, 20)
        self.assertEqual(
            self.manager.snapshot()["definitions"][second]["policy_source"],
            "GLOBAL_DEFAULT",
        )
        self.assertNotIn(second, self.manager.snapshot()["strategies"])

    def test_new_strategy_global_default_reaches_explicit_paper_evaluation_gate(self):
        strategy_id = "strat_33333333333333333333333333333333"
        self.engine._runtimes["runtime-1"]._pipeline.context.strategy_id = strategy_id
        definition = self.manager.register_definition(
            strategy_id=strategy_id, name="Default policy strategy",
            strategy_version="1.0.0", symbols=["BTCUSDT"],
            timeframes=["1m"], status="CONFIGURATION_REQUIRED")

        status, started = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": strategy_id, "action": "START_EVALUATION",
                  "confirm": True})

        self.assertEqual(status, 200, started)
        self.assertTrue(started["data"]["evaluation_running"])
        self.assertTrue(self.engine.paper_evaluation_gate.is_running(strategy_id))
        self.assertEqual(self.manager.definition_for(strategy_id).status, "PAPER_READY")
        self.assertEqual(self.manager.get(strategy_id).rr_denominator, 20)
        self.assertEqual(self.manager.capture(strategy_id, "BTCUSDT", "1m").policy.rr_denominator, 20)
        snapshot = self.manager.snapshot()
        self.assertNotIn(strategy_id, snapshot["strategies"])
        self.assertEqual(snapshot["definitions"][strategy_id]["policy_source"], "GLOBAL_DEFAULT")
        self.assertEqual(definition.metadata_version, 1)

    def test_configuration_permission_is_admin_only_and_status_route_is_unavailable(self):
        status, _ = self._request(
            "/strategies/configuration", token=self.reader_token)
        self.assertEqual(status, 403)
        status, denied = self._request(
            "/strategies/builtin/register", method="POST", token=self.reader_token,
            body={"strategy_version": "1.0.0", "confirm": True})
        self.assertEqual(status, 403)
        self.assertEqual(denied["data"]["error"], "permission_denied")
        status, unsupported = self._request(
            "/strategies/status", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "status": "PAPER_READY", "expected_metadata_version": 1})
        self.assertEqual(status, 405)
        self.assertEqual(unsupported["data"]["error"], "operation_not_supported")
        status, denied = self._request(
            "/strategies/evaluation", method="POST", token=self.reader_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "ARM_ENTRIES", "confirm": True})
        self.assertEqual(status, 403)
        self.assertEqual(denied["data"]["error"], "permission_denied")

    def test_explicit_arm_requires_registered_policy_and_disarm_is_idempotent(self):
        status, _ = self._request(
            "/strategies/builtin/register", method="POST", token=self.admin_token,
            body={"strategy_version": "1.0.0", "confirm": True})
        self.assertEqual(status, 200)
        status, refused = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "ARM_ENTRIES", "confirm": True})
        self.assertEqual(status, 409)
        status, refused = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "START_EVALUATION", "confirm": True})
        self.assertEqual(status, 409)
        self.assertFalse(self.engine.paper_evaluation_gate.is_running(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))
        self.assertFalse(self.engine.paper_entry_gate.is_armed(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))

        self.manager.set_strategy(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID, 5,
            source="test-operator", expected_policy_version=1,
        )
        status, started = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "START_EVALUATION", "confirm": True})
        self.assertEqual(status, 200, started)
        self.assertTrue(started["data"]["evaluation_running"])
        self.assertFalse(started["data"]["entries_armed"])
        self.assertFalse(self.engine.paper_entry_gate.is_armed(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))
        status, armed = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "ARM_ENTRIES", "confirm": True})
        self.assertEqual(status, 200, armed)
        self.assertTrue(armed["data"]["armed"])
        self.assertFalse(armed["data"]["direct_order_created"])
        self.assertEqual(armed["data"]["existing_position_management"], "CONTINUES")
        self.assertTrue(self.engine.paper_entry_gate.is_armed(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))
        self.assertEqual(self.manager.definition_for(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID).status, "PAPER_READY")

        status, stopped_eval = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "STOP_EVALUATION", "confirm": True})
        self.assertEqual(status, 200, stopped_eval)
        self.assertFalse(stopped_eval["data"]["evaluation_running"])
        self.assertFalse(stopped_eval["data"]["entries_armed"])
        self.assertFalse(self.engine.paper_evaluation_gate.is_running(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))
        self.assertFalse(self.engine.paper_entry_gate.is_armed(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))

        status, stopped = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "DISARM_ENTRIES", "confirm": True})
        self.assertEqual(status, 200, stopped)
        self.assertFalse(self.engine.paper_entry_gate.is_armed(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))
        self.assertTrue(any(event["event_type"] == "PAPER_STRATEGY_ENTRY_CONTROL_REQUEST"
                            for event in self.auth.audit_events()))
        self.assertTrue(any(event["event_type"] == "PAPER_STRATEGY_EVALUATION_CONTROL_REQUEST"
                            for event in self.auth.audit_events()))

    def test_unverified_contract_blocks_paper_entry_arm(self):
        from core.registry.instrument import Instrument

        status, _ = self._request(
            "/strategies/builtin/register", method="POST", token=self.admin_token,
            body={"strategy_version": "1.0.0", "confirm": True})
        self.assertEqual(status, 200)
        self.manager.set_strategy(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID, 5,
            source="test-operator", expected_policy_version=1,
        )
        self.engine._runtimes["runtime-1"].instrument = Instrument(
            instrument_id="BTCUSDT", symbol="BTCUSDT", exchange="DELTA",
            product_type="SPOT", tick_size=0.01, quantity_step=0.001,
            minimum_quantity=0.001, trading_enabled=True,
            metadata={"synthetic_fallback": True},
        )
        self.engine._runtimes["runtime-1"]._paper_lifecycle._verified_contract_available = False
        self.engine._runtimes["runtime-1"]._paper_lifecycle._verified_contract_reason = (
            "contract kind and multiplier require external venue verification evidence")
        status, started = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "START_EVALUATION", "confirm": True})
        self.assertEqual(status, 200, started)
        self.assertFalse(started["data"]["entries_armed"])
        status, preview = self._request(
            "/strategies/configuration", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertFalse(preview["data"]["paper_entry_control"][
            "verified_contracts_available"])
        detail = preview["data"]["paper_entry_control"]["contract_details"][0]
        self.assertEqual(detail["symbol"], "BTCUSDT")
        self.assertEqual(detail["instrument_id"], "BTC")
        self.assertIn("external venue verification evidence", detail["reason"])
        status, refused = self._request(
            "/strategies/evaluation", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "action": "ARM_ENTRIES", "confirm": True})
        self.assertEqual(status, 409)
        self.assertIn("verified contract specification", refused["data"]["detail"])
        self.assertFalse(self.engine.paper_entry_gate.is_armed(
            INSTITUTIONAL_PIPELINE_STRATEGY_ID))

    def test_invalid_target_missing_confirmation_and_open_trade_are_rejected(self):
        status, _ = self._request(
            "/strategies/builtin/register", method="POST", token=self.admin_token,
            body={"strategy_version": "1.0.0", "confirm": True})
        self.assertEqual(status, 200)
        for invalid in (0, 21, 1.5, True):
            status, payload = self._request(
                "/strategies/policy", method="POST", token=self.admin_token,
                body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                      "denominator": invalid, "expected_policy_version": 1,
                      "confirm": True})
            self.assertEqual(status, 400, payload)
        status, _ = self._request(
            "/strategies/policy", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "denominator": 1, "expected_policy_version": 1,
                  "confirm": False})
        self.assertEqual(status, 400)

        self.manager.set_strategy(INSTITUTIONAL_PIPELINE_STRATEGY_ID, 4,
                                  source="test", expected_policy_version=1)
        from types import SimpleNamespace
        self.engine._runtimes["runtime-1"]._engine._registry.trades.append(
            SimpleNamespace(strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                            status="OPEN"))
        status, payload = self._request(
            "/strategies/policy", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "denominator": 5, "expected_policy_version": 2,
                  "confirm": True})
        self.assertEqual(status, 409)
        self.assertEqual(payload["data"]["error"], "strategy_has_open_trade")
        self.assertEqual(self.manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID).rr_denominator, 4)

    def test_missing_runtime_trade_visibility_blocks_registration_and_policy_save(self):
        self.engine._runtimes.clear()
        status, preview = self._request(
            "/strategies/configuration", token=self.admin_token)
        self.assertEqual(status, 200)
        self.assertFalse(preview["data"]["builtin_preview"]["registration_safe"])
        status, refused = self._request(
            "/strategies/builtin/register", method="POST", token=self.admin_token,
            body={"strategy_version": "1.0.0", "confirm": True})
        self.assertEqual(status, 409)
        self.assertEqual(refused["data"]["error"], "builtin_registration_not_safe")

        self.manager.register_definition(
            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
            name="InstitutionalPipeline", strategy_version="1.0.0",
            symbols=["BTCUSDT"], timeframes=["1m"],
            status="CONFIGURATION_REQUIRED",
        )
        status, refused = self._request(
            "/strategies/policy", method="POST", token=self.admin_token,
            body={"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                  "denominator": 3, "expected_policy_version": 1,
                  "confirm": True})
        self.assertEqual(status, 409)
        self.assertEqual(refused["data"]["error"], "open_trade_ownership_unavailable")
        with self.assertRaisesRegex(ValueError, "explicit strategy R:R selection"):
            self.manager.get(INSTITUTIONAL_PIPELINE_STRATEGY_ID)


if __name__ == "__main__":
    unittest.main()

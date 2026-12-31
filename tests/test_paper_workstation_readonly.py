"""Focused tests for the isolated local PAPER monitoring surface."""

import json
import hashlib
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from core.monitoring.paper_workstation import (
    PaperMonitoringServer,
    _market_data_transport_snapshot,
    _known_worker_health,
    _indicator_snapshot,
    _journal_storage_status,
    build_workstation_snapshot,
)
from core.monitoring import paper_workstation


class _Lifecycle:
    def health(self):
        return {"lifecycle_state": "RUNNING", "engine_started": True}


class _PollingEngine:
    def __init__(self):
        self.started = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def poll(self, client=None, normalizer=None):
        return None


class _EmptyEngine:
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


class TestPaperWorkstationReadOnly(unittest.TestCase):
    def setUp(self):
        self.engine = object()
        self.lifecycle = _Lifecycle()
        self.server = PaperMonitoringServer(
            self.engine, self.lifecycle, token="test-monitor-token", port=0
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%s" % self.server.port

    def tearDown(self):
        self.server.shutdown()

    def test_indicator_snapshot_is_detached_and_instrument_scoped(self):
        cache_btc = SimpleNamespace(data={
            "EMA_20": [10.0, 12.5],
            "RSI_14": [],
            "ADX_14": [float("nan")],
            "INVALID": [True],
        })
        context_btc = SimpleNamespace(
            indicators=cache_btc,
            strategy_id="strategy-a",
            market=SimpleNamespace(instrument_id="DELTA:BTCUSDT:SPOT"),
            latest_candle=SimpleNamespace(timestamp=1700000000),
        )
        context_eth = SimpleNamespace(
            indicators=SimpleNamespace(data={"EMA_20": [21.0]}),
            strategy_id="strategy-b",
            market=SimpleNamespace(instrument_id="DELTA:ETHUSDT:SPOT"),
            latest_candle=None,
        )
        engine = SimpleNamespace(_runtimes={
            "BTCUSDT": SimpleNamespace(
                symbol="BTCUSDT", _pipeline=SimpleNamespace(context=context_btc)
            ),
            "ETHUSDT": SimpleNamespace(
                symbol="ETHUSDT", _pipeline=SimpleNamespace(context=context_eth)
            ),
        })

        rows = _indicator_snapshot(engine)
        btc_ema = next(row for row in rows
                       if row["symbol"] == "BTCUSDT" and row["indicator"] == "EMA_20")
        self.assertEqual(btc_ema["value"], 12.5)
        self.assertEqual(btc_ema["sample_count"], 2)
        self.assertEqual(btc_ema["strategy_id"], "strategy-a")
        self.assertEqual(btc_ema["instrument_id"], "DELTA:BTCUSDT:SPOT")
        self.assertEqual(btc_ema["latest_candle_timestamp"], 1700000000.0)
        self.assertTrue(all(row["status"] == "UNAVAILABLE" for row in rows
                            if row["indicator"] in {"RSI_14", "ADX_14", "INVALID"}))
        eth_ema = next(row for row in rows
                       if row["symbol"] == "ETHUSDT" and row["indicator"] == "EMA_20")
        self.assertEqual(eth_ema["value"], 21.0)
        btc_ema["value"] = -1
        self.assertEqual(cache_btc.data["EMA_20"][-1], 12.5)

    def test_journal_storage_status_reports_metadata_without_reading_contents(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "journal.jsonl"
            missing = _journal_storage_status(SimpleNamespace(
                path=path, _lock=threading.Lock(), _next_ordinal=1,
            ))
            self.assertEqual(missing["state"], "NOT_CREATED")
            self.assertEqual(missing["record_count"], 0)

            path.write_bytes(b"one-record\n")
            present = _journal_storage_status(SimpleNamespace(
                path=path, _lock=threading.Lock(), _next_ordinal=3,
            ))
            self.assertEqual(present, {
                "state": "PRESENT", "file_present": True,
                "record_count": 2, "size_bytes": 11,
            })

            path.unlink()
            inconsistent = _journal_storage_status(SimpleNamespace(
                path=path, _lock=threading.Lock(), _next_ordinal=2,
            ))
            self.assertEqual(inconsistent["state"], "INCONSISTENT")

    def test_terminal_market_data_view_discloses_persisted_store_status(self):
        with urlopen(self.base + "/dashboard", timeout=2) as response:
            html = response.read().decode("utf-8")
        self.assertIn("Persisted market-data journals", html)
        self.assertIn("Journal metadata is read-only", html)
        self.assertIn("function marketDataStorageRows()", html)

    def test_monitoring_data_requires_bearer_token(self):
        with patch(
            "core.monitoring.paper_workstation.build_workstation_snapshot",
            return_value={"mode": "PAPER_READ_ONLY"},
        ) as snapshot:
            with self.assertRaises(HTTPError) as error:
                urlopen(self.base + "/api/workstation", timeout=2)
            self.assertEqual(error.exception.code, 401)
            snapshot.assert_not_called()

            request = Request(
                self.base + "/api/workstation",
                headers={"Authorization": "Bearer test-monitor-token"},
            )
            with urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read()),
                                 {"mode": "PAPER_READ_ONLY"})
            snapshot.assert_called_once_with(self.engine, self.lifecycle)

    def test_mutation_methods_are_rejected(self):
        request = Request(
            self.base + "/api/workstation",
            data=b"{}",
            headers={"Authorization": "Bearer test-monitor-token",
                     "Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as error:
            urlopen(request, timeout=2)
        self.assertEqual(error.exception.code, 405)
        self.assertIn("read-only", error.exception.read().decode("utf-8"))

    def test_static_shell_has_thirteen_workspaces_and_no_persistent_token_storage(self):
        with urlopen(self.base + "/dashboard", timeout=2) as response:
            html = response.read().decode("utf-8")
        for workspace in (
            "Overview", "Trading Terminal", "PAPER Account",
            "Market Intelligence", "Strategy Lab", "Research Lab",
            "Performance Analytics", "Risk Centre", "Audit & Evidence", "System Operations",
            "Exchange Connections", "Account & Permissions", "Capability Map",
        ):
            self.assertIn(workspace, html)
        self.assertIn("No order can be created here.", html)
        self.assertIn("Local Delta read-only credential check", html)
        self.assertIn("Available local candle datasets", html)
        self.assertIn("UNVERIFIED_LOCAL_CACHE", html)
        self.assertIn("or raw candle rows", html)
        self.assertIn(
            "provider permission verification remains unavailable",
            html,
        )
        # Session tokens must never persist; chart preferences under a
        # dedicated namespace are the only localStorage use.
        self.assertNotIn('localStorage.setItem("token"', html)
        self.assertNotIn("localStorage.setItem('token'", html)
        self.assertNotIn('sessionStorage.setItem("token"', html)
        self.assertNotIn("sessionStorage.setItem('token'", html)
        self.assertIn("qe-market-chart-v1:", html)
        self.assertIn("/api/workstation/v1", html)
        self.assertIn("/session/login", html)
        self.assertIn("document.getElementById(\"refresh\").addEventListener(\"click\",refresh)", html)
        self.assertIn("First-run setup is disabled in this server process", html)
        self.assertIn("Could not check first-run setup (HTTP ", html)
        self.assertIn("Session expired or revoked. Sign in again.", html)
        self.assertIn("serverPermissions=Array.isArray(permissionSnapshot.granted)?permissionSnapshot.granted:[]", html)
        self.assertIn("Your authenticated workstation role does not grant", html)
        self.assertNotIn('id="token"', html)
        for label in ("Implementation", "Verification", "Runtime availability",
                      "Data readiness"):
            self.assertIn(label, html)
        self.assertIn("Market-feed status by instrument", html)
        self.assertIn("Current strategy signal snapshots", html)
        self.assertIn("function signalRows()", html)
        self.assertIn("These are current pipeline snapshots, not a historical signal log.",
                      html)
        self.assertIn("Latest strategy candidate rejections", html)
        self.assertIn("not a complete or persisted rejection history", html)
        self.assertIn("state.last_closed_at", html)
        self.assertIn("rt.market_data_gate_enabled", html)
        self.assertIn("rt.rejected_market_data_candles", html)
        self.assertIn("Last closed-candle delivery", html)
        self.assertIn("Recent processed closed candles", html)
        self.assertIn("bounded in-memory candles successfully processed by PAPER", html)
        self.assertIn("local receipt timestamps and the browser clock", html)
        self.assertIn("Age since event receipt", html)
        self.assertIn("Developer details", html)
        self.assertIn("function capabilityDimension", html)
        self.assertIn("function renderPaperEntryControls", html)
        self.assertIn("Enable new PAPER entries", html)
        self.assertIn("existing open positions continue their management path", html)
        self.assertIn("function drawdownCurve", html)
        self.assertIn("ALLOWLISTED SUMMARY VIEW", html)
        self.assertIn("function renderHistoricalArchiveSummaries(artifacts)", html)
        self.assertIn("Known worker and subscription status", html)
        self.assertIn("UNVERIFIED_ARCHIVE", html)
        self.assertIn("does not expose artifact contents", html)

    def test_settings_gate_is_opt_in_and_tokenless_enable_fails_closed(self):
        import config.settings as settings_module
        settings = settings_module.settings
        saved = (settings.PAPER_MONITORING_ENABLED,
                 settings.PAPER_MONITORING_TOKEN,
                 settings.PAPER_MONITORING_PORT,
                 settings.LIVE_MODE, settings.PAPER_MODE)
        try:
            settings.PAPER_MONITORING_ENABLED = False
            settings.PAPER_MONITORING_TOKEN = ""
            self.assertIsNone(paper_workstation.start_from_settings(
                self.engine, self.lifecycle
            ))
            settings.PAPER_MONITORING_ENABLED = True
            settings.LIVE_MODE = True
            settings.PAPER_MODE = False
            with self.assertRaisesRegex(RuntimeError, "LIVE-configured"):
                PaperMonitoringServer(
                    self.engine, self.lifecycle, token="temporary-test-token", port=0
                )
            settings.LIVE_MODE = False
            settings.PAPER_MODE = True
            with self.assertRaisesRegex(RuntimeError, "without token"):
                paper_workstation.start_from_settings(self.engine, self.lifecycle)
            settings.PAPER_MONITORING_TOKEN = "temporary-test-token"
            settings.PAPER_MONITORING_PORT = 0
            server = paper_workstation.start_from_settings(self.engine, self.lifecycle)
            self.assertTrue(server.running())
            self.assertEqual(server.host, "127.0.0.1")
            paper_workstation.stop(server)
        finally:
            (settings.PAPER_MONITORING_ENABLED, settings.PAPER_MONITORING_TOKEN,
             settings.PAPER_MONITORING_PORT, settings.LIVE_MODE,
             settings.PAPER_MODE) = saved


class TestLifecycleDiagnostics(unittest.TestCase):
    def test_persisted_order_history_is_bounded_redacted_and_visible_during_unresolved_state(self):
        from core.paper_trading.paper_lifecycle_store import PaperLifecycleStore

        with tempfile.TemporaryDirectory() as directory:
            store = PaperLifecycleStore(Path(directory) / "lifecycle.sqlite3")
            try:
                candle_id = store.begin_candle(
                    bar_key="synthetic-order-history",
                    policy_state={"strategy_id": "strat_synthetic"},
                    execution_gate={"paper_mode": True},
                    decision_context={"source": "test"},
                )
                decision_id = store.begin_order(
                    candle_id=candle_id, order_id="order-rejected",
                    setup_id="setup-rejected",
                )
                store.finish_order(
                    decision_id=decision_id, status="REJECTED",
                    reason="policy_refused token=synthetic-secret",
                )
                store.finish_candle(
                    candle_id=candle_id, total_bars=1,
                    account={"balance": 100.0}, open_trade=None,
                )
                unresolved_candle = store.begin_candle(
                    bar_key="synthetic-unresolved-order-history",
                    policy_state={"strategy_id": "strat_synthetic"},
                    execution_gate={"paper_mode": True},
                    decision_context={"source": "test"},
                )
                unresolved_decision = store.begin_order(
                    candle_id=unresolved_candle, order_id="order-unresolved",
                    setup_id="setup-unresolved",
                )
                store.finish_order(
                    decision_id=unresolved_decision, status="UNRESOLVED",
                    reason="ambiguous injected failure",
                )

                result = store.diagnostics_snapshot(event_limit=10)

                by_id = {row["order_id"]: row for row in result["order_history"]}
                self.assertEqual(by_id["order-rejected"]["status"], "REJECTED")
                self.assertEqual(by_id["order-rejected"]["setup_id"], "setup-rejected")
                self.assertEqual(by_id["order-unresolved"]["status"], "UNRESOLVED")
                serialized = json.dumps(result)
                self.assertIn("[REDACTED]", serialized)
                self.assertNotIn("synthetic-secret", serialized)
            finally:
                store.close()

    def test_persisted_order_history_is_separate_from_volatile_intents(self):
        from core.monitoring.paper_workstation import _orders_with_persisted_history

        runtime_intent = {"order_id": "volatile-1", "status": "FILLED"}
        engine = SimpleNamespace(runtimes={"BTCUSDT": SimpleNamespace(
            symbol="BTCUSDT", executed_intents=[runtime_intent],
        )})
        lifecycle = {"available": True, "errors": [], "records": [{
            "runtime": "BTCUSDT", "order_history": [{
                "order_id": "stored-1", "status": "REJECTED",
                "setup_id": "setup-1", "reason": "policy_refused",
            }],
        }]}

        result = _orders_with_persisted_history(engine, lifecycle)

        self.assertEqual(result["BTCUSDT"]["intents"], [runtime_intent])
        self.assertEqual(result["persisted_history"]["records"][0]["order_id"],
                         "stored-1")
        self.assertEqual(result["persisted_history"]["records"][0]["runtime"],
                         "BTCUSDT")

    def test_persisted_closed_trades_are_separate_from_runtime_analytics(self):
        from core.monitoring.paper_workstation import _persisted_completed_trades

        trade = {"trade_id": "closed-1", "strategy_id": "strategy-a",
                 "symbol": "BTCUSDT", "status": "CLOSED", "pnl": 12.5}
        state = {"closed_trades": [trade]}
        runtime = SimpleNamespace(
            symbol="BTCUSDT",
            paper_lifecycle=SimpleNamespace(load_state=lambda: state),
        )

        result = _persisted_completed_trades(
            SimpleNamespace(_runtimes={"BTCUSDT": runtime})
        )

        self.assertTrue(result["available"])
        self.assertEqual(len(result["records"]), 1)
        self.assertEqual(result["records"][0]["history_source"],
                         "validated_paper_lifecycle_store")
        self.assertEqual(result["records"][0]["trade_id"], "closed-1")
        self.assertEqual(result["records"][0]["runtime"], "BTCUSDT")
        self.assertEqual(trade, {"trade_id": "closed-1", "strategy_id": "strategy-a",
                                 "symbol": "BTCUSDT", "status": "CLOSED", "pnl": 12.5})

    def test_persisted_strategy_summary_covers_all_closed_rows_and_fails_closed_on_bad_identity(self):
        from core.monitoring.paper_workstation import _persisted_completed_trades

        btc_rows = [
            {"trade_id": "a-win", "strategy_id": "strategy-a", "status": "CLOSED",
             "pnl": 8.0, "commission": 1.0, "slippage": 1.0},
            {"trade_id": "a-loss", "strategy_id": "strategy-a", "status": "CLOSED",
             "pnl": -3.0, "commission": 0.5, "slippage": 0.5},
            {"trade_id": "a-win-no-cost", "strategy_id": "strategy-a", "status": "CLOSED",
             "pnl": 1.0},
            {"trade_id": "b-win", "strategy_id": "strategy-b", "status": "CLOSED",
             "pnl": 4.0, "commission": 1.0, "slippage": 1.0},
            {"trade_id": "missing-strategy", "status": "CLOSED", "pnl": 50.0},
        ]
        eth_rows = [
            {"trade_id": "eth-a-win", "strategy_id": "strategy-a", "status": "CLOSED",
             "pnl": 5.0, "commission": 0.0, "slippage": 0.0},
        ]
        runtimes = {
            "BTCUSDT": SimpleNamespace(
                symbol="BTCUSDT",
                paper_lifecycle=SimpleNamespace(
                    load_state=lambda: {"closed_trades": btc_rows}
                ),
            ),
            "ETHUSDT": SimpleNamespace(
                symbol="ETHUSDT",
                paper_lifecycle=SimpleNamespace(
                    load_state=lambda: {"closed_trades": eth_rows}
                ),
            ),
        }

        result = _persisted_completed_trades(
            SimpleNamespace(_runtimes=runtimes), limit=2
        )

        summary = result["strategy_performance"]
        self.assertEqual(len(result["records"]), 2)
        self.assertTrue(result["history_truncated"])
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["scope"],
                         "ALL_CLOSED_ROWS_IN_CURRENTLY_ATTACHED_LIFECYCLE_STORES")
        self.assertEqual(summary["source_closed_rows"], 6)
        self.assertEqual(summary["included_rows"], 5)
        self.assertEqual(summary["excluded_rows"], 1)
        self.assertEqual(
            [(row["runtime"], row["strategy_id"]) for row in summary["groups"]],
            [("BTCUSDT", "strategy-a"), ("BTCUSDT", "strategy-b"),
             ("ETHUSDT", "strategy-a")],
        )
        strategy_a = summary["groups"][0]
        self.assertEqual(strategy_a["closed_trades"], 3)
        self.assertEqual(strategy_a["net_profit"], 6.0)
        self.assertEqual(strategy_a["wins"], 2)
        self.assertEqual(strategy_a["losses"], 1)
        self.assertIsNone(strategy_a["reported_costs"])
        self.assertEqual(strategy_a["cost_rows"], 2)
        self.assertEqual(summary["groups"][1]["profit_factor"], "UNBOUNDED")

    def test_strategy_summary_is_partial_when_an_active_runtime_has_no_lifecycle_store(self):
        from core.monitoring.paper_workstation import _persisted_completed_trades

        stored_runtime = SimpleNamespace(
            symbol="BTCUSDT",
            paper_lifecycle=SimpleNamespace(load_state=lambda: {"closed_trades": []}),
        )
        runtime_without_store = SimpleNamespace(symbol="ETHUSDT")
        result = _persisted_completed_trades(SimpleNamespace(
            _runtimes={"BTCUSDT": stored_runtime, "ETHUSDT": runtime_without_store}
        ))

        self.assertTrue(result["available"])
        summary = result["strategy_performance"]
        self.assertFalse(summary["complete"])
        self.assertEqual(summary["store_count"], 1)
        self.assertEqual(summary["runtime_count"], 2)
        self.assertEqual(summary["runtimes_without_store"], ["ETHUSDT"])

    def test_persisted_trade_history_reports_integrity_or_shape_failure(self):
        from core.monitoring.paper_workstation import _persisted_completed_trades

        runtime = SimpleNamespace(
            symbol="BTCUSDT",
            paper_lifecycle=SimpleNamespace(
                load_state=lambda: {"closed_trades": [{"trade_id": "open", "status": "OPEN"}]}
            ),
        )
        result = _persisted_completed_trades(
            SimpleNamespace(_runtimes={"BTCUSDT": runtime})
        )

        self.assertFalse(result["available"])
        self.assertEqual(result["records"], [])
        self.assertEqual(result["errors"][0]["reason"],
                         "lifecycle_history_unavailable: ValueError")


    def test_unresolved_records_are_visible_without_recovery_or_mutation(self):
        from core.paper_trading.paper_lifecycle_store import (
            LifecycleRecoveryRequired,
            PaperLifecycleStore,
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lifecycle.sqlite3"
            store = PaperLifecycleStore(path)
            try:
                candle_id = store.begin_candle(
                    bar_key="synthetic-boundary",
                    policy_state={"strategy_id": "strat_synthetic"},
                    execution_gate={"paper_mode": True},
                    decision_context={"source": "test"},
                )
                store.mark_candle_unresolved(
                    candle_id=candle_id,
                    reason="injected_diagnostic_only token=synthetic-secret",
                )
                with self.assertRaises(LifecycleRecoveryRequired):
                    store.load_state()
                before = store._db.execute(
                    "SELECT status FROM candles WHERE candle_id=?", (candle_id,)
                ).fetchone()["status"]

                result = store.diagnostics_snapshot()
                after = store._db.execute(
                    "SELECT status FROM candles WHERE candle_id=?", (candle_id,)
                ).fetchone()["status"]

                self.assertEqual(before, "UNRESOLVED")
                self.assertEqual(after, "UNRESOLVED")
                self.assertEqual(result["unresolved_candles"][0]["candle_id"], candle_id)
                serialized = json.dumps(result)
                self.assertIn("injected_diagnostic_only", serialized)
                self.assertIn("[REDACTED]", serialized)
                self.assertNotIn("synthetic-secret", serialized)
                self.assertNotIn("account_json", json.dumps(result))
                self.assertNotIn("trade_json", json.dumps(result))
            finally:
                store.close()


class TestMonitoringServiceIntegration(unittest.TestCase):
    def test_paper_service_starts_and_stops_readonly_surface_separately(self):
        import config.settings as settings_module
        from core.monitoring import service

        settings = settings_module.settings
        saved = (settings.CONTROL_API_ENABLED, settings.CONTROL_API_TOKEN,
                 settings.PAPER_MONITORING_ENABLED,
                 settings.PAPER_MONITORING_TOKEN,
                 settings.PAPER_MONITORING_PORT)
        lifecycle = control_server = monitor = None
        try:
            settings.CONTROL_API_ENABLED = False
            settings.CONTROL_API_TOKEN = ""
            settings.PAPER_MONITORING_ENABLED = True
            settings.PAPER_MONITORING_TOKEN = "temporary-integration-token"
            settings.PAPER_MONITORING_PORT = 0
            with patch("core.remote.service.start_remote_gateway", return_value=None):
                lifecycle, control_server = service.start_paper_service(
                    _PollingEngine(), poll_interval_seconds=0.01
                )
            monitor = service._active_readonly_server
            self.assertIsNone(control_server)
            self.assertIsNotNone(monitor)
            self.assertTrue(monitor.running())
            self.assertTrue(lifecycle.running())
            lifecycle.stop()
            service.block_until_stopped(lifecycle, control_server)
            self.assertFalse(monitor.running())
        finally:
            if lifecycle is not None and lifecycle.running():
                lifecycle.stop()
            if monitor is not None and monitor.running():
                paper_workstation.stop(monitor)
            (settings.CONTROL_API_ENABLED, settings.CONTROL_API_TOKEN,
             settings.PAPER_MONITORING_ENABLED, settings.PAPER_MONITORING_TOKEN,
             settings.PAPER_MONITORING_PORT) = saved


class TestWorkstationSnapshot(unittest.TestCase):
    def test_known_worker_health_is_bounded_detached_and_redacts_error_text(self):
        live_thread = SimpleNamespace(is_alive=lambda: True)
        stopped_thread = SimpleNamespace(is_alive=lambda: False)
        subscription = SimpleNamespace(state=SimpleNamespace(
            status="RECONNECTING", last_error="secret-bearing raw error text"))
        transport = SimpleNamespace(_pump_thread=live_thread,
                                    _threads={"BTCUSDT": stopped_thread})
        engine = SimpleNamespace(
            refresh_scheduler=SimpleNamespace(
                _thread=live_thread, refresh_in_progress=True,
                last_refresh_error="sensitive provider response"),
            subscriptions=SimpleNamespace(
                _workers={"BTCUSDT": subscription}, transport=transport),
        )
        lifecycle = SimpleNamespace(_thread=live_thread)

        result = _known_worker_health(engine, lifecycle)

        self.assertTrue(result["available"])
        self.assertEqual(result["coverage"], "KNOWN_COMPONENTS_ONLY")
        rows = result["workers"]
        by_component = {row["component"]: row for row in rows}
        self.assertEqual(by_component["engine_lifecycle_poll_loop"]["state"], "RUNNING")
        self.assertEqual(by_component["universe_refresh"]["state"], "RUNNING")
        self.assertEqual(by_component["universe_refresh"]["error_status"], "ERROR_RECORDED")
        self.assertEqual(by_component["market_data_subscription"]["state"], "RECONNECTING")
        self.assertEqual(by_component["market_data_subscription"]["error_status"], "ERROR_RECORDED")
        self.assertEqual(by_component["multiplexed_transport_pump"]["thread_alive"], True)
        self.assertEqual(by_component["transport_poll"]["scope"], "symbol BTCUSDT")
        self.assertEqual(result["truncated_count"], 0)
        self.assertNotIn("secret-bearing raw error text", json.dumps(result))
        self.assertNotIn("sensitive provider response", json.dumps(result))

    def test_signal_snapshot_serializes_internal_runtime_values_without_returning_handles(self):
        from core.monitoring.api_server import _market_snapshot, _signal_snapshot

        signal = {
            "strategy_id": "strategy-a",
            "direction": "BULLISH",
            "setup_id": "setup-1",
            "entry": 100.0,
        }
        context = SimpleNamespace(
            market={"symbol": "BTCUSDT", "timeframe": "1m",
                    "mark_price": 101.0},
            execution_signal=signal,
            execution_signals=[signal],
        )
        runtime = SimpleNamespace(
            symbol="BTCUSDT",
            _pipeline=SimpleNamespace(context=context),
        )
        engine = SimpleNamespace(_runtimes={"runtime-1": runtime})

        result = _signal_snapshot(engine)
        market_result = _market_snapshot(engine)
        self.assertEqual(market_result["BTCUSDT"]["mark_price"], 101.0)
        self.assertEqual(result["BTCUSDT"]["signal"]["strategy_id"], "strategy-a")
        self.assertEqual(result["BTCUSDT"]["signals"][0]["setup_id"], "setup-1")
        self.assertEqual(result["BTCUSDT"]["rejections"], [])
        signal["direction"] = "MUTATED_AFTER_SNAPSHOT"
        self.assertEqual(result["BTCUSDT"]["signal"]["direction"], "BULLISH")
        self.assertIsNot(result["BTCUSDT"]["signal"], signal)

    def test_signal_snapshot_includes_bounded_detached_rejection_diagnostics(self):
        from core.monitoring.api_server import _signal_snapshot

        class Candidate:
            strategy_id = "strategy-a"
            entry = 100
            stop_loss = 95
            take_profit = 110
            risk_reward = 2.0
            confidence = 0.75

        class Rejection:
            direction = "LONG"
            reasons = ["policy_refused"]
            candidate = Candidate()

        class DecisionEngine:
            rejected = [Rejection()]

        pipeline = SimpleNamespace(
            context=SimpleNamespace(strategy_id="strategy-a"),
            world=SimpleNamespace(engines=[DecisionEngine()]),
        )
        runtime = SimpleNamespace(symbol="BTCUSDT", _pipeline=pipeline)
        engine = SimpleNamespace(_runtimes={"BTCUSDT": runtime})

        result = _signal_snapshot(engine)["BTCUSDT"]["rejections"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["strategy_id"], "strategy-a")
        self.assertEqual(result[0]["reasons"], ["policy_refused"])
        self.assertEqual(result[0]["risk_reward"], 2.0)
        self.assertNotIsInstance(result[0], Rejection)

    def test_feed_snapshot_keeps_closed_delivery_and_runtime_gate_evidence(self):
        from core.monitoring.api_server import (
            _runtime_status_snapshot,
            _subscription_snapshot,
        )
        from data.realtime.subscription_state import SubscriptionState

        state = SubscriptionState(
            symbol="BTCUSDT", status="LIVE", received=7, delivered=3,
            last_seen_at=1_800_000_100, last_closed_at=1_800_000_060,
        )

        class _Subscriptions:
            errors = ()

            def statuses(self):
                return {"BTCUSDT": state}

        class _FeedEngine:
            subscriptions = _Subscriptions()

            def statuses(self):
                return {"BTCUSDT": {
                    "symbol": "BTCUSDT",
                    "instrument_id": "DELTA:BTCUSDT:SPOT",
                    "market_data_gate_enabled": True,
                    "rejected_market_data_candles": 2,
                    "processed_bars": 3,
                    "subscription_status": state,
                }}

        engine = _FeedEngine()
        subscription = _subscription_snapshot(engine)
        runtime = _runtime_status_snapshot(engine)
        observed = subscription["statuses"]["BTCUSDT"]
        self.assertEqual(observed["last_closed_at"], 1_800_000_060)
        self.assertEqual(observed["delivered"], 3)
        self.assertTrue(runtime["BTCUSDT"]["market_data_gate_enabled"])
        self.assertEqual(runtime["BTCUSDT"]["rejected_market_data_candles"], 2)

    def test_paper_runtime_snapshot_exposes_starting_balance_per_instrument(self):
        from core.runtime.paper_runtime import PaperRuntime

        runtime = PaperRuntime.__new__(PaperRuntime)
        runtime.instrument = SimpleNamespace(
            symbol="BTCUSDT", exchange="DELTA",
            instrument_id="DELTA:BTCUSDT:SPOT",
        )
        runtime.retired = False
        runtime.market_data_max_age_seconds = None
        runtime.rejected_market_data_candles = 0
        runtime.starting_balance_explicit = False
        runtime.local_starting_capital_required = False
        runtime._engine = SimpleNamespace(
            current_trade=None,
            _registry=SimpleNamespace(all=lambda: ()),
            processed_bars=0,
            account=SimpleNamespace(
                state=SimpleNamespace(
                    starting_balance=2500.0,
                    free_margin=1800.0,
                    used_margin=700.0,
                    realized_pnl=125.0,
                    unrealized_pnl=-25.0,
                ),
                balance=2500.0,
                equity=2500.0,
            ),
        )

        snapshot = runtime.state()

        self.assertEqual(snapshot["starting_balance"], 2500.0)
        self.assertEqual(snapshot["balance"], 2500.0)
        self.assertEqual(snapshot["free_margin"], 1800.0)
        self.assertEqual(snapshot["used_margin"], 700.0)
        self.assertEqual(snapshot["realized_pnl"], 125.0)
        self.assertEqual(snapshot["unrealized_pnl"], -25.0)

    def test_processed_closed_candle_read_model_is_bounded_and_detached(self):
        from core.monitoring.paper_workstation import _processed_closed_candles

        source = {
            "timestamp": 1_800_000_000,
            "timestamp_semantics": "UTC_EPOCH_SECONDS_CANDLE_START",
            "symbol": "BTCUSDT",
            "open": 100.0,
            "high": 102.0,
            "low": 99.0,
            "close": 101.0,
            "volume": 1.0,
            "closed": True,
            "freshness_gate_enabled": True,
        }
        runtime = SimpleNamespace(
            symbol="BTCUSDT",
            processed_closed_candles=tuple(dict(source) for _ in range(125)),
        )
        result = _processed_closed_candles(
            SimpleNamespace(_runtimes={"runtime": runtime})
        )
        self.assertEqual(len(result["BTCUSDT"]), 120)
        self.assertEqual(result["BTCUSDT"][0]["timestamp"], source["timestamp"])
        source["close"] = -1
        self.assertEqual(result["BTCUSDT"][0]["close"], 101.0)

    def test_market_data_gate_decisions_are_bounded_detached_and_untimestamped(self):
        from core.exchanges.paper_data_quality_gate import PaperDataGateDecision
        from core.monitoring.paper_workstation import _market_data_gate_decisions

        decisions = [PaperDataGateDecision(
            accepted=index % 2 == 0,
            reason_codes=("PAPER_DATA_ACCEPTED",) if index % 2 == 0 else ("MARKET_DATA_STALE",),
            symbol="BTCUSDT",
            source="paper-candle",
        ) for index in range(60)]
        runtime = SimpleNamespace(symbol="BTCUSDT", market_data_gate_decisions=decisions)
        result = _market_data_gate_decisions(
            SimpleNamespace(_runtimes={"runtime": runtime})
        )

        self.assertEqual(len(result["BTCUSDT"]), 50)
        self.assertFalse(result["BTCUSDT"][0]["accepted"])
        self.assertEqual(result["BTCUSDT"][0]["reason_codes"], ["MARKET_DATA_STALE"])
        self.assertNotIn("timestamp", result["BTCUSDT"][0])
        result["BTCUSDT"][0]["reason_codes"].append("local mutation")
        self.assertEqual(decisions[-1].reason_codes, ("MARKET_DATA_STALE",))

    def test_missing_runtime_sources_are_explicitly_unavailable(self):
        result = build_workstation_snapshot(_EmptyEngine(), _Lifecycle())
        self.assertEqual(result["mode"], "PAPER_READ_ONLY")
        self.assertEqual(result["workspaces"]["runtime"]["availability"],
                         "UNAVAILABLE")
        self.assertEqual(result["workspaces"]["positions"]["availability"],
                         "UNAVAILABLE")
        self.assertEqual(result["workspaces"]["trades"]["availability"],
                         "UNAVAILABLE")
        research = result["workspaces"]["research"]
        self.assertEqual(research["availability"], "AVAILABLE")
        self.assertEqual(research["data"]["catalog_type"],
                         "ARCHIVE_FILE_INVENTORY_ONLY")
        self.assertTrue(research["data"]["artifacts"])
        self.assertNotIn("content", research["data"]["artifacts"][0])
        candle_catalog = research["data"]["local_candle_datasets"]
        self.assertEqual(candle_catalog["catalog_type"],
                         "LOCAL_CANDLE_DATASET_METADATA_ONLY")
        if candle_catalog["datasets"]:
            self.assertEqual(candle_catalog["datasets"][0]["status"],
                             "UNVERIFIED_LOCAL_CACHE")
            self.assertNotIn("raw", candle_catalog["datasets"][0])
        capabilities = result["workspaces"]["capabilities"]["data"]
        self.assertEqual(len(capabilities), 22)
        by_name = {row["name"]: row for row in capabilities}
        self.assertEqual(by_name["Local Delta credential vault"]["status"],
                         "BLOCKED")
        self.assertFalse(by_name["Local Delta credential vault"]["runtime_available"])
        diagnostic = by_name["Local diagnostic backtests"]
        self.assertFalse(diagnostic["runtime_available"])
        self.assertEqual(diagnostic["status"], "UNVERIFIED")
        self.assertEqual(diagnostic["data_readiness"], "UNVERIFIED")
        backup = by_name["Offline local-state backup and restore"]
        self.assertFalse(backup["runtime_available"])
        self.assertEqual(backup["status"], "IMPLEMENTED_LIMITED")
        self.assertIn("stop the engine", backup["reason"])
        self.assertIn("scripts/local_platform_data.py", backup["source_reference"])
        auth_audit = by_name["Operator authentication audit"]
        self.assertFalse(auth_audit["runtime_available"])
        self.assertEqual(auth_audit["status"], "UNVERIFIED")

    def test_transport_absence_is_explicitly_not_initialized(self):
        result = _market_data_transport_snapshot(_EmptyEngine())
        self.assertEqual(result["status"], "NOT_INITIALIZED")
        self.assertEqual(result["rest_fallback"], "NOT_CONFIGURED")

    def test_rest_transport_snapshot_exposes_detached_poll_health_without_claims(self):
        from data.realtime.verified_rest_candle_transport import (
            VerifiedRestCandleTransport,
        )

        transport = object.__new__(VerifiedRestCandleTransport)
        transport._lock = threading.RLock()
        transport._stats = {
            "BTCUSDT": {
                "polls": 3,
                "delivered": 2,
                "failures": 0,
                "last_ok": 1_700_000_060,
                "last_market_data": 1_700_000_000,
                "last_error": None,
                "watermark": 1_700_000_000,
                "dispatch_rejections": 1,
                "dispatch_rejections_by_reason": {
                    "MARKET_DATA_VOLUME_UNAVAILABLE": 1,
                },
                "last_dispatch_reason": "MARKET_DATA_VOLUME_UNAVAILABLE",
            },
        }
        transport.resolution = "1m"
        transport.bar_seconds = 60
        transport.poll_interval = 15.0
        transport.clock = lambda: 1_700_000_060
        transport.history = SimpleNamespace(rest=SimpleNamespace(
            base_url="https://api.delta.exchange",
        ))
        engine = SimpleNamespace(
            subscriptions=SimpleNamespace(transport=transport),
        )

        result = _market_data_transport_snapshot(engine)

        self.assertEqual(result["transport_type"], "VerifiedRestCandleTransport")
        self.assertEqual(result["transport_mode"], "DELTA_PUBLIC_REST")
        self.assertEqual(result["endpoint"], "https://api.delta.exchange")
        self.assertEqual(result["environment"], "GLOBAL_PRODUCTION")
        self.assertEqual(result["websocket_state"], "NOT_USED_BY_SELECTED_REST_TRANSPORT")
        self.assertEqual(result["rest_fallback"], "NOT_CONFIGURED")
        self.assertEqual(result["symbols"][0]["status"], "LAST_POLL_OK")
        self.assertEqual(result["symbols"][0]["provider_rows_received"], 0)
        self.assertEqual(result["symbols"][0]["provider_rows_admitted"], 0)
        self.assertEqual(result["symbols"][0]["accepted_closed_candles"], 2)
        self.assertEqual(result["symbols"][0]["candle_age_seconds"], 0)
        self.assertEqual(result["symbols"][0]["stale_after_seconds"], 90)
        self.assertEqual(result["symbols"][0]["delivered_closed_candles"], 2)
        self.assertEqual(result["symbols"][0]["dispatch_rejections"], 1)
        self.assertEqual(result["symbols"][0]["last_dispatch_reason"], "MARKET_DATA_VOLUME_UNAVAILABLE")
        self.assertEqual(result["symbols"][0]["dispatch_rejections_by_reason"], {
            "MARKET_DATA_VOLUME_UNAVAILABLE": 1,
        })
        self.assertEqual(result["symbols"][0]["last_successful_poll_at"], 1_700_000_060)
        self.assertIn("do not certify", result["detail"])
        result["symbols"][0]["status"] = "local mutation"
        self.assertIsNone(transport._stats["BTCUSDT"]["last_error"])

    def test_missing_interval_snapshot_reports_recorded_gap_without_certification(self):
        from data.realtime.verified_rest_candle_transport import (
            VerifiedRestCandleTransport,
        )

        tracker = SimpleNamespace(status=lambda venue, symbol, resolution: {
            "status": "DATA_GAP_UNREPAIRED",
            "gaps": [SimpleNamespace(after_start=100, before_start=280,
                                      missing_candles=2)],
            "missing_candles": 2,
        })
        transport = object.__new__(VerifiedRestCandleTransport)
        transport._lock = threading.RLock()
        transport._stats = {"BTCUSDT": {"polls": 1}}
        transport.resolution = "1m"
        transport.stream = SimpleNamespace(continuity=tracker)
        engine = SimpleNamespace(subscriptions=SimpleNamespace(transport=transport))

        result = paper_workstation._missing_interval_evidence(engine)
        self.assertEqual(result["availability"], "AVAILABLE")
        self.assertEqual(result["data"]["records"][0]["known_missing_candles"], 2)
        self.assertIn("not a continuity certificate", result["data"]["limitations"][0])

    def test_missing_interval_snapshot_stays_unavailable_without_tracker_evidence(self):
        result = paper_workstation._missing_interval_evidence(_EmptyEngine())
        self.assertEqual(result["availability"], "UNAVAILABLE")

    def test_transport_snapshot_exposes_only_recorded_gap_evidence(self):
        from data.realtime.verified_rest_candle_transport import (
            VerifiedRestCandleTransport,
        )

        gap = SimpleNamespace(after_start=100, before_start=280, missing_candles=2)
        tracker = SimpleNamespace(status=lambda venue, symbol, resolution: {
            "status": "DATA_GAP_UNREPAIRED",
            "gaps": [gap],
            "missing_candles": 2,
        })
        transport = object.__new__(VerifiedRestCandleTransport)
        transport._lock = threading.RLock()
        transport._stats = {"BTCUSDT": {"polls": 1, "delivered": 0}}
        transport.resolution = "1m"
        transport.stream = SimpleNamespace(continuity=tracker)
        engine = SimpleNamespace(
            subscriptions=SimpleNamespace(transport=transport),
        )

        result = _market_data_transport_snapshot(engine)
        row = result["symbols"][0]

        self.assertEqual(row["continuity_observation"], "UNREPAIRED_GAPS_OBSERVED")
        self.assertEqual(row["known_missing_candles"], 2)
        self.assertEqual(row["known_gap_ranges"], [{
            "after_start": 100, "before_start": 280, "missing_candles": 2,
        }])
        row["known_gap_ranges"][0]["after_start"] = -1
        self.assertEqual(gap.after_start, 100)

    def test_transport_snapshot_does_not_certify_no_recorded_gap_as_continuity(self):
        from data.realtime.verified_rest_candle_transport import (
            VerifiedRestCandleTransport,
        )

        transport = object.__new__(VerifiedRestCandleTransport)
        transport._lock = threading.RLock()
        transport._stats = {"BTCUSDT": {"polls": 1, "delivered": 1}}
        transport.resolution = "1m"
        transport.stream = SimpleNamespace(continuity=SimpleNamespace(
            status=lambda venue, symbol, resolution: {
                "status": "CONTINUOUS", "gaps": [], "missing_candles": 0,
            }
        ))
        engine = SimpleNamespace(
            subscriptions=SimpleNamespace(transport=transport),
        )

        row = _market_data_transport_snapshot(engine)["symbols"][0]
        self.assertEqual(
            row["continuity_observation"],
            "NO_GAP_RECORDED_IN_OBSERVED_CANDLES",
        )
        self.assertIn("do not certify", _market_data_transport_snapshot(engine)["detail"])

    def test_local_admin_capability_is_explicit_and_limited(self):
        result = build_workstation_snapshot(
            _EmptyEngine(), _Lifecycle(),
            local_exchange_credentials_available=True,
        )
        by_name = {row["name"]: row for row in
                   result["workspaces"]["capabilities"]["data"]}
        credential = by_name["Local Delta credential vault"]
        self.assertEqual(credential["status"], "IMPLEMENTED_LIMITED")
        self.assertTrue(credential["runtime_available"])
        self.assertIn("provider permissions are not independently verified",
                      credential["limitations"])

    def test_local_diagnostic_backtest_capability_is_separate_from_oos_research(self):
        result = build_workstation_snapshot(
            _EmptyEngine(), _Lifecycle(),
            local_diagnostic_backtest_available=True,
        )
        by_name = {row["name"]: row for row in
                   result["workspaces"]["capabilities"]["data"]}
        diagnostic = by_name["Local diagnostic backtests"]
        self.assertEqual(diagnostic["status"], "IMPLEMENTED_LIMITED")
        self.assertTrue(diagnostic["runtime_available"])
        self.assertEqual(diagnostic["data_readiness"], "UNVERIFIED")
        self.assertIn("do not establish source authenticity",
                      diagnostic["limitations"])
        historical = by_name["Historical archive summaries and dataset metadata"]
        self.assertEqual(historical["status"], "IMPLEMENTED_LIMITED")
        self.assertEqual(historical["implementation"], "PARTIAL")
        self.assertEqual(historical["data_readiness"], "UNVERIFIED")

    def test_operator_auth_audit_capability_requires_server_permission(self):
        result = build_workstation_snapshot(
            _EmptyEngine(), _Lifecycle(),
            local_operator_auth_audit_available=True,
        )
        by_name = {row["name"]: row for row in
                   result["workspaces"]["capabilities"]["data"]}
        audit = by_name["Operator authentication audit"]
        self.assertEqual(audit["status"], "IMPLEMENTED_LIMITED")
        self.assertTrue(audit["runtime_available"])
        self.assertEqual(audit["data_readiness"], "UNVERIFIED")
        self.assertIn("Event details and secret material are not exposed",
                      audit["limitations"])

    def test_research_archive_inventory_exposes_metadata_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "phase_test.json"
            artifact.write_text('{"result": "must not be returned"}', encoding="utf-8")
            (root / "notes.txt").write_text("not an archive artifact", encoding="utf-8")

            inventory = paper_workstation.research_archive_inventory(root)

        self.assertTrue(inventory["inventory_complete"])
        self.assertEqual(inventory["catalog_type"], "ARCHIVE_FILE_INVENTORY_ONLY")
        self.assertEqual(len(inventory["artifacts"]), 1)
        row = inventory["artifacts"][0]
        self.assertEqual(row["name"], "phase_test.json")
        self.assertEqual(row["size_bytes"], len('{"result": "must not be returned"}'))
        self.assertEqual(row["sha256"], hashlib.sha256(
            b'{"result": "must not be returned"}'
        ).hexdigest())
        self.assertEqual(row["status"], "UNVERIFIED_ARCHIVE")
        self.assertFalse(row["summary_available"])
        self.assertNotIn("content", row)
        self.assertNotIn("result", row)

    def test_allowlisted_archive_summary_projects_only_known_fields(self):
        from core.monitoring.research_archive_summary import historical_research_summary

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "phase18_oos_validation.json"
            artifact.write_text(json.dumps({
                "phase": "18", "status": "HISTORICAL",
                "aggregate_results": {"wins": 4, "losses": 3,
                                       "secret": "must not be returned"},
                "per_period_results": [
                    {"period_id": "p1", "completed_trades": 7,
                     "private_payload": "must not be returned"},
                ],
                "credential": "must not be returned",
            }), encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            inventory = paper_workstation.research_archive_inventory(root)
            summary = historical_research_summary(digest, root=root)

        self.assertTrue(inventory["artifacts"][0]["summary_available"])
        self.assertEqual(summary["artifact_status"], "UNVERIFIED_ARCHIVE")
        self.assertEqual(summary["classification"],
                         "DIAGNOSTIC_ONLY_UNVERIFIED_ARCHIVE")
        self.assertEqual(summary["summary"]["overview"]["phase"], "18")
        self.assertEqual(summary["summary"]["aggregate"]["wins"], 4)
        self.assertEqual(summary["summary"]["periods"][0]["period_id"], "p1")
        serialized = json.dumps(summary)
        self.assertNotIn("must not be returned", serialized)
        self.assertNotIn("credential", serialized)
        self.assertEqual(summary["oos_independence"], "NOT_ESTABLISHED")

    def test_archive_summary_requires_current_allowlisted_fingerprint(self):
        from core.monitoring.research_archive_summary import historical_research_summary

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "phase18_oos_validation.json"
            artifact.write_text('{"aggregate_results":{"wins":1}}', encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            artifact.write_text('{"aggregate_results":{"wins":2}}', encoding="utf-8")
            stale = historical_research_summary(digest, root=root)
            unsupported = historical_research_summary("0" * 64, root=root)

        self.assertIsNone(stale)
        self.assertIsNone(unsupported)

    def test_local_candle_catalog_exposes_only_unverified_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [
                {"time": 300}, {"time": 60}, {"time": 60},
                {"time": 120}, {"time": False}, {"time": "180"},
                {"time": 180.5},
            ]
            fixture = {
                "schema_version": "gate-a-raw-v1",
                "symbol": "BTCUSDT",
                "timeframe": "1m",
                "requested": 8,
                "received": len(rows),
                "raw": rows,
            }
            (root / "candles.json").write_text(
                json.dumps(fixture), encoding="utf-8"
            )
            (root / "unsupported.json").write_text(
                json.dumps({"raw": []}), encoding="utf-8"
            )
            expected_sha256 = hashlib.sha256(
                (root / "candles.json").read_bytes()
            ).hexdigest()

            inventory = paper_workstation.local_candle_dataset_inventory(root)

        self.assertTrue(inventory["inventory_complete"])
        self.assertEqual(inventory["catalog_type"],
                         "LOCAL_CANDLE_DATASET_METADATA_ONLY")
        self.assertEqual(inventory["unsupported_count"], 1)
        self.assertEqual(len(inventory["datasets"]), 1)
        row = inventory["datasets"][0]
        self.assertEqual(row["name"], "candles.json")
        self.assertEqual(row["rows_declared"], 7)
        self.assertEqual(row["timestamps_valid"], 4)
        self.assertEqual(row["invalid_timestamp_rows"], 3)
        self.assertEqual(row["duplicate_timestamps"], 1)
        self.assertEqual(row["missing_intervals_estimate"], 2)
        self.assertEqual(row["status"], "UNVERIFIED_LOCAL_CACHE")
        self.assertEqual(row["sha256"], expected_sha256)
        self.assertNotIn("raw", row)
        self.assertNotIn("content", row)
        self.assertIn("not a provider signature", " ".join(inventory["limitations"]))

    def test_capability_dimensions_separate_runtime_and_data_readiness(self):
        from core.monitoring.paper_workstation import _capabilities

        sections = {
            "health": {"availability": "AVAILABLE", "data": {}},
            "data": {"availability": "AVAILABLE", "data": {
                "subscriptions": {
                    "enabled": True,
                    "symbols": ["BTCUSDT"],
                    "statuses": {"BTCUSDT": {
                        "status": "RECONNECTING", "received": 0,
                    }},
                },
            }},
            "strategies": {"availability": "AVAILABLE", "data": {
                "definitions": {},
            }},
            "positions": {"availability": "AVAILABLE", "data": {}},
            "trades": {"availability": "AVAILABLE", "data": {"completed": []}},
            "orders": {"availability": "AVAILABLE", "data": {}},
            "lifecycle": {"availability": "AVAILABLE", "data": {"records": []}},
            "research": {"availability": "UNAVAILABLE", "data": None},
            "risk": {"availability": "AVAILABLE", "data": {}},
        }
        rows = _capabilities(_EmptyEngine(), sections)
        by_name = {row["name"]: row for row in rows}
        feed = by_name["Feed and market observability"]
        self.assertEqual(feed["runtime_availability"], "AVAILABLE")
        self.assertEqual(feed["data_readiness"], "EMPTY")
        self.assertEqual(feed["implementation"], "PARTIAL")
        research = by_name["Historical archive summaries and dataset metadata"]
        self.assertEqual(research["status"], "IMPLEMENTED_LIMITED")
        self.assertEqual(research["implementation"], "PARTIAL")
        self.assertEqual(research["data_readiness"], "UNVERIFIED")
        self.assertFalse(research["runtime_available"])

        available_sections = dict(sections)
        available_sections["research"] = {
            "availability": "AVAILABLE",
            "data": {"artifacts": [{"name": "archive.json"}],
                     "local_candle_datasets": {"datasets": []}},
        }
        available_research = {
            row["name"]: row for row in
            _capabilities(_EmptyEngine(), available_sections)
        }["Historical archive summaries and dataset metadata"]
        self.assertEqual(available_research["status"], "IMPLEMENTED_LIMITED")
        self.assertTrue(available_research["runtime_available"])
        self.assertEqual(available_research["data_readiness"], "UNVERIFIED")
        live = by_name["Broker connectivity and live execution"]
        self.assertEqual(live["runtime_availability"], "DISABLED")
        self.assertEqual(live["data_readiness"], "UNSUPPORTED")


if __name__ == "__main__":
    unittest.main()

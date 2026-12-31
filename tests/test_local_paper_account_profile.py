from __future__ import annotations

import json
from pathlib import Path
from decimal import Decimal
import tempfile
import threading
import unittest
from unittest import mock
from types import SimpleNamespace

from core.local_paper_account_profile import (
    LocalPaperAccountProfileError,
    LocalPaperAccountProfileStore,
    apply_local_paper_account_profile,
)


class LocalPaperAccountProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "QuantEngine" / "local-platform" / "paper-account-profile.json"
        self.store = LocalPaperAccountProfileStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_profile_has_no_instrument_seed(self):
        env = {}
        profile = apply_local_paper_account_profile(self.root, env)
        self.assertEqual(profile["configured_instrument_ids"], [])
        self.assertEqual(profile["starting_balances"], {})
        self.assertEqual(env["QE_PAPER_STARTING_BALANCES_JSON"], "{}")
        self.assertEqual(env["QE_PAPER_STARTING_BALANCE_PROFILE_ENABLED"], "True")

    def test_explicit_amount_is_scoped_to_canonical_instrument(self):
        saved = self.store.save("DELTA:BTCUSDT", Decimal("2500.75"))
        saved = self.store.save("DELTA:ETHUSDT", 900)
        self.assertEqual(saved["configured_instrument_ids"],
                         ["DELTA:BTCUSDT", "DELTA:ETHUSDT"])
        self.assertEqual(saved["starting_balances"]["DELTA:BTCUSDT"], 2500.75)
        self.assertEqual(saved["starting_balances"]["DELTA:ETHUSDT"], 900)
        self.assertEqual(saved["starting_balances_decimal"]["DELTA:BTCUSDT"], "2500.75")
        env = {}
        profile = apply_local_paper_account_profile(self.root, env)
        self.assertEqual(json.loads(env["QE_PAPER_STARTING_BALANCES_JSON"]),
                         {"DELTA:BTCUSDT": "2500.75", "DELTA:ETHUSDT": "900"})
        self.assertEqual(profile["apply_timing"], "NEXT_LAUNCH")

    def test_invalid_amounts_are_rejected_without_replacing_previous_profile(self):
        self.store.save("DELTA:BTCUSDT", 2000)
        before = self.path.read_bytes()
        for value in (True, False, 0, -1, float("nan"), float("inf"),
                      Decimal("1e-10000"), Decimal("1e10000"), "2000", None):
            with self.subTest(value=repr(value)):
                with self.assertRaises(LocalPaperAccountProfileError):
                    self.store.save("DELTA:BTCUSDT", value)
                self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_or_unsupported_profile_fails_closed(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{bad json", encoding="utf-8")
        with self.assertRaises(LocalPaperAccountProfileError):
            self.store.load()
        self.path.write_text(json.dumps({"schema": "old", "starting_balance": 2000,
                                         "updated_at": "2026-12-11T00:00:00+00:00"}),
                             encoding="utf-8")
        with self.assertRaises(LocalPaperAccountProfileError):
            self.store.load()

    def test_replace_interruption_preserves_previous_profile(self):
        self.store.save("DELTA:BTCUSDT", 1000)
        before = self.path.read_bytes()
        with mock.patch("core.local_paper_account_profile.os.replace",
                        side_effect=OSError("injected replace failure")):
            with self.assertRaises(OSError):
                self.store.save("DELTA:BTCUSDT", 3000)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unconfigured_local_account_does_not_process_or_persist_strategy_candles(self):
        from core.runtime.paper_runtime import PaperRuntime

        runtime = object.__new__(PaperRuntime)
        runtime.retired = False
        runtime._account_checkpoint_lock = threading.RLock()
        runtime.market_data_max_age_seconds = None
        runtime.local_starting_capital_required = True
        runtime.starting_balance_explicit = False
        runtime._engine = SimpleNamespace(
            current_trade=None,
            run_candle=mock.Mock(),
        )
        result = runtime.process_closed_candle(SimpleNamespace(closed=True))
        self.assertFalse(result)
        runtime._engine.run_candle.assert_not_called()

    def test_realtime_engine_applies_seeds_by_exchange_and_instrument_identity(self):
        from core.runtime import realtime_engine as realtime_module
        from core.runtime.realtime_engine import RealTimeEngine

        instruments = [
            SimpleNamespace(exchange="DEMO", instrument_id="BTC-1", symbol="BTCUSDT"),
            SimpleNamespace(exchange="DEMO", instrument_id="ETH-2", symbol="ETHUSDT"),
        ]
        pipelines = {
            (item.exchange, item.instrument_id): SimpleNamespace(instrument=item)
            for item in instruments
        }
        captured = []

        class RuntimeSpy:
            def __init__(self, **kwargs):
                captured.append(kwargs)

            def retire(self):
                pass

        class Registry:
            def reconcile(self, requested):
                self.asserted = requested
                return {"added": list(pipelines), "retained": [], "retired": []}

            def get(self, key):
                return pipelines[key]

        class Subscriptions:
            def sync(self, requested):
                self.asserted = requested

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                realtime_module, "PaperRuntime", RuntimeSpy):
            engine = RealTimeEngine.__new__(RealTimeEngine)
            engine.lifecycle_store_dir = Path(tmp)
            engine.timeframe = "1m"
            engine._registry = Registry()
            engine._runtimes = {}
            engine._retired_runtimes = {}
            engine._lifecycle_store_owners = {}
            engine.starting_balance = 2000
            engine.starting_balances_by_instrument_id = {"DEMO:BTC-1": 2750.5}
            engine.local_account_seed_profile_enabled = True
            engine.market_data_max_age_seconds = None
            engine.market_data_now_provider = None
            engine.market_data_gate_required = False
            engine._portfolio_gate = lambda *_args, **_kwargs: True
            engine._portfolio_release = lambda *_args, **_kwargs: None
            engine.journal = None
            engine.paper_entry_gate = object()
            engine.paper_evaluation_gate = object()
            engine.subscriptions = Subscriptions()

            engine._reconcile(SimpleNamespace(eligible_instruments=lambda: instruments))

        by_id = {item["instrument"].instrument_id: item for item in captured}
        self.assertEqual(by_id["BTC-1"]["starting_balance"], 2750.5)
        self.assertTrue(by_id["BTC-1"]["starting_balance_explicit"])
        self.assertTrue(by_id["BTC-1"]["local_starting_capital_required"])
        self.assertEqual(by_id["ETH-2"]["starting_balance"], 2000)
        self.assertFalse(by_id["ETH-2"]["starting_balance_explicit"])
        self.assertTrue(by_id["ETH-2"]["local_starting_capital_required"])

    def test_local_realtime_engine_rejects_malformed_seed_overrides(self):
        from core.runtime.realtime_engine import RealTimeEngine

        for overrides in (
            [],
            {"BTCUSDT": 1000},
            {"DEMO:BTCUSDT": True},
            {"DEMO:BTCUSDT": 0},
            {"DEMO:BTCUSDT": float("inf")},
        ):
            with self.subTest(overrides=repr(overrides)):
                with self.assertRaises(ValueError):
                    RealTimeEngine(
                        universe_manager=object(),
                        starting_balances_by_instrument_id=overrides,
                        local_account_seed_profile_enabled=True,
                    )


if __name__ == "__main__":
    unittest.main()

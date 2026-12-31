"""Local PAPER product mapping tests without exchange access."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from core.local_market_data_profile import LocalMarketDataProfileStore, apply_local_market_data_profile
from core.paper_trading.paper_read_views import PaperRuntimeReadView
from core.runtime.paper_runtime import PaperRuntime
from core.runtime.paper_main import PublicCatalogSymbolUniverseManager, build_paper_engine
from core.runtime.paper_main import _fetch_public_product_pages, _load_public_delta_products
from core.risk.contract_spec_factory import contract_spec_from_instrument


def _product(product_id=84, symbol="BTCUSDT", *, state="live",
             trading_status="operational", contract_type="perpetual_futures"):
    return {
        "id": product_id,
        "symbol": symbol,
        "contract_type": contract_type,
        "state": state,
        "trading_status": trading_status,
        "underlying_asset": {"symbol": "BTC"},
        "quoting_asset": {"symbol": "USDT"},
        "settling_asset": {"symbol": "USDT"},
        "tick_size": "0.5",
        "contract_value": "0.001",
        "contract_value_precision": 3,
        "minimum_order_size": "1",
    }


class PublicCatalogSymbolUniverseTests(unittest.TestCase):
    def test_local_catalog_flag_selects_catalog_manager_in_engine_builder(self):
        from core.runtime import realtime_engine

        captured = {}

        class CapturedEngine:
            def __init__(self, **kwargs):
                captured.update(kwargs)

        with patch.object(realtime_engine, "RealTimeEngine", CapturedEngine), patch.dict(
                "os.environ", {
                    "QE_PAPER_PUBLIC_PRODUCT_UNIVERSE": "True",
                    "QE_PAPER_VERIFIED_REST_TRANSPORT": "",
                    "QE_PAPER_VERIFIED_TRANSPORT": "",
                    "QE_PAPER_STARTING_BALANCE_PROFILE_ENABLED": "",
                }, clear=False):
            engine, manager = build_paper_engine()

        self.assertIsInstance(manager, PublicCatalogSymbolUniverseManager)
        self.assertIsInstance(engine, CapturedEngine)

    def test_rest_market_profile_selects_catalog_universe_and_disabled_clears_it(self):
        with TemporaryDirectory() as directory:
            local_app_data = Path(directory)
            profile_path = local_app_data / "QuantEngine" / "local-platform" / "market-data-profile.json"
            store = LocalMarketDataProfileStore(profile_path)
            store.save("DELTA_PUBLIC_REST", 30, symbols=["BTCUSDT"])
            environment = {"QE_PAPER_PUBLIC_PRODUCT_UNIVERSE": "stale"}

            apply_local_market_data_profile(local_app_data, environment)
            self.assertEqual(environment["QE_PAPER_PUBLIC_PRODUCT_UNIVERSE"], "True")

            store.save("DISABLED", None, symbols=["BTCUSDT"])
            apply_local_market_data_profile(local_app_data, environment)
            self.assertNotIn("QE_PAPER_PUBLIC_PRODUCT_UNIVERSE", environment)

    def test_selected_product_uses_provider_type_and_id_without_verifying_terms(self):
        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"], product_loader=lambda: [_product()],
        )

        summary = manager.refresh_discovery()
        instrument = manager.build_universe().get_by_symbol("BTCUSDT")

        self.assertEqual(summary["instruments"], 1)
        self.assertEqual(instrument.product_type, "PERPETUAL")
        # The existing per-symbol lifecycle identity is kept stable.
        self.assertEqual(instrument.instrument_id, "BTCUSDT")
        self.assertEqual(instrument.metadata["provider_product_id"], 84)
        self.assertEqual(instrument.metadata["provider_product_type"], "perpetual_futures")
        self.assertFalse(instrument.metadata["contract_terms_verified"])
        self.assertEqual(instrument.quantity_step, 0.0)
        self.assertFalse(instrument.valid_precision)
        self.assertFalse(instrument.metadata["provider_quantity_step_available"])
        self.assertNotIn("verified_contract_kind", instrument.metadata)
        self.assertIsNone(contract_spec_from_instrument(instrument).spec)

    def test_detached_runtime_view_exposes_provider_identity_as_unverified(self):
        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"], product_loader=lambda: [_product()],
        )
        manager.refresh_discovery()
        instrument = manager.build_universe().get_by_symbol("BTCUSDT")
        runtime = SimpleNamespace(
            key=("DELTA", "BTCUSDT"), symbol="BTCUSDT", instrument=instrument,
            retired=False, current_trade=None, ledger=SimpleNamespace(all=lambda: []),
            account=SimpleNamespace(state=SimpleNamespace(balance=100.0)),
            processed_bars=0, market_data_max_age_seconds=30,
            rejected_market_data_candles=0,
        )

        row = PaperRuntimeReadView(runtime).state()

        self.assertEqual(row["provider_product_id"], "84")
        self.assertEqual(row["provider_product_type"], "perpetual_futures")
        self.assertFalse(row["contract_terms_verified"])

    def test_provider_identity_reaches_authoritative_runtime_status_endpoint_data(self):
        from core.monitoring.api_server import _runtime_status_snapshot

        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"], product_loader=lambda: [_product()],
        )
        manager.refresh_discovery()
        instrument = manager.build_universe().get_by_symbol("BTCUSDT")
        account_state = SimpleNamespace(
            starting_balance=100.0, free_margin=100.0, used_margin=0.0,
            realized_pnl=0.0, unrealized_pnl=0.0,
        )
        runtime = SimpleNamespace(
            symbol="BTCUSDT", instrument=instrument, retired=False,
            market_data_max_age_seconds=30, rejected_market_data_candles=0,
            processed_bars=0, current_trade=None,
            ledger=SimpleNamespace(count=lambda: 0),
            account=SimpleNamespace(state=account_state, balance=100.0, equity=100.0),
            starting_balance_explicit=True,
            local_starting_capital_required=False,
        )
        state = PaperRuntime.state(runtime)

        class Engine:
            def statuses(self):
                return {"BTCUSDT": state}

        exposed = _runtime_status_snapshot(Engine())["BTCUSDT"]
        self.assertEqual(exposed["product_type"], "PERPETUAL")
        self.assertEqual(exposed["provider_product_id"], "84")
        self.assertEqual(exposed["provider_product_type"], "perpetual_futures")
        self.assertFalse(exposed["contract_terms_verified"])

    def test_missing_or_non_operational_product_is_not_synthesized(self):
        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT", "ETHUSDT"],
            product_loader=lambda: [_product(state="expired")],
        )

        summary = manager.refresh_discovery()
        universe = manager.build_universe()

        self.assertEqual(summary["instruments"], 0)
        self.assertEqual(universe.instruments, [])
        self.assertEqual(universe.reasons["BTCUSDT"], "PUBLIC_PRODUCT_NOT_LIVE_AND_OPERATIONAL")
        self.assertEqual(universe.reasons["ETHUSDT"], "PUBLIC_PRODUCT_NOT_FOUND")

    def test_non_perpetual_product_is_rejected_by_perpetual_profile(self):
        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"], product_loader=lambda: [_product(contract_type="spot")],
        )

        manager.refresh_discovery()

        self.assertEqual(manager.build_universe().instruments, [])
        self.assertEqual(manager.reasons["BTCUSDT"],
                         "PUBLIC_PRODUCT_TYPE_NOT_SUPPORTED_BY_PROFILE")

    def test_duplicate_catalog_symbols_are_rejected_as_ambiguous(self):
        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"], product_loader=lambda: [_product(), _product(product_id=85)],
        )

        manager.refresh_discovery()

        self.assertEqual(manager.build_universe().instruments, [])
        self.assertEqual(manager.reasons["BTCUSDT"], "PUBLIC_PRODUCT_SYMBOL_AMBIGUOUS")

    def test_catalog_failure_retains_last_resolved_identity_for_management(self):
        fail = {"enabled": False}

        def load():
            if fail["enabled"]:
                raise OSError("network unavailable")
            return [_product()]

        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"], product_loader=load, catalog_cache_seconds=0,
        )
        manager.refresh_discovery()
        fail["enabled"] = True
        manager.refresh_discovery()

        instrument = manager.build_universe().get_by_symbol("BTCUSDT")
        self.assertIsNotNone(instrument)
        self.assertEqual(instrument.metadata["provider_product_id"], 84)

    def test_cold_catalog_failure_does_not_synthesize_an_instrument(self):
        manager = PublicCatalogSymbolUniverseManager(
            ["BTCUSDT"],
            product_loader=lambda: (_ for _ in ()).throw(OSError("offline")),
        )

        manager.refresh_discovery()

        self.assertEqual(manager.build_universe().instruments, [])
        self.assertEqual(manager.reasons["BTCUSDT"], "PUBLIC_PRODUCT_CATALOG_UNAVAILABLE")

    def test_product_catalog_uses_bounded_cursor_pagination(self):
        class Client:
            def __init__(self):
                self.cursors = []

            def get(self, endpoint, params=None):
                self.cursors.append((endpoint, dict(params or {})))
                if "after" not in (params or {}):
                    return {"success": True, "result": [_product()],
                            "meta": {"after": "page-2"}}
                return {"success": True, "result": [_product(85, "ETHUSDT")],
                        "meta": {}}

        client = Client()
        rows = _fetch_public_product_pages(client)

        self.assertEqual([row["symbol"] for row in rows], ["BTCUSDT", "ETHUSDT"])
        self.assertEqual(len(client.cursors), 2)

    def test_local_catalog_uses_short_timeout_and_no_retry(self):
        captured = {}

        class FakeRest:
            def __init__(self, **kwargs):
                captured.update(kwargs)
                self.client = SimpleNamespace(close=lambda: None)

            def get(self, endpoint, params=None):
                return {"success": True, "result": [_product()], "meta": {}}

        with patch("core.exchanges.delta.delta_rest.DeltaREST", FakeRest):
            rows = _load_public_delta_products()

        self.assertEqual(captured, {"max_retries": 0, "timeout": 5})
        self.assertEqual(rows[0]["symbol"], "BTCUSDT")


if __name__ == "__main__":
    unittest.main()

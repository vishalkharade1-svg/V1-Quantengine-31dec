from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from core.local_market_data_profile import (
    LocalMarketDataProfileError,
    LocalMarketDataProfileStore,
    apply_local_market_data_profile,
)


class TestLocalMarketDataProfile(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = LocalMarketDataProfileStore(
            self.root / "QuantEngine" / "local-platform" /
            "market-data-profile.json"
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_absent_profile_defaults_to_disabled(self):
        profile = self.store.load()
        self.assertEqual(profile["transport"], "DISABLED")
        self.assertIsNone(profile["max_age_seconds"])
        self.assertEqual(profile["apply_timing"], "NEXT_LAUNCH")
        self.assertFalse(profile["configured"])

    def test_rest_profile_is_saved_and_reloaded(self):
        saved = self.store.save("DELTA_PUBLIC_REST", 12.5, symbols=["BTCUSDT"])
        loaded = self.store.load()
        self.assertEqual(saved, loaded)
        self.assertEqual(loaded["max_age_seconds"], 12.5)
        self.assertTrue(loaded["configured"])
        self.assertEqual(loaded["symbols"], ["BTCUSDT"])

    def test_rest_profile_requires_explicit_symbols(self):
        with self.assertRaisesRegex(LocalMarketDataProfileError, "explicit symbol selection"):
            self.store.save("DELTA_PUBLIC_REST", 12.5)
        self.assertFalse(self.store.path.exists(), "a refused profile is not published")

    def test_symbols_are_normalized_and_applied_only_to_launcher_environment(self):
        saved = self.store.save(
            "DELTA_PUBLIC_REST", 30, symbols=["btcusdt", "ETHUSDT"],
        )
        self.assertEqual(saved["symbols"], ["BTCUSDT", "ETHUSDT"])
        local_app_data = self.root / "localappdata"
        store = LocalMarketDataProfileStore(
            local_app_data / "QuantEngine" / "local-platform" /
            "market-data-profile.json"
        )
        store.save("DELTA_PUBLIC_REST", 30, symbols=["BTCUSDT", "ETHUSDT"])
        environment = {"SYMBOLS": "stale-shell-value"}
        loaded = apply_local_market_data_profile(local_app_data, environment)
        self.assertEqual(loaded["symbols"], ["BTCUSDT", "ETHUSDT"])
        self.assertEqual(environment["SYMBOLS"], "BTCUSDT,ETHUSDT")

    def test_invalid_symbol_selection_is_rejected_without_replacing_profile(self):
        self.store.save("DELTA_PUBLIC_REST", 30, symbols=["BTCUSDT"])
        for symbols in ([], ["BTCUSDT", "btcusdt"], [" bad symbol "],
                        ["Ω"], [object()], ["A"] * 21):
            with self.subTest(symbols=str(symbols)[:40]):
                with self.assertRaises(LocalMarketDataProfileError):
                    self.store.save("DISABLED", None, symbols=symbols)
        self.assertEqual(self.store.load()["symbols"], ["BTCUSDT"])

    def test_v1_profile_remains_readable_without_inferred_symbols(self):
        self.store.path.parent.mkdir(parents=True)
        self.store.path.write_text(json.dumps({
            "schema": "quantengine.local-market-data-profile.v1",
            "transport": "DISABLED",
            "max_age_seconds": None,
            "updated_at": "2026-12-10T00:00:00+00:00",
        }), encoding="utf-8")
        loaded = self.store.load()
        self.assertIsNone(loaded["symbols"])

    def test_invalid_profiles_fail_closed(self):
        for value in (None, True, "5", b"5", complex(1, 0), -1,
                      float("nan"), float("inf"), -float("inf"),
                      10 ** 10000):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(LocalMarketDataProfileError):
                    self.store.save("DELTA_PUBLIC_REST", value, symbols=["BTCUSDT"])
        with self.assertRaises(LocalMarketDataProfileError):
            self.store.save("DISABLED", 0)
        with self.assertRaises(LocalMarketDataProfileError):
            self.store.save("UNKNOWN", None)

    def test_corrupt_saved_profile_is_not_replaced_by_default(self):
        self.store.path.parent.mkdir(parents=True)
        self.store.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(LocalMarketDataProfileError):
            self.store.load()

    def test_launcher_profile_is_authoritative_and_disabled_clears_shell_opt_in(self):
        local_app_data = self.root / "localappdata"
        store = LocalMarketDataProfileStore(
            local_app_data / "QuantEngine" / "local-platform" /
            "market-data-profile.json"
        )
        env = {
            "QE_PAPER_VERIFIED_TRANSPORT": "True",
            "QE_PAPER_VERIFIED_REST_TRANSPORT": "True",
            "QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS": "999",
            "PAPER_MARKET_DATA_DIR": "old-path",
        }
        profile = apply_local_market_data_profile(local_app_data, env)
        self.assertEqual(profile["transport"], "DISABLED")
        self.assertNotIn("QE_PAPER_VERIFIED_TRANSPORT", env)
        self.assertNotIn("QE_PAPER_VERIFIED_REST_TRANSPORT", env)
        self.assertNotIn("QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS", env)
        self.assertNotIn("PAPER_MARKET_DATA_DIR", env)

    def test_rest_profile_sets_explicit_freshness_and_local_journal_path(self):
        local_app_data = self.root / "localappdata"
        store = LocalMarketDataProfileStore(
            local_app_data / "QuantEngine" / "local-platform" /
            "market-data-profile.json"
        )
        store.save("DELTA_PUBLIC_REST", 45, symbols=["BTCUSDT"])
        env = {"QE_PAPER_VERIFIED_TRANSPORT": "True"}
        profile = apply_local_market_data_profile(local_app_data, env)
        self.assertEqual(profile["transport"], "DELTA_PUBLIC_REST")
        self.assertEqual(env["SYMBOLS"], "BTCUSDT")
        self.assertEqual(env["QE_PAPER_VERIFIED_REST_TRANSPORT"], "True")
        self.assertEqual(env["QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS"], "45.0")
        self.assertEqual(
            Path(env["PAPER_MARKET_DATA_DIR"]),
            local_app_data / "QuantEngine" / "paper-lifecycle" /
            "market-data",
        )
        self.assertNotIn("QE_PAPER_VERIFIED_TRANSPORT", env)

    def test_legacy_enabled_rest_profile_without_symbols_fails_closed(self):
        local_app_data = self.root / "localappdata"
        store = LocalMarketDataProfileStore(
            local_app_data / "QuantEngine" / "local-platform" /
            "market-data-profile.json"
        )
        store.path.parent.mkdir(parents=True)
        store.path.write_text(json.dumps({
            "schema": "quantengine.local-market-data-profile.v1",
            "transport": "DELTA_PUBLIC_REST",
            "max_age_seconds": 45,
            "updated_at": "2026-12-10T00:00:00+00:00",
        }), encoding="utf-8")
        environment = {"SYMBOLS": "existing-shell-value"}
        with self.assertRaisesRegex(LocalMarketDataProfileError, "no explicit symbol selection"):
            apply_local_market_data_profile(local_app_data, environment)
        self.assertEqual(environment, {"SYMBOLS": "existing-shell-value"})

    def test_selected_profile_symbols_reach_runtime_settings_in_fresh_process(self):
        local_app_data = self.root / "localappdata"
        store = LocalMarketDataProfileStore(
            local_app_data / "QuantEngine" / "local-platform" /
            "market-data-profile.json"
        )
        store.save(
            "DELTA_PUBLIC_REST", 45, symbols=["ETHUSDT", "BTCUSDT"],
        )
        repository_root = Path(__file__).resolve().parents[1]
        code = (
            "import os, sys; "
            "from core.local_market_data_profile import apply_local_market_data_profile; "
            "apply_local_market_data_profile(sys.argv[1], os.environ); "
            "from config.settings import Settings; "
            "print(','.join(Settings.SYMBOLS))"
        )
        environment = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHON_DOTENV_DISABLED": "1",
            "SYMBOLS": "STALE_SHELL_SYMBOL",
        }
        for name in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
            if name in os.environ:
                environment[name] = os.environ[name]
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(local_app_data)],
            cwd=str(repository_root), env=environment, text=True,
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "ETHUSDT,BTCUSDT")


if __name__ == "__main__":
    unittest.main()

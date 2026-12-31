"""Strategy Lab contracts: hashing, specs, timing classes, reproduction.

Synthetic fixtures only; genuine-data verification lives in the
documented verification record, never in these unit tests.
"""

import hashlib
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.research.strategy_lab import (
    CLASS_A,
    CLASS_B,
    CLASS_C,
    CLASS_D,
    StrategyLabError,
    builtin_spec,
    canonical_sha256,
    classify_timing_class,
    config_fingerprint,
    create_pipeline,
    output_fingerprint,
    reproduction_verdict,
    strip_volatile,
    validate_strategy_config,
)
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


class _PolicyManager:
    def __init__(self):
        self._lock = threading.RLock()
        self.definition = SimpleNamespace(
            policy_version=4, strategy_version="1.0.0", status="PAPER_READY",
            symbols=("BTCUSDT",), timeframes=("1m",),
        )
        from core.risk.trading_policy import TradingPolicy

        self.policy = TradingPolicy(rr_denominator=20)

    def get(self, _strategy_id):
        return self.policy

    def definition_for(self, _strategy_id):
        return self.definition


def _dataset(root, rows=None):
    if rows is None:
        rows = [
            {"time": stamp, "open": 100 + n, "high": 102 + n,
             "low": 99 + n, "close": 101 + n, "volume": 1}
            for n, stamp in enumerate((1_700_000_000, 1_700_000_060, 1_700_000_120))
        ]
    payload = {"schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
               "timeframe": "1m", "raw": rows}
    path = root / "sample.json"
    content = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


class HashingTests(unittest.TestCase):
    def test_canonical_hash_is_stable_and_order_independent(self):
        a = {"b": 1, "a": [1, 2], "nested": {"y": 2, "x": 1}}
        b = {"nested": {"x": 1, "y": 2}, "a": [1, 2], "b": 1}
        self.assertEqual(canonical_sha256(a), canonical_sha256(b))
        self.assertEqual(len(canonical_sha256(a)), 64)

    def test_config_fingerprint_ignores_volatile_fields(self):
        base = {"strategy_id": "s1", "dataset_sha256": "d" * 64,
                "job_id": "1111", "created_at": "2026-01-01T00:00:00Z"}
        other = {"strategy_id": "s1", "dataset_sha256": "d" * 64,
                 "job_id": "2222", "created_at": "2026-01-02T00:00:00Z",
                 "updated_at": "2026-01-03T00:00:00Z"}
        self.assertEqual(config_fingerprint(base), config_fingerprint(other))
        changed = {**base, "dataset_sha256": "e" * 64}
        self.assertNotEqual(config_fingerprint(base), config_fingerprint(changed))

    def test_output_fingerprint_ignores_identity_but_detects_pnl_change(self):
        result = {
            "metrics": {"net_profit": 1.5, "total_trades": 1},
            "trades": [{"trade_id": "t1", "pnl": 1.5}],
            "equity_curve": [[100, 2001.5]],
            "job_id": "aaa", "created_at": "2026-01-01T00:00:00Z",
        }
        rerun = {**result, "job_id": "bbb", "created_at": "2026-02-01T00:00:00Z"}
        self.assertEqual(output_fingerprint(result), output_fingerprint(rerun))
        changed = {**result, "trades": [{"trade_id": "t1", "pnl": 2.5}]}
        self.assertNotEqual(output_fingerprint(result), output_fingerprint(changed))

    def test_non_finite_values_are_rejected(self):
        with self.assertRaises(StrategyLabError):
            canonical_sha256({"value": float("nan")})
        with self.assertRaises(StrategyLabError):
            canonical_sha256({"value": float("inf")})

    def test_export_checksum_detects_tampering(self):
        from core.research.strategy_lab import (
            export_checksum, verify_export_package,
        )

        package = {"schema": "quantengine.strategy-lab.export.v1",
                   "job_id": "j1", "metrics": {"net_profit": 1.0},
                   "trades": [{"trade_id": "t1", "pnl": 1.0}]}
        package["package_sha256"] = export_checksum(package)
        self.assertTrue(verify_export_package(package))
        tampered = {**package, "trades": [{"trade_id": "t1", "pnl": 999.0}]}
        self.assertFalse(verify_export_package(tampered))
        self.assertFalse(verify_export_package({"job_id": "j1"}))
        self.assertFalse(verify_export_package("not-a-dict"))

    def test_export_hmac_signing_when_key_configured(self):
        from core.research.strategy_lab import (
            export_checksum, sign_export_package, verify_export_package,
            verify_export_signature,
        )

        key = "test-signing-key-not-a-real-secret"
        package = {"schema": "quantengine.strategy-lab.export.v1",
                   "job_id": "j1", "metrics": {"net_profit": 1.0},
                   "trades": [{"trade_id": "t1", "pnl": 1.0}]}
        # Unsigned without a key: checksum only, signature absent.
        unsigned = sign_export_package(dict(package))
        self.assertNotIn("package_signature", unsigned)
        self.assertTrue(verify_export_package(unsigned))
        self.assertFalse(verify_export_signature(unsigned, key))
        # Signed with an explicit key.
        signed = sign_export_package(dict(package), key, key_id="test-key-1")
        self.assertTrue(signed["package_signature"].startswith("hmac-sha256:"))
        self.assertEqual(signed["signature_algorithm"], "HMAC-SHA256")
        self.assertEqual(signed["signature_key_id"], "test-key-1")
        self.assertNotIn(key, json.dumps(signed))
        # Checksum verification still works on signed packages.
        self.assertTrue(verify_export_package(signed))
        self.assertTrue(verify_export_signature(signed, key))
        # Wrong key, tampered body, and tampered metadata all fail.
        self.assertFalse(verify_export_signature(signed, "wrong-key"))
        tampered = {**signed, "trades": [{"trade_id": "t1", "pnl": 999.0}]}
        self.assertFalse(verify_export_signature(tampered, key))
        self.assertFalse(verify_export_package(tampered))
        meta_tampered = {**signed, "signature_key_id": "other-key"}
        self.assertFalse(verify_export_signature(meta_tampered, key))
        # Signing timestamp recorded and covered by the signature.
        self.assertIn("signed_at", signed)
        ts_tampered = {**signed, "signed_at": "1970-01-01T00:00:00+00:00"}
        self.assertFalse(verify_export_signature(ts_tampered, key))
        # Re-signing with the same key/timestamp is deterministic.
        resigned = sign_export_package(
            {k: v for k, v in signed.items() if k != "package_signature"},
            key, key_id="test-key-1", signed_at=signed["signed_at"])
        self.assertEqual(resigned["package_signature"],
                         signed["package_signature"])
        # Env-configured key path.
        import os
        from unittest.mock import patch as _patch
        with _patch.dict(os.environ, {"QE_EXPORT_SIGNING_KEY": key}):
            env_signed = sign_export_package(dict(package))
            self.assertIn("package_signature", env_signed)
            self.assertTrue(verify_export_signature(env_signed))
            self.assertFalse(verify_export_signature(env_signed, "wrong-key"))

    def test_export_signing_key_rotation_and_malformed(self):
        from core.research.strategy_lab import (
            sign_export_package, verify_export_signature,
        )

        key_a = "rotation-key-a-test-only"
        key_b = "rotation-key-b-test-only"
        body = {"schema": "quantengine.strategy-lab.export.v1",
                "job_id": "j9", "metrics": {"net_profit": 2.0}}
        old = sign_export_package(dict(body), key_a, key_id="k1",
                                  signed_at="2026-01-01T00:00:00+00:00")
        new = sign_export_package(dict(body), key_b, key_id="k2",
                                  signed_at="2026-06-01T00:00:00+00:00")
        ring = {"k1": key_a, "k2": key_b}
        # Rotation: historical signatures verify against the ring.
        self.assertTrue(verify_export_signature(old, keyring=ring))
        self.assertTrue(verify_export_signature(new, keyring=ring))
        # Retired-key-only ring rejects the new key ID.
        self.assertFalse(verify_export_signature(new, keyring={"k1": key_a}))
        # Unknown key ID rejected even with a valid key present.
        unknown = sign_export_package(dict(body), key_a, key_id="k9",
                                      signed_at="2026-01-01T00:00:00+00:00")
        self.assertFalse(verify_export_signature(unknown, keyring=ring))
        # Wrong key for a known ID rejected.
        self.assertFalse(verify_export_signature(old, keyring={"k1": key_b}))
        # Malformed signatures rejected.
        for bad_sig in ("hmac-sha256:", "sha256:abc", "", 12345, None):
            bad = {**old, "package_signature": bad_sig}
            self.assertFalse(verify_export_signature(bad, key_a))
        bad_algo = {**old, "signature_algorithm": "none"}
        self.assertFalse(verify_export_signature(bad_algo, key_a))

    def test_strip_volatile_recurses(self):
        payload = {"a": [{"job_id": "x", "keep": 1}], "created_at": "now"}
        self.assertEqual(strip_volatile(payload), {"a": [{"keep": 1}]})


class TimingClassTests(unittest.TestCase):
    def test_classes(self):
        self.assertEqual(
            classify_timing_class({"source": "SYNTHETIC_TEST"}), CLASS_D)
        self.assertEqual(
            classify_timing_class({"source": "HISTORICAL_PROVIDER"}), CLASS_B)
        self.assertEqual(
            classify_timing_class({"source": "UNVERIFIED_LOCAL_CACHE"}), CLASS_B)
        self.assertEqual(
            classify_timing_class({"derived_from": "sha256:abc"}), CLASS_C)
        self.assertEqual(
            classify_timing_class({"source": "HISTORICAL_PROVIDER",
                                   "publication_evidence": True}), CLASS_A)
        self.assertEqual(classify_timing_class({}), "UNKNOWN_UNVERIFIED")
        self.assertEqual(classify_timing_class(None), "UNKNOWN_UNVERIFIED")


class StrategySpecTests(unittest.TestCase):
    def test_builtin_spec_validation(self):
        spec = builtin_spec("1.0.0")
        self.assertEqual(validate_strategy_config(spec, {}), {})
        self.assertEqual(
            validate_strategy_config(spec, None, timeframe="1m"), {})
        with self.assertRaises(StrategyLabError):
            validate_strategy_config(spec, {"optimizer": {"lr": 0.1}})
        with self.assertRaises(StrategyLabError):
            validate_strategy_config(spec, {}, timeframe="7m")
        with self.assertRaises(StrategyLabError):
            validate_strategy_config(spec, ["not", "a", "dict"])

    def test_builtin_spec_identity_and_hash(self):
        spec = builtin_spec("1.0.0")
        self.assertEqual(spec.strategy_id, INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        payload = spec.to_dict()
        self.assertEqual(payload["strategy_id"], spec.strategy_id)
        self.assertEqual(payload["version"], "1.0.0")
        self.assertIsInstance(payload["implementation_sha256"], str)
        self.assertEqual(len(payload["implementation_sha256"]), 64)
        self.assertGreaterEqual(spec.required_history_bars, 200)

    def test_create_pipeline_rejects_unknown_strategy(self):
        spec = builtin_spec("1.0.0")
        from dataclasses import replace

        other = replace(spec, strategy_id="strat_" + "0" * 32)
        with self.assertRaises(StrategyLabError):
            create_pipeline(other, object())


class PointInTimeBoundaryTests(unittest.TestCase):
    def test_pipeline_context_never_contains_future_candles(self):
        """Adversarial boundary: after feeding N candles by on_candle,
        the strategy-visible context holds exactly those N candles."""
        from core.events.candle_event import CandleEvent
        from core.history.candle import Candle
        from core.market_state import MarketState
        from core.pipeline.pipeline_context import PipelineContext

        context = PipelineContext(strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        context.market = MarketState(symbol="BTCUSDT", timeframe="1m")
        pipeline = create_pipeline(builtin_spec("1.0.0"), context)
        fed = []
        for index in range(5):
            candle = Candle(
                timestamp=1_700_000_000 + index * 60,
                open=100.0, high=101.0, low=99.0, close=100.5,
                volume=1.0, closed=True, symbol="BTCUSDT",
            )
            fed.append(candle.timestamp)
            pipeline.on_candle(CandleEvent(candle=candle, symbol="BTCUSDT",
                                           timeframe="1m"))
            visible = [c.timestamp for c in context.candles]
            self.assertEqual(visible, fed)


class ReproductionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.data = root / "data"
        self.data.mkdir()
        self.state = root / "state"
        self.digest = _dataset(self.data)
        self.manager = _PolicyManager()

    def tearDown(self):
        self.temp.cleanup()

    def _wait(self, service, job_id, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = service.get(job_id)
            if job["status"] not in {"PENDING", "RUNNING"}:
                return job
            time.sleep(0.02)
        self.fail("job did not reach a terminal state")

    def test_canonical_job_fingerprints_ledger_and_reproduction(self):
        import importlib

        from core.monitoring.research_backtest_service import (
            ResearchBacktestService,
        )

        module = importlib.import_module("core.risk.trading_policy")
        service = ResearchBacktestService(
            state_root=self.state / "lab", data_root=self.data,
            policy_manager=self.manager,
        )
        try:
            with patch.object(module, "_manager", self.manager):
                job = service.submit(
                    strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                    dataset_sha256=self.digest,
                    start_timestamp=1_700_000_000,
                    end_timestamp=1_700_000_180,
                )
                self.assertTrue(job.get("config_fingerprint"))
                self.assertEqual(job.get("data_timing_class"),
                                 "CLASS_B_HISTORICAL_FINALIZED")
                completed = self._wait(service, job["job_id"])
                self.assertEqual(completed["status"], "COMPLETED")
                self.assertTrue(completed.get("output_fingerprint"))
                result = service.get_results(job["job_id"])
                self.assertIsNotNone(result)
                ledger = result.get("decision_ledger")
                self.assertIsNotNone(ledger)
                self.assertEqual(ledger["journal_schema"], "9A-journal-v1")
                self.assertTrue(ledger["journal_content_identity"])
                self.assertIn("outcome_counts", ledger)
                self.assertEqual(
                    result["reproducibility"]["config_fingerprint"],
                    job["config_fingerprint"],
                )

                rerun = service.reproduce_job(job["job_id"])
                self.assertEqual(rerun.get("reproduces"), job["job_id"])
                rerun_done = self._wait(service, rerun["job_id"])
                self.assertEqual(rerun_done["status"], "COMPLETED")
                self.assertEqual(
                    rerun_done.get("config_fingerprint"),
                    job["config_fingerprint"],
                )
                verdict = service.reproduction_verdict_for(rerun["job_id"])
                self.assertEqual(verdict["verdict"], "EXACT_MATCH")
                self.assertEqual(verdict["original_job_id"], job["job_id"])
        finally:
            service.shutdown()

    def test_wait_progress_timeout_and_change(self):
        from uuid import uuid4

        from core.monitoring.research_backtest_service import (
            ResearchBacktestService,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            service = ResearchBacktestService(
                state_root=root / "state", data_root=root / "data",
                policy_manager=self.manager,
            )
            try:
                job_id = str(uuid4())
                with service._lock:
                    service._jobs[job_id] = {
                        "job_id": job_id, "status": "RUNNING",
                        "progress_state": "RUNNING_ISOLATED_REPLAY",
                        "progress_percent": 10,
                    }

                def updater():
                    time.sleep(0.2)
                    with service._lock:
                        service._jobs[job_id]["progress_percent"] = 20
                        service._save_state()

                threading.Thread(target=updater, daemon=True).start()
                started = time.monotonic()
                snap = service.wait_progress(job_id, 10, 5)
                self.assertTrue(snap["changed"])
                self.assertEqual(snap["progress_percent"], 20)
                self.assertLess(time.monotonic() - started, 4)

                started = time.monotonic()
                snap = service.wait_progress(job_id, 20, 1)
                self.assertFalse(snap["changed"])
                self.assertGreaterEqual(time.monotonic() - started, 0.9)
            finally:
                service.shutdown()

    def test_class_a_archive_import_stamps_timing_class(self):
        import importlib

        from core.monitoring.research_backtest_service import (
            ResearchBacktestService,
        )
        from core.research.strategy_lab import archive_class_a_dataset

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_root = root / "svc-data"
            data_root.mkdir()
            base = 1_700_000_100
            helper = ClassADatasetTests()
            deliveries, normalized = helper._journals(root, [
                (base, base + 30, "BTCUSDT"),
                (base + 60, base + 90, "BTCUSDT"),
            ], [
                (base, base + 70, "BTCUSDT", True),
                (base + 60, base + 130, "BTCUSDT", True),
            ])
            archived = archive_class_a_dataset(
                root / "archive", deliveries, normalized,
                symbol="BTCUSDT", timeframe="1m",
                max_receipt_delay_seconds=600)
            archive_path = root / "archive" / (
                archived["dataset_reference"].split(":")[1] + ".json")
            archive_text = archive_path.read_text(encoding="utf-8")

            module = importlib.import_module("core.risk.trading_policy")
            service = ResearchBacktestService(
                state_root=root / "state", data_root=data_root,
                policy_manager=self.manager,
            )
            try:
                with patch.object(module, "_manager", self.manager):
                    imported = service.import_terminal_archive(archive_text)
                    self.assertEqual(imported["timing_class"],
                                     "CLASS_A_POINT_IN_TIME_VERIFIED")
                    self.assertEqual(imported["archive_reference"],
                                     archived["dataset_reference"])
                    from core.research.accumulation import SessionStore, new_session
                    session_store = SessionStore(
                        service.state_root / "accumulation-sessions.json")
                    start_iso = datetime.fromtimestamp(base - 60, timezone.utc).isoformat()
                    end_iso = datetime.fromtimestamp(base + 180, timezone.utc).isoformat()
                    session_store.create(new_session(
                        "ACC-ADMISSION-TEST", provider="DELTA_PUBLIC_REST",
                        timeframe="1m", instruments=("BTCUSDT",),
                        start_timestamp=start_iso))
                    session_store.apply("ACC-ADMISSION-TEST", "RUNNING")
                    session_store.apply("ACC-ADMISSION-TEST", "INTERRUPTED",
                                        timestamp=end_iso)
                    session_store.finalize_reconciliation(
                        "ACC-ADMISSION-TEST", {"unique_candles": 2},
                        has_gaps=False, timestamp=end_iso)
                    from core.local_market_data_profile import LocalMarketDataProfileStore
                    LocalMarketDataProfileStore(
                        service.state_root.parent.parent / "local-platform"
                        / "market-data-profile.json").save(
                            "DELTA_PUBLIC_REST", 600, ["BTCUSDT"])
                    service._accumulation_journal_path = lambda: Path(deliveries)
                    admission = service.assess_runtime_admission(
                        "ACC-ADMISSION-TEST", imported["sha256"])
                    self.assertEqual(admission["status"], "BLOCKED")
                    self.assertTrue(admission["measurements"][
                        "journal_reconstruction_complete"], admission["measurements"])
                    self.assertFalse(admission["measurements"]["provenance_complete"])
                    self.assertEqual(admission["measurements"][
                        "provenance_missing_fields"], ["market_type"])
                    self.assertEqual(admission["measurements"]["unique_candles"], 2)
                    self.assertEqual(admission["readiness"], "USAGE_GOVERNANCE_BLOCKED")
                    from core.monitoring.research_backtest_service import BacktestRequestError
                    with self.assertRaisesRegex(
                            BacktestRequestError, "runtime-derived dataset requires"):
                        service.submit(
                            strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                            dataset_sha256=imported["sha256"],
                            start_timestamp=base, end_timestamp=base + 120,
                        )
            finally:
                service.shutdown()

    def test_reproduction_verdict_blocks_missing_and_mismatch(self):
        base = {"job_id": "a", "status": "COMPLETED",
                "config_fingerprint": "cfg1", "output_fingerprint": "out1",
                "software_environment": {"replay_source_sha256": "env1"},
                "metrics": {"net_profit": 1.0}}
        self.assertEqual(
            reproduction_verdict(base, None)["verdict"],
            "BLOCKED_MISSING_ARTIFACT")
        drifted = {**base, "job_id": "b", "config_fingerprint": "cfg2"}
        self.assertEqual(
            reproduction_verdict(base, drifted)["verdict"],
            "BLOCKED_VERSION_MISMATCH")
        diverged = {**base, "job_id": "b", "output_fingerprint": "out2",
                    "metrics": {"net_profit": 9.0}}
        self.assertEqual(
            reproduction_verdict(base, diverged)["verdict"], "MISMATCH")
        same = {**base, "job_id": "b"}
        self.assertEqual(
            reproduction_verdict(base, same)["verdict"], "EXACT_MATCH")


class StrategyLabApiTests(unittest.TestCase):
    """HTTP contract for strategies/reproduce/reproduction routes."""

    def setUp(self):
        import os
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen

        self._HTTPError = HTTPError
        self._Request = Request
        self._urlopen = urlopen
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        from core.paper_trading.operator_auth import PaperOperatorAuth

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
        self.auth = PaperOperatorAuth(path, **kwargs)
        self.auth.bootstrap_first_admin("lab-admin", "adequate-password-123")
        self.token, _ = self.auth.authenticate("lab-admin", "adequate-password-123")

        calls = self.calls = []

        class _FakeService:
            def available_strategies(self):
                return [{"strategy_id": INSTITUTIONAL_PIPELINE_STRATEGY_ID,
                         "strategy_version": "1.0.0"}]

            def reproduce_job(self, job_id):
                calls.append(("reproduce", job_id))
                return {"job_id": "rerun-1", "reproduces": job_id, "status": "PENDING"}

            def reproduction_verdict_for(self, job_id):
                calls.append(("verdict", job_id))
                return {"verdict": "EXACT_MATCH", "rerun_job_id": job_id}

            def export_package(self, job_id):
                calls.append(("export", job_id))
                from core.research.strategy_lab import export_checksum

                package = {"schema": "quantengine.strategy-lab.export.v1",
                           "job_id": job_id, "trades": [], "metrics": {}}
                package["package_sha256"] = export_checksum(package)
                return package

            def wait_progress(self, job_id, since_percent, wait_seconds):
                calls.append(("progress", job_id, since_percent, wait_seconds))
                return {"job_id": job_id, "status": "RUNNING",
                        "progress_state": "RUNNING_ISOLATED_REPLAY",
                        "progress_percent": since_percent + 10,
                        "changed": True}

        class _Lifecycle:
            def health(self):
                return {"lifecycle_state": "STOPPED", "engine_started": False}

        from core.monitoring.workstation_application_api import (
            API_PREFIX, WorkstationApplicationApiServer,
        )

        self.server = WorkstationApplicationApiServer(
            SimpleNamespace(_runtimes={}, subscriptions=None), _Lifecycle(),
            self.auth, port=0, ui_origin="http://127.0.0.1:8788",
            allow_initial_admin_setup=True,
            backtest_service=_FakeService(),
        )
        self.server.serve_forever_threaded()
        self.base = "http://127.0.0.1:%d%s" % (self.server.port, API_PREFIX)

    def tearDown(self):
        self.server.shutdown()
        self.auth.close()
        self.temp.cleanup()

    def _request(self, route, *, method="GET", token=None, body=None):
        headers = {"Origin": "http://127.0.0.1:8788"}
        if token:
            headers["Authorization"] = "Bearer " + token
        data = None if body is None else json.dumps(body).encode("utf-8")
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = self._Request(self.base + route, data=data,
                                 headers=headers, method=method)
        try:
            response = self._urlopen(request, timeout=5)
        except self._HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        with response:
            return response.status, json.loads(response.read().decode("utf-8"))

    def test_strategies_route_lists_builtin_spec(self):
        status, payload = self._request("/research/strategies", token=self.token)
        self.assertEqual(status, 200, payload)
        strategies = payload["data"]["strategies"]
        self.assertEqual(len(strategies), 1)
        self.assertEqual(strategies[0]["strategy_id"],
                         INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        self.assertEqual(len(strategies[0]["implementation_sha256"]), 64)

    def test_reproduce_requires_confirmation(self):
        status, _payload = self._request(
            "/research/backtests/reproduce", method="POST",
            token=self.token, body={"job_id": "job-1"})
        self.assertEqual(status, 400)

    def test_reproduce_and_verdict_routes(self):
        status, payload = self._request(
            "/research/backtests/reproduce", method="POST", token=self.token,
            body={"job_id": "job-1", "confirm": True})
        self.assertEqual(status, 202, payload)
        self.assertEqual(payload["data"]["reproduces"], "job-1")
        status, payload = self._request(
            "/research/backtests/job-1/reproduction", token=self.token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["data"]["verdict"], "EXACT_MATCH")
        self.assertIn(("reproduce", "job-1"), self.calls)
        self.assertIn(("verdict", "job-1"), self.calls)

    def test_reproduction_requires_auth(self):
        status, _payload = self._request("/research/backtests/job-1/reproduction")
        self.assertEqual(status, 401)

    def test_export_route_returns_research_package(self):
        status, payload = self._request(
            "/research/backtests/job-1/export", token=self.token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["data"]["schema"],
                         "quantengine.strategy-lab.export.v1")
        self.assertEqual(len(payload["data"]["package_sha256"]), 64)
        self.assertIn(("export", "job-1"), self.calls)

    def test_progress_long_poll_route(self):
        status, payload = self._request(
            "/research/backtests/job-1/progress/10/20", token=self.token)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["data"]["changed"])
        self.assertIn(("progress", "job-1", 10, 20), self.calls)


class ClassADatasetTests(unittest.TestCase):
    def _journals(self, root, normalized, deliveries):
        norm_path = root / "normalized-events.jsonl"
        norm_path.write_text("\n".join(json.dumps({
            "event_type": "CANDLE", "schema_version": 1, "ordinal": 1,
            "event": {
                "candle_start_timestamp": stamp, "open": 100.0,
                "high": 101.0, "low": 99.0, "close": 100.5,
                "volume": 2.0, "closed": False,
                "price_basis": "TRADED_PRICE", "resolution": "1m",
                "provenance": {
                    "event_type": "CANDLE", "venue": "DELTA",
                    "instrument": symbol, "exchange_timestamp": stamp,
                    "receipt_timestamp": receipt,
                    "normalization_status": "VALID",
                    "source_channel": "history_rest",
                },
            },
        }) for stamp, receipt, symbol in normalized) + "\n", encoding="utf-8")
        del_path = root / "closed-candle-deliveries.jsonl"
        del_path.write_text("\n".join(json.dumps({
            "schema_version": 1, "ordinal": 1, "symbol": symbol,
            "resolution": "1m", "candle_start_timestamp": stamp,
            "observed_at": observed, "dispatch_allowed": allowed,
            "dispatch_reason": "MARKET_DATA_ACCEPTED",
            "callback_result": "TRUE",
        }) for stamp, observed, symbol, allowed in deliveries) + "\n",
            encoding="utf-8")
        return del_path, norm_path

    def test_builder_accepts_only_receipt_evidenced_deliveries(self):
        from core.research.strategy_lab import (
            CLASS_A as _CLASS_A, archive_class_a_dataset, build_class_a_dataset,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = 1_700_000_100  # aligned to 60
            deliveries, normalized = self._journals(root, [
                (base, base + 30, "BTCUSDT"),          # timely forming update
                (base + 60, base + 90, "BTCUSDT"),     # timely for bucket 2
                (base + 120, base + 500, "BTCUSDT"),   # receipt after delivery
            ], [
                (base, base + 70, "BTCUSDT", True),        # delay 10: accept
                (base + 60, base + 3600, "BTCUSDT", True), # late: reject
                (base + 120, base + 190, "BTCUSDT", True), # values not yet received: reject
                (base + 180, base + 250, "ETHUSDT", True), # other symbol: ignore
                (base + 240, base + 310, "BTCUSDT", False),# not dispatched: reject
            ])
            built = build_class_a_dataset(
                deliveries, normalized, symbol="BTCUSDT", timeframe="1m",
                max_receipt_delay_seconds=600)
            self.assertEqual(built["timing_class"], _CLASS_A)
            self.assertEqual([c.timestamp for c in built["candles"]], [base])
            self.assertEqual(built["evidence"]["accepted_candles"], 1)
            self.assertEqual(built["evidence"]["rejected_deliveries"], 3)
            self.assertEqual(
                built["evidence"]["max_receipt_delay_observed_seconds"], 10)
            archived = archive_class_a_dataset(
                root / "archive", deliveries, normalized,
                symbol="BTCUSDT", timeframe="1m",
                max_receipt_delay_seconds=600)
            self.assertTrue(
                archived["dataset_reference"].startswith("sha256:"))

    def test_builder_rejects_when_no_evidence(self):
        from core.research.strategy_lab import build_class_a_dataset

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deliveries, normalized = self._journals(root, [
                (1_700_000_100, 1_700_000_130, "BTCUSDT"),
            ], [
                (1_700_000_100, 1_700_000_100 + 5000, "BTCUSDT", True),
            ])
            built = build_class_a_dataset(
                deliveries, normalized, symbol="BTCUSDT", timeframe="1m",
                max_receipt_delay_seconds=60)
            self.assertEqual(built["candles"], ())
            self.assertEqual(built["timing_class"], "UNKNOWN_UNVERIFIED")

    def test_builder_excludes_duplicate_delivery_evidence_for_bucket(self):
        from core.research.strategy_lab import build_class_a_dataset

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stamp = 1_700_000_100
            normalized = root / "normalized-events.jsonl"
            normalized.write_text(json.dumps({
                "event": {
                    "venue": "DELTA", "instrument": "BTCUSDT",
                    "resolution": "1m", "candle_start_timestamp": stamp,
                    "open": 10, "high": 12, "low": 9, "close": 11,
                    "volume": 5, "price_basis": "TRADED_PRICE",
                    "provenance": {
                        "venue": "DELTA", "instrument": "BTCUSDT",
                        "receipt_timestamp": stamp + 70,
                        "normalization_status": "VALID",
                    },
                },
            }) + "\n", encoding="utf-8")
            deliveries = root / "closed-candle-deliveries.jsonl"
            row = {
                "symbol": "BTCUSDT", "resolution": "1m",
                "candle_start_timestamp": stamp, "observed_at": stamp + 70,
                "dispatch_allowed": True, "callback_result": "TRUE",
            }
            deliveries.write_text(
                json.dumps(row) + "\n" + json.dumps({**row, "ordinal": 2}) + "\n",
                encoding="utf-8")

            built = build_class_a_dataset(
                deliveries, normalized, symbol="BTCUSDT", timeframe="1m")

            self.assertEqual(built["candles"], ())
            self.assertEqual(built["evidence"]["duplicate_delivery_timestamps"], 1)
            self.assertEqual(built["evidence"]["rejected_deliveries"], 2)


if __name__ == "__main__":
    unittest.main()

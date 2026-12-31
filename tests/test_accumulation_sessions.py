"""Sustained-accumulation contract tests (fixture journals only).

These verify session/health/reconciliation mechanics on synthetic
tmp journals. They are NOT genuine-data verification.
"""
import tempfile
import unittest
from pathlib import Path

from core.research.accumulation import (
    AccumulationIndex,
    AccumulationError,
    SessionStore,
    assess_readiness,
    compute_symbol_health,
    new_session,
    reconcile,
    set_usage,
    transition,
)


class SessionLifecycleTests(unittest.TestCase):
    def test_completion_requires_reconciliation(self):
        session = new_session("ACC-1", instruments=("BTCUSDT",))
        transition(session, "RUNNING")
        with self.assertRaises(AccumulationError):
            transition(session, "COMPLETED")
        session["reconciled"] = True
        transition(session, "COMPLETED_WITH_GAPS")
        self.assertEqual(session["status"], "COMPLETED_WITH_GAPS")
        with self.assertRaises(AccumulationError):
            transition(session, "RUNNING")  # terminal is final

    def test_store_duplicate_active_and_restart_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sessions.json"
            store = SessionStore(path)
            session = new_session("ACC-2", instruments=("BTCUSDT",))
            store.create(session)
            with self.assertRaises(AccumulationError):
                store.create(new_session("ACC-2", instruments=("BTCUSDT",)))
            store.apply("ACC-2", "RUNNING")
            # Simulate restart: fresh store over same file, interrupt, recover.
            store2 = SessionStore(path)
            interrupted = store2.interrupt_active(reason="restart_test")
            self.assertEqual(interrupted, ["ACC-2"])
            self.assertEqual(store2.get("ACC-2")["status"], "INTERRUPTED")
            store2.apply("ACC-2", "RECOVERING")
            store2.apply("ACC-2", "RUNNING")
            recovered = store2.get("ACC-2")
            self.assertEqual(recovered["status"], "RUNNING")
            self.assertEqual(recovered["session_id"], "ACC-2")  # identity preserved
            self.assertTrue(recovered["interruptions"])

    def test_active_session_cannot_be_replaced_with_same_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "sessions.json")
            original = new_session("ACC-REPLACE", instruments=("BTCUSDT",))
            store.create(original)
            store.apply("ACC-REPLACE", "RUNNING")
            with self.assertRaises(AccumulationError):
                store.create(new_session(
                    "ACC-REPLACE", instruments=("ETHUSDT",)))
            preserved = store.get("ACC-REPLACE")
            self.assertEqual(preserved["instruments"], ["BTCUSDT"])
            self.assertEqual(preserved["status"], "RUNNING")
            self.assertEqual(
                [item["state"] for item in preserved["transitions"]],
                ["INITIALIZING", "RUNNING"],
            )

    def test_multiple_store_views_reload_before_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sessions.json"
            first = SessionStore(path)
            second = SessionStore(path)
            first.create(new_session("ACC-SHARED", instruments=("BTCUSDT",)))
            first.apply("ACC-SHARED", "RUNNING")
            second_snapshot = second.get("ACC-SHARED")
            self.assertEqual(second_snapshot["status"], "RUNNING")
            second_snapshot["instruments"].append("ETHUSDT")
            self.assertEqual(first.get("ACC-SHARED")["instruments"], ["BTCUSDT"])
            second.apply("ACC-SHARED", "INTERRUPTED", reason="test_stop")
            self.assertEqual(first.get("ACC-SHARED")["status"], "INTERRUPTED")

    def test_usage_transitions_are_audited(self):
        session = new_session("ACC-3")
        set_usage(session, "COLLECTION_VERIFIED", reason="reconciled_ok")
        self.assertEqual(session["usage_classification"], "COLLECTION_VERIFIED")
        self.assertEqual(len(session["usage_history"]), 2)
        with self.assertRaises(AccumulationError):
            set_usage(session, "BOGUS", reason="x")
        with self.assertRaises(AccumulationError):
            set_usage(session, "HOLDOUT_DATA", reason="")


class HealthReconciliationTests(unittest.TestCase):
    ROWS = [
        {"symbol": "BTCUSDT", "candle_start_timestamp": 1000, "observed_at": 1075},
        {"symbol": "BTCUSDT", "candle_start_timestamp": 1000, "observed_at": 1080},  # dup
        {"symbol": "BTCUSDT", "candle_start_timestamp": 1060, "observed_at": 1130},
        {"symbol": "BTCUSDT", "candle_start_timestamp": 1240, "observed_at": 1315},  # gap: 1120,1180 missing
        {"symbol": "ETHUSDT", "candle_start_timestamp": 1000, "observed_at": 1200},
    ]

    def test_health_unique_duplicates_missing_lag(self):
        health = compute_symbol_health(self.ROWS)
        btc = health["BTCUSDT"]
        self.assertEqual(btc["deliveries"], 4)
        self.assertEqual(btc["unique_candles"], 3)
        self.assertEqual(btc["duplicate_deliveries"], 1)
        self.assertEqual(btc["out_of_order_deliveries"], 0)
        self.assertEqual(btc["estimated_missing"], 2)
        self.assertEqual(btc["max_delivery_lag_seconds"], 20.0)
        self.assertEqual(health["ETHUSDT"]["unique_candles"], 1)

    def test_health_preserves_arrival_order_for_out_of_order_detection(self):
        rows = [
            {"symbol": "BTCUSDT", "candle_start_timestamp": 1080},
            {"symbol": "BTCUSDT", "candle_start_timestamp": 1020},
            {"symbol": "BTCUSDT", "candle_start_timestamp": 1140},
        ]
        health = compute_symbol_health(rows)["BTCUSDT"]
        self.assertEqual(health["unique_candles"], 3)
        self.assertEqual(health["out_of_order_deliveries"], 1)

    def test_reconcile_deterministic_and_mismatch_detected(self):
        first = reconcile(self.ROWS, baseline_counts={"BTCUSDT": 99})
        second = reconcile(self.ROWS, baseline_counts={"BTCUSDT": 99})
        self.assertEqual(first, second)
        self.assertTrue(any(m["type"] == "COUNT_MISMATCH" for m in first["mismatches"]))
        self.assertTrue(any(m["type"] == "DUPLICATE_DELIVERIES"
                            for m in first["mismatches"]))
        self.assertTrue(any(m["type"] == "MISALIGNED_DELIVERIES"
                            for m in first["mismatches"]))
        clean = reconcile(self.ROWS, baseline_counts={"BTCUSDT": 3, "ETHUSDT": 1})
        self.assertFalse(any(m["type"] == "COUNT_MISMATCH" for m in clean["mismatches"]))

    def test_incremental_index_is_idempotent_and_tracks_duplicates_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = AccumulationIndex(Path(tmp) / "accumulation-index.sqlite3")
            first = {
                "ordinal": 1, "symbol": "BTCUSDT", "resolution": "1m",
                "candle_start_timestamp": 1080, "observed_at": 1140,
                "dispatch_allowed": True, "callback_result": "TRUE",
            }
            duplicate = {**first, "ordinal": 2, "observed_at": 1141}
            out_of_order = {**first, "ordinal": 3,
                            "candle_start_timestamp": 1020, "observed_at": 1142}
            self.assertTrue(index.record("ACC-INDEX", first))
            self.assertFalse(index.record("ACC-INDEX", first))
            self.assertTrue(index.record("ACC-INDEX", duplicate))
            self.assertTrue(index.record("ACC-INDEX", out_of_order))
            row = index.snapshot("ACC-INDEX")[0]
            self.assertEqual(row["delivery_records"], 3)
            self.assertEqual(row["unique_successful_candles"], 2)
            self.assertEqual(row["duplicate_records"], 1)
            self.assertEqual(row["out_of_order_records"], 1)
            health = index.symbol_health()["BTCUSDT"]
            self.assertEqual(health["deliveries"], 3)
            self.assertEqual(health["unique_candles"], 2)
            self.assertEqual(health["duplicate_deliveries"], 1)
            self.assertEqual(health["out_of_order_deliveries"], 1)
            self.assertEqual(health["estimated_missing"], 0)


class ReadinessTests(unittest.TestCase):
    def test_outcomes_fail_closed(self):
        base = {"unique_candles": 5000, "continuity_ratio": 0.99,
                "invalid_ohlc": 0, "provenance_complete": True,
                "market_type_verified": True,
                "missing_pct": 1.0, "zero_volume_pct": 0.0,
                "freshness_ok": True, "cost_profile_compatible": True,
                "holdout_clear": True}
        self.assertEqual(assess_readiness(
            base, usage_classification="COLLECTED_UNASSESSED")["readiness"],
            "USAGE_GOVERNANCE_BLOCKED")
        self.assertEqual(assess_readiness(
            {**base, "unique_candles": 50},
            usage_classification="COLLECTION_VERIFIED")["readiness"],
            "INSUFFICIENT_HISTORY")
        self.assertEqual(assess_readiness(
            {**base, "invalid_ohlc": 3},
            usage_classification="COLLECTION_VERIFIED")["readiness"],
            "DATA_INTEGRITY_FAILED")
        self.assertEqual(assess_readiness(
            {**base, "continuity_ratio": 0.5},
            usage_classification="COLLECTION_VERIFIED")["readiness"],
            "INSUFFICIENT_CONTINUITY")
        self.assertEqual(assess_readiness(
            base, usage_classification="COLLECTION_VERIFIED")["readiness"],
            "ADMISSION_READY")
        self.assertEqual(assess_readiness(
            {**base, "market_type_verified": False},
            usage_classification="COLLECTION_VERIFIED")["readiness"],
            "PROVENANCE_INCOMPLETE")
        self.assertEqual(assess_readiness(
            base, usage_classification="HOLDOUT_DATA")["readiness"],
            "USAGE_GOVERNANCE_BLOCKED")

    def test_runtime_minimum_and_missing_evidence_fail_closed(self):
        base = {"unique_candles": 4999, "continuity_ratio": 1.0,
            "invalid_ohlc": 0, "provenance_complete": True,
            "market_type_verified": True,
            "missing_pct": 0.0, "zero_volume_pct": 0.0,
            "freshness_ok": True, "cost_profile_compatible": True,
            "holdout_clear": True}
        self.assertEqual(assess_readiness(
            base, usage_classification="COLLECTION_VERIFIED")["readiness"],
            "INSUFFICIENT_HISTORY")
        complete = {**base, "unique_candles": 5000}
        self.assertEqual(assess_readiness(
            complete, usage_classification="COLLECTION_VERIFIED")["readiness"],
            "ADMISSION_READY")
        for key, expected in (("freshness_ok", "FRESHNESS_BLOCKED"),
                              ("cost_profile_compatible", "COST_PROFILE_BLOCKED")):
            self.assertEqual(assess_readiness(
                {**complete, key: False},
                usage_classification="COLLECTION_VERIFIED")["readiness"], expected)

    def test_corrupt_session_registry_is_not_treated_as_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sessions.json"
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(AccumulationError):
                SessionStore(path)


if __name__ == "__main__":
    unittest.main()

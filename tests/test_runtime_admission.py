"""Persistent runtime-window admission tests; fixtures are not live evidence."""
import tempfile
import unittest
from pathlib import Path

from core.research.runtime_admission import RuntimeAdmissionError, RuntimeAdmissionStore


class RuntimeAdmissionStoreTests(unittest.TestCase):
    SUBJECT = {
        "session_id": "fixture-session",
        "provider": "DELTA_PUBLIC_REST",
        "symbol": "BTCUSDT",
        "timeframe": "1m",
        "dataset_sha256": "a" * 64,
        "start_timestamp": 60,
        "end_timestamp_exclusive": 300060,
        "evidence_source": "CANONICAL_RUNTIME_JOURNALS",
        "evidence_fingerprint": "b" * 64,
    }
    MEASUREMENTS = {
        "unique_candles": 5000,
        "continuity_ratio": 1.0,
        "missing_pct": 0.0,
        "zero_volume_pct": 0.0,
        "invalid_ohlc": 0,
        "provenance_complete": True,
        "market_type_verified": True,
        "freshness_ok": True,
        "cost_profile_compatible": True,
        "holdout_clear": True,
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RuntimeAdmissionStore(Path(self.tmp.name) / "admissions.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_governance_approval_and_exact_dataset_window_required(self):
        review = self.store.assess_and_record(
            self.SUBJECT, self.MEASUREMENTS,
            usage_classification="COLLECTION_VERIFIED")
        self.assertEqual(review["status"], "REVIEW_REQUIRED")
        self.assertFalse(self.store.verify(
            review["admission_id"], dataset_sha256=self.SUBJECT["dataset_sha256"],
            symbol="BTCUSDT", timeframe="1m", start_timestamp=60,
            end_timestamp_exclusive=300060)["valid"])

        admitted = self.store.assess_and_record(
            self.SUBJECT, self.MEASUREMENTS,
            usage_classification="COLLECTION_VERIFIED", evidence_verified=True)
        verified = self.store.verify(
            admitted["admission_id"], dataset_sha256=self.SUBJECT["dataset_sha256"],
            symbol="BTCUSDT", timeframe="1m", start_timestamp=120,
            end_timestamp_exclusive=180060)
        self.assertTrue(verified["valid"])
        self.assertFalse(self.store.verify(
            admitted["admission_id"], dataset_sha256="b" * 64,
            symbol="BTCUSDT", timeframe="1m", start_timestamp=120,
            end_timestamp_exclusive=180060)["valid"])

    def test_revocation_is_persistent_and_fail_closed(self):
        admitted = self.store.assess_and_record(
            self.SUBJECT, self.MEASUREMENTS,
            usage_classification="COLLECTION_VERIFIED", evidence_verified=True)
        self.store.revoke(admitted["admission_id"], reason="fixture revocation")
        reloaded = RuntimeAdmissionStore(Path(self.tmp.name) / "admissions.sqlite3")
        result = reloaded.verify(
            admitted["admission_id"], dataset_sha256=self.SUBJECT["dataset_sha256"],
            symbol="BTCUSDT", timeframe="1m", start_timestamp=60,
            end_timestamp_exclusive=300060)
        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], "admission was revoked")

    def test_preview_is_non_persistent_and_returns_stable_subject_identity(self):
        preview = self.store.preview(
            self.SUBJECT, self.MEASUREMENTS,
            usage_classification="COLLECTION_VERIFIED", evidence_verified=True)
        self.assertEqual(preview["status"], "ADMITTED_FOR_RESEARCH")
        self.assertEqual(self.store.list_decisions(), [])
        admitted = self.store.assess_and_record(
            self.SUBJECT, self.MEASUREMENTS,
            usage_classification="COLLECTION_VERIFIED", evidence_verified=True)
        self.assertEqual(preview["subject_sha256"], admitted["subject_sha256"])
        verified = self.store.verify(
            admitted["admission_id"], dataset_sha256=self.SUBJECT["dataset_sha256"],
            symbol="BTCUSDT", timeframe="1m", start_timestamp=60,
            end_timestamp_exclusive=300060)
        self.assertEqual(verified["session_id"], "fixture-session")
        self.assertEqual(verified["evidence_fingerprint"], "b" * 64)

    def test_freshness_deadline_expires_admission(self):
        measurements = dict(self.MEASUREMENTS, freshness_limit_seconds=0)
        admitted = self.store.assess_and_record(
            self.SUBJECT, measurements,
            usage_classification="COLLECTION_VERIFIED", evidence_verified=True)
        verified = self.store.verify(
            admitted["admission_id"], dataset_sha256=self.SUBJECT["dataset_sha256"],
            symbol="BTCUSDT", timeframe="1m", start_timestamp=60,
            end_timestamp_exclusive=300060)
        self.assertFalse(verified["valid"])
        self.assertEqual(verified["reason"], "admission has expired")
        self.assertEqual(self.store.list_decisions()[0]["status"], "EXPIRED")

    def test_noncanonical_provenance_and_holdout_are_blocked(self):
        with self.assertRaises(RuntimeAdmissionError):
            self.store.assess_and_record(
                {**self.SUBJECT, "evidence_source": "CALLER_CLAIM"},
                self.MEASUREMENTS, usage_classification="COLLECTION_VERIFIED",
                evidence_verified=True)
        result = self.store.assess_and_record(
            self.SUBJECT, self.MEASUREMENTS,
            usage_classification="HOLDOUT_DATA", evidence_verified=True)
        self.assertEqual(result["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()

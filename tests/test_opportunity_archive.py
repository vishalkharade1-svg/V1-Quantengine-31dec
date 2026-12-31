import json
import tempfile
import unittest
from pathlib import Path

from core.research.journal.opportunity_archive import (
    OpportunityArchiveError,
    OpportunityArchiveStore,
)


def archive(*records):
    return json.dumps({"schema": "9A-journal-v1", "records": list(records),
                       "events": []}, separators=(",", ":"))


def record(identifier="O-1", symbol="BTCUSDT", timeframe="1m", provenance="BACKTEST"):
    return {"canonical_id": identifier, "provenance": provenance,
            "exchange": "DELTA", "instrument_id": symbol,
            "timeframe": timeframe, "direction": "BULLISH", "strategy": "test",
            "setup_id": "S-1", "terminal_outcome": "PENDING",
            "setup": {"bar": 4}, "order": {}, "trade": {}}


class OpportunityArchiveTests(unittest.TestCase):
    def test_import_is_content_addressed_and_retains_declared_provenance(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = OpportunityArchiveStore(Path(temp_dir) / "opportunities")
            source = archive(record(), record("O-2", symbol="ETHUSDT", provenance="PAPER"))
            first = store.import_json(source)
            repeated = store.import_json(source)
            self.assertEqual(first["sha256"], repeated["sha256"])
            self.assertFalse(first["already_present"])
            self.assertTrue(repeated["already_present"])
            self.assertEqual(first["record_count"], 2)
            self.assertEqual(first["declared_provenance"], {"BACKTEST": 1, "PAPER": 1})
            self.assertEqual(store.read(first["sha256"])["records"][0].canonical_id, "O-1")

    def test_duplicate_keys_invalid_records_and_wrong_schema_are_refused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = OpportunityArchiveStore(temp_dir)
            with self.assertRaisesRegex(OpportunityArchiveError, "strict UTF-8"):
                store.import_json('{"schema":"9A-journal-v1","schema":"x","records":[],"events":[]}')
            with self.assertRaisesRegex(OpportunityArchiveError, "stable identity"):
                store.import_json(archive({"instrument_id": "BTCUSDT"}))
            with self.assertRaisesRegex(OpportunityArchiveError, "unsupported"):
                store.import_json(json.dumps({"schema": "unknown", "records": [], "events": []}))

    def test_changed_content_at_hash_path_is_detected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = OpportunityArchiveStore(temp_dir)
            item = store.import_json(archive(record()))
            (Path(temp_dir) / item["name"]).write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(OpportunityArchiveError, "changed"):
                store.read(item["sha256"])


if __name__ == "__main__":
    unittest.main()

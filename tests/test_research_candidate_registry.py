import json
from pathlib import Path
import tempfile
import unittest

from core.research.discovery.candidate_registry import (
    ResearchCandidateRegistry, ResearchCandidateRegistryError,
)


def candidate_body():
    return {
        "campaign_id": "C" + "a" * 24,
        "hypothesis_id": "H" + "b" * 24,
        "parent_strategy_id": "strat_00000000000000000000000000000001",
        "parent_candidate_version_id": None,
        "lineage_type": "CANDIDATE_VARIATION",
        "hypothesis_lineage_type": "USER_HYPOTHESIS",
        "variation_id": "V" + "c" * 24,
        "variation_fingerprint": "c" * 64,
        "job_id": "00000000-0000-4000-8000-000000000001",
        "result_sha256": "d" * 64,
        "dataset_sha256": "e" * 64,
        "symbol": "BTCUSDT",
        "timeframe": "1m",
        "configuration": {"rr": 2.0},
        "metrics": {"settled": 3},
        "created_at": "2026-12-23T00:00:00+00:00",
        "status": "RESEARCH_ONLY_NOT_REGISTERED",
        "activation_allowed": False,
    }


class ResearchCandidateRegistryTests(unittest.TestCase):
    def test_append_is_idempotent_and_recovery_verifies_full_record_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.jsonl"
            registry = ResearchCandidateRegistry(path)
            saved = registry.append(candidate_body())
            duplicate = registry.append(candidate_body())
            self.assertEqual(saved, duplicate)
            self.assertRegex(saved["candidate_version_sha256"], r"^[0-9a-f]{64}$")
            recovered = ResearchCandidateRegistry(path)
            self.assertEqual(recovered.get(saved["candidate_version_id"]), saved)
            record = json.loads(path.read_text(encoding="utf-8"))
            record["metrics"]["settled"] = 99
            path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ResearchCandidateRegistryError, "fingerprint or uniqueness"):
                ResearchCandidateRegistry(path)

    def test_candidates_cannot_claim_activation_or_unknown_lineage(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = ResearchCandidateRegistry(Path(directory) / "candidates.jsonl")
            body = candidate_body()
            body["activation_allowed"] = True
            with self.assertRaisesRegex(ResearchCandidateRegistryError, "cannot be registered or activated"):
                registry.append(body)
            body = candidate_body()
            body["lineage_type"] = "PRODUCTION_STRATEGY"
            with self.assertRaisesRegex(ResearchCandidateRegistryError, "lineage type"):
                registry.append(body)

    def test_improved_and_validation_versions_require_existing_non_validation_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = ResearchCandidateRegistry(Path(directory) / "candidates.jsonl")
            child = candidate_body()
            child["lineage_type"] = "IMPROVED_VERSION"
            child["parent_candidate_version_id"] = "R" + "f" * 24
            with self.assertRaisesRegex(ResearchCandidateRegistryError, "parent version"):
                registry.append(child)

            parent_body = candidate_body()
            parent = registry.append(parent_body)
            child.update({
                "parent_candidate_version_id": parent["candidate_version_id"],
                "variation_id": "V" + "f" * 24,
                "variation_fingerprint": "f" * 64,
                "job_id": "00000000-0000-4000-8000-000000000002",
                "result_sha256": "1" * 64,
                "lineage_type": "VALIDATION_VERSION",
            })
            child_record = registry.append(child)
            invalid_grandchild = candidate_body()
            invalid_grandchild.update({
                "campaign_id": "C" + "2" * 24,
                "hypothesis_id": "H" + "2" * 24,
                "parent_candidate_version_id": child_record["candidate_version_id"],
                "lineage_type": "IMPROVED_VERSION",
                "variation_id": "V" + "2" * 24,
                "variation_fingerprint": "2" * 64,
                "job_id": "00000000-0000-4000-8000-000000000003",
                "result_sha256": "3" * 64,
            })
            with self.assertRaisesRegex(ResearchCandidateRegistryError, "cannot be used"):
                registry.append(invalid_grandchild)


if __name__ == "__main__":
    unittest.main()

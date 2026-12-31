"""Bounded role summaries stay factual and usable as provider evidence."""

import json
import unittest

from core.research.researcher.agent_roles import build_agent_role_views


class ResearchAgentRoleTests(unittest.TestCase):
    def test_maximum_campaign_summaries_stay_compact_and_reference_allowlisted_sources(self):
        campaign = {
            "campaign_id": "C" + "a" * 24,
            "generation_config": {"dataset_validation": {
                "dataset_sha256": "d" * 64,
                "opportunity_sha256": "o" * 64,
                "data_provenance": "UNVERIFIED_LOCAL_CACHE",
            }},
            "variations": [{
                "variation_id": "V%03d" % index,
                "fingerprint": "%064x" % index,
                "configuration": {"overrides": {"rr": 1.0 + index / 10}},
            } for index in range(128)],
        }
        jobs = [{
            "job_id": "J%03d" % index,
            "variation_id": "V%03d" % index,
            "experiment_id": "E1" if index == 0 else "E%03d" % index,
            "result_sha256": "%064x" % (index + 500),
            "status": "COMPLETED",
            "metrics": {"settled": index, "expectancy": 0.1,
                        "debug_blob": "discarded" * 500},
        } for index in range(100)]
        evidence = {"evidence_gaps": ["UNVERIFIED_INPUTS"], "variations": [{
            "job_id": item["job_id"], "variation_id": item["variation_id"],
            "status": "COMPLETED", "outcome_categories": {"WIN": 2, "LOSS": 1},
            "outcome_diagnostics": {
                "result_counts": {"WIN": 2, "LOSS": 1},
                "exit_reason_counts": {"STOP": 1, "TARGET": 2},
                "warning_counts": {"bad geometry": 1},
                "losing_opportunity_ids_sample": ["O-LOSS"],
            },
            "metrics": item["metrics"],
        } for item in jobs]}
        report = {"hypotheses": [{"hypothesis_id": "H1", "question": "q",
                                  "statement": "s"}],
                  "recommendations": [{"recommendation_id": "R1",
                                       "status": "INSUFFICIENT_EVIDENCE",
                                       "hypothesis_id": "H1",
                                       "question": "Does the result persist?",
                                       "evidence": [{"experiment_id": "E1",
                                                     "settled": 3,
                                                     "expectancy": 0.1}],
                                       "next_step": "Collect independent data."}]}
        dataset = {"symbol": "BTCUSDT", "timeframe": "1m",
                   "timestamps": [1700000000, 1700000060],
                   "payload": {"raw": [{"close": 10}, {"close": 11}]}}
        views = build_agent_role_views(campaign=campaign, dataset=dataset,
                                       jobs=jobs, evidence_report=evidence,
                                       researcher_report=report)
        encoded = json.dumps(views, sort_keys=True, separators=(",", ":"))
        self.assertLess(len(encoded.encode("utf-8")), 48 * 1024)
        self.assertNotIn("debug_blob", encoded)
        roles = {item["role"]: item for item in views}
        self.assertEqual(roles["Failure Analyst"]["observations"][
            "outcome_category_counts"], {"LOSS": 100, "WIN": 200})
        self.assertEqual(roles["Failure Analyst"]["observations"][
            "outcome_result_counts"], {"LOSS": 100, "WIN": 200})
        self.assertEqual(roles["Failure Analyst"]["observations"][
            "exit_reason_counts"], {"STOP": 100, "TARGET": 200})
        self.assertEqual(roles["Failure Analyst"]["observations"][
            "warning_counts"], {"bad geometry": 100})
        self.assertEqual(roles["Failure Analyst"]["observations"][
            "sample_losing_opportunity_ids"], ["O-LOSS"])
        performance = roles["Performance Analyst"]["observations"]
        self.assertEqual(performance["highest_observed_expectancy"]["job_id"], "J099")
        self.assertEqual(performance["lowest_observed_expectancy"]["job_id"], "J000")
        self.assertEqual(performance["highest_observed_expectancy"]["expectancy"], 0.1)
        self.assertIn("job:J099", performance["highest_observed_expectancy"]["evidence_refs"])
        self.assertIn("result:" + jobs[99]["result_sha256"],
                      performance["highest_observed_expectancy"]["evidence_refs"])
        self.assertIn("not a validated winner",
                      performance["highest_observed_expectancy"]["interpretation"])
        self.assertEqual(roles["Regime Analyst"]["status"],
                         "BLOCKED_MISSING_VERIFIED_REGIME_LABELS")
        coordinator = roles["Research Coordinator"]
        recommendation = coordinator["observations"][0]
        self.assertEqual(recommendation["experiment_ids"], ["E1"])
        self.assertIn("experiment:E1", recommendation["evidence_refs"])
        self.assertIn("job:J000", recommendation["evidence_refs"])
        self.assertIn("result:" + jobs[0]["result_sha256"], recommendation["evidence_refs"])
        self.assertIn("dataset:" + "d" * 64, recommendation["evidence_refs"])
        self.assertIn("opportunity_archive:" + "o" * 64,
                      recommendation["evidence_refs"])
        self.assertEqual(recommendation["evidence"][0]["expectancy"], 0.1)
        for role in views:
            self.assertTrue(role["evidence_refs"])
            self.assertTrue(all(ref.startswith(("campaign:", "dataset:",
                                                "opportunity_archive:", "job:", "result:",
                                                "experiment:"))
                                for ref in role["evidence_refs"]))


if __name__ == "__main__":
    unittest.main()

import unittest

from core.research.evaluation.ranking import rank_candidates


def candidate(identifier, *, net=10, drawdown=5, oos=(2, 3), provenance="DERIVED"):
    trades = [
        {"pnl": net / 20.0 + 1.0, "entry_time": 2 * index + 1,
         "exit_time": 2 * index + 2}
        for index in range(20)
    ] + [
        {"pnl": -1.0, "entry_time": 2 * index + 1,
         "exit_time": 2 * index + 2}
        for index in range(20, 40)
    ]
    return {
        "candidate_id": identifier,
        "cohort_id": "same-data-and-assumptions",
        "metrics": {
            "net_profit": net, "expectancy": net / 40,
            "profit_factor": 1.2, "max_drawdown_percent": drawdown,
            "max_consecutive_losses": 3, "sharpe": 0.8,
            "closed_trades": 40, "cost_basis": "MODELED_COSTS_APPLIED",
        },
        "configuration": {"dataset_sha256": "a" * 64,
                          "replay_source_sha256": "b" * 64,
                          "execution_assumptions": {
                              "commission_per_trade": 0.1,
                              "commission_rate": 0.0001,
                              "slippage_bps": 2.0,
                              "cost_provenance": "VENUE_VERIFIED",
                          }},
        "data_provenance": provenance,
        "trades": trades,
        "equity_curve": [[0, 100.0], [25, 110.0 + net], [50, 90.0],
                         [75, 105.0 + net], [100, 106.0 + net]],
        "robustness_evidence": {
            "dataset_sha256": "a" * 64,
            "validation_report_sha256": "c" * 64,
            "outcome_independence": "CERTIFIED",
            "confirmatory_independence": True,
            "outcome_boundary_evidence_supplied": True,
            "selection_frozen_before_oos": True,
            "oos_net_returns": list(oos),
            "oos_period_ids": ["oos-1", "oos-2"],
            "parameter_neighbourhood_returns": [1.0, 1.5, 2.0],
            "parameter_neighbourhood_ids": ["parameter-1", "parameter-2", "parameter-3"],
            "regime_returns": [0.5, 1.0],
            "regime_ids": ["regime-1", "regime-2"],
            "cost_sensitivity_returns": [0.2, 0.4],
            "cost_scenario_ids": ["cost-1", "cost-2"],
        },
    }


class ResearchRankingTests(unittest.TestCase):
    def test_unverified_hypothetical_cost_basis_never_satisfies_reliability(self):
        item = candidate("hypothetical-cost")
        item["metrics"]["cost_basis"] = "USER_ASSUMED_BPS_NOT_VENUE_VERIFIED"
        result = rank_candidates([item])
        row = result["candidates"][0]
        self.assertIsNone(row["rank"])
        self.assertNotIn("reliability", row["dimension_scores"])
        self.assertTrue(any("modeled execution costs were not applied" in reason
                            for reason in row["rejection_reasons"]))

    def test_configured_simulation_costs_do_not_satisfy_reliability(self):
        item = candidate("configured-costs")
        item["configuration"]["execution_assumptions"]["cost_provenance"] = (
            "CONFIGURED_SIMULATION"
        )
        result = rank_candidates([item])
        row = result["candidates"][0]
        self.assertIsNone(row["rank"])
        self.assertNotIn("reliability", row["dimension_scores"])
        self.assertTrue(any("venue-verified execution cost provenance" in reason
                            for reason in row["rejection_reasons"]))

    def test_saved_trade_detail_derives_additional_performance_and_risk_dimensions(self):
        result = rank_candidates([candidate("a"), candidate("b", net=20, drawdown=3)])
        row = next(item for item in result["candidates"] if item["candidate_id"] == "b")
        detail = row["derived_detail_metrics"]
        self.assertEqual(detail["evidence_status"], "DERIVED_FROM_SAVED_DETAIL")
        self.assertAlmostEqual(detail["average_win"], 2.0)
        self.assertEqual(detail["average_loss"], -1.0)
        self.assertEqual(detail["max_consecutive_losses_from_trade_order"], 20)
        self.assertIsNotNone(detail["empirical_tail_average_trade_pnl"])
        self.assertIsNotNone(detail["max_drawdown_duration_seconds"])
        self.assertIsNotNone(detail["exposure_percent_of_equity_observation_window"])
        self.assertIn("performance", row["dimension_scores"])
        self.assertIn("risk", row["dimension_scores"])
        self.assertRegex(row["trade_detail_sha256"], r"^[0-9a-f]{64}$")

    def test_missing_trade_detail_keeps_candidate_visible_but_unranked(self):
        row = candidate("missing")
        row.pop("trades")
        row.pop("equity_curve")
        result = rank_candidates([row, candidate("peer")])
        missing = next(item for item in result["candidates"]
                       if item["candidate_id"] == "missing")
        self.assertIsNone(missing["rank"])
        self.assertTrue(any("average win/loss" in reason
                            for reason in missing["rejection_reasons"]))
        self.assertEqual(missing["derived_detail_metrics"]["evidence_status"],
                         "PARTIAL_OR_UNAVAILABLE")
        self.assertIsNone(missing["trade_detail_sha256"])

    def test_invalid_trade_rows_cannot_be_dropped_from_detail_and_still_score(self):
        item = candidate("malformed")
        item["trades"].append({"pnl": "not-a-number", "entry_time": 101, "exit_time": 102})
        result = rank_candidates([item, candidate("peer")])
        row = next(value for value in result["candidates"]
                   if value["candidate_id"] == "malformed")
        self.assertEqual(row["derived_detail_metrics"]["invalid_trade_row_count"], 1)
        self.assertEqual(row["derived_detail_metrics"]["evidence_status"],
                         "PARTIAL_OR_UNAVAILABLE")
        self.assertIsNone(row["composite_score"])
        self.assertTrue(any("complete saved trade" in reason
                            for reason in row["rejection_reasons"]))

    def test_reported_trade_count_must_match_persisted_trade_detail(self):
        item = candidate("count-mismatch")
        item["metrics"]["closed_trades"] = 400
        result = rank_candidates([item, candidate("peer")])
        row = next(value for value in result["candidates"]
                   if value["candidate_id"] == "count-mismatch")
        self.assertIsNone(row["composite_score"])
        self.assertTrue(any("does not match saved trade detail" in reason
                            for reason in row["rejection_reasons"]))

    def test_comparable_complete_evidence_is_ranked_with_no_promotion_claim(self):
        result = rank_candidates([candidate("a", net=10),
                                  candidate("b", net=20, drawdown=3)])
        self.assertEqual(result["status"], "RESEARCH_ONLY_NO_PROMOTION")
        self.assertEqual(result["ranked_count"], 2)
        for row in result["candidates"]:
            self.assertGreaterEqual(row["dimension_scores"]["performance"], 0.0)
            self.assertLessEqual(row["dimension_scores"]["performance"], 1.0)
            self.assertGreaterEqual(row["dimension_scores"]["risk"], 0.0)
            self.assertLessEqual(row["dimension_scores"]["risk"], 1.0)
            self.assertGreaterEqual(row["composite_score"], 0.0)
            self.assertLessEqual(row["composite_score"], 1.0)
        best = next(row for row in result["candidates"] if row["rank"] == 1)
        self.assertEqual(best["candidate_id"], "b")
        self.assertEqual(best["status"], "RESEARCH_RANKED_NOT_VALIDATED")

    def test_unverified_and_missing_robustness_block_composite(self):
        row = candidate("local", provenance="UNVERIFIED")
        row["robustness_evidence"] = None
        result = rank_candidates([row])
        item = result["candidates"][0]
        self.assertIsNone(item["composite_score"])
        self.assertIsNone(item["rank"])
        self.assertTrue(any("robustness" in reason for reason in item["rejection_reasons"]))
        self.assertTrue(any("provenance" in reason for reason in item["rejection_reasons"]))
        self.assertEqual(item["validation_status"], "NOT_RECORDED")
        self.assertEqual(item["validation_outcome_independence"], "NOT_CERTIFIED")

    def test_unverified_persisted_validation_is_visible_but_does_not_satisfy_robustness(self):
        row = candidate("diagnostic")
        row["validation_evidence"] = {
            "classification": "MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC",
            "outcome_independence": "NOT_CERTIFIED",
            "validation_report_sha256": "f" * 64,
            "period_count": 3,
        }
        row["robustness_evidence"] = None
        result = rank_candidates([row])
        item = result["candidates"][0]
        self.assertEqual(item["validation_status"],
                         "MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC")
        self.assertEqual(item["validation_report_sha256"], "f" * 64)
        self.assertEqual(item["validation_period_count"], 3)
        self.assertIsNone(item["rank"])
        self.assertTrue(any("not independently certified" in reason
                            for reason in item["rejection_reasons"]))

    def test_noncomparable_cohorts_do_not_share_a_rank(self):
        left, right = candidate("a"), candidate("b")
        right["cohort_id"] = "other-data-window"
        result = rank_candidates([left, right])
        self.assertEqual(result["ranked_count"], 0)

    def test_declared_cohort_cannot_mix_datasets_and_still_receive_ranks(self):
        left, right = candidate("a"), candidate("b", net=20)
        right["configuration"]["dataset_sha256"] = "d" * 64
        right["robustness_evidence"]["dataset_sha256"] = "d" * 64
        result = rank_candidates([left, right])
        self.assertEqual(result["ranked_count"], 0)
        self.assertTrue(all(row["rank"] is None for row in result["candidates"]))
        self.assertTrue(all(any("different dataset" in reason
                              for reason in row["rejection_reasons"])
                            for row in result["candidates"]))

    def test_weights_and_duplicate_ids_are_rejected(self):
        with self.assertRaises(ValueError):
            rank_candidates([candidate("a")], weights={"performance": 1})
        with self.assertRaisesRegex(ValueError, "unique"):
            rank_candidates([candidate("a"), candidate("a")])

    def test_malformed_fingerprints_and_zero_cost_assumptions_block_reliability(self):
        row = candidate("weak")
        row["configuration"]["dataset_sha256"] = "not-a-sha256"
        row["configuration"]["execution_assumptions"] = {
            "commission_per_trade": 0, "commission_rate": 0, "slippage_bps": 0,
        }
        result = rank_candidates([row, candidate("peer")])
        weak = next(item for item in result["candidates"] if item["candidate_id"] == "weak")
        self.assertIsNone(weak["composite_score"])
        self.assertTrue(any("SHA-256" in reason for reason in weak["rejection_reasons"]))
        self.assertTrue(any("positive modeled costs" in reason
                            for reason in weak["rejection_reasons"]))

    def test_undersampled_robustness_arrays_block_composite(self):
        weak = candidate("weak")
        weak["robustness_evidence"]["oos_net_returns"] = [1.0]
        weak["robustness_evidence"]["parameter_neighbourhood_returns"] = [1.0]
        result = rank_candidates([weak, candidate("peer")])
        item = next(row for row in result["candidates"] if row["candidate_id"] == "weak")
        self.assertIsNone(item["composite_score"])
        self.assertTrue(any("fewer than" in reason for reason in item["rejection_reasons"]))

    def test_failed_execution_remains_visible_without_a_composite_score(self):
        row = candidate("failed")
        row["metrics"] = None
        row["execution_status"] = "FAILED"
        row["failure_code"] = "diagnostic_worker_start_failed"
        result = rank_candidates([row])
        item = result["candidates"][0]
        self.assertEqual(item["execution_status"], "FAILED")
        self.assertEqual(item["failure_code"], "diagnostic_worker_start_failed")
        self.assertIsNone(item["composite_score"])
        self.assertIsNone(item["rank"])


if __name__ == "__main__":
    unittest.main()

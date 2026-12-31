import unittest
from core.research.discovery.hypothesis_templates import supported_hypothesis_templates, unsupported_family_notice

class HypothesisTemplateTests(unittest.TestCase):
    def test_templates_map_only_supported_models_and_bounded_ranges(self):
        templates = supported_hypothesis_templates(symbol="ETHUSDT", timeframe="5m")
        self.assertEqual(len(templates), 11)
        for item in templates:
            self.assertEqual(item["execution_status"], "SUPPORTED_9C_COUNTERFACTUAL_MODEL")
            self.assertEqual(item["hypothesis"]["instruments"], ["ETHUSDT"])
            self.assertEqual(item["hypothesis"]["timeframes"], ["5m"])
            self.assertLessEqual(len(item["ranges"]["rr"]) * max(len(v) for k, v in item["ranges"].items() if k != "rr"), 16)
        atr_template = next(item for item in templates
                            if item["template_id"] == "atr_stop_sensitivity")
        self.assertEqual(atr_template["strategy_parameters"]["stop_mode"], "ATR")
        self.assertEqual(atr_template["ranges"]["atr_period"], [10, 14, 20])
        volume_template = next(item for item in templates
                               if item["template_id"] == "volume_filter_sensitivity")
        self.assertEqual(volume_template["strategy_parameters"]["volume_filter_lookback"], 20)
        self.assertEqual(volume_template["ranges"]["volume_filter_min_ratio"], [0.5, 1.0, 1.5])
        regime_template = next(item for item in templates
                               if item["template_id"] == "volatility_regime_filter")
        self.assertEqual(regime_template["ranges"]["volatility_regime_filter"],
                         ["LOW", "NORMAL", "HIGH"])
        general_regime = next(item for item in templates
                              if item["template_id"] == "causal_regime_filter_sensitivity")
        self.assertEqual(len(general_regime["ranges"]["regime_filter"]), 6)
        cost_template = next(item for item in templates
                             if item["template_id"] == "execution_cost_sensitivity")
        self.assertIn("commission_bps_per_side", cost_template["ranges"])
        sma_template = next(item for item in templates
                            if item["template_id"] == "sma_trend_filter_sensitivity")
        self.assertEqual(sma_template["ranges"]["sma_filter_period"], [10, 20, 40])
        self.assertEqual(sma_template["ranges"]["sma_filter_min_distance_atr"], [0.0, 0.1])
        mean_reversion = next(item for item in templates
                              if item["template_id"] == "sma_mean_reversion")
        self.assertEqual(mean_reversion["strategy_parameters"]["entry_model"],
                         "SMA_MEAN_REVERSION")
        self.assertEqual(mean_reversion["ranges"]["mean_reversion_period"], [10, 20])
        reversal = next(item for item in templates
                        if item["template_id"] == "sma_band_reversal")
        self.assertEqual(reversal["strategy_parameters"]["entry_model"],
                         "SMA_BAND_REVERSAL")
        templates[0]["hypothesis"]["instruments"].append("MUTATION")
        self.assertEqual(supported_hypothesis_templates()[0]["hypothesis"]["instruments"], ["BTCUSDT"])

    def test_unsupported_families_are_explicitly_non_executable(self):
        notice = unsupported_family_notice()
        self.assertEqual(notice["status"], "NO_SUPPORTED_CAMPAIGN_EXECUTION_ADAPTER")
        self.assertNotIn("DEDICATED_REVERSAL", notice["families"])
        self.assertNotIn("MEAN_REVERSION", notice["families"])
        self.assertNotIn("VOLUME_FILTER", notice["families"])

if __name__ == "__main__":
    unittest.main()

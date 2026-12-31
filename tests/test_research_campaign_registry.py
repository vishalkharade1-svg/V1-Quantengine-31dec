import hashlib
import tempfile
import json
import unittest
from pathlib import Path

from core.research.discovery.campaign_registry import (
    CampaignRegistryError,
    ResearchCampaignRegistry,
    ResearchHypothesis,
    generate_variations,
)
from core.research.discovery.candidate_space import campaign_vocabulary
from core.monitoring.research_backtest_service import ResearchBacktestService


def hypothesis(**changes):
    values = {
        "description": "Test whether a bounded breakout threshold changes outcomes.",
        "market_scope": ("DELTA_GLOBAL_PERPETUAL",),
        "instruments": ("BTCUSDT",),
        "timeframes": ("1m",),
        "entry_conditions": {"model": "BREAKOUT_CONTINUATION"},
        "exit_conditions": {"rule": "existing exit"},
        "stop_definition": {"mode": "EXISTING_STOP"},
        "target_definition": {"mode": "FIXED_RR"},
        "indicators": {"atr": {"period": 14}},
        "regime_assumptions": ("trend",),
        "invalidating_conditions": ("sample below minimum",),
        "data_requirements": ("chronological OHLCV",),
        "provenance": {"source": "unit-test", "dataset_sha256": "a" * 64},
        "lineage_type": "USER_HYPOTHESIS",
    }
    values.update(changes)
    return ResearchHypothesis(**values)


class ResearchCampaignRegistryTests(unittest.TestCase):
    def test_campaign_vocabulary_separates_executable_and_schema_only_axes(self):
        vocabulary = campaign_vocabulary()
        self.assertTrue(vocabulary["fail_closed_for_unsupported_axes"])
        self.assertIn("entry_model", vocabulary["supported_axes"])
        self.assertIn("rr", vocabulary["supported_axes"])
        self.assertIn("atr_period", vocabulary["supported_axes"])
        self.assertIn("volume_filter_min_ratio", vocabulary["supported_axes"])
        self.assertIn("volume_filter_lookback", vocabulary["supported_axes"])
        self.assertIn("volatility_regime_filter", vocabulary["supported_axes"])
        self.assertIn("regime_filter", vocabulary["supported_axes"])
        self.assertIn("sma_filter_relation", vocabulary["supported_axes"])
        self.assertIn("sma_filter_period", vocabulary["supported_axes"])
        self.assertIn("mean_reversion_period", vocabulary["supported_axes"])
        self.assertIn("mean_reversion_z_threshold", vocabulary["supported_axes"])
        self.assertIn("timeframe", vocabulary["supported_axes"])
        self.assertIn("changed_filters",
                      vocabulary["schema_axes_without_campaign_semantics"])
        self.assertNotIn("changed_filters", vocabulary["supported_axes"])

    def test_hypothesis_id_and_variations_are_deterministic(self):
        item = hypothesis()
        first = generate_variations(
            item, {"rr": [1.5, 2.0], "entry_offset_atr": [0.0, 0.1]},
            max_experiments=8,
            base_configuration={"strategy_id": "candidate-only"},
        )
        second = generate_variations(
            item, {"entry_offset_atr": [0.0, 0.1], "rr": [1.5, 2.0]},
            max_experiments=8,
            base_configuration={"strategy_id": "candidate-only"},
        )
        self.assertEqual(item.hypothesis_id, hypothesis().hypothesis_id)
        self.assertEqual(first, second)
        self.assertEqual(first["generation_config"]["estimated_experiments"], 4)
        self.assertEqual(len(first["variations"]), 4)
        self.assertEqual(len({v["fingerprint"] for v in first["variations"]}), 4)

    def test_duplicate_configurations_are_counted_in_saved_generation_metadata(self):
        generated = generate_variations(
            hypothesis(), {"rr": [1.5, 1.5, 2.0]}, max_experiments=3,
        )
        metadata = generated["generation_config"]
        self.assertEqual(metadata["estimated_experiments"], 3)
        self.assertEqual(metadata["unique_experiments"], 2)
        self.assertEqual(metadata["duplicate_configurations_skipped"], 1)

    def test_budget_and_unsupported_axes_fail_before_generation(self):
        with self.assertRaisesRegex(CampaignRegistryError, "exceeds budget"):
            generate_variations(hypothesis(), {"rr": [1, 2, 3]}, max_experiments=2)
        with self.assertRaisesRegex(CampaignRegistryError, "unsupported experiment parameter axis"):
            generate_variations(hypothesis(), {"invented_rule": [1]}, max_experiments=2)

    def test_campaign_rejects_axes_without_implemented_replay_semantics(self):
        for ranges in ({"changed_filters": [["volume"]]},
                       {"max_entry_distance": [0.5]},
                       {"stop_mode": ["STRUCTURAL"]},
                       {"target_mode": ["FIBONACCI"]}):
            with self.subTest(ranges=ranges):
                with self.assertRaisesRegex(CampaignRegistryError,
                                            "no implemented 9C execution semantics|no implemented semantics"):
                    generate_variations(hypothesis(), ranges, max_experiments=2)

    def test_campaign_rejects_parameter_combinations_that_would_be_noops(self):
        with self.assertRaisesRegex(CampaignRegistryError,
                                    "custom_stop_ratio has no effect"):
            generate_variations(
                hypothesis(), {"custom_stop_ratio": [1.0]}, max_experiments=1,
                base_configuration={"strategy_parameters": {"stop_mode": "EXISTING_STOP"}},
            )
        with self.assertRaisesRegex(CampaignRegistryError, "rr variations require"):
            generate_variations(
                hypothesis(), {"rr": [1.5, 2.0]}, max_experiments=2,
                base_configuration={"strategy_parameters": {"target_mode": "EXISTING_TARGET"}},
            )
        with self.assertRaisesRegex(CampaignRegistryError, "CUSTOM stop mode requires"):
            generate_variations(
                hypothesis(), {"stop_mode": ["CUSTOM"]}, max_experiments=1,
            )

    def test_atr_period_campaign_variations_require_and_use_atr_semantics(self):
        with self.assertRaisesRegex(CampaignRegistryError,
                                    "atr_period has no effect"):
            generate_variations(hypothesis(), {"atr_period": [10, 20]},
                                max_experiments=2)
        campaign = generate_variations(
            hypothesis(), {"atr_period": [10, 20]}, max_experiments=2,
            base_configuration={"strategy_parameters": {
                "entry_model": "BREAKOUT_CONTINUATION",
                "stop_mode": "ATR", "target_mode": "FIXED_RR", "rr": 2.0,
            }},
        )
        self.assertEqual(
            {item["configuration"]["overrides"]["atr_period"]
             for item in campaign["variations"]},
            {10, 20},
        )

    def test_volume_filter_campaign_varies_executable_threshold_and_lookback(self):
        campaign = generate_variations(
            hypothesis(),
            {"volume_filter_min_ratio": [0.5, 1.5], "volume_filter_lookback": [10, 20]},
            max_experiments=4,
        )
        self.assertEqual(len(campaign["variations"]), 4)
        reversal = generate_variations(
            hypothesis(),
            {"entry_model": ["SMA_BAND_REVERSAL"],
             "mean_reversion_period": [10],
             "mean_reversion_z_threshold": [1.5]},
            max_experiments=1,
        )
        self.assertEqual(reversal["variations"][0]["configuration"]["overrides"]["entry_model"],
                         "SMA_BAND_REVERSAL")
        with self.assertRaisesRegex(CampaignRegistryError, "without volume_filter_min_ratio|no implemented"):
            generate_variations(hypothesis(), {"volume_filter_lookback": [10]}, max_experiments=1)

    def test_volatility_regime_filter_campaign_generates_supported_labels(self):
        campaign = generate_variations(
            hypothesis(), {"volatility_regime_filter": ["LOW", "NORMAL", "HIGH"]},
            max_experiments=3,
        )
        self.assertEqual(len(campaign["variations"]), 3)
        with self.assertRaises(CampaignRegistryError):
            generate_variations(hypothesis(), {"volatility_regime_filter": ["UNKNOWN"]},
                                max_experiments=1)

    def test_general_regime_filter_campaign_generates_only_detector_labels(self):
        campaign = generate_variations(
            hypothesis(), {"regime_filter": [
                {"dimension": "trend_vs_range", "label": "TREND"},
                {"dimension": "volatility_regime", "label": "LOW"},
            ]}, max_experiments=2,
        )
        self.assertEqual(len(campaign["variations"]), 2)
        with self.assertRaisesRegex(CampaignRegistryError, "detector vocabulary"):
            generate_variations(hypothesis(), {"regime_filter": [
                {"dimension": "trend_vs_range", "label": "BULLISH"}],
            }, max_experiments=1)

    def test_cost_sensitivity_campaign_uses_explicit_nonzero_scenarios(self):
        campaign = generate_variations(
            hypothesis(),
            {"commission_bps_per_side": [0.0, 2.0],
             "slippage_bps_per_side": [0.0, 3.0]},
            max_experiments=4,
        )
        self.assertEqual(len(campaign["variations"]), 4)
        with self.assertRaisesRegex(CampaignRegistryError, "all-zero cost assumptions"):
            generate_variations(hypothesis(), {"spread_bps_full": [0.0]}, max_experiments=1)

    def test_sma_filter_campaign_requires_active_relation_and_uses_period(self):
        campaign = generate_variations(
            hypothesis(), {"sma_filter_relation": ["ABOVE", "BELOW"],
                           "sma_filter_period": [10, 20]}, max_experiments=4,
        )
        self.assertEqual(len(campaign["variations"]), 4)
        with self.assertRaisesRegex(CampaignRegistryError, "has no effect without"):
            generate_variations(hypothesis(), {"sma_filter_period": [10]}, max_experiments=1)

    def test_mean_reversion_campaign_requires_model_and_varies_both_parameters(self):
        with self.assertRaisesRegex(CampaignRegistryError, "require SMA_MEAN_REVERSION"):
            generate_variations(hypothesis(), {"mean_reversion_period": [10]}, max_experiments=1)
        campaign = generate_variations(
            hypothesis(),
            {"entry_model": ["SMA_MEAN_REVERSION"],
             "mean_reversion_period": [10, 20],
             "mean_reversion_z_threshold": [1.0, 2.0]},
            max_experiments=4,
        )
        self.assertEqual(len(campaign["variations"]), 4)
        with self.assertRaises(CampaignRegistryError):
            generate_variations(hypothesis(), {"mean_reversion_z_threshold": [6.0]}, max_experiments=1)

    def test_timeframe_variations_require_explicit_matching_source_pairs(self):
        item = hypothesis(timeframes=("1m", "5m"))
        base = {"strategy_parameters": {"entry_model": "BREAKOUT_CONTINUATION"},
                "timeframe_sources": {
                    "1m": {"dataset_sha256": "a" * 64,
                           "opportunity_sha256": "b" * 64},
                    "5m": {"dataset_sha256": "c" * 64,
                           "opportunity_sha256": "d" * 64},
                }}
        campaign = generate_variations(
            item, {"timeframe": ["1m", "5m"]}, max_experiments=2,
            base_configuration=base,
        )
        self.assertEqual(
            {row["configuration"]["overrides"]["timeframe"]
             for row in campaign["variations"]}, {"1m", "5m"},
        )
        with self.assertRaisesRegex(CampaignRegistryError, "matching content-addressed"):
            generate_variations(
                item, {"timeframe": ["15m"]}, max_experiments=1,
                base_configuration=base,
            )

    def test_campaign_numeric_ranges_reject_non_finite_values(self):
        for value in (float("nan"), float("inf"), float("-inf"), 10 ** 400, None):
            with self.subTest(value=value):
                with self.assertRaises(CampaignRegistryError):
                    generate_variations(hypothesis(), {"rr": [value]}, max_experiments=1)

    def test_registry_persists_idempotently_and_recovers_immutable_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "campaigns.jsonl"
            campaign = generate_variations(
                hypothesis(), {"rr": [1.5, 2.0]}, max_experiments=4,
            )
            registry = ResearchCampaignRegistry(path)
            first = registry.append(campaign)
            same = registry.append(campaign)
            self.assertEqual(first, same)
            recovered = ResearchCampaignRegistry(path)
            self.assertEqual(recovered.get(first["campaign_id"]), first)
            self.assertEqual(len(recovered.list()), 1)

    def test_registry_rejects_campaign_with_changed_variation_or_budget_metadata(self):
        campaign = generate_variations(
            hypothesis(), {"rr": [1.5, 2.0]}, max_experiments=4,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = ResearchCampaignRegistry(Path(temp_dir) / "campaigns.jsonl")
            changed_variation = json.loads(json.dumps(campaign))
            changed_variation["variations"][0]["configuration"]["overrides"]["rr"] = 3.0
            with self.assertRaisesRegex(CampaignRegistryError, "outside its declared ranges"):
                registry.append(changed_variation)
            changed_budget = json.loads(json.dumps(campaign))
            changed_budget["generation_config"]["estimated_experiments"] = 99
            with self.assertRaisesRegex(CampaignRegistryError, "budget or estimate"):
                registry.append(changed_budget)
            malformed_identity = json.loads(json.dumps(campaign))
            malformed_identity["hypothesis_fingerprint"] = "unverified"
            with self.assertRaisesRegex(CampaignRegistryError, "hypothesis identity"):
                registry.append(malformed_identity)
            self.assertEqual(registry.list(), [])

    def test_recovery_rejects_duplicate_campaign_identity_even_with_next_ordinal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "campaigns.jsonl"
            registry = ResearchCampaignRegistry(path)
            registry.append(generate_variations(hypothesis(), {"rr": [1.5]}))
            first = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            first["ordinal"] = 2
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(json.dumps(first, sort_keys=True, separators=(",", ":")) + "\n")
            with self.assertRaisesRegex(CampaignRegistryError, "duplicate campaign identity"):
                ResearchCampaignRegistry(path)

    def test_recovery_rejects_boolean_generation_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = ResearchCampaignRegistry(Path(directory) / "campaigns.jsonl")
            generated = generate_variations(hypothesis(), {"rr": [1.5]})
            generated["generation_config"]["estimated_experiments"] = True
            with self.assertRaisesRegex(CampaignRegistryError, "budget or estimate"):
                registry.append(generated)

    def test_recovery_revalidates_re_fingerprinted_campaign_content(self):
        campaign = generate_variations(
            hypothesis(), {"rr": [1.5, 2.0]}, max_experiments=4,
        )
        campaign["variations"][0]["configuration"]["overrides"]["rr"] = 3.0
        body = dict(campaign)
        digest = hashlib.sha256(json.dumps(
            body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")).hexdigest()
        record = {"schema_version": 1, "ordinal": 1,
                  "campaign_id": "C" + digest[:24], **body}
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "campaigns.jsonl"
            path.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(CampaignRegistryError, "invalid campaign content"):
                ResearchCampaignRegistry(path)

    def test_partial_record_is_refused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "campaigns.jsonl"
            path.write_text('{"partial":', encoding="utf-8")
            with self.assertRaisesRegex(CampaignRegistryError, "partial"):
                ResearchCampaignRegistry(path)

    def test_hypothesis_requires_provenance_and_finite_values(self):
        with self.assertRaisesRegex(CampaignRegistryError, "provenance"):
            hypothesis(provenance={}).payload()
        with self.assertRaisesRegex(CampaignRegistryError, "non-finite"):
            hypothesis(indicators={"threshold": float("nan")}).payload()

    def test_backtest_service_exposes_persisted_campaigns_without_running_jobs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            service = ResearchBacktestService(
                state_root=root / "backtests", data_root=root / "history",
            )
            dataset = {"schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
                       "timeframe": "1m", "raw": [
                           {"time": 1_700_000_000, "open": 100, "high": 101,
                            "low": 99, "close": 100, "volume": 1},
                           {"time": 1_700_000_060, "open": 100, "high": 102,
                            "low": 99, "close": 101, "volume": 2},
                       ]}
            imported = service.import_dataset(json.dumps(dataset))
            journal = {"schema": "9A-journal-v1", "records": [{
                "canonical_id": "O-BTC-1", "provenance": "BACKTEST",
                "exchange": "DELTA", "instrument_id": "BTCUSDT",
                "timeframe": "1m", "direction": "BULLISH", "strategy": "test",
                "setup_id": "setup-1", "terminal_outcome": "PENDING",
                "setup": {"bar": 1}, "order": {}, "trade": {},
            }], "events": []}
            opportunity_import = service.import_opportunity_archive(json.dumps(journal))
            model = hypothesis()
            values = model.payload()
            values["market_scope"] = tuple(values["market_scope"])
            values["instruments"] = tuple(values["instruments"])
            values["timeframes"] = tuple(values["timeframes"])
            for key in ("regime_assumptions", "invalidating_conditions", "data_requirements"):
                values[key] = tuple(values[key])
            saved = service.create_campaign(
                hypothesis=values, ranges={"rr": [1.5, 2.0]},
                max_experiments=4,
                base_configuration={"dataset_sha256": imported["sha256"],
                                    "opportunity_sha256": opportunity_import["sha256"]},
            )
            self.assertEqual(len(service.list_campaigns()), 1)
            self.assertEqual(len(saved["variations"]), 2)
            self.assertEqual(saved["generation_config"]["dataset_validation"]["data_provenance"],
                             "UNVERIFIED_LOCAL_CACHE")
            self.assertEqual(saved["generation_config"]["dataset_validation"]["execution_eligibility"],
                             "NOT_ESTABLISHED")
            self.assertEqual(saved["generation_config"]["dataset_validation"]["opportunities_matching_scope"], 1)
            self.assertEqual(saved["generation_config"]["dataset_validation"]["candle_to_opportunity_source_linkage"],
                             "NOT_ESTABLISHED")
            self.assertEqual(service.recent(), [])
            with self.assertRaisesRegex(ValueError, "unsupported experiment parameter axis"):
                service.create_campaign(
                    hypothesis=values, ranges={"rr": [1.5]}, max_experiments=1,
                    base_configuration={"dataset_sha256": imported["sha256"],
                                        "opportunity_sha256": opportunity_import["sha256"],
                                        "strategy_parameters": {"invented_rule": True}},
                )
            self.assertEqual(len(service.list_campaigns()), 1)

    def test_campaign_refuses_missing_or_mismatched_dataset_before_variations(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            service = ResearchBacktestService(
                state_root=root / "backtests", data_root=root / "history",
            )
            values = hypothesis().payload()
            values["market_scope"] = tuple(values["market_scope"])
            values["instruments"] = tuple(values["instruments"])
            values["timeframes"] = tuple(values["timeframes"])
            for key in ("regime_assumptions", "invalidating_conditions", "data_requirements"):
                values[key] = tuple(values[key])
            with self.assertRaisesRegex(ValueError, "select content-addressed"):
                service.create_campaign(hypothesis=values, ranges={"rr": [2]},
                                        max_experiments=1, base_configuration={})
            imported = service.import_dataset(json.dumps({
                "schema_version": "gate-a-raw-v1", "symbol": "ETHUSDT",
                "timeframe": "1m", "raw": [
                    {"time": 1_700_000_000, "open": 100, "high": 101,
                     "low": 99, "close": 100, "volume": 1},
                    {"time": 1_700_000_060, "open": 100, "high": 102,
                     "low": 99, "close": 101, "volume": 2},
                ]}))
            journal = {"schema": "9A-journal-v1", "records": [{
                "canonical_id": "O-BTC-1", "provenance": "BACKTEST",
                "instrument_id": "BTCUSDT", "timeframe": "1m",
                "setup": {}, "order": {}, "trade": {},
            }], "events": []}
            opportunities = service.import_opportunity_archive(json.dumps(journal))
            with self.assertRaisesRegex(ValueError, "must exactly match"):
                service.create_campaign(
                    hypothesis=values, ranges={"rr": [2]}, max_experiments=1,
                    base_configuration={"dataset_sha256": imported["sha256"],
                                        "opportunity_sha256": opportunities["sha256"]},
                )
            self.assertEqual(service.list_campaigns(), [])


if __name__ == "__main__":
    unittest.main()

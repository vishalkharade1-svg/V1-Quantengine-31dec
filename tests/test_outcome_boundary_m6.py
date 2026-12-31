"""Outcome-interval certification regressions for Milestone 6."""

from types import SimpleNamespace

from core.research.ml.split import temporal_split, walk_forward
from core.research.oos.period import partition
from core.research.oos.oos_types import HypothesisRecord
from core.research.oos.report import build_report
from core.research.oos.validator import evaluate_pool


def _rows(n):
    return [SimpleNamespace(opportunity_id=f"o{i}", decision_bar=i,
                            feature_available_through=i - 1,
                            window_size=2) for i in range(n)]


def _outcomes(rows, ends):
    return {row.opportunity_id: {"result": "WIN", "complete": True,
                                 "exit_bar": ends[i]}
            for i, row in enumerate(rows)}


def test_temporal_split_purges_actual_cross_boundary_outcomes():
    rows = _rows(10)
    ends = [i + 1 for i in range(10)]
    ends[5] = 6   # reaches validation boundary; purge from training
    ends[7] = 8   # reaches OOS boundary; exclude from validation
    ends[9] = 10  # beyond final observed decision; censor from OOS
    split = temporal_split(rows, validation_fraction=.2, oos_fraction=.2,
                           outcomes=_outcomes(rows, ends))
    assert 5 not in split.train.indices
    assert 7 not in split.validation.indices
    assert 9 not in split.oos.indices
    assert split.independence_status == "PARTIALLY_CERTIFIED_WITH_EXCLUSIONS"
    assert {reason for _, reason in split.excluded_observations} >= {
        "OUTCOME_CROSSES_validation_BOUNDARY",
        "OUTCOME_CROSSES_oos_BOUNDARY",
    }


def test_missing_or_structural_unbounded_outcomes_are_excluded():
    rows = _rows(10)
    outcomes = _outcomes(rows, list(range(10)))
    outcomes.pop("o0")
    outcomes["o9"] = {"result": "PENDING", "complete": False}
    split = temporal_split(rows, outcomes=outcomes)
    assert 0 not in split.train.indices
    assert 9 not in split.oos.indices
    assert split.independence_status != "CERTIFIED"


def test_walk_forward_uses_actual_outcomes_and_records_purge_reasons():
    rows = _rows(20)
    ends = list(range(20))
    ends[7] = 8   # first fold train label reaches test boundary
    ends[13] = 14 # first fold test outcome crosses its fold end
    result = walk_forward(rows, train_size=.4, step=.3, min_oos=2,
                          outcomes=_outcomes(rows, ends))
    assert result.independence_status != "CERTIFIED"
    assert any(f.purged_indices for f in result.folds)
    assert any(f.excluded_test_indices for f in result.folds)


def test_walk_forward_without_intervals_remains_explicitly_unverified():
    result = walk_forward(_rows(20), train_size=.4, step=.3, min_oos=2)
    assert result.independence_status == "UNVERIFIED_OUTCOME_BOUNDARIES"


def test_configured_purge_and_embargo_are_reported_separately():
    rows = _rows(20)
    outcomes = _outcomes(rows, list(range(20)))
    result = walk_forward(rows, train_size=.4, step=.3, min_oos=2,
                          purge_bars=2, embargo_bars=1, outcomes=outcomes)
    assert result.folds
    assert result.folds[0].purged_indices == (6, 7)
    assert result.folds[0].embargoed_indices == (8,)


def test_outcome_must_end_after_decision_and_feature_end_before_decision():
    rows = _rows(10)
    outcomes = _outcomes(rows, [max(1, i) for i in range(10)])
    outcomes["o0"]["exit_bar"] = 0  # no observable post-decision outcome
    rows[1].feature_available_through = 1
    split = temporal_split(rows, outcomes=outcomes)
    assert 0 not in split.train.indices
    assert 1 not in split.train.indices
    reasons = {reason for _, reason in split.excluded_observations}
    assert "INVALID_OUTCOME_INTERVAL" in reasons
    assert "FEATURES_EXTEND_AFTER_DECISION" in reasons


def test_oos_period_partition_excludes_unresolved_and_boundary_crossing():
    rows = [SimpleNamespace(opportunity_id=f"o{i}", canonical_id=f"c{i}",
                            decision_bar=i, feature_available_through=i - 1,
                            window_size=1)
            for i in range(10)]
    outcomes = {row.opportunity_id: {"result": "WIN", "complete": True,
                                     "exit_bar": row.decision_bar + 1}
                for row in rows}
    outcomes["o4"]["exit_bar"] = 5  # reaches first OOS decision
    outcomes["o9"]["exit_bar"] = 10  # extends beyond observed final bar
    part = partition(rows, oos_periods=1, discovery_fraction=.5,
                     outcomes=outcomes, min_oos_opportunities_per_period=1)
    assert all(row.opportunity_id != "o4" for row in part.discovery)
    assert all(row.opportunity_id != "o9" for row in part.oos_periods[0])
    assert part.outcome_independence == "PARTIALLY_CERTIFIED_WITH_EXCLUSIONS"
    assert part.boundaries[-1].n == len(part.oos_periods[0])


def test_oos_confirmatory_pool_excludes_cross_boundary_pairs():
    records = [SimpleNamespace(decision_bar=1, canonical_id="a"),
               SimpleNamespace(decision_bar=2, canonical_id="b")]

    class Runner:
        calls = 0

        def run_config(self, _records, _config):
            self.calls += 1
            exits = ([("WIN", 5), ("WIN", 12)] if self.calls == 1
                     else [("LOSS", 5), ("LOSS", 5)])
            return [SimpleNamespace(
                result=result, exit_bar=exit_bar, decision_bar=record.decision_bar,
                filled=True, opportunity_id=record.canonical_id,
                r=(1.0 if result == "WIN" else -1.0), mae=0.0, mfe=1.0,
            ) for record, (result, exit_bar) in zip(records, exits)]

    hypothesis = HypothesisRecord(
        hypothesis_id="m6", params={"entry_model": "LIMIT_RETEST", "expiry": 1})
    metrics = evaluate_pool(
        records, [], {"entry_model": "BREAKOUT_CONTINUATION", "expiry": 1},
        hypothesis, 2, {"min_oos_opportunities_per_period": 1,
                       "min_oos_trades_per_period": 1},
        runner=Runner(), evaluation_end_bar=10,
    )
    assert metrics["n_opportunities"] == 1
    assert metrics["n_raw_opportunities"] == 2
    assert metrics["n_outcome_excluded"] == 1
    assert metrics["outcome_exclusion_reasons"] == {
        "OUTCOME_CROSSES_EVALUATION_BOUNDARY": 1}


def test_malformed_completion_flag_cannot_certify_a_settled_label():
    rows = _rows(10)
    outcomes = _outcomes(rows, [i + 1 for i in range(10)])
    outcomes["o0"]["complete"] = "false"
    split = temporal_split(rows, outcomes=outcomes)
    assert 0 not in split.train.indices
    assert split.independence_status != "CERTIFIED"
    assert (0, "INVALID_OUTCOME_COMPLETION_FLAG") in split.excluded_observations


def test_empty_temporal_and_walk_forward_splits_are_never_certified():
    split = temporal_split([], outcomes={})
    assert split.independence_status == "NO_EVALUABLE_OBSERVATIONS"
    assert split.to_dict()["no_temporal_leakage"] is False
    result = walk_forward([], outcomes={})
    assert result.independence_status == "NO_EVALUABLE_OBSERVATIONS"
    assert result.to_dict()["no_temporal_leakage"] is False


def test_naive_or_reversed_time_evidence_is_not_reported_chronological():
    rows = [SimpleNamespace(decision_bar=2), SimpleNamespace(decision_bar=1)]
    split = temporal_split(rows)
    assert split.to_dict()["chronological"] is True  # explicitly sorted by decision_bar
    rows = [SimpleNamespace(timestamp="2024-01-02T00:00:00Z"),
            SimpleNamespace(timestamp="2024-01-01T00:00:00Z")]
    split = temporal_split(rows)
    assert split.to_dict()["chronological"] is False
    assert split.to_dict()["no_temporal_leakage"] is False


def test_window_size_is_not_substituted_for_feature_availability_evidence():
    rows = [SimpleNamespace(opportunity_id=f"x{i}", decision_bar=i,
                            window_size=20) for i in range(10)]
    split = temporal_split(rows, outcomes=_outcomes(rows, [i + 1 for i in range(10)]))
    assert split.independence_status != "CERTIFIED"
    assert any(reason == "MISSING_FEATURE_AVAILABILITY_END"
               for _, reason in split.excluded_observations)


def test_duplicate_decision_timestamps_cannot_be_certified():
    rows = _rows(10)
    rows[1].decision_bar = rows[0].decision_bar
    split = temporal_split(rows, outcomes=_outcomes(rows, [i + 2 for i in range(10)]))
    assert split.independence_status != "CERTIFIED"
    assert any(reason == "DUPLICATE_DECISION_TIMESTAMP"
               for _, reason in split.excluded_observations)


def test_oos_partition_without_intervals_is_explicitly_diagnostic_only():
    rows = [SimpleNamespace(opportunity_id=f"p{i}", decision_bar=i,
                            feature_available_through=i - 1)
            for i in range(12)]
    result = partition(rows, oos_periods=2, discovery_fraction=.5,
                       min_oos_opportunities_per_period=1)
    direct_boundary = result.to_dict()["outcome_boundary_review"]
    assert direct_boundary["status"] == "UNVERIFIED_OUTCOME_BOUNDARIES"
    assert direct_boundary["confirmatory_independence"] is False
    report = build_report([], result, None, None, [])
    boundary = report.metadata["outcome_boundary_review"]
    assert boundary["status"] == "UNVERIFIED_OUTCOME_BOUNDARIES"
    assert boundary["confirmatory_independence"] is False
    assert boundary["interpretation"] == "DIAGNOSTIC_ONLY_INDEPENDENCE_UNVERIFIED"


def test_oos_partition_duplicate_decision_time_is_not_certified():
    rows = [SimpleNamespace(opportunity_id=f"d{i}", decision_bar=i,
                            feature_available_through=i - 1)
            for i in range(12)]
    rows[2].decision_bar = rows[1].decision_bar
    outcomes = {row.opportunity_id: {"complete": True, "result": "WIN",
                                     "exit_bar": row.decision_bar + 1}
                for row in rows}
    result = partition(rows, oos_periods=2, discovery_fraction=.5,
                       outcomes=outcomes,
                       min_oos_opportunities_per_period=1)
    assert result.outcome_independence != "CERTIFIED"
    assert any(reason == "DUPLICATE_DECISION_TIMESTAMP"
               for _, reason in result.excluded_outcomes)


def test_oos_partition_rejects_boolean_bars_and_unrepresentable_endpoints():
    rows = [SimpleNamespace(opportunity_id=f"z{i}", decision_bar=i,
                            feature_available_through=i - 1)
            for i in range(12)]
    rows[0].decision_bar = True
    outcomes = {row.opportunity_id: {"complete": True, "result": "WIN",
                                     "exit_bar": i + 1}
                for i, row in enumerate(rows)}
    outcomes["z1"]["exit_bar"] = 10 ** 10000
    result = partition(rows, oos_periods=2, discovery_fraction=.5,
                       outcomes=outcomes,
                       min_oos_opportunities_per_period=1)
    assert result.outcome_independence != "CERTIFIED"
    reasons = {reason for _, reason in result.excluded_outcomes}
    assert "MISSING_OR_INVALID_DECISION_BAR" in reasons
    assert "INVALID_OUTCOME_INTERVAL" in reasons


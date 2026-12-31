"""Transparent, diagnostic-only multi-factor candidate ranking.

This module ranks only comparable saved records. Missing evidence produces an
explicit unavailable dimension and prevents a composite score. A score is a
research ordering aid, never strategy approval or evidence of an edge.
"""

from __future__ import annotations

import math
import hashlib
import json
import re


DEFAULT_WEIGHTS = {
    "performance": 0.25,
    "risk": 0.25,
    "robustness": 0.25,
    "reliability": 0.25,
}
MINIMUM_TRADES = 30
MINIMUM_ROBUSTNESS_SAMPLES = {
    "oos_net_returns": 2,
    "parameter_neighbourhood_returns": 3,
    "regime_returns": 2,
    "cost_sensitivity_returns": 2,
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _finite_number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _scale(values, *, higher_is_better=True):
    numeric = [float(value) for value in values]
    low, high = min(numeric), max(numeric)
    if high == low:
        return [0.5] * len(numeric)
    return [((value - low) / (high - low) if higher_is_better
             else (high - value) / (high - low)) for value in numeric]


def _validated_weights(weights):
    if weights is None:
        weights = DEFAULT_WEIGHTS
    if not isinstance(weights, dict) or set(weights) != set(DEFAULT_WEIGHTS):
        raise ValueError("weights must define performance, risk, robustness, and reliability")
    values = list(weights.values())
    if (any(not _finite_number(value) or float(value) < 0 for value in values)
            or sum(float(value) for value in values) <= 0):
        raise ValueError("research ranking weights must be finite, non-negative, and non-zero")
    total = sum(float(value) for value in values)
    return {key: float(weights[key]) / total for key in DEFAULT_WEIGHTS}


def derive_trade_detail_metrics(trades, equity_curve):
    """Derive descriptive risk/economics only from persisted result detail.

    No values are annualized because a validated sampling frequency and
    trading calendar are not part of the artifact contract. Missing or
    malformed detail is returned as unavailable with explicit reasons.
    """
    reasons = []
    if not isinstance(trades, list):
        trades = []
        reasons.append("closed-trade detail is unavailable")
    pnls = []
    intervals = []
    max_consecutive_losses = current_loss_streak = 0
    for index, trade in enumerate(trades):
        if not isinstance(trade, dict) or not _finite_number(trade.get("pnl")):
            reasons.append("trade row %d has no finite booked PnL" % index)
            continue
        pnl = float(trade["pnl"])
        pnls.append(pnl)
        if pnl < 0:
            current_loss_streak += 1
            max_consecutive_losses = max(max_consecutive_losses, current_loss_streak)
        else:
            current_loss_streak = 0
        entry, exit_ = trade.get("entry_time"), trade.get("exit_time")
        if (isinstance(entry, int) and not isinstance(entry, bool)
                and isinstance(exit_, int) and not isinstance(exit_, bool)
                and 0 < entry <= exit_):
            intervals.append((entry, exit_))
        elif trade:
            reasons.append("trade exposure timestamps are missing or invalid")

    wins = [value for value in pnls if value > 0]
    losses = [value for value in pnls if value < 0]
    ordered_losses = sorted(pnls)
    tail = None
    cvar = None
    if ordered_losses:
        tail_index = max(0, math.ceil(0.05 * len(ordered_losses)) - 1)
        tail = ordered_losses[tail_index]
        tail_rows = [value for value in pnls if value <= tail]
        cvar = sum(tail_rows) / len(tail_rows) if tail_rows else None

    equity_points = []
    if not isinstance(equity_curve, list):
        equity_curve = []
    for index, row in enumerate(equity_curve):
        if (not isinstance(row, (list, tuple)) or len(row) != 2
                or isinstance(row[0], bool) or not isinstance(row[0], int)
                or not _finite_number(row[1])):
            reasons.append("equity point %d is malformed" % index)
            equity_points = []
            break
        point = (row[0], float(row[1]))
        if equity_points and point[0] <= equity_points[-1][0]:
            reasons.append("equity timestamps are duplicate or out of order")
            equity_points = []
            break
        equity_points.append(point)
    max_drawdown = 0.0 if equity_points else None
    max_drawdown_duration = 0 if equity_points else None
    returns = []
    if equity_points:
        peak_balance, peak_time = equity_points[0][1], equity_points[0][0]
        current_drawdown_start = None
        max_drawdown_duration = 0
        for timestamp, balance in equity_points:
            if balance >= peak_balance:
                if current_drawdown_start is not None:
                    max_drawdown_duration = max(
                        max_drawdown_duration, timestamp - current_drawdown_start,
                    )
                    current_drawdown_start = None
                peak_balance, peak_time = balance, timestamp
            else:
                if current_drawdown_start is None:
                    current_drawdown_start = peak_time
                max_drawdown = max(max_drawdown, peak_balance - balance)
        if current_drawdown_start is not None:
            max_drawdown_duration = max(
                max_drawdown_duration,
                equity_points[-1][0] - current_drawdown_start,
            )
        returns = [current / previous - 1.0
                   for (_, previous), (_, current) in zip(equity_points, equity_points[1:])
                   if previous > 0]
    sharpe = None
    if len(returns) >= 2:
        mean = sum(returns) / len(returns)
        variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
        if variance > 0:
            sharpe = mean / math.sqrt(variance)
        else:
            reasons.append("equity observation returns have zero variance; Sharpe unavailable")
    elif equity_points:
        reasons.append("fewer than two equity returns; Sharpe unavailable")

    net_profit = sum(pnls) if pnls else None
    recovery = (net_profit / max_drawdown
                if net_profit is not None and max_drawdown is not None and max_drawdown > 0
                else None)
    exposure_seconds = None
    exposure_pct = None
    if equity_points and intervals:
        start, end = equity_points[0][0], equity_points[-1][0]
        clipped = sorted((max(start, left), min(end, right))
                         for left, right in intervals if right >= start and left <= end)
        merged = []
        for left, right in clipped:
            if right < left:
                continue
            if merged and left <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], right))
            else:
                merged.append((left, right))
        exposure_seconds = sum(right - left for left, right in merged)
        duration = end - start
        exposure_pct = 100.0 * exposure_seconds / duration if duration > 0 else None
    else:
        reasons.append("equity observation window and closed-trade intervals are needed for exposure")

    return {
        "closed_trade_count": len(pnls),
        "max_consecutive_losses_from_trade_order": max_consecutive_losses if pnls else None,
        "average_win": sum(wins) / len(wins) if wins else None,
        "average_loss": sum(losses) / len(losses) if losses else None,
        "payoff_ratio": ((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)))
                        if wins and losses and sum(losses) != 0 else None,
        "recovery_factor_gross_detail": recovery,
        "max_drawdown_currency_from_equity": max_drawdown,
        "max_drawdown_duration_seconds": max_drawdown_duration,
        "unannualized_equity_observation_sharpe": sharpe,
        "empirical_lower_five_percent_trade_pnl": tail,
        "empirical_tail_average_trade_pnl": cvar,
        "exposure_seconds_union_of_closed_trades": exposure_seconds,
        "exposure_percent_of_equity_observation_window": exposure_pct,
        "evidence_status": (
            "DERIVED_FROM_SAVED_DETAIL"
            if (pnls and equity_points and len(pnls) == len(trades)
                and len(intervals) == len(pnls))
            else "PARTIAL_OR_UNAVAILABLE"
        ),
        "invalid_trade_row_count": max(0, len(trades) - len(pnls)),
        "limitations": sorted(set(reasons)),
    }


def _detail_fingerprint(trades, equity_curve):
    if not isinstance(trades, list) or not isinstance(equity_curve, list):
        return None
    try:
        encoded = json.dumps(
            {"trades": trades, "equity_curve": equity_curve},
            sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def _comparison_signature(record):
    """Return fields that must match before candidates can share a ranking.

    A caller-provided cohort label is useful metadata, but cannot prove that
    records are comparable. Keep dataset, window, replay, and cost assumptions
    in the actual comparison boundary.
    """
    configuration = record.get("configuration")
    if not isinstance(configuration, dict):
        return None
    fields = {key: configuration.get(key) for key in (
        "analysis_type", "dataset_sha256", "start_timestamp",
        "end_timestamp_exclusive", "execution_assumptions",
        "environment_replay_source_sha256", "replay_source_sha256",
    )}
    try:
        return json.dumps(fields, sort_keys=True, separators=(",", ":"),
                          allow_nan=False)
    except (TypeError, ValueError):
        return None


def _robustness(record):
    evidence = record.get("robustness_evidence")
    reasons = []
    if not isinstance(evidence, dict):
        return None, ["independent robustness evidence is missing"]
    configuration = record.get("configuration")
    if not isinstance(configuration, dict):
        reasons.append("robustness dataset binding is unavailable")
    elif evidence.get("dataset_sha256") != configuration.get("dataset_sha256"):
        reasons.append("robustness evidence is not bound to the ranked dataset")
    if (evidence.get("outcome_independence") != "CERTIFIED"
            or evidence.get("confirmatory_independence") is not True
            or evidence.get("outcome_boundary_evidence_supplied") is not True):
        reasons.append("independent OOS outcome boundaries are not certified")
    if (not isinstance(evidence.get("validation_report_sha256"), str)
            or not _SHA256.fullmatch(evidence.get("validation_report_sha256", ""))):
        reasons.append("content-addressed validation report identity is unavailable")
    required = tuple(MINIMUM_ROBUSTNESS_SAMPLES)
    for key, minimum in MINIMUM_ROBUSTNESS_SAMPLES.items():
        values = evidence.get(key)
        if (not isinstance(values, list) or not values
                or any(not _finite_number(value) for value in values)):
            reasons.append(key + " is missing or invalid")
        elif len(values) < minimum:
            reasons.append(key + " has fewer than " + str(minimum) + " independent observations")
        else:
            identity_key = {
                "oos_net_returns": "oos_period_ids",
                "parameter_neighbourhood_returns": "parameter_neighbourhood_ids",
                "regime_returns": "regime_ids",
                "cost_sensitivity_returns": "cost_scenario_ids",
            }[key]
            identities = evidence.get(identity_key)
            if (not isinstance(identities, list) or len(identities) < minimum
                    or len(set(item for item in identities if isinstance(item, str))) < minimum
                    or any(not isinstance(item, str) or not item.strip() for item in identities)
                    or len(identities) != len(values)):
                reasons.append(identity_key + " do not identify distinct observations")
    if evidence.get("selection_frozen_before_oos") is not True:
        reasons.append("candidate selection was not recorded as frozen before OOS evaluation")
    if reasons:
        return None, reasons
    # Each component rewards non-negative consistency and limits dispersion;
    # the values are normalized to the candidate's own scale, never compared
    # against fabricated thresholds or another candidate's different dataset.
    components = []
    for key in required:
        values = [float(value) for value in evidence[key]]
        mean = sum(values) / len(values)
        spread = max(values) - min(values)
        scale = max(abs(mean), abs(spread), 1e-12)
        components.append((sum(value >= 0 for value in values) / len(values)
                           + max(0.0, 1.0 - spread / scale)) / 2.0)
    return sum(components) / len(components), []


def _reliability(record, min_trades, *, detail_metrics):
    metrics = record.get("metrics")
    configuration = record.get("configuration")
    reasons = []
    if not isinstance(metrics, dict):
        return None, ["canonical result metrics are unavailable"]
    trades = metrics.get("closed_trades", metrics.get("total_trades"))
    if not isinstance(trades, int) or isinstance(trades, bool) or trades < min_trades:
        reasons.append("closed-trade sample is below the configured minimum")
    if (not isinstance(detail_metrics, dict)
            or detail_metrics.get("evidence_status") != "DERIVED_FROM_SAVED_DETAIL"):
        reasons.append("complete saved trade and equity detail is required for reliability")
    elif trades != detail_metrics.get("closed_trade_count"):
        reasons.append("reported closed-trade count does not match saved trade detail")
    if not isinstance(configuration, dict):
        reasons.append("reproducibility configuration is unavailable")
    else:
        if not isinstance(configuration.get("dataset_sha256"), str) or not _SHA256.fullmatch(
                configuration.get("dataset_sha256", "")):
            reasons.append("canonical dataset SHA-256 is unavailable or malformed")
        replay_digest = (configuration.get("replay_source_sha256")
                         or configuration.get("environment_replay_source_sha256"))
        if not isinstance(replay_digest, str) or not _SHA256.fullmatch(replay_digest):
            reasons.append("canonical replay source SHA-256 is unavailable or malformed")
    assumptions = configuration.get("execution_assumptions") if isinstance(configuration, dict) else None
    if metrics.get("cost_basis") != "MODELED_COSTS_APPLIED":
        reasons.append("modeled execution costs were not applied to the saved result")
    if (not isinstance(assumptions, dict)
            or assumptions.get("cost_provenance") != "VENUE_VERIFIED"):
        reasons.append("venue-verified execution cost provenance is unavailable")
    cost_fields = ("commission_per_trade", "commission_rate", "slippage_bps")
    if not isinstance(assumptions, dict):
        reasons.append("captured execution cost assumptions are unavailable")
    else:
        cost_values = [assumptions.get(key) for key in cost_fields]
        if (any(not _finite_number(value) or float(value) < 0 for value in cost_values)
                or not any(float(value) > 0 for value in cost_values
                           if _finite_number(value))):
            reasons.append("captured execution assumptions do not establish positive modeled costs")
    if record.get("data_provenance") not in {"VERIFIED", "DERIVED"}:
        reasons.append("market-data provenance is not verified or derived")
    if reasons:
        return None, reasons
    # Full provenance and reproducibility are binary gates here. A large sample
    # does not erase other limitations; it only supplies the trade-count gate.
    return 1.0, []


def rank_candidates(candidates, *, weights=None, min_trades=MINIMUM_TRADES):
    """Return scored comparable candidates and explicit evidence gaps.

    Each record requires candidate_id, cohort_id, metrics and configuration.
    Ranking is within a cohort only. Candidate records remain in input order
    when composite scoring is unavailable.
    """
    weights = _validated_weights(weights)
    if (isinstance(min_trades, bool) or not isinstance(min_trades, int)
            or not 1 <= min_trades <= 1_000_000):
        raise ValueError("minimum trade count is outside supported bounds")
    rows = []
    seen = set()
    for source in candidates:
        if not isinstance(source, dict):
            raise ValueError("candidate records must be objects")
        candidate_id, cohort_id = source.get("candidate_id"), source.get("cohort_id")
        if not isinstance(candidate_id, str) or not candidate_id or not isinstance(cohort_id, str) or not cohort_id:
            raise ValueError("candidate and cohort identities are required")
        if candidate_id in seen:
            raise ValueError("candidate identities must be unique")
        seen.add(candidate_id)
        metrics = source.get("metrics")
        if not isinstance(metrics, dict):
            metrics = {}
        derived_detail = derive_trade_detail_metrics(
            source.get("trades"), source.get("equity_curve"),
        )
        detail_complete = derived_detail.get("evidence_status") == "DERIVED_FROM_SAVED_DETAIL"
        performance_inputs = (
            metrics.get("net_profit"), metrics.get("expectancy"),
            metrics.get("profit_factor"),
            derived_detail.get("average_win") if detail_complete else None,
            derived_detail.get("average_loss") if detail_complete else None,
            derived_detail.get("recovery_factor_gross_detail") if detail_complete else None,
        )
        risk_inputs = (
            metrics.get("max_drawdown_percent"),
            derived_detail.get("max_consecutive_losses_from_trade_order") if detail_complete else None,
            derived_detail.get("unannualized_equity_observation_sharpe") if detail_complete else None,
            derived_detail.get("empirical_tail_average_trade_pnl") if detail_complete else None,
            derived_detail.get("max_drawdown_duration_seconds") if detail_complete else None,
            derived_detail.get("exposure_percent_of_equity_observation_window") if detail_complete else None,
        )
        row = {"candidate_id": candidate_id, "cohort_id": cohort_id,
               "_comparison_signature": _comparison_signature(source),
               "metrics": metrics, "derived_detail_metrics": derived_detail,
               "source_result_sha256": source.get("source_result_sha256"),
               "trade_detail_sha256": _detail_fingerprint(
                   source.get("trades"), source.get("equity_curve"),
               ),
               "dimension_scores": {}, "rejection_reasons": [],
               "execution_status": source.get("execution_status", "UNKNOWN"),
               "failure_code": source.get("failure_code"),
               "validation_evidence": source.get("validation_evidence", {
                   "classification": "NOT_RECORDED",
                   "outcome_independence": "NOT_CERTIFIED",
                   "validation_report_sha256": None,
                   "period_count": 0,
               }),
               "composite_score": None, "rank": None,
               "status": "RESEARCH_RANK_UNAVAILABLE"}
        if not detail_complete:
            row["rejection_reasons"].append(
                "closed-trade detail is unavailable or incomplete; saved equity detail may also be missing"
            )
        validation = row["validation_evidence"]
        if not isinstance(validation, dict):
            validation = {}
            row["validation_evidence"] = validation
        row["validation_status"] = validation.get("classification", "NOT_RECORDED")
        row["validation_report_sha256"] = validation.get("validation_report_sha256")
        row["validation_outcome_independence"] = validation.get(
            "outcome_independence", "NOT_CERTIFIED",
        )
        row["validation_period_count"] = validation.get("period_count", 0)
        if (row["validation_outcome_independence"] != "CERTIFIED"
                or not isinstance(row["validation_report_sha256"], str)
                or not _SHA256.fullmatch(row["validation_report_sha256"])):
            row["rejection_reasons"].append(
                "persisted validation report is absent or not independently certified"
            )
        if all(_finite_number(value) for value in performance_inputs):
            row["_performance_values"] = tuple(float(x) for x in performance_inputs)
        else:
            row["rejection_reasons"].append(
                "performance dimension lacks finite net profit, expectancy, profit factor, "
                "average win/loss, or gross-detail recovery factor"
            )
        if all(_finite_number(value) for value in risk_inputs):
            row["_risk_values"] = tuple(float(x) for x in risk_inputs)
        else:
            row["rejection_reasons"].append(
                "risk dimension lacks drawdown, trade-order loss streak, unannualized Sharpe, "
                "tail-loss, drawdown-duration, or exposure evidence"
            )
        robustness, robustness_reasons = _robustness(source)
        if robustness is not None:
            row["dimension_scores"]["robustness"] = robustness
        else:
            row["rejection_reasons"].extend(robustness_reasons)
        reliability, reliability_reasons = _reliability(
            source, min_trades, detail_metrics=derived_detail,
        )
        if reliability is not None:
            row["dimension_scores"]["reliability"] = reliability
        else:
            row["rejection_reasons"].extend(reliability_reasons)
        rows.append(row)

    cohorts = {}
    for row in rows:
        cohorts.setdefault(row["cohort_id"], []).append(row)
    for cohort in cohorts.values():
        comparison_groups = {}
        for row in cohort:
            comparison_groups.setdefault(row["_comparison_signature"], []).append(row)
        if len(comparison_groups) > 1:
            for row in cohort:
                row["rejection_reasons"].append(
                    "declared cohort contains different dataset, window, replay, or cost assumptions"
                )
        for comparable in comparison_groups.values():
            eligible = [row for row in comparable if row["_comparison_signature"] is not None
                        and "_performance_values" in row and "_risk_values" in row
                    and "robustness" in row["dimension_scores"]
                    and "reliability" in row["dimension_scores"]]
            if len(eligible) < 2:
                continue
            perf = [_scale([row["_performance_values"][index] for row in eligible])
                    for index in range(6)]
            risk = [_scale([row["_risk_values"][0] for row in eligible], higher_is_better=False),
                    _scale([row["_risk_values"][1] for row in eligible], higher_is_better=False),
                    _scale([row["_risk_values"][2] for row in eligible]),
                    _scale([row["_risk_values"][3] for row in eligible]),
                    _scale([row["_risk_values"][4] for row in eligible], higher_is_better=False),
                    _scale([row["_risk_values"][5] for row in eligible], higher_is_better=False)]
            for index, row in enumerate(eligible):
                # Each dimension contains six independently normalized inputs.
                # Divide by six so dimensions remain in [0, 1], as does the
                # configured weighted composite (whose weights sum to one).
                row["dimension_scores"]["performance"] = sum(
                    values[index] for values in perf
                ) / len(perf)
                row["dimension_scores"]["risk"] = sum(
                    values[index] for values in risk
                ) / len(risk)
                row["composite_score"] = sum(
                    weights[key] * row["dimension_scores"][key] for key in weights
                )
                row["status"] = "RESEARCH_RANKED_NOT_VALIDATED"
            ordered = sorted(eligible, key=lambda row: (-row["composite_score"], row["candidate_id"]))
            for rank, row in enumerate(ordered, 1):
                row["rank"] = rank
    for row in rows:
        row.pop("_performance_values", None)
        row.pop("_risk_values", None)
        row.pop("_comparison_signature", None)
    return {"status": "RESEARCH_ONLY_NO_PROMOTION", "weights": weights,
            "minimum_trades": min_trades, "candidate_count": len(rows),
            "ranked_count": sum(row["rank"] is not None for row in rows),
            "candidates": rows,
            "limitations": ["rankings compare candidates only within the declared cohort",
                            "ranking does not establish independent OOS evidence or a profitable edge",
                            "missing evidence prevents a composite score"]}

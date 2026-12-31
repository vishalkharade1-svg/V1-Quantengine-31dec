"""
====================================================
QuantEngine -- Phase 18 OOS aggregation + gates.

Research-only, deterministic, stdlib-only. Pure
functions over per-period funnel dicts produced by
execution.run_frozen_oos. No strategy logic, no
threshold invention: all gates reuse the frozen 9M
protocol constants by read-only reference.

Closed vocabularies only. Insufficient evidence is
INCONCLUSIVE/UNAVAILABLE, never a silent pass; one
good period is never robustness.
====================================================
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from numbers import Real


_PERIOD_STATUSES = frozenset({
    "PROMISING", "VALIDATED", "REJECTED", "INCONCLUSIVE", "UNAVAILABLE",
})


def _count(record, key, *, default=0):
    value = record.get(key, default)
    if (not isinstance(value, int) or isinstance(value, bool) or value < 0):
        raise ValueError("%s must be a non-negative integer" % key)
    return value


def _finite_amount(value, key):
    if (isinstance(value, bool)
            or not isinstance(value, (Real, Decimal))):
        raise ValueError("%s must be a finite number" % key)
    try:
        amount = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("%s must be a finite number" % key) from exc
    if not math.isfinite(amount):
        raise ValueError("%s must be a finite number" % key)
    return amount


def classify_period(funnel):
    """Classify one executed OOS period.

    0 bars/orders/fills evidence -> UNAVAILABLE (no eligible
    evidence) when orders == 0, else INCONCLUSIVE (evidence
    below the frozen 10-trade settling gate). Settled
    classification (PROMISING/VALIDATED/REJECTED) requires
    >= 10 completed trades and is decided by net economics;
    with < 10 trades the period can never be settled.
    """
    if not isinstance(funnel, Mapping):
        raise ValueError("funnel must be a mapping")
    orders = _count(funnel, "orders")
    fills = _count(funnel, "completed_trades")
    wins = _count(funnel, "wins")
    losses = _count(funnel, "losses")
    if fills > orders:
        raise ValueError("completed trades cannot exceed orders")
    if wins + losses > fills:
        raise ValueError("wins and losses cannot exceed completed trades")
    if orders == 0 and fills == 0:
        return ("UNAVAILABLE", "no orders or fills in period")
    if fills < 10:
        return ("INCONCLUSIVE", "below 10-trade settling gate")
    raw_net = funnel.get("net_pnl")
    if raw_net is None:
        return ("INCONCLUSIVE", "settled net economics unavailable")
    net = _finite_amount(raw_net, "net_pnl")
    if net > 0 and wins > losses:
        return ("PROMISING", "settled positive but single-period")
    if net <= 0:
        return ("REJECTED", "settled non-positive net")
    return ("INCONCLUSIVE", "settled ambiguous")


def aggregate_results(per_period):
    """Aggregate executed per-period funnels (periods preserved)."""
    if not isinstance(per_period, (list, tuple)):
        raise ValueError("per_period must be a list or tuple")
    if any(not isinstance(period, Mapping) for period in per_period):
        raise ValueError("each period must be a mapping")
    total_bars = sum(_count(p, "bars") for p in per_period)
    total_orders = sum(_count(p, "orders") for p in per_period)
    total_fills = sum(_count(p, "completed_trades") for p in per_period)
    if total_fills > total_orders:
        raise ValueError("aggregate completed trades cannot exceed orders")
    wins = sum(_count(p, "wins") for p in per_period)
    losses = sum(_count(p, "losses") for p in per_period)
    if wins + losses > total_fills:
        raise ValueError("aggregate wins and losses cannot exceed completed trades")
    gross_values = []
    for period in per_period:
        raw_gross = period.get("gross_pnl", 0.0)
        if raw_gross is None:
            raw_gross = 0.0
        gross_values.append(_finite_amount(raw_gross, "gross_pnl"))
    try:
        gross = math.fsum(gross_values)
    except OverflowError as exc:
        raise ValueError("aggregate gross_pnl must be finite") from exc
    if not math.isfinite(gross):
        raise ValueError("aggregate gross_pnl must be finite")
    raw_nets = [p.get("net_pnl") for p in per_period]
    net_total = None
    if raw_nets and all(value is not None for value in raw_nets):
        try:
            parsed_nets = [_finite_amount(value, "net_pnl") for value in raw_nets]
            if all(math.isfinite(value) for value in parsed_nets):
                candidate_total = math.fsum(parsed_nets)
                if math.isfinite(candidate_total):
                    net_total = candidate_total
        except (TypeError, ValueError, OverflowError):
            pass
    statuses = [p.get("status", "INCONCLUSIVE") for p in per_period]
    if any(not isinstance(status, str) or status not in _PERIOD_STATUSES
           for status in statuses):
        raise ValueError("period status is outside the closed vocabulary")
    survived = sum(1 for s in statuses if s in ("PROMISING", "VALIDATED"))
    rejected = sum(1 for s in statuses if s == "REJECTED")
    inconclusive = sum(1 for s in statuses if s == "INCONCLUSIVE")
    unavailable = sum(1 for s in statuses if s == "UNAVAILABLE")
    tested = len(per_period)
    return {
        "total_periods": tested,
        "tested_periods": tested,
        "survived": survived,
        "rejected": rejected,
        "inconclusive": inconclusive,
        "unavailable": unavailable,
        "survival_ratio": (survived / tested) if tested else 0.0,
        "total_bars": total_bars,
        "total_orders": total_orders,
        "total_fills": total_fills,
        "total_completed_trades": total_fills,
        "wins": wins,
        "losses": losses,
        "gross_pnl": gross,
        "net_pnl": net_total,
    }


def decide_final(agg, min_total_trades=60, min_surviving=5):
    """Final Phase-18 decision from aggregate evidence.

    OOS_BLOCKED when the sample cannot support validation
    (< min_total_trades completed); otherwise the frozen 9M
    survival ladder applies. Never promotes on aggregate P/L
    alone.
    """
    if not isinstance(agg, Mapping):
        raise ValueError("aggregate must be a mapping")
    total = _count(agg, "total_completed_trades")
    survived = _count(agg, "survived")
    tested = _count(agg, "tested_periods")
    minimum_total = _count({"minimum_total": min_total_trades}, "minimum_total")
    minimum_surviving = _count({"minimum_surviving": min_surviving}, "minimum_surviving")
    if survived > tested:
        raise ValueError("survived periods cannot exceed tested periods")
    if total > 0 and tested == 0:
        raise ValueError("completed trades require at least one tested period")
    other_category_keys = ("rejected", "inconclusive", "unavailable")
    supplied_categories = [key in agg for key in other_category_keys]
    if any(supplied_categories):
        if not all(supplied_categories):
            raise ValueError("aggregate period categories must be supplied together")
        category_total = survived + sum(
            _count(agg, key) for key in other_category_keys)
        if category_total != tested:
            raise ValueError("aggregate period categories must sum to tested periods")
    if total < minimum_total:
        return ("OOS_BLOCKED", "only %d completed trades (< %d)" % (
            total, minimum_total))
    if survived >= minimum_surviving and tested >= 6:
        return ("VALIDATED_RESEARCH_ONLY", "frozen survival gate met")
    if survived > 0:
        return ("PROMISING", "partial survival without robustness")
    return ("REJECTED", "sufficient sample without survival")

"""
====================================================

QuantEngine -- Phase 17 OOS sample-size feasibility.

Research-only, deterministic, stdlib-only. Recomputes
the fresh-data requirement from MEASURED funnel rates
(supplied by the caller, never fitted here) using the
frozen Phase-16 sample_math, then budgets the available
fresh span into adequate OOS periods.

Closed verdict vocabulary (gate words only):
  OOS_FEASIBLE / OOS_BLOCKED.

No hypothesis selection, no ranking, no parameter
search, no strategy logic -- arithmetic plus a gate.
====================================================
"""

from __future__ import annotations

import math

from core.research.readiness.sample_math import (
    expected_fills,
    oos_span_bars,
    required_bars,
)

# Frozen 9M OOS protocol values (read-only reference;
# owned by core/research/oos/constants.py, never copied
# as new thresholds).
OOS_PERIODS = 6
DISCOVERY_FRACTION = 0.5
MIN_TRADES_PER_PERIOD = 10
MIN_TOTAL_TRADES = 60

FEASIBILITY_VERDICTS = ("OOS_FEASIBLE", "OOS_BLOCKED")


def _finite(name, value):
    if isinstance(value, bool):
        raise ValueError("%s must be finite" % name)
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s must be finite" % name) from None
    if not math.isfinite(parsed):
        raise ValueError("%s must be finite" % name)
    return parsed


def _positive_integer(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("%s must be a positive integer" % name)


def recalculate_requirements(order_rate, fill_rate,
                             per_period_trades=MIN_TRADES_PER_PERIOD,
                             n_periods=OOS_PERIODS,
                             discovery_fraction=DISCOVERY_FRACTION):
    """Fresh-data requirement from measured funnel rates.

    Returns the theoretical minimum span plus the
    realistic-acquisition statement. Rates measured on N=2
    fills are point estimates: the theoretical span is a
    LOWER BOUND, unbounded above -- reported, not margined
    away with an invented safety factor.
    """
    order_rate = _finite("order_rate", order_rate)
    fill_rate = _finite("fill_rate", fill_rate)
    discovery_fraction = _finite("discovery_fraction", discovery_fraction)
    _positive_integer("per_period_trades", per_period_trades)
    _positive_integer("n_periods", n_periods)
    if order_rate <= 0.0:
        raise ValueError("order_rate must be positive")
    if not 0.0 < fill_rate <= 1.0:
        raise ValueError("fill_rate must be in (0, 1]")
    if not 0.0 <= discovery_fraction < 1.0:
        raise ValueError("discovery_fraction must be in [0, 1)")

    rate_product = order_rate * fill_rate
    if not math.isfinite(rate_product) or rate_product <= 0.0:
        raise ValueError("order and fill rates produce an invalid rate product")
    per_period_bars = required_bars(
        per_period_trades, order_rate, fill_rate)
    if not math.isfinite(per_period_bars) or per_period_bars <= 0.0:
        raise ValueError("required per-period bars are outside the finite domain")
    oos_span = per_period_bars * n_periods
    total_span = oos_span_bars(
        per_period_bars, n_periods, discovery_fraction)
    expected_per_period = expected_fills(
        per_period_bars, order_rate, fill_rate)
    if not all(math.isfinite(value) for value in
               (oos_span, total_span, expected_per_period)):
        raise ValueError("sample requirements are outside the finite domain")
    return {
        "order_rate": order_rate,
        "fill_rate": fill_rate,
        "per_period_trades": per_period_trades,
        "n_periods": n_periods,
        "discovery_fraction": discovery_fraction,
        "per_period_bars": per_period_bars,
        "oos_span_bars": oos_span,
        "total_span_bars": total_span,
        "expected_fills_per_period": expected_per_period,
        "formula": "bars=trades/(order_rate*fill_rate); "
                   "oos=per_period*periods; "
                   "total=oos/(1-discovery_fraction)",
        "realistic_requirement": (
            "AT LEAST %(total).0f bars (lower bound; rate "
            "uncertainty from N=2 fills is unbounded above)"
            % {"total": total_span}),
    }


def budget_periods(available_bars, per_period_bars,
                   n_periods=OOS_PERIODS):
    """How many adequate OOS periods fit in the fresh span."""
    available_bars = _finite("available_bars", available_bars)
    per_period_bars = _finite("per_period_bars", per_period_bars)
    _positive_integer("n_periods", n_periods)
    if available_bars < 0.0:
        raise ValueError("available_bars must be non-negative")
    if per_period_bars <= 0.0:
        raise ValueError("per_period_bars must be positive")
    ratio = available_bars / per_period_bars
    if not math.isfinite(ratio):
        raise ValueError("period budget is outside the finite numeric domain")
    adequate = int(ratio // 1)
    verdict = ("OOS_FEASIBLE" if adequate >= n_periods
               else "OOS_BLOCKED")
    return {
        "available_bars": available_bars,
        "per_period_bars": per_period_bars,
        "adequate_periods": adequate,
        "required_periods": n_periods,
        "verdict": verdict,
    }

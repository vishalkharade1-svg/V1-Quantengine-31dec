"""Finite and bounded input checks for OOS feasibility arithmetic."""
import pytest

from core.research.acquisition.feasibility import (
    budget_periods,
    recalculate_requirements,
)


@pytest.mark.parametrize("rate", [float("nan"), float("inf"), True, 0, -0.1])
def test_invalid_order_rates_are_rejected(rate):
    with pytest.raises(ValueError):
        recalculate_requirements(rate, 0.08)


@pytest.mark.parametrize(
    "rate", [float("nan"), float("inf"), True, 0, -0.1, 1.01]
)
def test_invalid_fill_rates_are_rejected(rate):
    with pytest.raises(ValueError):
        recalculate_requirements(0.005, rate)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"per_period_trades": 0},
        {"per_period_trades": True},
        {"per_period_trades": 1.5},
        {"n_periods": 0},
        {"n_periods": True},
        {"n_periods": 1.5},
        {"discovery_fraction": float("nan")},
        {"discovery_fraction": float("inf")},
        {"discovery_fraction": True},
        {"discovery_fraction": 1.0},
        {"discovery_fraction": -0.1},
    ],
)
def test_invalid_sample_protocol_inputs_are_rejected(kwargs):
    with pytest.raises(ValueError):
        recalculate_requirements(0.005, 0.08, **kwargs)


def test_underflowing_funnel_rates_are_rejected():
    with pytest.raises(ValueError, match="rate product"):
        recalculate_requirements(1e-308, 1e-308)


@pytest.mark.parametrize(
    "available,per_period,periods",
    [
        (-1, 10, 6),
        (float("nan"), 10, 6),
        (float("inf"), 10, 6),
        (True, 10, 6),
        (100, 0, 6),
        (100, float("inf"), 6),
        (100, 10, 0),
        (100, 10, True),
    ],
)
def test_invalid_budget_inputs_are_rejected(available, per_period, periods):
    with pytest.raises(ValueError):
        budget_periods(available, per_period, periods)


def test_overflowing_period_ratio_is_rejected():
    with pytest.raises(ValueError, match="finite numeric domain"):
        budget_periods(1e308, 1e-308)

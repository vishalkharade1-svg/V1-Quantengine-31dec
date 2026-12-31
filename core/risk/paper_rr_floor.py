"""Check the configured minimum planned reward/risk for PAPER entries."""

import math

from config import risk_settings


def paper_reward_risk_floor_allowed(reward_risk: float | None) -> bool:
    """Reject missing or invalid values and enforce the configured floor."""
    try:
        rr = float(reward_risk)
        floor = float(risk_settings.TRADING_MIN_RISK_REWARD)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(rr) or not math.isfinite(floor) or floor <= 0:
        return False
    return rr >= floor or math.isclose(rr, floor, rel_tol=1e-10, abs_tol=1e-10)

"""Research-only scaling of per-unit option Greeks to signed contracts."""

from __future__ import annotations

from dataclasses import dataclass
import math

from core.options.black_scholes import OptionValuation


@dataclass(frozen=True, slots=True)
class OptionPositionExposure:
    signed_contracts: int
    lot_size: int
    contract_multiplier: float
    units: float
    model_market_value: float
    delta_units: float
    delta_notional: float
    gamma_units: float
    gamma_pnl_for_one_percent_spot_move: float
    vega_per_volatility_point: float
    theta_per_day: float
    rho_per_one_percent_rate: float


def _positive(name: str, value: object) -> float:
    if isinstance(value, bool):
        raise ValueError("%s must be finite and positive" % name)
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("%s must be finite and positive" % name) from None
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError("%s must be finite and positive" % name)
    return parsed


def _valuation_values(valuation: OptionValuation) -> dict[str, float]:
    """Validate public dataclass values before using them in exposure math."""
    names = (
        "fair_value", "intrinsic_value", "time_value", "delta", "gamma",
        "vega", "theta_per_year", "theta_per_day", "rho",
    )
    values: dict[str, float] = {}
    for name in names:
        raw = getattr(valuation, name)
        if isinstance(raw, bool):
            raise ValueError("valuation %s must be finite" % name)
        try:
            parsed = float(raw)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("valuation %s must be finite" % name) from None
        if not math.isfinite(parsed):
            raise ValueError("valuation %s must be finite" % name)
        values[name] = parsed
    for name in ("fair_value", "intrinsic_value", "time_value", "gamma", "vega"):
        if values[name] < 0:
            raise ValueError("valuation %s must be non-negative" % name)
    return values


def scale_option_position(
    valuation: OptionValuation,
    *,
    spot: float,
    signed_contracts: int,
    lot_size: int,
    contract_multiplier: float = 1.0,
) -> OptionPositionExposure:
    """Scale a per-unit valuation into signed lot/contract risk exposures.

    Positive contracts represent long options; negative contracts represent
    short options. This is an exposure calculation, not a margin or max-loss
    model. The contract multiplier and lot size must come from verified
    instrument metadata, not guessed defaults.
    """
    if not isinstance(valuation, OptionValuation):
        raise TypeError("valuation must be an OptionValuation")
    greeks = _valuation_values(valuation)
    reference_spot = _positive("spot", spot)
    multiplier = _positive("contract_multiplier", contract_multiplier)
    if isinstance(signed_contracts, bool) or not isinstance(signed_contracts, int):
        raise ValueError("signed_contracts must be an integer")
    if isinstance(lot_size, bool) or not isinstance(lot_size, int) or lot_size <= 0:
        raise ValueError("lot_size must be a positive integer")

    try:
        units = float(signed_contracts * lot_size) * multiplier
    except (OverflowError, ValueError):
        raise ValueError("option position units are outside the finite numeric domain") from None
    delta_units = greeks["delta"] * units
    gamma_units = greeks["gamma"] * units
    one_percent_move = reference_spot * 0.01
    exposure_values = (
        units,
        greeks["fair_value"] * units,
        delta_units,
        delta_units * reference_spot,
        gamma_units,
        0.5 * gamma_units * one_percent_move * one_percent_move,
        greeks["vega"] * units * 0.01,
        greeks["theta_per_day"] * units,
        greeks["rho"] * units * 0.01,
    )
    if not all(math.isfinite(value) for value in exposure_values):
        raise ValueError("option exposure is outside the finite numeric domain")
    return OptionPositionExposure(
        signed_contracts=signed_contracts,
        lot_size=lot_size,
        contract_multiplier=multiplier,
        units=units,
        model_market_value=exposure_values[1],
        delta_units=delta_units,
        delta_notional=exposure_values[3],
        gamma_units=gamma_units,
        gamma_pnl_for_one_percent_spot_move=(
            exposure_values[5]
        ),
        vega_per_volatility_point=exposure_values[6],
        theta_per_day=exposure_values[7],
        rho_per_one_percent_rate=exposure_values[8],
    )

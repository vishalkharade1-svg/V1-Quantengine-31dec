"""Load operator-verified linear contract terms and compare with public products.

The public catalog does not provide every quantity rule. A local declaration
supplies those facts with a source and verification date. No declaration is
created or inferred automatically.
"""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path


DEFAULT_TERMS_PATH = Path("config/paper_contract_terms.json")


def load_contract_terms(path=DEFAULT_TERMS_PATH):
    path = Path(path)
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("PAPER contract terms must be a list of declarations")
    return data


def _number(value):
    if isinstance(value, bool):
        raise ValueError("invalid number")
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0 or not math.isfinite(float(number)):
        raise ValueError("invalid number")
    return number


def _nonnegative(value):
    if isinstance(value, bool):
        raise ValueError("invalid number")
    number = Decimal(str(value))
    if not number.is_finite() or number < 0 or not math.isfinite(float(number)):
        raise ValueError("invalid number")
    return number


def verified_linear_terms(product, declarations, *, region):
    """Return verified metadata only for one exact matching declaration."""
    matches = [row for row in declarations if row.get("region") == region
               and row.get("symbol") == product.get("symbol")
               and type(row.get("product_id")) is int
               and row["product_id"] == product.get("id")]
    if len(matches) != 1:
        return None
    row = matches[0]
    try:
        if (row.get("kind") != "LINEAR" or product.get("contract_type") != "perpetual_futures"
                or product.get("notional_type") != "vanilla" or product.get("is_quanto") is not False):
            return None
        underlying = (product.get("underlying_asset") or {}).get("symbol")
        quote = (product.get("quoting_asset") or {}).get("symbol")
        settlement = (product.get("settling_asset") or {}).get("symbol")
        if (not underlying or not quote or quote != settlement
                or product.get("contract_unit_currency") != underlying
                or row.get("underlying_currency") != underlying
                or row.get("quote_currency") != quote
                or row.get("settlement_currency") != settlement):
            return None
        multiplier = _number(row["multiplier"])
        tick = _number(row["tick_size"])
        step = _number(row["quantity_step"])
        minimum = _number(row["minimum_quantity"])
        if (multiplier != _number(product["contract_value"])
                or tick != _number(product["tick_size"])
                or step != step.to_integral_value() or minimum % step != 0):
            return None
        source, verified_at = row.get("source"), row.get("verified_at")
        if not isinstance(source, str) or not source.strip() or not isinstance(verified_at, str):
            return None
        verified_date = date.fromisoformat(verified_at)
        if verified_date > datetime.now(timezone.utc).date():
            return None
    except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation, ArithmeticError):
        return None
    metadata = {
        "verified_contract_kind": "LINEAR",
        "verified_contract_multiplier": str(multiplier),
        "verified_contract_tick_size": str(tick),
        "verified_contract_quantity_step": str(step),
        "verified_contract_minimum_quantity": str(minimum),
        "verified_venue_source": source.strip(),
        "verified_venue_verified_at": verified_date.isoformat(),
        "contract_terms_verified": True,
        "provider_quantity_step_available": True,
    }
    if "paper_costs" in row:
        try:
            costs = row["paper_costs"]
            if not isinstance(costs, dict) or costs.get("fee_basis") != "PUBLIC_TAKER_BOTH_SIDES":
                return None
            name = costs["name"]
            if not isinstance(name, str) or not name.strip():
                return None
            taker = _nonnegative(product["taker_commission_rate"])
            if taker > 1:
                return None
            slippage = _nonnegative(costs["additional_slippage_bps"])
            metadata["paper_cost_profile"] = {
                "name": name.strip(), "per_trade": 0.0, "rate": float(taker * 2),
                "slippage_bps": float(slippage),
                "venue_source": "DELTA_PUBLIC_V2_PRODUCTS:%s:%s" % (region, product["id"]),
                "fee_basis": "PUBLIC_TAKER_BOTH_SIDES",
            }
        except (KeyError, TypeError, ValueError, InvalidOperation, ArithmeticError):
            return None
    return metadata

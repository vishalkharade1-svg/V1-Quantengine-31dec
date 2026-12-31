from copy import deepcopy
from unittest.mock import patch

from core.paper_trading.verified_contract_terms import verified_linear_terms, load_contract_terms
from core.risk.contract_spec_factory import contract_spec_from_instrument
from core.runtime.paper_main import PublicCatalogSymbolUniverseManager


def product():
    return {"id": 27, "symbol": "BTCUSD", "contract_type": "perpetual_futures",
            "notional_type": "vanilla", "is_quanto": False, "contract_value": "0.001",
            "contract_unit_currency": "BTC", "tick_size": "0.5", "state": "live",
            "trading_status": "operational", "underlying_asset": {"symbol": "BTC"},
            "quoting_asset": {"symbol": "USD"}, "settling_asset": {"symbol": "USD"}}


def declaration():
    return {"region": "INDIA", "product_id": 27, "symbol": "BTCUSD", "kind": "LINEAR",
            "multiplier": "0.001", "tick_size": "0.5", "quantity_step": "1",
            "minimum_quantity": "1", "underlying_currency": "BTC", "quote_currency": "USD",
            "settlement_currency": "USD", "source": "synthetic test venue evidence",
            "verified_at": "2025-01-01"}


def test_only_exact_verified_declaration_is_accepted():
    assert verified_linear_terms(product(), [declaration()], region="INDIA")
    assert verified_linear_terms(product(), [declaration()], region="GLOBAL") is None
    assert verified_linear_terms(product(), [declaration(), declaration()], region="INDIA") is None
    for field, value in [("multiplier", "1"), ("tick_size", "1"), ("quantity_step", "0.1"),
                         ("minimum_quantity", "0"), ("source", ""), ("verified_at", "bad"),
                         ("settlement_currency", "INR")]:
        row = declaration()
        row[field] = value
        assert verified_linear_terms(product(), [row], region="INDIA") is None
    for field, value in [("is_quanto", True), ("notional_type", "inverse"),
                         ("settling_asset", {"symbol": "INR"}), ("underlying_asset", "BTC")]:
        row = deepcopy(product())
        row[field] = value
        assert verified_linear_terms(row, [declaration()], region="INDIA") is None


def test_discovery_connects_matched_terms_to_contract_factory():
    manager = PublicCatalogSymbolUniverseManager(symbols=["BTCUSD"], region="INDIA",
                                                 product_loader=lambda: [product()])
    with patch("core.paper_trading.verified_contract_terms.load_contract_terms",
               return_value=[declaration()]):
        manager.refresh_discovery()
    instrument = manager.instruments[0]
    assert instrument.metadata["contract_terms_verified"]
    assert contract_spec_from_instrument(instrument).spec is not None
    assert manager.reasons["BTCUSD"] == "PUBLIC_PRODUCT_AND_CONTRACT_TERMS_MATCHED"


def test_missing_file_has_no_implicit_contract_terms(tmp_path):
    assert load_contract_terms(tmp_path / "missing.json") == []


def test_public_taker_cost_profile_is_explicit_and_validated():
    market = product()
    market["taker_commission_rate"] = "0.0005"
    row = declaration()
    row["paper_costs"] = {"name": "public taker plus modeled slippage",
                          "fee_basis": "PUBLIC_TAKER_BOTH_SIDES",
                          "additional_slippage_bps": "2"}
    profile = verified_linear_terms(market, [row], region="INDIA")["paper_cost_profile"]
    assert profile["rate"] == 0.001
    assert profile["slippage_bps"] == 2
    assert profile["venue_source"] == "DELTA_PUBLIC_V2_PRODUCTS:INDIA:27"
    market.pop("taker_commission_rate")
    assert verified_linear_terms(market, [row], region="INDIA") is None
    market["taker_commission_rate"] = "0.0005"
    row["paper_costs"]["additional_slippage_bps"] = "NaN"
    assert verified_linear_terms(market, [row], region="INDIA") is None

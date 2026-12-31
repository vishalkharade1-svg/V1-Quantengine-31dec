import hashlib

import pytest

from core.identity.canonical_instrument import (
    CanonicalInstrumentIdentity,
    InstrumentIdentityError,
    InstrumentMasterStore,
    adapt_delta_instrument,
)


def _equity(exchange, contract="EQ-001"):
    return CanonicalInstrumentIdentity(
        exchange=exchange,
        market_segment="CASH",
        instrument_type="equity",
        underlying_id="ISSUER-001",
        official_contract_id=contract,
        trading_currency="INR",
    )


def _option(*, expiry="2026-12-31", strike="25000", right="CE"):
    return CanonicalInstrumentIdentity(
        exchange="NSE",
        market_segment="FO",
        instrument_type="option",
        underlying_id="INDEX-001",
        official_contract_id="CONTRACT-001",
        trading_currency="INR",
        settlement_currency="INR",
        expiry=expiry,
        strike=strike,
        option_right=right,
        contract_multiplier="1.00",
        lot_size=25,
    )


def test_exchange_namespace_and_derivative_contract_fields_are_identity_inputs():
    nse = _equity("NSE")
    bse = _equity("BSE")
    assert nse.canonical_id != bse.canonical_id
    base = _option()
    assert base.canonical_id != _option(expiry="2027-01-28").canonical_id
    assert base.canonical_id != _option(strike="25100").canonical_id
    assert base.canonical_id != _option(right="PE").canonical_id
    assert _option(strike="25000.0").canonical_id == base.canonical_id
    spot = CanonicalInstrumentIdentity(
        exchange="NSE", market_segment="CASH", instrument_type="spot",
        underlying_id="ISSUER-001", official_contract_id="EQ-001",
        trading_currency="INR",
    )
    assert spot.canonical_id != nse.canonical_id


def test_delta_adapter_preserves_legacy_fields_and_does_not_guess_contract_data():
    class LegacyInstrument:
        exchange = "delta"
        instrument_id = "27"
        symbol = "BTCUSD"
        canonical_id = "delta:27:1m:BULLISH:strategy:setup-1"

    record = LegacyInstrument()
    mapping = adapt_delta_instrument(record, contract_facts={
        "market_segment": "PERPETUAL", "instrument_type": "perpetual",
        "underlying_id": "BTC", "official_contract_id": "27",
        "trading_currency": "USD", "settlement_currency": "BTC",
        "contract_multiplier": "1",
    })
    assert mapping.status == "UNRESOLVED"
    assert mapping.canonical_identity is None
    assert mapping.legacy_exchange == record.exchange
    assert mapping.legacy_instrument_id == record.instrument_id
    assert mapping.legacy_symbol == record.symbol
    assert mapping.legacy_setup_identity == record.canonical_id


@pytest.mark.parametrize("change", [
    {"exchange": ""},
    {"official_contract_id": ""},
    {"trading_currency": ""},
    {"expiry": ""},
    {"strike": None},
    {"option_right": "XX"},
    {"contract_multiplier": "NaN"},
    {"lot_size": 0},
])
def test_missing_or_invalid_identity_fields_fail_closed(change):
    values = dict(
        exchange="NSE", market_segment="FO", instrument_type="option",
        underlying_id="INDEX-001", official_contract_id="CONTRACT-001",
        trading_currency="INR", settlement_currency="INR", expiry="2026-12-31",
        strike="25000", option_right="CE", contract_multiplier="1", lot_size=25,
    )
    values.update(change)
    with pytest.raises(InstrumentIdentityError):
        CanonicalInstrumentIdentity(**values)


def test_raw_unknown_official_format_is_preserved_but_unresolved_and_idempotent(tmp_path):
    store = InstrumentMasterStore(tmp_path / "masters.sqlite")
    raw = b"synthetic bytes; not a real exchange master"
    first = store.import_artifact(
        exchange="NSE", artifact_name="unknown-format.dat", raw_bytes=raw,
        source_reference="", parser_version="unverified-parser-v1",
    )
    second = store.import_artifact(
        exchange="NSE", artifact_name="renamed-copy.dat", raw_bytes=raw,
        parser_version="unverified-parser-v1",
    )
    assert first["import_status"] == "UNRESOLVED_FORMAT"
    assert second["import_id"] == first["import_id"]
    row = store.db.execute("SELECT * FROM master_artifacts WHERE import_id=?",
                           (first["import_id"],)).fetchone()
    assert bytes(row["artifact_bytes"]) == raw
    assert row["artifact_sha256"] == hashlib.sha256(raw).hexdigest()
    assert row["normalizer_version"] == "canonical-instrument-v1"
    assert "no verified official parser" in row["validation_errors_json"]
    store.close()


def test_synthetic_master_is_never_mislabeled_official_and_mapping_stays_unresolved(tmp_path):
    store = InstrumentMasterStore(tmp_path / "masters.sqlite")
    identity = _equity("BSE")
    result = store.import_synthetic_fixture(
        exchange="BSE", artifact_name="synthetic-bse-fixture.json",
        raw_bytes=b"synthetic fixture", records=[(identity, "SAME-SYMBOL")],
    )
    assert result["import_status"] == "SYNTHETIC"
    row = store.db.execute("SELECT validation_status FROM master_instruments").fetchone()
    assert row["validation_status"] == "SYNTHETIC"
    mapping = store.add_broker_mapping(
        broker_namespace="TEST-BROKER", broker_instrument_id="token-1",
        broker_symbol="SAME-SYMBOL", canonical_identity_id=identity.canonical_id,
        mapping_source="synthetic fixture", mapping_version="1",
    )
    assert mapping["validation_status"] == "UNRESOLVED"
    assert store.db.execute("SELECT count(*) FROM broker_mappings").fetchone()[0] == 1
    store.close()


def test_duplicate_official_contract_id_fixture_is_reported_without_partial_rows(tmp_path):
    store = InstrumentMasterStore(tmp_path / "masters.sqlite")
    first = _equity("NSE", "DUPLICATE")
    conflicting = CanonicalInstrumentIdentity(
        exchange="NSE", market_segment="CASH", instrument_type="equity",
        underlying_id="OTHER-ISSUER", official_contract_id="DUPLICATE",
        trading_currency="INR",
    )
    result = store.import_synthetic_fixture(
        exchange="NSE", artifact_name="duplicate-contract-test.json",
        raw_bytes=b"synthetic duplicate contract test",
        records=[(first, "ONE"), (conflicting, "TWO")],
    )
    assert result["import_status"] == "SYNTHETIC"
    assert "duplicate official contract ID" in result["validation_errors_json"]
    assert store.db.execute("SELECT count(*) FROM master_instruments").fetchone()[0] == 0
    store.close()


def test_conflicting_artifact_versions_are_retained_separately(tmp_path):
    store = InstrumentMasterStore(tmp_path / "masters.sqlite")
    older = store.import_artifact(
        exchange="NSE", artifact_name="master-2026-11-25.dat",
        raw_bytes=b"old raw artifact", effective_date="2026-11-25",
    )
    newer = store.import_artifact(
        exchange="NSE", artifact_name="master-2026-11-26.dat",
        raw_bytes=b"new raw artifact", effective_date="2026-11-26",
    )
    assert older["import_id"] != newer["import_id"]
    assert store.db.execute("SELECT count(*) FROM master_artifacts").fetchone()[0] == 2
    statuses = {row[0] for row in store.db.execute("SELECT import_status FROM master_artifacts")}
    assert statuses == {"UNRESOLVED_FORMAT"}
    store.close()

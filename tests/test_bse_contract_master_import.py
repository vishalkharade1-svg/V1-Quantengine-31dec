"""Strict mechanics tests for operator-supplied BSE contract masters."""

import csv
import io

import pytest

from core.research.expiry_squeeze import (
    ContractMasterError,
    parse_bse_eqd_contract_master,
)


def _row(*, token, product_type="IO", underlying="SENSEX", expiry="25-DEC-2026",
         strike="7250000", right="CE", status="A"):
    values = [""] * 76
    values[0] = str(token)
    values[1] = "101"
    values[2] = product_type
    values[3] = underlying
    values[4] = expiry
    values[5] = strike
    values[6] = right
    values[8] = "15"
    values[9] = "15"
    values[10] = "5"
    values[16] = "BSX"
    values[21] = status
    values[68] = str(token + 1000)
    values[70] = str(token + 2000)
    values[71] = "1"
    values[73] = "1"
    values[74] = "M"
    values[75] = "SENSEXOPT"
    return values


def _csv(*rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def test_import_maps_only_sensex_index_options_and_keeps_source_unverified():
    content = _csv(
        _row(token=11, strike="7250000", right="CE"),
        _row(token=12, strike="7300000", right="PE", status="X"),
        _row(token=13, underlying="OTHER"),
        _row(token=14, product_type="IF", right=""),
    )
    result = parse_bse_eqd_contract_master(
        content, filename="BSE_EQD_CONTRACT_24122026.csv",
    )
    assert result["source_classification"] == "UNVERIFIED_OPERATOR_SUPPLIED_FILE"
    assert result["source_entitlement_verified"] is False
    assert result["file_date"] == "2026-12-24"
    assert result["contract_count"] == 2
    call, put = result["contracts"]
    assert (call["right"], call["strike_rupees"], call["active"]) == ("CE", "72500.00", True)
    assert (put["right"], put["strike_rupees"], put["active"]) == ("PE", "73000.00", False)
    assert call["provider_instrument_id"] == "2011"
    assert call["minimum_lot_size"] == 15
    assert call["tick_rupees"] == "0.05"
    assert call["settlement_currency"] is None
    assert call["contract_terms_status"] == "UNVERIFIED_IMPORTED_SOURCE"


@pytest.mark.parametrize("mutate, message", [
    (lambda row: row.__setitem__(0, ""), "contract token"),
    (lambda row: row.__setitem__(6, "XX"), "option right"),
    (lambda row: row.__setitem__(8, "0"), "minimum lot size"),
    (lambda row: row.__setitem__(21, "?"), "incomplete SENSEX"),
])
def test_malformed_sensex_option_rows_fail_closed(mutate, message):
    row = _row(token=15)
    mutate(row)
    with pytest.raises(ContractMasterError, match=message):
        parse_bse_eqd_contract_master(
            _csv(row), filename="BSE_EQD_CONTRACT_24122026.csv",
        )


def test_duplicate_contract_identity_and_wrong_filename_are_rejected():
    with pytest.raises(ContractMasterError, match="duplicate SENSEX"):
        parse_bse_eqd_contract_master(
            _csv(_row(token=21), _row(token=22)),
            filename="BSE_EQD_CONTRACT_24122026.csv",
        )
    with pytest.raises(ContractMasterError, match="source filename"):
        parse_bse_eqd_contract_master(
            _csv(_row(token=23)), filename="contracts.csv",
        )


def test_no_sensex_options_or_truncated_fields_are_rejected():
    with pytest.raises(ContractMasterError, match="no SENSEX"):
        parse_bse_eqd_contract_master(
            _csv(_row(token=31, underlying="OTHER")),
            filename="BSE_EQD_CONTRACT_24122026.csv",
        )
    with pytest.raises(ContractMasterError, match="too few fields"):
        parse_bse_eqd_contract_master(
            _csv(["1", "2", "IO"]),
            filename="BSE_EQD_CONTRACT_24122026.csv",
        )

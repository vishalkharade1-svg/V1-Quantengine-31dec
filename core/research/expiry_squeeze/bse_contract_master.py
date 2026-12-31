"""Read-only importer for operator-supplied BSE equity-derivative masters.

The public BSE exchange-interface specification documents the positional
contract fields used here. This parser does not download files or authenticate
their origin: imported bytes remain unverified until an entitled source and
provenance are established.
"""
from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import io
import re


_MAX_BYTES = 32 * 1024 * 1024
_MIN_FIELDS = 76
_FILENAME = re.compile(r"^BSE_EQD_CONTRACT_(\d{2})(\d{2})(\d{4})(?:\.csv)?$", re.I)
_FORMAT_REFERENCE = (
    "https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?"
    "attachedId=e29aaba3-ce0b-437b-b2d6-29992a9f11b3&id=20220812-47"
)


class ContractMasterError(ValueError):
    """A supplied BSE contract master is malformed or ambiguous."""


def _positive_int(value, field, line_number):
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]+", text) or int(text) <= 0:
        raise ContractMasterError("invalid %s at contract-master row %d" %
                                  (field, line_number))
    return int(text)


def _expiry(value, line_number):
    text = str(value).strip()
    for pattern in ("%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text.upper(), pattern).date().isoformat()
        except ValueError:
            pass
    raise ContractMasterError("invalid contract expiry at row %d" % line_number)


def parse_bse_eqd_contract_master(content: bytes, *, filename: str):
    """Parse documented BSE contract rows into SENSEX index options only.

    Prices and ticks in the BSE file are expressed in paise. The returned
    contract terms preserve both the source integer and a decimal string in
    rupees. No contract is marked execution-eligible from this import.
    """
    if not isinstance(content, bytes) or not content or len(content) > _MAX_BYTES:
        raise ContractMasterError("contract master bytes are missing or exceed the import limit")
    match = _FILENAME.fullmatch(filename) if isinstance(filename, str) else None
    if match is None:
        raise ContractMasterError("source filename must use BSE_EQD_CONTRACT_DDMMYYYY")
    try:
        file_date = datetime.strptime("".join(match.groups()), "%d%m%Y").date().isoformat()
        text = content.decode("utf-8-sig")
    except (UnicodeError, ValueError):
        raise ContractMasterError("contract master encoding or filename date is invalid") from None
    rows = csv.reader(io.StringIO(text, newline=""))
    contracts = []
    seen_tokens = set()
    seen_identity = set()
    for line_number, row in enumerate(rows, 1):
        if not row or not any(str(value).strip() for value in row):
            continue
        if len(row) < _MIN_FIELDS:
            raise ContractMasterError("contract master row %d has too few fields" % line_number)
        product_type = row[2].strip().upper()
        underlying = row[3].strip().upper()
        if product_type != "IO" or underlying != "SENSEX":
            continue
        token = _positive_int(row[0], "contract token", line_number)
        expiry = _expiry(row[4], line_number)
        strike_paise = _positive_int(row[5], "strike price", line_number)
        right = row[6].strip().upper()
        if right not in {"CE", "PE"}:
            raise ContractMasterError("invalid SENSEX option right at row %d" % line_number)
        minimum_lot = _positive_int(row[8], "minimum lot size", line_number)
        board_lot = _positive_int(row[9], "board lot quantity", line_number)
        tick_paise = _positive_int(row[10], "price tick", line_number)
        symbol = row[16].strip().upper()
        status = row[21].strip().upper()
        product_id = _positive_int(row[68], "product ID", line_number)
        instrument_id = _positive_int(row[70], "instrument ID", line_number)
        multiplier = _positive_int(row[71], "quantity multiplier", line_number)
        underlying_market = row[73].strip()
        contract_type = row[74].strip().upper()
        product_code = row[75].strip().upper()
        if (not symbol or status not in {"A", "E", "X"}
                or underlying_market != "1" or contract_type not in {"M", "W", "Q", "H"}
                or not product_code):
            raise ContractMasterError("incomplete SENSEX contract metadata at row %d" % line_number)
        if token in seen_tokens:
            raise ContractMasterError("duplicate SENSEX contract token in supplied master")
        identity = (expiry, strike_paise, right)
        if identity in seen_identity:
            raise ContractMasterError("duplicate SENSEX expiry/strike/right contract identity")
        seen_tokens.add(token)
        seen_identity.add(identity)
        contracts.append({
            "exchange": "BSE",
            "underlying": "SENSEX",
            "product_type": "INDEX_OPTION",
            "expiry": expiry,
            "strike_paise": strike_paise,
            "strike_rupees": "%.2f" % (strike_paise / 100.0),
            "right": right,
            "provider_instrument_id": str(instrument_id),
            "contract_token": str(token),
            "product_id": product_id,
            "symbol": symbol,
            "product_code": product_code,
            "contract_type": contract_type,
            "status": status,
            "active": status == "A",
            "minimum_lot_size": minimum_lot,
            "board_lot_quantity": board_lot,
            "quantity_multiplier": multiplier,
            "tick_paise": tick_paise,
            "tick_rupees": "%.2f" % (tick_paise / 100.0),
            "settlement_currency": None,
            "contract_terms_status": "UNVERIFIED_IMPORTED_SOURCE",
        })
    if not contracts:
        raise ContractMasterError("supplied contract master contains no SENSEX index options")
    contracts.sort(key=lambda item: (item["expiry"], item["strike_paise"], item["right"]))
    return {
        "schema": "quantengine.bse-eqd-contract-master-import.v1",
        "source_classification": "UNVERIFIED_OPERATOR_SUPPLIED_FILE",
        "source_entitlement_verified": False,
        "filename": filename,
        "file_date": file_date,
        "source_sha256": hashlib.sha256(content).hexdigest(),
        "format_reference": _FORMAT_REFERENCE,
        "parser_version": 1,
        "contract_count": len(contracts),
        "contracts": contracts,
        "limitations": [
            "File bytes are not authenticated as an official BSE download.",
            "User entitlement, data license, and source delivery chain are not verified.",
            "Settlement currency and executable market observations are not supplied by this importer.",
            "Imported contracts are not PAPER execution eligible from contract-master data alone.",
        ],
    }

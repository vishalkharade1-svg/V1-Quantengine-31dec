"""Versioned exchange-neutral PAPER/research instrument identity.

Display symbols and broker tokens are references, never canonical identity.
NSE/BSE artifacts are not accepted as verified until a built-in parser for a
verified official format is registered in this module. No such parser is
registered in this repository snapshot; raw imports therefore remain
UNRESOLVED_FORMAT. Synthetic fixtures can exercise normalization but are
persisted as SYNTHETIC and cannot authorize an instrument mapping.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


IDENTITY_SCHEMA_VERSION = 1
NORMALIZER_VERSION = "canonical-instrument-v1"
SUPPORTED_EXCHANGES = frozenset(("NSE", "BSE", "DELTA"))
_INSTRUMENT_TYPES = frozenset(("equity", "index", "spot", "future", "option", "perpetual"))
_OPTION_RIGHTS = frozenset(("CE", "PE"))


class InstrumentIdentityError(ValueError):
    pass


def _required_text(name, value):
    if not isinstance(value, str) or not value.strip():
        raise InstrumentIdentityError("%s is required" % name)
    value = value.strip()
    if any(ord(char) < 32 for char in value):
        raise InstrumentIdentityError("%s contains control characters" % name)
    return value


def _decimal_text(name, value, *, required=False):
    if value is None or value == "":
        if required:
            raise InstrumentIdentityError("%s is required" % name)
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise InstrumentIdentityError("%s must be a finite positive decimal" % name) from exc
    if not number.is_finite() or number <= 0:
        raise InstrumentIdentityError("%s must be a finite positive decimal" % name)
    return format(number.normalize(), "f")


def _currency(name, value, *, required):
    if value is None or str(value).strip() == "":
        if required:
            raise InstrumentIdentityError("%s is required" % name)
        return ""
    code = _required_text(name, str(value)).upper()
    if len(code) != 3 or not code.isalpha():
        raise InstrumentIdentityError("%s must be a three-letter currency code" % name)
    return code


@dataclass(frozen=True, slots=True)
class CanonicalInstrumentIdentity:
    exchange: str
    market_segment: str
    instrument_type: str
    underlying_id: str
    official_contract_id: str
    trading_currency: str
    settlement_currency: str = ""
    expiry: str = ""
    strike: str = ""
    option_right: str = ""
    contract_multiplier: str = ""
    lot_size: int | None = None
    schema_version: int = IDENTITY_SCHEMA_VERSION

    def __post_init__(self):
        exchange = _required_text("exchange", self.exchange).upper()
        if exchange not in SUPPORTED_EXCHANGES:
            raise InstrumentIdentityError("unsupported exchange namespace")
        segment = _required_text("market_segment", self.market_segment).upper()
        kind = _required_text("instrument_type", self.instrument_type).lower()
        if kind not in _INSTRUMENT_TYPES:
            raise InstrumentIdentityError("unsupported instrument type")
        underlying = _required_text("underlying_id", self.underlying_id)
        contract = _required_text("official_contract_id", self.official_contract_id)
        trading_currency = _currency("trading_currency", self.trading_currency, required=True)
        derivative = kind in {"future", "option", "perpetual"}
        settlement = _currency("settlement_currency", self.settlement_currency,
                               required=derivative)
        multiplier = _decimal_text("contract_multiplier", self.contract_multiplier,
                                   required=derivative)

        expiry = self.expiry or ""
        strike = _decimal_text("strike", self.strike)
        right = (self.option_right or "").upper()
        lot = self.lot_size
        if kind in {"future", "option"}:
            if not expiry:
                raise InstrumentIdentityError("expiry is required for expiring derivatives")
            try:
                if date.fromisoformat(expiry).isoformat() != expiry:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise InstrumentIdentityError("expiry must be canonical YYYY-MM-DD") from exc
            if not isinstance(lot, int) or isinstance(lot, bool) or lot <= 0:
                raise InstrumentIdentityError("positive lot_size is required for derivatives")
        elif expiry:
            raise InstrumentIdentityError("expiry is not valid for this instrument type")
        if kind == "option":
            if strike is None:
                raise InstrumentIdentityError("strike is required for options")
            if right not in _OPTION_RIGHTS:
                raise InstrumentIdentityError("option_right must be CE or PE")
        elif strike is not None or right:
            raise InstrumentIdentityError("strike and option_right are valid only for options")
        if kind in {"equity", "index", "spot"} and (lot is not None or multiplier is not None):
            # These facts may be useful metadata but are not identity keys for these classes.
            # Keeping them in identity without an agreed product contract could split aliases.
            if lot is not None or multiplier is not None:
                raise InstrumentIdentityError("lot_size/multiplier are unsupported for this type")
        if self.schema_version != IDENTITY_SCHEMA_VERSION:
            raise InstrumentIdentityError("unsupported canonical identity schema version")

        object.__setattr__(self, "exchange", exchange)
        object.__setattr__(self, "market_segment", segment)
        object.__setattr__(self, "instrument_type", kind)
        object.__setattr__(self, "underlying_id", underlying)
        object.__setattr__(self, "official_contract_id", contract)
        object.__setattr__(self, "trading_currency", trading_currency)
        object.__setattr__(self, "settlement_currency", settlement)
        object.__setattr__(self, "expiry", expiry)
        object.__setattr__(self, "strike", strike or "")
        object.__setattr__(self, "option_right", right)
        object.__setattr__(self, "contract_multiplier", multiplier or "")

    def identity_payload(self):
        return {
            "schema_version": self.schema_version,
            "exchange": self.exchange,
            "market_segment": self.market_segment,
            "instrument_type": self.instrument_type,
            "underlying_id": self.underlying_id,
            "official_contract_id": self.official_contract_id,
            "expiry": self.expiry,
            "strike": self.strike,
            "option_right": self.option_right,
            "contract_multiplier": self.contract_multiplier,
            "lot_size": self.lot_size,
            "trading_currency": self.trading_currency,
            "settlement_currency": self.settlement_currency,
        }

    @property
    def canonical_id(self):
        encoded = json.dumps(self.identity_payload(), sort_keys=True,
                             separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return "qe-instrument-v1:" + hashlib.sha256(encoded).hexdigest()


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class InstrumentMasterStore:
    """Append-only artifact/provenance boundary; no live network access."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self._initialize()

    def close(self):
        self.db.close()

    def _initialize(self):
        version = int(self.db.execute("PRAGMA user_version").fetchone()[0])
        if version not in (0, 1):
            raise InstrumentIdentityError("unsupported instrument master schema")
        if version == 1:
            return
        self.db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE master_artifacts (
                import_id TEXT PRIMARY KEY,
                exchange TEXT NOT NULL,
                artifact_name TEXT NOT NULL,
                source_reference TEXT NOT NULL DEFAULT '',
                artifact_sha256 TEXT NOT NULL,
                artifact_bytes BLOB NOT NULL,
                retrieved_at TEXT NOT NULL,
                effective_date TEXT NOT NULL DEFAULT '',
                source_schema_version TEXT NOT NULL DEFAULT '',
                parser_version TEXT NOT NULL,
                normalizer_version TEXT NOT NULL,
                import_status TEXT NOT NULL CHECK(import_status IN (
                    'UNRESOLVED_FORMAT','SYNTHETIC','IMPORTED_UNVERIFIED','OFFICIAL_VERIFIED'
                )),
                validation_errors_json TEXT NOT NULL,
                UNIQUE(exchange,artifact_sha256,parser_version)
            );
            CREATE TABLE master_instruments (
                import_id TEXT NOT NULL REFERENCES master_artifacts(import_id),
                canonical_identity_id TEXT NOT NULL,
                display_symbol TEXT NOT NULL,
                identity_json TEXT NOT NULL,
                validation_status TEXT NOT NULL CHECK(validation_status IN (
                    'UNRESOLVED','SYNTHETIC','OFFICIAL_VERIFIED'
                )),
                PRIMARY KEY(import_id,canonical_identity_id)
            );
            CREATE TABLE broker_mappings (
                mapping_id TEXT PRIMARY KEY,
                broker_namespace TEXT NOT NULL,
                broker_instrument_id TEXT NOT NULL,
                broker_symbol TEXT NOT NULL DEFAULT '',
                canonical_identity_id TEXT,
                mapping_source TEXT NOT NULL,
                mapped_at TEXT NOT NULL,
                mapping_version TEXT NOT NULL,
                validation_status TEXT NOT NULL CHECK(validation_status IN (
                    'UNRESOLVED','VERIFIED'
                )),
                UNIQUE(broker_namespace,broker_instrument_id,mapping_version)
            );
            PRAGMA user_version=1;
            COMMIT;
        """)

    def import_artifact(self, *, exchange: str, artifact_name: str,
                        raw_bytes: bytes, source_reference: str = "",
                        effective_date: str = "", source_schema_version: str = "",
                        parser_version: str = "unverified-parser-v1"):
        """Preserve source bytes; with no verified built-in parser, keep unresolved.

        This intentionally does not accept an arbitrary caller parser as
        proof of an official format. Parser IDs must be added to a reviewed
        in-code registry only after source format verification.
        """
        venue = _required_text("exchange", exchange).upper()
        if venue not in {"NSE", "BSE"}:
            raise InstrumentIdentityError("official master imports are limited to NSE/BSE")
        name = _required_text("artifact_name", artifact_name)
        if not isinstance(raw_bytes, bytes) or not raw_bytes:
            raise InstrumentIdentityError("source artifact bytes are required")
        if effective_date:
            try:
                if date.fromisoformat(effective_date).isoformat() != effective_date:
                    raise ValueError
            except ValueError as exc:
                raise InstrumentIdentityError("effective_date must be canonical YYYY-MM-DD") from exc
        parser = _required_text("parser_version", parser_version)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        existing = self.db.execute(
            "SELECT import_id,import_status,validation_errors_json FROM master_artifacts "
            "WHERE exchange=? AND artifact_sha256=? AND parser_version=?",
            (venue, digest, parser),
        ).fetchone()
        if existing:
            return dict(existing)
        import_id = str(uuid4())
        errors = ["no verified official parser is registered for this artifact format"]
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "INSERT INTO master_artifacts(import_id,exchange,artifact_name,source_reference,"
                "artifact_sha256,artifact_bytes,retrieved_at,effective_date,source_schema_version,"
                "parser_version,normalizer_version,import_status,validation_errors_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (import_id, venue, name, str(source_reference or ""), digest, raw_bytes,
                 _utc(), str(effective_date or ""), str(source_schema_version or ""),
                 parser, NORMALIZER_VERSION, "UNRESOLVED_FORMAT",
                 json.dumps(errors, separators=(",", ":"))),
            )
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise
        return {"import_id": import_id, "import_status": "UNRESOLVED_FORMAT",
                "artifact_sha256": digest, "validation_errors_json": json.dumps(errors)}

    def import_synthetic_fixture(self, *, exchange: str, artifact_name: str,
                                 raw_bytes: bytes, records: list[tuple[CanonicalInstrumentIdentity, str]],
                                 parser_version="synthetic-fixture-v1"):
        """Persist deterministic test records with an explicit SYNTHETIC label."""
        venue = _required_text("exchange", exchange).upper()
        if venue not in {"NSE", "BSE"}:
            raise InstrumentIdentityError("synthetic fixture exchange must be NSE or BSE")
        if not isinstance(raw_bytes, bytes) or not raw_bytes:
            raise InstrumentIdentityError("fixture bytes are required")
        if not isinstance(records, list):
            raise InstrumentIdentityError("fixture records must be a list")
        encoded = []
        errors = []
        seen = set()
        seen_contract_ids = set()
        for identity, display_symbol in records:
            if not isinstance(identity, CanonicalInstrumentIdentity) or identity.exchange != venue:
                errors.append("record has invalid or conflicting venue identity")
                continue
            if identity.canonical_id in seen:
                errors.append("duplicate canonical contract identity in artifact")
                continue
            if identity.official_contract_id in seen_contract_ids:
                errors.append("duplicate official contract ID in artifact")
                continue
            seen.add(identity.canonical_id)
            seen_contract_ids.add(identity.official_contract_id)
            encoded.append((identity, _required_text("display_symbol", display_symbol)))
        digest = hashlib.sha256(raw_bytes).hexdigest()
        existing = self.db.execute(
            "SELECT import_id,import_status,validation_errors_json FROM master_artifacts "
            "WHERE exchange=? AND artifact_sha256=? AND parser_version=?",
            (venue, digest, parser_version),
        ).fetchone()
        if existing:
            return dict(existing)
        import_id = str(uuid4())
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "INSERT INTO master_artifacts(import_id,exchange,artifact_name,artifact_sha256,"
                "artifact_bytes,retrieved_at,parser_version,normalizer_version,import_status,"
                "validation_errors_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (import_id, venue, _required_text("artifact_name", artifact_name), digest,
                 raw_bytes, _utc(), parser_version, NORMALIZER_VERSION, "SYNTHETIC",
                 json.dumps(errors, separators=(",", ":"))),
            )
            if not errors:
                for identity, symbol in encoded:
                    self.db.execute(
                        "INSERT INTO master_instruments(import_id,canonical_identity_id,display_symbol,"
                        "identity_json,validation_status) VALUES(?,?,?,?,?)",
                        (import_id, identity.canonical_id, symbol,
                         json.dumps(identity.identity_payload(), sort_keys=True, separators=(",", ":")),
                         "SYNTHETIC"),
                    )
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise
        return {"import_id": import_id, "import_status": "SYNTHETIC",
                "artifact_sha256": digest, "validation_errors_json": json.dumps(errors)}

    def add_broker_mapping(self, *, broker_namespace: str,
                           broker_instrument_id: str, broker_symbol: str,
                           canonical_identity_id: str, mapping_source: str,
                           mapping_version: str):
        broker = _required_text("broker_namespace", broker_namespace).upper()
        broker_id = _required_text("broker_instrument_id", broker_instrument_id)
        version = _required_text("mapping_version", mapping_version)
        source = _required_text("mapping_source", mapping_source)
        canonical = str(canonical_identity_id or "")
        verified = False
        if canonical:
            verified = bool(self.db.execute(
                "SELECT 1 FROM master_instruments i JOIN master_artifacts a USING(import_id) "
                "WHERE i.canonical_identity_id=? AND i.validation_status='OFFICIAL_VERIFIED' "
                "AND a.import_status='OFFICIAL_VERIFIED' LIMIT 1", (canonical,),
            ).fetchone())
        status = "VERIFIED" if verified else "UNRESOLVED"
        mapping_id = str(uuid4())
        self.db.execute(
            "INSERT INTO broker_mappings(mapping_id,broker_namespace,broker_instrument_id,broker_symbol,"
            "canonical_identity_id,mapping_source,mapped_at,mapping_version,validation_status) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (mapping_id, broker, broker_id, str(broker_symbol or ""), canonical or None,
             source, _utc(), version, status),
        )
        return {"mapping_id": mapping_id, "validation_status": status,
                "canonical_identity_id": canonical or None}


@dataclass(frozen=True, slots=True)
class DeltaIdentityMapping:
    """New canonical view plus untouched historical Delta references."""

    legacy_exchange: str
    legacy_instrument_id: str
    legacy_symbol: str
    legacy_setup_identity: str
    canonical_identity: CanonicalInstrumentIdentity | None
    status: str
    reason: str = ""


def adapt_delta_instrument(instrument, *, contract_facts: dict | None = None):
    """Preserve Delta references and refuse unsupported contract conversion.

    The legacy exchange/instrument/symbol/setup-identity values are copied
    verbatim. Since this checkout does not supply a verified Delta-to-canonical
    contract catalog for each Instrument, absent contract_facts returns an
    unresolved mapping and leaves legacy identity untouched.
    """
    exchange = str(getattr(instrument, "exchange", "") or "")
    instrument_id = str(getattr(instrument, "instrument_id", "") or "")
    symbol = str(getattr(instrument, "symbol", "") or "")
    setup_identity = str(getattr(instrument, "canonical_id", "") or "")
    if exchange.strip().upper() != "DELTA" or not instrument_id or not symbol:
        return DeltaIdentityMapping(exchange, instrument_id, symbol, setup_identity,
                                    None, "UNRESOLVED", "legacy Delta reference is incomplete")
    # No verified Delta contract adapter is registered in this checkout.
    # Caller-provided dictionaries are not themselves authoritative evidence.
    reason = ("verified Delta contract adapter is unavailable" if contract_facts is not None
              else "verified contract facts were not supplied")
    return DeltaIdentityMapping(exchange, instrument_id, symbol, setup_identity,
                                None, "UNRESOLVED", reason)

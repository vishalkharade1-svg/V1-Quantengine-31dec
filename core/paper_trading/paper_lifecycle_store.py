"""Transactional PAPER-only lifecycle and provenance store.

This store uses opaque event/record UUIDs, not policy identity digests. It is
deliberately separate from strategy identity, execution-gate attestation, and
bounded research-run context. SQLite transactions make each database commit
all-or-nothing for process-crash recovery; this module makes no OS-crash or
power-loss durability claim.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from threading import RLock
from uuid import uuid4


_SCHEMA_VERSION = 5
_DEFAULT_WRITER_LEASE_SECONDS = 30.0
_SECRET_KEY = re.compile(
    r"(?:secret|credential|password|private[_-]?key|api[_-]?key|access[_-]?token|token|bearer)",
    re.IGNORECASE,
)
_SECRET_VALUE = re.compile(
    r"(?i)\b(token|secret|password|credential|api[_-]?key|bearer)\b"
    r"([=:]\s*)[^\s,;]+"
)
_ORIGIN_FIELDS = (
    "trade_id", "strategy_id", "strategy_version", "metadata_version",
    "policy_version", "policy_capture_id", "canonical_id", "direction",
    "entry_time", "entry", "initial_stop_loss", "take_profit", "quantity",
    "risk_amount", "commission", "slippage",
)


class LifecycleStoreError(RuntimeError):
    """The PAPER lifecycle store cannot safely accept or restore state."""


class LifecycleRecoveryRequired(LifecycleStoreError):
    """A prior candle/order transition is incomplete and must not be replayed."""


class LifecycleConflict(LifecycleStoreError):
    """Persisted PAPER lifecycle records disagree or fail integrity checks."""


class LifecycleWriterBusy(LifecycleStoreError):
    """Another live process currently owns the PAPER lifecycle writer lease."""


class LifecycleWriterFenced(LifecycleStoreError):
    """This store instance has a stale or missing durable writer epoch."""


def _json(value) -> str:
    _reject_secret_keys(value)
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise LifecycleStoreError("lifecycle record is not strict JSON") from exc


def _reject_secret_keys(value, path="record"):
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise LifecycleStoreError("lifecycle record keys must be strings")
            if _SECRET_KEY.search(key):
                raise LifecycleStoreError("secret-like field is forbidden in lifecycle records")
            _reject_secret_keys(child, "%s.%s" % (path, key))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _reject_secret_keys(child, "%s[%s]" % (path, index))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _opening_origin(trade: dict) -> dict:
    """Capture complete immutable origin and opening economics from a new Trade."""
    if not isinstance(trade, dict):
        raise LifecycleStoreError("opening PAPER Trade must be an object")
    missing = [key for key in _ORIGIN_FIELDS if key not in trade]
    if missing:
        raise LifecycleConflict("opening PAPER Trade lacks origin fields")
    for key in ("trade_id", "strategy_id", "strategy_version",
                "policy_capture_id", "canonical_id"):
        if not isinstance(trade[key], str) or not trade[key].strip():
            raise LifecycleConflict("opening PAPER Trade has incomplete origin identity")
    if trade["direction"] not in {"BULLISH", "BEARISH"}:
        raise LifecycleConflict("opening PAPER Trade direction is invalid")
    if (isinstance(trade["entry_time"], bool) or
            not isinstance(trade["entry_time"], (int, float)) or
            not math.isfinite(float(trade["entry_time"]))):
        raise LifecycleConflict("opening PAPER Trade timestamp is invalid")
    for key in ("metadata_version", "policy_version"):
        if isinstance(trade[key], bool) or not isinstance(trade[key], int) or trade[key] < 0:
            raise LifecycleConflict("opening PAPER Trade version is invalid")
    for key in ("entry", "initial_stop_loss", "take_profit", "quantity",
                "risk_amount", "commission", "slippage"):
        value = trade[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or
                not math.isfinite(float(value))):
            raise LifecycleConflict("opening PAPER Trade baseline is invalid")
    if float(trade["entry"]) <= 0 or float(trade["quantity"]) <= 0:
        raise LifecycleConflict("opening PAPER Trade baseline is non-positive")
    return {"version": 1, "fields": {key: trade[key] for key in _ORIGIN_FIELDS}}


class PaperLifecycleStore:
    """A single-file transactional PAPER lifecycle ledger.

A caller must use this as the authoritative persistence surface for its
PAPER engine. Legacy JSON engine/simulator state files must not be combined
with this store. Each instance acquires a durable SQLite writer lease. Every
public write transaction validates the current fencing epoch while holding
``BEGIN IMMEDIATE``; an expired/stale instance cannot write after takeover.
    """

    def __init__(self, path: str | Path, *, writer_lease_seconds: float = _DEFAULT_WRITER_LEASE_SECONDS):
        if path is None:
            raise ValueError("PAPER lifecycle store path is required")
        if (isinstance(writer_lease_seconds, bool)
                or not isinstance(writer_lease_seconds, (int, float))
                or not 0.1 <= float(writer_lease_seconds) <= 3600.0):
            raise ValueError("writer lease must be between 0.1 and 3600 seconds")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._lease_seconds = float(writer_lease_seconds)
        self._writer_id = "%s:%s" % (os.getpid(), uuid4())
        self._writer_epoch = None
        self._db = sqlite3.connect(str(self.path), timeout=10.0,
                                   isolation_level=None,
                                   check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = DELETE")
        # FULL is selected for committed process-crash recovery. It does not
        # constitute a claim about OS crash or power-loss durability.
        self._db.execute("PRAGMA synchronous = FULL")
        try:
            self._initialize()
            self.acquire_writer()
        except BaseException:
            self._db.close()
            raise

    def close(self):
        with self._lock:
            if self._db is None:
                return
            try:
                self.release_writer()
            finally:
                self._db.close()
                self._db = None

    @contextmanager
    def transaction(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._validate_writer_fence(self._db)
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            else:
                self._db.execute("COMMIT")

    def _initialize(self):
        version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
        if version not in (0, 1, 2, 3, 4, _SCHEMA_VERSION):
            raise LifecycleStoreError("unsupported PAPER lifecycle schema")
        if version == _SCHEMA_VERSION:
            return
        if version == 4:
            self._backup_before_v5_migration()
            self._migrate_v4_to_v5()
            return
        if version == 3:
            self._backup_before_v4_migration()
            self._migrate_v3_to_v4()
            self._backup_before_v5_migration()
            self._migrate_v4_to_v5()
            return
        if version == 2:
            self._backup_before_v3_migration()
            self._migrate_v2_to_v3()
            self._backup_before_v4_migration()
            self._migrate_v3_to_v4()
            self._backup_before_v5_migration()
            self._migrate_v4_to_v5()
            return
        if version == 1:
            self._backup_before_v2_migration()
        self._db.execute("BEGIN IMMEDIATE")
        try:
            db = self._db
            # Another opener may have completed initialization while this
            # connection waited for the SQLite write reservation.
            locked_version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if locked_version == _SCHEMA_VERSION:
                db.execute("COMMIT")
                return
            if locked_version not in (0, 1):
                raise LifecycleStoreError("unsupported PAPER lifecycle schema")
            version = locked_version
            if version == 1:
                db.execute("""
                    CREATE TABLE writer_lease (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        epoch INTEGER NOT NULL CHECK(epoch >= 0),
                        owner_id TEXT NOT NULL,
                        owner_pid INTEGER NOT NULL,
                        lease_expires_at TEXT NOT NULL
                    )
                """)
                db.execute("INSERT INTO writer_lease VALUES(1,0,'',0,'1970-01-01T00:00:00+00:00')")
                db.execute("PRAGMA user_version = 2")
                db.execute("COMMIT")
                self._backup_before_v3_migration()
                self._migrate_v2_to_v3()
                self._backup_before_v4_migration()
                self._migrate_v3_to_v4()
                self._backup_before_v5_migration()
                self._migrate_v4_to_v5()
                return
            schema = """
                CREATE TABLE context_records (
                    record_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK (kind IN (
                        'TRADING_POLICY_STATE', 'EXECUTION_GATE_ATTESTATION',
                        'PAPER_DECISION_CONTEXT', 'BOUNDED_RESEARCH_RUN_CONTEXT'
                    )),
                    parent_record_id TEXT REFERENCES context_records(record_id),
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1))
                );
                CREATE TABLE candles (
                    candle_id TEXT PRIMARY KEY,
                    policy_record_id TEXT NOT NULL REFERENCES context_records(record_id),
                    gate_record_id TEXT NOT NULL REFERENCES context_records(record_id),
                    decision_context_id TEXT NOT NULL REFERENCES context_records(record_id),
                    research_run_context_id TEXT REFERENCES context_records(record_id),
                    bar_key TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('IN_PROGRESS','COMPLETED','UNRESOLVED')),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE decisions (
                    decision_id TEXT PRIMARY KEY,
                    candle_id TEXT NOT NULL REFERENCES candles(candle_id),
                    setup_id TEXT NOT NULL,
                    order_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL CHECK (status IN ('IN_PROGRESS','FILLED','REJECTED','UNRESOLVED')),
                    reason TEXT NOT NULL DEFAULT '',
                    trade_id TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE orders (
                    order_id TEXT PRIMARY KEY,
                    decision_id TEXT NOT NULL UNIQUE REFERENCES decisions(decision_id),
                    status TEXT NOT NULL CHECK (status IN ('IN_PROGRESS','FILLED','REJECTED','UNRESOLVED')),
                    reason TEXT NOT NULL DEFAULT '',
                    trade_id TEXT
                );
                CREATE TABLE positions (
                    trade_id TEXT PRIMARY KEY,
                    decision_id TEXT NOT NULL UNIQUE REFERENCES decisions(decision_id),
                    status TEXT NOT NULL CHECK (status IN ('OPEN','CLOSED')),
                    policy_record_id TEXT NOT NULL REFERENCES context_records(record_id),
                    gate_record_id TEXT NOT NULL REFERENCES context_records(record_id),
                    decision_context_id TEXT NOT NULL REFERENCES context_records(record_id),
                    trade_json TEXT NOT NULL,
                    origin_json TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE paper_state (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    total_bars INTEGER NOT NULL,
                    account_json TEXT NOT NULL,
                    open_trade_json TEXT,
                    last_candle_id TEXT REFERENCES candles(candle_id),
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_account_ledger (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_id TEXT NOT NULL UNIQUE,
                    entry_type TEXT NOT NULL CHECK (entry_type IN (
                        'INITIAL_CAPITAL', 'BASELINE', 'REALIZED_TRADE_PNL'
                    )),
                    candle_id TEXT NOT NULL REFERENCES candles(candle_id),
                    trade_id TEXT UNIQUE REFERENCES positions(trade_id),
                    amount TEXT NOT NULL,
                    balance_after TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX paper_account_opening_entry_unique
                    ON paper_account_ledger(entry_type)
                    WHERE entry_type IN ('INITIAL_CAPITAL', 'BASELINE');
                CREATE TABLE lifecycle_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE writer_lease (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    epoch INTEGER NOT NULL CHECK(epoch >= 0),
                    owner_id TEXT NOT NULL,
                    owner_pid INTEGER NOT NULL,
                    lease_expires_at TEXT NOT NULL
                );
            """
            for statement in schema.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS paper_account_ledger_no_update
                BEFORE UPDATE ON paper_account_ledger
                BEGIN SELECT RAISE(ABORT, 'PAPER account ledger is append-only'); END
            """)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS paper_account_ledger_no_delete
                BEFORE DELETE ON paper_account_ledger
                BEGIN SELECT RAISE(ABORT, 'PAPER account ledger is append-only'); END
            """)
            db.execute("INSERT INTO writer_lease VALUES(1,0,'',0,'1970-01-01T00:00:00+00:00')")
            db.execute("PRAGMA user_version = 4")
            db.execute("COMMIT")
            self._backup_before_v5_migration()
            self._migrate_v4_to_v5()
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _backup_before_v5_migration(self):
        """Create and verify a non-overwriting backup before resolution schema."""
        handle, temp_name = tempfile.mkstemp(
            prefix=self.path.name + ".pre-v5-", suffix=".tmp", dir=str(self.path.parent)
        )
        os.close(handle)
        try:
            backup = sqlite3.connect(temp_name, isolation_level=None)
            try:
                self._db.backup(backup)
                result = backup.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise LifecycleStoreError("pre-v5 lifecycle backup failed integrity check")
            finally:
                backup.close()
            digest = hashlib.sha256(Path(temp_name).read_bytes()).hexdigest()
            destination = self.path.with_name(self.path.name + ".pre-v5-" + digest + ".sqlite")
            if destination.exists():
                if hashlib.sha256(destination.read_bytes()).hexdigest() != digest:
                    raise LifecycleStoreError("pre-v5 lifecycle backup destination conflicts")
            else:
                os.replace(temp_name, destination)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _migrate_v4_to_v5(self):
        """Add an append-only audit table for human no-effect resolutions."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
            if version == 5:
                self._db.execute("COMMIT")
                return
            if version != 4:
                raise LifecycleStoreError("unsupported PAPER lifecycle migration source")
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS lifecycle_resolutions (
                    resolution_id TEXT PRIMARY KEY,
                    target_kind TEXT NOT NULL CHECK(target_kind IN ('ORDER','CANDLE')),
                    target_id TEXT NOT NULL,
                    disposition TEXT NOT NULL CHECK(disposition IN ('CONFIRM_NO_EFFECT')),
                    original_state_json TEXT NOT NULL,
                    reason TEXT NOT NULL CHECK(length(trim(reason)) > 0),
                    evidence_references_json TEXT NOT NULL,
                    operator_id TEXT NOT NULL,
                    operator_role TEXT NOT NULL,
                    resolved_at TEXT NOT NULL,
                    resulting_state TEXT NOT NULL CHECK(resulting_state='RESOLVED_NO_EFFECT'),
                    UNIQUE(target_kind,target_id)
                )
            """)
            self._db.execute("""
                CREATE TRIGGER IF NOT EXISTS lifecycle_resolutions_no_update
                BEFORE UPDATE ON lifecycle_resolutions
                BEGIN SELECT RAISE(ABORT, 'PAPER lifecycle resolutions are append-only'); END
            """)
            self._db.execute("""
                CREATE TRIGGER IF NOT EXISTS lifecycle_resolutions_no_delete
                BEFORE DELETE ON lifecycle_resolutions
                BEGIN SELECT RAISE(ABORT, 'PAPER lifecycle resolutions are append-only'); END
            """)
            self._db.execute("PRAGMA user_version=5")
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _backup_before_v3_migration(self):
        """Hash and integrity-check a non-overwriting SQLite backup before v3."""
        handle, temp_name = tempfile.mkstemp(
            prefix=self.path.name + ".pre-v3-", suffix=".tmp", dir=str(self.path.parent)
        )
        os.close(handle)
        try:
            backup = sqlite3.connect(temp_name, isolation_level=None)
            try:
                self._db.backup(backup)
                result = backup.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise LifecycleStoreError("pre-v3 lifecycle backup failed integrity check")
            finally:
                backup.close()
            digest = hashlib.sha256(Path(temp_name).read_bytes()).hexdigest()
            backup_path = self.path.with_name(self.path.name + ".pre-v3-" + digest + ".sqlite")
            if backup_path.exists():
                if hashlib.sha256(backup_path.read_bytes()).hexdigest() != digest:
                    raise LifecycleStoreError("existing pre-v3 backup hash conflicts")
                os.unlink(temp_name)
            else:
                os.replace(temp_name, backup_path)
            if hashlib.sha256(backup_path.read_bytes()).hexdigest() != digest:
                raise LifecycleStoreError("pre-v3 lifecycle backup verification failed")
        except BaseException:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
            raise

    def _migrate_v2_to_v3(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
            if version == 3:
                self._db.execute("COMMIT")
                return
            if version != 2:
                raise LifecycleStoreError("unsupported PAPER lifecycle migration source")
            columns = {row[1] for row in self._db.execute("PRAGMA table_info(positions)")}
            if "origin_json" not in columns:
                self._db.execute("ALTER TABLE positions ADD COLUMN origin_json TEXT")
            self._db.execute("PRAGMA user_version = 3")
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _backup_before_v4_migration(self):
        """Verify a non-overwriting SQLite backup before adding the PAPER ledger."""
        handle, temp_name = tempfile.mkstemp(
            prefix=self.path.name + ".pre-v4-", suffix=".tmp", dir=str(self.path.parent)
        )
        os.close(handle)
        try:
            backup = sqlite3.connect(temp_name, isolation_level=None)
            try:
                self._db.backup(backup)
                result = backup.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise LifecycleStoreError("pre-v4 lifecycle backup failed integrity check")
            finally:
                backup.close()
            digest = hashlib.sha256(Path(temp_name).read_bytes()).hexdigest()
            backup_path = self.path.with_name(
                self.path.name + ".pre-v4-" + digest + ".sqlite"
            )
            if backup_path.exists():
                if hashlib.sha256(backup_path.read_bytes()).hexdigest() != digest:
                    raise LifecycleStoreError("existing pre-v4 backup hash conflicts")
                os.unlink(temp_name)
            else:
                os.replace(temp_name, backup_path)
            if hashlib.sha256(backup_path.read_bytes()).hexdigest() != digest:
                raise LifecycleStoreError("pre-v4 lifecycle backup verification failed")
        except BaseException:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
            raise

    def _migrate_v3_to_v4(self):
        """Add the append-only per-instrument PAPER account ledger."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
            if version == 4:
                self._db.execute("COMMIT")
                return
            if version != 3:
                raise LifecycleStoreError("unsupported PAPER lifecycle migration source")
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS paper_account_ledger (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_id TEXT NOT NULL UNIQUE,
                    entry_type TEXT NOT NULL CHECK (entry_type IN (
                        'INITIAL_CAPITAL', 'BASELINE', 'REALIZED_TRADE_PNL'
                    )),
                    candle_id TEXT NOT NULL REFERENCES candles(candle_id),
                    trade_id TEXT UNIQUE REFERENCES positions(trade_id),
                    amount TEXT NOT NULL,
                    balance_after TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            self._db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS paper_account_opening_entry_unique "
                "ON paper_account_ledger(entry_type) "
                "WHERE entry_type IN ('INITIAL_CAPITAL','BASELINE')"
            )
            self._db.execute("""
                CREATE TRIGGER IF NOT EXISTS paper_account_ledger_no_update
                BEFORE UPDATE ON paper_account_ledger
                BEGIN SELECT RAISE(ABORT, 'PAPER account ledger is append-only'); END
            """)
            self._db.execute("""
                CREATE TRIGGER IF NOT EXISTS paper_account_ledger_no_delete
                BEFORE DELETE ON paper_account_ledger
                BEGIN SELECT RAISE(ABORT, 'PAPER account ledger is append-only'); END
            """)
            self._db.execute("PRAGMA user_version = 4")
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _backup_before_v2_migration(self):
        """Create and hash a SQLite-consistent backup before the additive v1 migration."""
        temp_handle, temp_name = tempfile.mkstemp(
            prefix=self.path.name + ".pre-v2-", suffix=".tmp", dir=str(self.path.parent)
        )
        os.close(temp_handle)
        try:
            backup = sqlite3.connect(temp_name, isolation_level=None)
            try:
                self._db.backup(backup)
            finally:
                backup.close()
            digest = hashlib.sha256(Path(temp_name).read_bytes()).hexdigest()
            backup_path = self.path.with_name(self.path.name + ".pre-v2-" + digest + ".sqlite")
            if backup_path.exists():
                if hashlib.sha256(backup_path.read_bytes()).hexdigest() != digest:
                    raise LifecycleStoreError("existing pre-migration backup hash conflicts")
                os.unlink(temp_name)
            else:
                os.replace(temp_name, backup_path)
            if hashlib.sha256(backup_path.read_bytes()).hexdigest() != digest:
                raise LifecycleStoreError("pre-migration backup verification failed")
        except BaseException:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
            raise

    def checkpoint_position_quote(self, *, account, open_trade, closed_trade, evidence):
        """Commit a quote-driven position change against the last real candle.

        The candle ID anchors the account ledger to an existing checkpoint.
        The quote event records the actual observation and execution time.
        """
        if not isinstance(evidence, dict) or not isinstance(account, dict):
            raise LifecycleConflict("PAPER quote checkpoint evidence is unavailable")
        with self.transaction() as db:
            self._validate_account_ledger(db)
            state = db.execute(
                "SELECT account_json,open_trade_json,last_candle_id FROM paper_state WHERE singleton=1"
            ).fetchone()
            if not state or not state["open_trade_json"] or not state["last_candle_id"]:
                raise LifecycleConflict("PAPER quote checkpoint lacks an open position")
            prior = json.loads(state["open_trade_json"])
            trade_id = str(prior.get("trade_id") or "")
            position = db.execute("SELECT status FROM positions WHERE trade_id=?", (trade_id,)).fetchone()
            if not trade_id or not position or position["status"] != "OPEN":
                raise LifecycleConflict("PAPER quote checkpoint position is not open")
            if db.execute(
                "SELECT 1 FROM candles c WHERE c.status='IN_PROGRESS' OR "
                "(c.status='UNRESOLVED' AND NOT EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                "WHERE r.target_kind='CANDLE' AND r.target_id=c.candle_id "
                "AND r.disposition='CONFIRM_NO_EFFECT')) LIMIT 1"
            ).fetchone():
                raise LifecycleConflict("PAPER quote checkpoint has an unfinished candle")
            if bool(open_trade) == bool(closed_trade):
                raise LifecycleConflict("PAPER quote checkpoint requires one position state")
            trade = closed_trade or open_trade
            if trade.get("trade_id") != trade_id or evidence.get("trade_id") != trade_id:
                raise LifecycleConflict("PAPER quote checkpoint identity mismatch")
            if closed_trade:
                if evidence.get("model") != "PAPER_EXIT_TOP_OF_BOOK_V1" or trade.get("status") != "CLOSED":
                    raise LifecycleConflict("PAPER quote close lacks exit evidence")
                db.execute("UPDATE positions SET status='CLOSED',trade_json=?,updated_at=? WHERE trade_id=?",
                           (_json(trade), _utc_now(), trade_id))
                self._append_account_ledger_entries(
                    db, candle_id=state["last_candle_id"], account=account,
                    closed_trades={trade_id: trade}, prior_state=state,
                    source="PAPER quote-driven close; candle ID anchors the prior checkpoint",
                )
                self._event(db, "PAPER_TRADE_CLOSED", trade_id,
                            {"status": "CLOSED", "exit_reason": trade.get("exit_reason", "")})
                self._event(db, "PAPER_EXIT_BOOK_EVIDENCE", trade_id, evidence)
                if evidence.get("exit_request_id"):
                    self._event(db, "PAPER_EXIT_REQUEST_FULFILLED", trade_id,
                                {"request_id": evidence["exit_request_id"],
                                 "exit_reason": evidence.get("exit_reason", "")})
            else:
                if trade.get("status") != "OPEN" or evidence.get("model") != "PAPER_POSITION_QUOTE_V1":
                    raise LifecycleConflict("PAPER quote update changes account or position status")
                from dataclasses import asdict
                from core.risk.account import Account
                from core.risk.account_state import AccountState
                from core.backtesting.accounting import gross_pnl
                try:
                    price = float(evidence["observed_price"])
                    if not math.isfinite(price) or price <= 0:
                        raise ValueError("invalid quote")
                    mark = gross_pnl(prior["direction"], prior["entry"], price, prior["quantity"])
                    expected = Account()
                    expected.state = AccountState(**json.loads(state["account_json"]))
                    expected.update_unrealized(mark)
                    expected.state.free_margin = expected.state.equity - expected.state.used_margin
                except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                    raise LifecycleConflict("PAPER quote mark is invalid") from exc
                if account != asdict(expected.state):
                    raise LifecycleConflict("PAPER quote account mark does not match observed price")
                db.execute("UPDATE positions SET trade_json=?,updated_at=? WHERE trade_id=?",
                           (_json(trade), _utc_now(), trade_id))
                self._event(db, "PAPER_POSITION_QUOTE_CHECKPOINT", trade_id, evidence)
            db.execute("UPDATE paper_state SET account_json=?,open_trade_json=?,updated_at=? WHERE singleton=1",
                       (_json(account), _json(open_trade) if open_trade else None, _utc_now()))
            self._validate_account_ledger(db)

    def record_exit_request(self, *, trade_id, request_id, reason, requested_us):
        if not all(isinstance(value, str) and value.strip()
                   for value in (trade_id, request_id, reason)):
            raise LifecycleConflict("PAPER exit request identity is invalid")
        if isinstance(requested_us, bool) or not isinstance(requested_us, int) or requested_us <= 0:
            raise LifecycleConflict("PAPER exit request timestamp is invalid")
        with self.transaction() as db:
            state = db.execute("SELECT open_trade_json FROM paper_state WHERE singleton=1").fetchone()
            if not state or not state["open_trade_json"]:
                raise LifecycleConflict("PAPER exit request has no open position")
            trade = json.loads(state["open_trade_json"])
            if trade.get("trade_id") != trade_id:
                raise LifecycleConflict("PAPER exit request trade identity mismatch")
            self._event(db, "PAPER_EXIT_REQUESTED", trade_id,
                        {"request_id": request_id, "reason": reason[:80],
                         "requested_us": requested_us})

    def pending_exit_request(self, trade_id):
        with self._lock:
            rows = self._db.execute(
                "SELECT event_type,payload_json FROM lifecycle_events WHERE record_id=? "
                "AND event_type IN ('PAPER_EXIT_REQUESTED','PAPER_EXIT_REQUEST_FULFILLED') "
                "ORDER BY rowid", (str(trade_id),),
            ).fetchall()
            pending = None
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"])
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if row["event_type"] == "PAPER_EXIT_REQUESTED":
                    pending = payload
                elif pending and payload.get("request_id") == pending.get("request_id"):
                    pending = None
            return pending

    @staticmethod
    def _pid_is_alive(pid: int) -> bool:
        """Return false only when the OS confirms that the owner PID is absent."""
        if pid <= 0:
            return False
        if os.name == "nt":
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.WaitForSingleObject.restype = ctypes.c_uint32
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            kernel32.SetLastError(0)
            handle = kernel32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
            if not handle:
                # ERROR_INVALID_PARAMETER means no such process. Access denied
                # or any unknown OS error is treated as alive to fail closed.
                return kernel32.GetLastError() != 87
            try:
                # Only WAIT_OBJECT_0 proves process exit. Timeout and all
                # unexpected OS results fail closed as a live owner.
                return kernel32.WaitForSingleObject(handle, 0) != 0x00000000
            finally:
                kernel32.CloseHandle(handle)
        try:
            os.kill(int(pid), 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return True

    def acquire_writer(self) -> int:
        """Acquire an exclusive durable writer epoch or refuse a live owner."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT epoch,owner_id,owner_pid,lease_expires_at FROM writer_lease WHERE singleton=1"
                ).fetchone()
                if not row:
                    raise LifecycleStoreError("PAPER writer lease record is missing")
                now = datetime.now(timezone.utc)
                expiry = datetime.fromisoformat(row["lease_expires_at"])
                current_owner = str(row["owner_id"] or "")
                current_pid = int(row["owner_pid"] or 0)
                same_owner = current_owner == self._writer_id
                expired = expiry <= now
                owner_dead = bool(current_owner) and not self._pid_is_alive(current_pid)
                if current_owner and not same_owner and not expired and not owner_dead:
                    raise LifecycleWriterBusy("PAPER lifecycle database already has a live writer")
                epoch = int(row["epoch"]) if same_owner else int(row["epoch"]) + 1
                until = (now + timedelta(seconds=self._lease_seconds)).isoformat(timespec="microseconds")
                self._db.execute(
                    "UPDATE writer_lease SET epoch=?,owner_id=?,owner_pid=?,lease_expires_at=? WHERE singleton=1",
                    (epoch, self._writer_id, os.getpid(), until),
                )
                self._db.execute("COMMIT")
                self._writer_epoch = epoch
                return epoch
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _validate_writer_fence(self, db):
        row = db.execute(
            "SELECT epoch,owner_id,owner_pid,lease_expires_at FROM writer_lease WHERE singleton=1"
        ).fetchone()
        if (self._writer_epoch is None or not row
                or int(row["epoch"]) != self._writer_epoch
                or str(row["owner_id"]) != self._writer_id):
            raise LifecycleWriterFenced("PAPER lifecycle writer epoch is stale")
        now = datetime.now(timezone.utc)
        expiry = datetime.fromisoformat(row["lease_expires_at"])
        if expiry <= now:
            # Renew only if this epoch is still the database owner. BEGIN
            # IMMEDIATE makes this renewal atomic with the protected write.
            until = (now + timedelta(seconds=self._lease_seconds)).isoformat(timespec="microseconds")
            db.execute(
                "UPDATE writer_lease SET lease_expires_at=? WHERE singleton=1 AND epoch=? AND owner_id=?",
                (until, self._writer_epoch, self._writer_id),
            )
            if db.execute("SELECT changes()").fetchone()[0] != 1:
                raise LifecycleWriterFenced("PAPER lifecycle writer renewal lost its epoch")

    def release_writer(self):
        """Release only this instance's current epoch; never release a successor."""
        if self._writer_epoch is None or self._db is None:
            return False
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                changed = self._db.execute(
                    "UPDATE writer_lease SET owner_id='',owner_pid=0,lease_expires_at=? "
                    "WHERE singleton=1 AND epoch=? AND owner_id=?",
                    (datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                     self._writer_epoch, self._writer_id),
                ).rowcount
                self._db.execute("COMMIT")
                self._writer_epoch = None
                return bool(changed)
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    @staticmethod
    def _context(db, kind, payload, parent_record_id=None):
        record_id = str(uuid4())
        db.execute(
            "INSERT INTO context_records(record_id,kind,parent_record_id,payload_json,created_at) "
            "VALUES(?,?,?,?,?)",
            (record_id, kind, parent_record_id, _json(payload), _utc_now()),
        )
        return record_id

    @staticmethod
    def _event(db, event_type, record_id, payload):
        db.execute(
            "INSERT INTO lifecycle_events(event_id,event_type,record_id,payload_json,created_at) "
            "VALUES(?,?,?,?,?)",
            (str(uuid4()), event_type, record_id, _json(payload), _utc_now()),
        )

    def create_research_run_context(self, payload: dict) -> str:
        """Store a bounded research-run context separately, without a digest."""
        if not isinstance(payload, dict):
            raise LifecycleStoreError("research-run context must be an object")
        with self.transaction() as db:
            record_id = self._context(db, "BOUNDED_RESEARCH_RUN_CONTEXT", payload)
            self._event(db, "RESEARCH_RUN_CONTEXT_RECORDED", record_id,
                        {"kind": "BOUNDED_RESEARCH_RUN_CONTEXT"})
            return record_id

    def begin_candle(self, *, bar_key: str, policy_state: dict,
                     execution_gate: dict, decision_context: dict,
                     research_run_context_id: str | None = None) -> str:
        """Durably mark work in progress before candidate/order processing."""
        if not all(isinstance(x, dict) for x in
                   (policy_state, execution_gate, decision_context)):
            raise LifecycleStoreError("candle context records must be objects")
        candle_id = str(uuid4())
        with self.transaction() as db:
            active = db.execute(
                "SELECT c.candle_id FROM candles c WHERE c.status='IN_PROGRESS' OR "
                "(c.status='UNRESOLVED' AND NOT EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                "WHERE r.target_kind='CANDLE' AND r.target_id=c.candle_id "
                "AND r.disposition='CONFIRM_NO_EFFECT')) LIMIT 1"
            ).fetchone()
            if active:
                raise LifecycleRecoveryRequired("prior PAPER candle is unresolved")
            policy_id = self._context(db, "TRADING_POLICY_STATE", policy_state)
            gate_id = self._context(db, "EXECUTION_GATE_ATTESTATION", execution_gate,
                                    parent_record_id=policy_id)
            decision_id = self._context(db, "PAPER_DECISION_CONTEXT", decision_context,
                                        parent_record_id=policy_id)
            if research_run_context_id is not None:
                row = db.execute(
                    "SELECT kind FROM context_records WHERE record_id=?",
                    (research_run_context_id,),
                ).fetchone()
                if not row or row["kind"] != "BOUNDED_RESEARCH_RUN_CONTEXT":
                    raise LifecycleConflict("bounded research-run context is missing or invalid")
            db.execute(
                "INSERT INTO candles(candle_id,policy_record_id,gate_record_id,"
                "decision_context_id,research_run_context_id,bar_key,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (candle_id, policy_id, gate_id, decision_id,
                 research_run_context_id, str(bar_key), "IN_PROGRESS", _utc_now()),
            )
            self._event(db, "PAPER_CANDLE_STARTED", candle_id,
                        {"bar_key": str(bar_key)})
        return candle_id

    def begin_order(self, *, candle_id: str, order_id: str, setup_id: str):
        """Record the accepted same-candle fill attempt before simulating it."""
        if not order_id or not setup_id:
            raise LifecycleStoreError("PAPER order requires stable order and setup IDs")
        decision_id = str(uuid4())
        with self.transaction() as db:
            row = db.execute("SELECT status FROM candles WHERE candle_id=?",
                             (candle_id,)).fetchone()
            if not row or row["status"] != "IN_PROGRESS":
                raise LifecycleConflict("order attempt is not inside an active PAPER candle")
            db.execute(
                "INSERT INTO decisions(decision_id,candle_id,setup_id,order_id,status,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (decision_id, candle_id, str(setup_id), str(order_id),
                 "IN_PROGRESS", _utc_now()),
            )
            db.execute("INSERT INTO orders(order_id,decision_id,status) VALUES(?,?,?)",
                       (str(order_id), decision_id, "IN_PROGRESS"))
            self._event(db, "PAPER_ORDER_ATTEMPT_STARTED", decision_id,
                        {"order_id": str(order_id), "setup_id": str(setup_id)})
        return decision_id

    def finish_order(self, *, decision_id: str, status: str, reason: str = "",
                     trade: dict | None = None):
        """Finish a same-candle order as FILLED, REJECTED, or UNRESOLVED."""
        status = str(status).upper()
        if status not in {"FILLED", "REJECTED", "UNRESOLVED"}:
            raise ValueError("invalid PAPER decision terminal status")
        if status == "FILLED" and not isinstance(trade, dict):
            raise LifecycleStoreError("filled PAPER order requires a Trade snapshot")
        if status != "FILLED" and trade is not None:
            raise LifecycleStoreError("non-filled PAPER decision cannot carry a Trade")
        with self.transaction() as db:
            row = db.execute(
                "SELECT d.candle_id,d.order_id,d.status,c.policy_record_id,c.gate_record_id,"
                "c.decision_context_id FROM decisions d JOIN candles c USING(candle_id) "
                "WHERE d.decision_id=?",
                (decision_id,),
            ).fetchone()
            if not row or row["status"] != "IN_PROGRESS":
                raise LifecycleConflict("PAPER order decision is missing or already terminal")
            trade_id = str(trade.get("trade_id") or "") if trade else None
            if status == "FILLED":
                if not trade_id:
                    raise LifecycleStoreError("filled Trade requires a trade ID")
                origin = _opening_origin(trade)
                open_position = db.execute(
                    "SELECT trade_id FROM positions WHERE status='OPEN' LIMIT 1"
                ).fetchone()
                if open_position:
                    raise LifecycleConflict("PAPER simulator already has an open position")
                db.execute(
                    "INSERT INTO positions(trade_id,decision_id,status,policy_record_id,"
                    "gate_record_id,decision_context_id,trade_json,origin_json,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (trade_id, decision_id, "OPEN", row["policy_record_id"],
                     row["gate_record_id"], row["decision_context_id"],
                     _json(trade), _json(origin), _utc_now()),
                )
            db.execute("UPDATE decisions SET status=?,reason=?,trade_id=? WHERE decision_id=?",
                       (status, str(reason), trade_id, decision_id))
            db.execute("UPDATE orders SET status=?,reason=?,trade_id=? WHERE decision_id=?",
                       (status, str(reason), trade_id, decision_id))
            self._event(db, "PAPER_ORDER_" + status, decision_id,
                        {"order_id": row["order_id"], "reason": str(reason),
                         "trade_id": trade_id})
            if status == "UNRESOLVED":
                db.execute("UPDATE candles SET status='UNRESOLVED' WHERE candle_id=?",
                           (row["candle_id"],))

    def finish_candle(self, *, candle_id: str, total_bars: int,
                      account: dict, open_trade: dict | None,
                      closed_trades=(), exit_evidence=None):
        """Atomically commit final paper state and the candle terminal marker."""
        if not isinstance(account, dict):
            raise LifecycleStoreError("PAPER account snapshot must be an object")
        with self.transaction() as db:
            self._validate_account_ledger(db)
            candle = db.execute("SELECT status FROM candles WHERE candle_id=?",
                                (candle_id,)).fetchone()
            if not candle or candle["status"] != "IN_PROGRESS":
                raise LifecycleConflict("PAPER candle is missing or not active")
            unfinished = db.execute(
                "SELECT decision_id FROM decisions WHERE candle_id=? AND status='IN_PROGRESS'",
                (candle_id,),
            ).fetchone()
            if unfinished:
                raise LifecycleRecoveryRequired("PAPER order decision did not reach a terminal result")
            opened = db.execute("SELECT trade_id,decision_id FROM positions WHERE status='OPEN'").fetchall()
            closed_by_id = {
                str(trade.get("trade_id") or ""): trade
                for trade in closed_trades if isinstance(trade, dict)
            }
            if "" in closed_by_id or len(closed_by_id) != len(closed_trades):
                raise LifecycleConflict("closed PAPER trade evidence is missing or duplicated")
            if exit_evidence is not None and (
                not isinstance(exit_evidence, dict)
                or exit_evidence.get("model") != "PAPER_EXIT_TOP_OF_BOOK_V1"
                or exit_evidence.get("trade_id") not in closed_by_id
            ):
                raise LifecycleConflict("PAPER exit quote evidence does not match a closed Trade")
            prior_state = db.execute(
                "SELECT account_json,last_candle_id FROM paper_state WHERE singleton=1"
            ).fetchone()
            if open_trade is not None and closed_by_id:
                raise LifecycleConflict("PAPER candle reports both an open Trade and a closed Trade")
            if open_trade is None:
                if opened:
                    actual = {str(row["trade_id"]) for row in opened}
                    supplied = set(closed_by_id)
                    if actual != supplied:
                        raise LifecycleConflict("PAPER close state lacks matching trade-close evidence")
                    for trade_id, trade in closed_by_id.items():
                        db.execute(
                            "UPDATE positions SET status='CLOSED',trade_json=?,updated_at=? "
                            "WHERE trade_id=? AND status='OPEN'",
                            (_json(trade), _utc_now(), trade_id),
                        )
                        self._event(db, "PAPER_TRADE_CLOSED", trade_id,
                                    {"status": trade.get("status"), "exit_reason": trade.get("exit_reason", "")})
                        if exit_evidence and exit_evidence["trade_id"] == trade_id:
                            self._event(db, "PAPER_EXIT_BOOK_EVIDENCE", trade_id, exit_evidence)
                elif closed_by_id:
                    raise LifecycleConflict("PAPER reported a close without an open persisted position")
            else:
                trade_id = str(open_trade.get("trade_id") or "")
                if len(opened) != 1 or opened[0]["trade_id"] != trade_id:
                    raise LifecycleConflict("PAPER state does not match its open position record")
                db.execute("UPDATE positions SET trade_json=?,updated_at=? WHERE trade_id=? AND status='OPEN'",
                           (_json(open_trade), _utc_now(), trade_id))
            db.execute(
                "INSERT INTO paper_state(singleton,total_bars,account_json,open_trade_json,"
                "last_candle_id,updated_at) VALUES(1,?,?,?,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET total_bars=excluded.total_bars,"
                "account_json=excluded.account_json,open_trade_json=excluded.open_trade_json,"
                "last_candle_id=excluded.last_candle_id,updated_at=excluded.updated_at",
                (int(total_bars), _json(account), _json(open_trade) if open_trade else None,
                 candle_id, _utc_now()),
            )
            db.execute("UPDATE candles SET status='COMPLETED' WHERE candle_id=?",
                       (candle_id,))
            self._append_account_ledger_entries(
                db, candle_id=candle_id, account=account,
                closed_trades=closed_by_id, prior_state=prior_state,
            )
            self._event(db, "PAPER_CANDLE_COMPLETED", candle_id,
                        {"total_bars": int(total_bars)})
            self._validate_account_ledger(db)

    @staticmethod
    def _insert_account_ledger_entry(db, *, entry_type, candle_id, amount,
                                     balance_after, source, trade_id=None):
        amount = float(amount)
        balance_after = float(balance_after)
        if not math.isfinite(amount) or not math.isfinite(balance_after):
            raise LifecycleConflict("PAPER account ledger contains a non-finite amount")
        db.execute(
            "INSERT INTO paper_account_ledger(entry_id,entry_type,candle_id,trade_id,"
            "amount,balance_after,source,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (str(uuid4()), str(entry_type), str(candle_id),
             str(trade_id) if trade_id is not None else None,
             repr(amount), repr(balance_after), str(source), _utc_now()),
        )

    def _append_account_ledger_entries(self, db, *, candle_id, account,
                                       closed_trades, prior_state,
                                       source="closed PAPER Trade net P&L (costs already included)"):
        """Append starting-balance and net close entries in the candle transaction.

        Historical schemas have no reliable account transaction log. Their
        first post-upgrade entry is a labeled balance baseline; no earlier
        trades are invented or backfilled.
        """
        rows = db.execute(
            "SELECT entry_type,balance_after FROM paper_account_ledger ORDER BY sequence"
        ).fetchall()
        if rows:
            current_balance = float(rows[-1]["balance_after"])
        elif prior_state is not None:
            try:
                prior_account = json.loads(prior_state["account_json"])
                current_balance = float(prior_account["balance"])
                prior_candle_id = str(prior_state["last_candle_id"] or "")
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise LifecycleConflict("legacy PAPER account baseline is unavailable") from exc
            if not prior_candle_id or not math.isfinite(current_balance):
                raise LifecycleConflict("legacy PAPER account baseline is invalid")
            self._insert_account_ledger_entry(
                db, entry_type="BASELINE", candle_id=prior_candle_id,
                amount=current_balance, balance_after=current_balance,
                source="pre-ledger persisted PAPER balance; earlier activity not reconstructed",
            )
        else:
            starting = account.get("starting_balance")
            try:
                starting = float(starting)
            except (TypeError, ValueError, OverflowError):
                starting = None
            if (isinstance(account.get("starting_balance"), bool)
                    or starting is None or not math.isfinite(starting)):
                # Older low-level callers can commit a minimal account snapshot.
                # Do not infer starting capital from a final balance or trade.
                return
            current_balance = starting
            if not math.isclose(float(account.get("balance")), current_balance,
                                rel_tol=1e-12, abs_tol=1e-9):
                if not closed_trades:
                    raise LifecycleConflict(
                        "initial PAPER balance differs from the starting balance"
                    )
                # The newly created account may close a trade on its first
                # processed candle. The initial balance is still the explicit
                # account seed; each net result is appended below.
            self._insert_account_ledger_entry(
                db, entry_type="INITIAL_CAPITAL", candle_id=candle_id,
                amount=current_balance, balance_after=current_balance,
                source="PAPER account starting_balance",
            )

        for trade_id, trade in closed_trades.items():
            pnl = trade.get("pnl") if isinstance(trade, dict) else None
            if isinstance(pnl, bool) or pnl is None:
                raise LifecycleConflict("closed PAPER Trade lacks a numeric net P&L")
            try:
                pnl = float(pnl)
            except (TypeError, ValueError, OverflowError) as exc:
                raise LifecycleConflict("closed PAPER Trade net P&L is invalid") from exc
            if not math.isfinite(pnl):
                raise LifecycleConflict("closed PAPER Trade net P&L is non-finite")
            current_balance += pnl
            self._insert_account_ledger_entry(
                db, entry_type="REALIZED_TRADE_PNL", candle_id=candle_id,
                trade_id=trade_id, amount=pnl, balance_after=current_balance,
                source=source,
            )

        final_balance = account.get("balance")
        if isinstance(final_balance, bool) or final_balance is None:
            raise LifecycleConflict("PAPER account snapshot lacks a numeric balance")
        try:
            final_balance = float(final_balance)
        except (TypeError, ValueError, OverflowError) as exc:
            raise LifecycleConflict("PAPER account balance is invalid") from exc
        if not math.isfinite(final_balance):
            raise LifecycleConflict("PAPER account balance is non-finite")
        if rows or prior_state is not None or "starting_balance" in account:
            if not math.isclose(current_balance, final_balance,
                                rel_tol=1e-12, abs_tol=1e-9):
                raise LifecycleConflict(
                    "PAPER account balance change is not reconciled to net closed-trade P&L"
                )

    def _validate_account_ledger(self, db):
        """Reject ledger/history drift without backfilling or correcting it."""
        rows = db.execute(
            "SELECT sequence,entry_type,candle_id,trade_id,amount,balance_after,source "
            "FROM paper_account_ledger ORDER BY sequence"
        ).fetchall()
        state = db.execute(
            "SELECT account_json,last_candle_id FROM paper_state WHERE singleton=1"
        ).fetchone()
        if not rows:
            return "NOT_STARTED" if state is None else "LEGACY_BASELINE_PENDING"
        if state is None:
            raise LifecycleConflict("PAPER account ledger exists without authoritative account state")
        first_type = rows[0]["entry_type"]
        if first_type not in {"INITIAL_CAPITAL", "BASELINE"}:
            raise LifecycleConflict("PAPER account ledger lacks one opening entry")
        if sum(row["entry_type"] in {"INITIAL_CAPITAL", "BASELINE"} for row in rows) != 1:
            raise LifecycleConflict("PAPER account ledger contains conflicting opening entries")
        try:
            previous = float(rows[0]["amount"])
            first_balance = float(rows[0]["balance_after"])
        except (TypeError, ValueError, OverflowError) as exc:
            raise LifecycleConflict("PAPER account opening ledger entry is malformed") from exc
        if (not math.isfinite(previous) or not math.isfinite(first_balance)
                or not math.isclose(previous, first_balance, rel_tol=1e-12, abs_tol=1e-9)):
            raise LifecycleConflict("PAPER account opening ledger entry is inconsistent")
        for index, row in enumerate(rows):
            candle = db.execute(
                "SELECT status FROM candles WHERE candle_id=?", (row["candle_id"],)
            ).fetchone()
            if not candle or candle["status"] != "COMPLETED":
                raise LifecycleConflict("PAPER account ledger references an incomplete candle")
            try:
                amount = float(row["amount"])
                balance_after = float(row["balance_after"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise LifecycleConflict("PAPER account ledger entry is malformed") from exc
            if not math.isfinite(amount) or not math.isfinite(balance_after):
                raise LifecycleConflict("PAPER account ledger contains a non-finite value")
            if index == 0:
                if row["trade_id"] is not None:
                    raise LifecycleConflict("PAPER account opening entry cannot link a Trade")
                previous = balance_after
                continue
            if row["entry_type"] != "REALIZED_TRADE_PNL" or not row["trade_id"]:
                raise LifecycleConflict("PAPER account ledger contains an unsupported entry")
            position = db.execute(
                "SELECT status,trade_json FROM positions WHERE trade_id=?",
                (row["trade_id"],),
            ).fetchone()
            if not position or position["status"] != "CLOSED":
                raise LifecycleConflict("PAPER realized ledger entry lacks a closed Trade")
            try:
                trade = json.loads(position["trade_json"])
                if isinstance(trade.get("pnl"), bool):
                    raise TypeError("boolean Trade P&L")
                trade_pnl = float(trade["pnl"])
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise LifecycleConflict("PAPER ledger Trade P&L is unavailable") from exc
            if (not math.isfinite(trade_pnl)
                    or not math.isclose(amount, trade_pnl, rel_tol=1e-12, abs_tol=1e-9)
                    or not math.isclose(previous + amount, balance_after,
                                        rel_tol=1e-12, abs_tol=1e-9)):
                raise LifecycleConflict("PAPER realized ledger entry conflicts with its Trade")
            previous = balance_after
        try:
            current_account = json.loads(state["account_json"])
            if isinstance(current_account.get("balance"), bool):
                raise TypeError("boolean PAPER account balance")
            if isinstance(current_account.get("starting_balance"), bool):
                raise TypeError("boolean PAPER starting balance")
            current_balance = float(current_account["balance"])
            opening_balance = float(current_account.get("starting_balance", previous))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise LifecycleConflict("PAPER account ledger cannot validate current account state") from exc
        if (not math.isfinite(current_balance)
                or not math.isclose(previous, current_balance,
                                    rel_tol=1e-12, abs_tol=1e-9)):
            raise LifecycleConflict("PAPER account balance disagrees with its ledger")
        if (first_type == "INITIAL_CAPITAL"
                and not math.isclose(float(rows[0]["amount"]), opening_balance,
                                     rel_tol=1e-12, abs_tol=1e-9)):
            raise LifecycleConflict("PAPER opening capital disagrees with account starting balance")
        return ("COMPLETE_FROM_INITIAL_CAPITAL" if first_type == "INITIAL_CAPITAL"
                else "PARTIAL_FROM_MIGRATION_BASELINE")

    def account_ledger_snapshot(self, *, limit=200):
        """Return bounded, read-only realized-capital entries for this instrument."""
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("PAPER account ledger limit must be an integer")
        limit = max(1, min(limit, 500))
        with self._lock:
            self._integrity_check()
            coverage = self._validate_account_ledger(self._db)
            count = int(self._db.execute(
                "SELECT count(*) FROM paper_account_ledger"
            ).fetchone()[0])
            state = self._db.execute(
                "SELECT account_json FROM paper_state WHERE singleton=1"
            ).fetchone()
            current_balance = None
            if state is not None:
                try:
                    current_balance = float(json.loads(state["account_json"])["balance"])
                except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise LifecycleConflict("PAPER account balance snapshot is malformed") from exc
            selected = self._db.execute(
                "SELECT sequence,entry_id,entry_type,candle_id,trade_id,amount,"
                "balance_after,source,created_at FROM paper_account_ledger "
                "ORDER BY sequence DESC LIMIT ?", (limit,),
            ).fetchall()
            entries = []
            for row in reversed(selected):
                entries.append({
                    "sequence": int(row["sequence"]),
                    "entry_id": str(row["entry_id"]),
                    "entry_type": str(row["entry_type"]),
                    "candle_id": str(row["candle_id"]),
                    "trade_id": row["trade_id"],
                    "amount": float(row["amount"]),
                    "balance_after": float(row["balance_after"]),
                    "source": str(row["source"]),
                    "created_at": str(row["created_at"]),
                })
            ledger_balance = entries[-1]["balance_after"] if entries else None
            quote_rows = self._db.execute(
                "SELECT rowid AS sequence,payload_json FROM lifecycle_events "
                "WHERE event_type IN ('PAPER_POSITION_QUOTE_CHECKPOINT','PAPER_EXIT_BOOK_EVIDENCE') "
                "ORDER BY rowid DESC LIMIT ?", (limit,),
            ).fetchall()
            equity_observations = []
            for row in reversed(quote_rows):
                try:
                    quote = json.loads(row["payload_json"])
                    equity, balance, unrealized = (float(quote[key]) for key in
                        ("account_equity", "account_balance", "unrealized_pnl"))
                    observed = int(quote["observed_us"])
                    if (observed <= 0 or not all(math.isfinite(x) for x in (equity, balance, unrealized))
                            or not math.isclose(equity, balance + unrealized, rel_tol=1e-12, abs_tol=1e-9)):
                        continue
                    equity_observations.append({"sequence": int(row["sequence"]),
                        "observed_us": observed, "equity": equity, "balance": balance,
                        "unrealized_pnl": unrealized})
                except (KeyError, TypeError, ValueError, ArithmeticError):
                    continue
            return {
                "availability": "AVAILABLE" if entries else "LIMITED",
                "coverage_status": coverage,
                "entry_count": count,
                "entries": entries,
                "has_older_entries": count > len(entries),
                "current_balance": current_balance,
                "ledger_balance": ledger_balance,
                "balance_reconciled": bool(
                    ledger_balance is not None and current_balance is not None
                    and math.isclose(ledger_balance, current_balance,
                                     rel_tol=1e-12, abs_tol=1e-9)
                ),
                "scope": "PER_INSTRUMENT_PAPER_ACCOUNT",
                "unrealized_pnl_included": False,
                "equity_observations": equity_observations,
                "equity_observation_scope": "BOUNDED_QUOTE_CHECKPOINTS_ONLY",
                "limitations": [
                    "Realized close entries use Trade.pnl, which already includes recorded costs.",
                    "No deposit, withdrawal, reservation, or cross-instrument ledger is implemented.",
                    "Pre-upgrade activity is not reconstructed; a migration baseline is labeled partial.",
                    "SQLite consistency is not cryptographic tamper resistance or power-loss proof.",
                ],
            }

    def account_ledger_page(self, *, before_sequence, limit=200):
        """Return an older, integrity-checked page of this instrument's ledger."""
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ValueError("PAPER account ledger page limit must be an integer")
        if isinstance(before_sequence, bool) or not isinstance(before_sequence, int):
            raise ValueError("PAPER account ledger cursor must be an integer")
        if before_sequence <= 1:
            raise ValueError("PAPER account ledger cursor must be greater than one")
        limit = max(1, min(limit, 200))
        with self._lock:
            self._integrity_check()
            coverage = self._validate_account_ledger(self._db)
            total = int(self._db.execute(
                "SELECT count(*) FROM paper_account_ledger"
            ).fetchone()[0])
            selected = self._db.execute(
                "SELECT sequence,entry_id,entry_type,candle_id,trade_id,amount,"
                "balance_after,source,created_at FROM paper_account_ledger "
                "WHERE sequence < ? ORDER BY sequence DESC LIMIT ?",
                (before_sequence, limit),
            ).fetchall()
            entries = [{
                "sequence": int(row["sequence"]),
                "entry_id": str(row["entry_id"]),
                "entry_type": str(row["entry_type"]),
                "candle_id": str(row["candle_id"]),
                "trade_id": row["trade_id"],
                "amount": float(row["amount"]),
                "balance_after": float(row["balance_after"]),
                "source": str(row["source"]),
                "created_at": str(row["created_at"]),
            } for row in reversed(selected)]
            older_count = 0
            if entries:
                older_count = int(self._db.execute(
                    "SELECT count(*) FROM paper_account_ledger WHERE sequence < ?",
                    (entries[0]["sequence"],),
                ).fetchone()[0])
            return {
                "availability": "AVAILABLE" if entries else "LIMITED",
                "coverage_status": coverage,
                "entry_count": total,
                "entries": entries,
                "has_older_entries": older_count > 0,
                "next_before_sequence": (
                    entries[0]["sequence"] if older_count > 0 else None
                ),
            }

    def mark_candle_unresolved(self, *, candle_id: str, reason: str):
        """Persist an ambiguous candle outcome that must not be replayed."""
        with self.transaction() as db:
            row = db.execute("SELECT status FROM candles WHERE candle_id=?",
                             (candle_id,)).fetchone()
            if not row or row["status"] != "IN_PROGRESS":
                raise LifecycleConflict("cannot mark missing or terminal candle unresolved")
            db.execute("UPDATE candles SET status='UNRESOLVED' WHERE candle_id=?",
                       (candle_id,))
            self._event(db, "PAPER_CANDLE_UNRESOLVED", candle_id,
                        {"reason": str(reason)})

    def resolve_candle_no_effect(self, *, candle_id: str, reason: str,
                                 evidence_references, operator_id: str,
                                 operator_role: str, runtime_state):
        """Record a human-confirmed no-effect disposition without changing economics.

        The caller must obtain the principal from the configured operator-auth
        service. This store method independently proves that no durable Trade,
        position, account-ledger entry, or paper-state update exists for the
        unresolved candle before it appends the resolution.
        """
        candle_id = str(candle_id or "").strip()
        reason = str(reason or "").strip()
        operator_id = str(operator_id or "").strip()
        operator_role = str(operator_role or "").strip()
        if not candle_id or not reason or not operator_id or not operator_role:
            raise LifecycleStoreError("resolution identity, reason, and candle are required")
        if len(reason) > 2000:
            raise LifecycleStoreError("resolution reason is too long")
        if (not isinstance(evidence_references, (list, tuple)) or
                not evidence_references or len(evidence_references) > 50):
            raise LifecycleStoreError("one to fifty evidence references are required")
        refs = []
        for item in evidence_references:
            if not isinstance(item, str) or not item.strip() or len(item.strip()) > 500:
                raise LifecycleStoreError("evidence references must be non-empty strings")
            refs.append(item.strip())
        if len(set(refs)) != len(refs):
            raise LifecycleStoreError("duplicate evidence references are not allowed")
        if (not isinstance(runtime_state, dict) or
                set(runtime_state) != {"account", "trade"} or
                not isinstance(runtime_state.get("account"), dict)):
            raise LifecycleConflict("current in-memory PAPER state is unavailable")
        with self.transaction() as db:
            candle = db.execute(
                "SELECT candle_id,status FROM candles WHERE candle_id=?", (candle_id,)
            ).fetchone()
            if not candle or candle["status"] != "UNRESOLVED":
                raise LifecycleConflict("only an existing unresolved candle can be resolved")
            if db.execute(
                    "SELECT 1 FROM lifecycle_resolutions WHERE target_kind='CANDLE' AND target_id=?",
                    (candle_id,)).fetchone():
                raise LifecycleConflict("unresolved candle already has a resolution record")
            state = db.execute(
                "SELECT last_candle_id,account_json,open_trade_json FROM paper_state WHERE singleton=1"
            ).fetchone()
            if not state:
                raise LifecycleConflict("no completed PAPER checkpoint proves the prior state")
            if state["last_candle_id"] == candle_id:
                raise LifecycleConflict("unresolved candle is already referenced by PAPER state")
            persisted_account = json.loads(state["account_json"])
            persisted_trade = json.loads(state["open_trade_json"]) if state["open_trade_json"] else None
            if (runtime_state["account"] != persisted_account or
                    runtime_state["trade"] != persisted_trade):
                raise LifecycleConflict(
                    "current in-memory account/Trade conflicts with the last persisted checkpoint"
                )
            decisions = db.execute(
                "SELECT d.decision_id,d.status AS decision_status,d.trade_id AS decision_trade_id,"
                "o.order_id,o.status AS order_status,o.trade_id AS order_trade_id "
                "FROM decisions d LEFT JOIN orders o ON o.decision_id=d.decision_id "
                "WHERE d.candle_id=?", (candle_id,)
            ).fetchall()
            if any(not row["order_id"] or row["decision_status"] != row["order_status"]
                   or row["decision_status"] not in {"REJECTED", "UNRESOLVED"}
                   or row["decision_trade_id"] not in (None, "")
                   or row["order_trade_id"] not in (None, "") for row in decisions):
                raise LifecycleConflict(
                    "candle has an in-progress, filled, or conflicting order outcome"
                )
            if db.execute(
                    "SELECT 1 FROM positions p JOIN decisions d USING(decision_id) "
                    "WHERE d.candle_id=? LIMIT 1", (candle_id,)).fetchone():
                raise LifecycleConflict("durable Trade/position effect exists for unresolved candle")
            if db.execute(
                    "SELECT 1 FROM paper_account_ledger WHERE candle_id=? LIMIT 1",
                    (candle_id,)).fetchone():
                raise LifecycleConflict("durable account-ledger effect exists for unresolved candle")
            now = _utc_now()
            resolution_id = str(uuid4())
            original = {
                "candle_id": candle_id,
                "candle_status": "UNRESOLVED",
                "decisions": [{
                    "decision_id": row["decision_id"],
                    "order_id": row["order_id"],
                    "decision_status": row["decision_status"],
                    "order_status": row["order_status"],
                    "decision_trade_id": row["decision_trade_id"],
                    "order_trade_id": row["order_trade_id"],
                } for row in decisions],
            }
            db.execute(
                "INSERT INTO lifecycle_resolutions(resolution_id,target_kind,target_id,"
                "disposition,original_state_json,reason,evidence_references_json,operator_id,"
                "operator_role,resolved_at,resulting_state) "
                "VALUES(?, 'CANDLE', ?, 'CONFIRM_NO_EFFECT', ?, ?, ?, ?, ?, ?, 'RESOLVED_NO_EFFECT')",
                (resolution_id, candle_id, _json(original), reason, _json(refs),
                 operator_id, operator_role, now),
            )
            self._event(db, "PAPER_CANDLE_RESOLVED_NO_EFFECT", candle_id, {
                "resolution_id": resolution_id,
                "disposition": "CONFIRM_NO_EFFECT",
                "operator_id": operator_id,
                "operator_role": operator_role,
                "reason": reason,
                "evidence_references": refs,
                "original_state": original,
                "resulting_state": "RESOLVED_NO_EFFECT",
            })
            return {
                "resolution_id": resolution_id,
                "target_kind": "CANDLE",
                "target_id": candle_id,
                "disposition": "CONFIRM_NO_EFFECT",
                "operator_id": operator_id,
                "operator_role": operator_role,
                "resolved_at": now,
                "resulting_state": "RESOLVED_NO_EFFECT",
            }

    def resolution_checkpoint(self):
        """Return a detached last-committed account/Trade checkpoint for comparison."""
        with self._lock:
            row = self._db.execute(
                "SELECT total_bars,last_candle_id,account_json,open_trade_json "
                "FROM paper_state WHERE singleton=1"
            ).fetchone()
            if not row:
                return None
            return {
                "total_bars": int(row["total_bars"]),
                "last_candle_id": row["last_candle_id"],
                "account": json.loads(row["account_json"]),
                "trade": json.loads(row["open_trade_json"]) if row["open_trade_json"] else None,
            }

    def load_state(self) -> dict | None:
        """Return state only if integrity and recovery predicates hold."""
        with self._lock:
            self._integrity_check()
            incomplete = self._db.execute(
                "SELECT c.candle_id,c.status FROM candles c WHERE c.status='IN_PROGRESS' OR "
                "(c.status='UNRESOLVED' AND NOT EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                "WHERE r.target_kind='CANDLE' AND r.target_id=c.candle_id "
                "AND r.disposition='CONFIRM_NO_EFFECT')) LIMIT 1"
            ).fetchone()
            if incomplete:
                raise LifecycleRecoveryRequired(
                    "PAPER restart has an incomplete or unresolved candle; operator resolution required"
                )
            pending = self._db.execute(
                "SELECT d.decision_id FROM decisions d WHERE d.status='IN_PROGRESS' OR "
                "(d.status='UNRESOLVED' AND NOT EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                "WHERE r.target_kind='CANDLE' AND r.target_id=d.candle_id "
                "AND r.disposition='CONFIRM_NO_EFFECT')) LIMIT 1"
            ).fetchone()
            if pending:
                raise LifecycleRecoveryRequired(
                    "PAPER restart has an incomplete or unresolved order; automatic retry is forbidden"
                )
            self._validate_lifecycle_ledger()
            row = self._db.execute("SELECT * FROM paper_state WHERE singleton=1").fetchone()
            if not row:
                lifecycle_rows = self._db.execute(
                    "SELECT (SELECT count(*) FROM candles c WHERE NOT "
                    "(c.status='UNRESOLVED' AND EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                    "WHERE r.target_kind='CANDLE' AND r.target_id=c.candle_id)) ) + "
                    "(SELECT count(*) FROM decisions d WHERE NOT "
                    "(d.status='UNRESOLVED' AND EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                    "WHERE r.target_kind='CANDLE' AND r.target_id=d.candle_id)) ) + "
                    "(SELECT count(*) FROM orders o JOIN decisions d USING(decision_id) WHERE NOT "
                    "(o.status='UNRESOLVED' AND EXISTS (SELECT 1 FROM lifecycle_resolutions r "
                    "WHERE r.target_kind='CANDLE' AND r.target_id=d.candle_id)) ) + "
                    "(SELECT count(*) FROM positions)"
                ).fetchone()[0]
                if lifecycle_rows:
                    raise LifecycleConflict(
                        "PAPER lifecycle history exists without authoritative PAPER state"
                    )
                return None
            last_candle = self._db.execute(
                "SELECT status FROM candles WHERE candle_id=?", (row["last_candle_id"],)
            ).fetchone()
            if not last_candle or last_candle["status"] != "COMPLETED":
                raise LifecycleConflict("authoritative PAPER state references an incomplete candle")
            all_positions = self._db.execute("SELECT * FROM positions").fetchall()
            for position_row in all_positions:
                lifecycle = self._db.execute(
                    "SELECT d.status AS decision_status,d.trade_id AS decision_trade_id,"
                    "d.setup_id,o.status AS order_status,o.order_id AS linked_order_id,"
                    "o.trade_id AS order_trade_id,"
                    "c.status AS candle_status,c.policy_record_id,c.gate_record_id,"
                    "c.decision_context_id FROM decisions d "
                    "JOIN orders o USING(decision_id) JOIN candles c USING(candle_id) "
                    "WHERE d.decision_id=?",
                    (position_row["decision_id"],),
                ).fetchone()
                snapshot = json.loads(position_row["trade_json"])
                expected_status = "OPEN" if position_row["status"] == "OPEN" else "CLOSED"
                if (not lifecycle or lifecycle["decision_status"] != "FILLED" or
                        lifecycle["order_status"] != "FILLED" or
                        lifecycle["candle_status"] != "COMPLETED" or
                        lifecycle["decision_trade_id"] != position_row["trade_id"] or
                        lifecycle["order_trade_id"] != position_row["trade_id"] or
                        snapshot.get("setup_id") != lifecycle["setup_id"] or
                        snapshot.get("order_id") != lifecycle["linked_order_id"] or
                        lifecycle["policy_record_id"] != position_row["policy_record_id"] or
                        lifecycle["gate_record_id"] != position_row["gate_record_id"] or
                        lifecycle["decision_context_id"] != position_row["decision_context_id"] or
                        snapshot.get("trade_id") != position_row["trade_id"] or
                        snapshot.get("status") != expected_status):
                    raise LifecycleConflict("persisted PAPER lifecycle records are inconsistent")
                refs = self._db.execute(
                    "SELECT record_id,kind,archived,payload_json FROM context_records "
                    "WHERE record_id IN (?,?,?)",
                    (position_row["policy_record_id"], position_row["gate_record_id"],
                     position_row["decision_context_id"]),
                ).fetchall()
                if len(refs) != 3 or {item["kind"] for item in refs} != {
                    "TRADING_POLICY_STATE", "EXECUTION_GATE_ATTESTATION",
                    "PAPER_DECISION_CONTEXT",
                }:
                    raise LifecycleConflict("persisted PAPER context references are incomplete")
                if (position_row["status"] == "OPEN" and
                        any(item["archived"] for item in refs)):
                    raise LifecycleConflict("active PAPER Trade references archived context")
                policy_ref = next(item for item in refs if item["kind"] == "TRADING_POLICY_STATE")
                policy_payload = json.loads(policy_ref["payload_json"])
                if policy_payload.get("capture_id") != snapshot.get("policy_capture_id"):
                    raise LifecycleConflict("persisted Trade policy capture reference is mismatched")
                if (policy_payload.get("strategy_id") != snapshot.get("strategy_id")
                        or not policy_payload.get("strategy_id")):
                    raise LifecycleConflict("persisted Trade strategy policy reference is mismatched")
                for version_field in ("strategy_version", "policy_version", "metadata_version"):
                    if (policy_payload.get(version_field) is None
                            or snapshot.get(version_field) != policy_payload.get(version_field)):
                        raise LifecycleConflict(
                            "persisted Trade %s is missing or mismatched" % version_field
                        )
                try:
                    from core.setup.strategy_key import validate_strategy_id
                    validate_strategy_id(policy_payload.get("strategy_id"))
                except (TypeError, ValueError) as exc:
                    raise LifecycleConflict(
                        "persisted Trade strategy identity is malformed"
                    ) from exc
                from core.risk.trading_policy import TradingPolicyManager
                if (TradingPolicyManager._key(policy_payload.get("symbol")) !=
                        TradingPolicyManager._key(snapshot.get("symbol"))):
                    raise LifecycleConflict("persisted Trade symbol conflicts with its policy context")
                values = policy_payload.get("values")
                if not isinstance(values, dict):
                    raise LifecycleConflict("persisted TradingPolicy values are unavailable")
                try:
                    from core.risk.trading_policy import TradingPolicy
                    TradingPolicy(**values).validate()
                except Exception as exc:
                    raise LifecycleConflict("persisted TradingPolicy values are invalid") from exc
            open_rows = self._db.execute(
                "SELECT * FROM positions WHERE status='OPEN'"
            ).fetchall()
            trade = json.loads(row["open_trade_json"]) if row["open_trade_json"] else None
            if trade is None and open_rows:
                raise LifecycleConflict("open position record conflicts with empty PAPER state")
            if trade is not None:
                if len(open_rows) != 1:
                    raise LifecycleConflict("open PAPER Trade is not uniquely represented")
                position = open_rows[0]
                if position["trade_id"] != str(trade.get("trade_id") or ""):
                    raise LifecycleConflict("PAPER Trade ID conflicts across persisted records")
                if json.loads(position["trade_json"]) != trade:
                    raise LifecycleConflict("PAPER Trade snapshots conflict")
            return {
                "total_bars": int(row["total_bars"]),
                "account": json.loads(row["account_json"]),
                "trade": trade,
                "closed_trades": [
                    json.loads(position["trade_json"])
                    for position in self._db.execute(
                        "SELECT trade_json FROM positions WHERE status='CLOSED' "
                        "ORDER BY updated_at, trade_id"
                    ).fetchall()
                ],
                "last_candle_id": row["last_candle_id"],
            }

    def diagnostics_snapshot(self, *, event_limit: int = 200) -> dict:
        """Return detached, non-economic lifecycle diagnostics for monitoring.

        This read deliberately does not call ``load_state``: unresolved and
        inconsistent records must remain visible even when normal recovery is
        blocked. No record payload containing policy/account/trade economics
        is returned; only allowlisted identifiers and lifecycle metadata are.
        """
        if isinstance(event_limit, bool) or not isinstance(event_limit, int):
            raise ValueError("event_limit must be an integer")
        event_limit = max(1, min(event_limit, 500))
        with self._lock:
            quick_check = self._db.execute("PRAGMA quick_check").fetchone()
            db_health = str(quick_check[0]) if quick_check else "UNKNOWN"
            schema_version = int(self._db.execute("PRAGMA user_version").fetchone()[0])
            unresolved_candles = [dict(row) for row in self._db.execute(
                "SELECT c.candle_id,c.status,c.bar_key,c.created_at,"
                "r.resolution_id,r.disposition,r.resulting_state,r.operator_id,"
                "r.operator_role,r.resolved_at FROM candles c LEFT JOIN lifecycle_resolutions r "
                "ON r.target_kind='CANDLE' AND r.target_id=c.candle_id "
                "WHERE c.status='UNRESOLVED' ORDER BY c.created_at"
            ).fetchall()]
            unresolved_orders = [dict(row) for row in self._db.execute(
                "SELECT o.order_id,o.status,o.reason,o.trade_id,d.candle_id,"
                "r.resulting_state AS candle_resolution_state FROM orders o "
                "LEFT JOIN decisions d ON d.decision_id=o.decision_id "
                "LEFT JOIN lifecycle_resolutions r ON r.target_kind='CANDLE' "
                "AND r.target_id=d.candle_id WHERE o.status='UNRESOLVED' ORDER BY o.rowid"
            ).fetchall()]
            for item in unresolved_orders:
                item["reason"] = _SECRET_VALUE.sub(
                    r"\1\2[REDACTED]", str(item.get("reason", ""))[:240]
                )
            rejections = [dict(row) for row in self._db.execute(
                "SELECT order_id,status,reason,trade_id FROM orders "
                "WHERE status='REJECTED' ORDER BY rowid DESC LIMIT ?", (event_limit,)
            ).fetchall()]
            for item in rejections:
                item["reason"] = _SECRET_VALUE.sub(
                    r"\1\2[REDACTED]", str(item.get("reason", ""))[:240]
                )
            order_history = [dict(row) for row in self._db.execute(
                "SELECT o.order_id,o.status,o.reason,o.trade_id,d.setup_id,"
                "d.candle_id,d.created_at FROM orders o "
                "LEFT JOIN decisions d ON d.decision_id=o.decision_id "
                "ORDER BY COALESCE(d.created_at,'') DESC,o.rowid DESC LIMIT ?",
                (event_limit,),
            ).fetchall()]
            for item in order_history:
                item["reason"] = _SECRET_VALUE.sub(
                    r"\1\2[REDACTED]", str(item.get("reason", ""))[:240]
                )
            events = []
            for row in self._db.execute(
                "SELECT sequence,event_id,event_type,record_id,payload_json,created_at "
                "FROM lifecycle_events ORDER BY sequence DESC LIMIT ?", (event_limit,)
            ).fetchall():
                try:
                    payload = json.loads(row["payload_json"])
                except (TypeError, ValueError):
                    payload = None
                if isinstance(payload, dict):
                    payload = {key: payload[key] for key in
                               ("reason", "order_id", "trade_id", "status", "bar_key",
                                "resolution_id", "disposition", "operator_id",
                                "operator_role", "evidence_references", "original_state",
                                "resulting_state")
                               if key in payload}
                    if isinstance(payload.get("reason"), str):
                        payload["reason"] = _SECRET_VALUE.sub(
                            r"\1\2[REDACTED]", payload["reason"][:240]
                        )
                else:
                    payload = None
                events.append({
                    "sequence": int(row["sequence"]),
                    "event_id": str(row["event_id"]),
                    "event_type": str(row["event_type"]),
                    "record_id": str(row["record_id"]),
                    "payload": payload,
                    "created_at": str(row["created_at"]),
                })
            lease = self._db.execute(
                "SELECT epoch,owner_id,owner_pid,lease_expires_at "
                "FROM writer_lease WHERE singleton=1"
            ).fetchone()
            return {
                "database_health": db_health,
                "schema_version": schema_version,
                "unresolved_candles": unresolved_candles,
                "unresolved_orders": unresolved_orders,
                "rejections": rejections,
                "order_history": list(reversed(order_history)),
                "events": list(reversed(events)),
                "writer_lease": ({
                    "epoch": int(lease["epoch"]),
                    "owner_process_present": bool(int(lease["owner_pid"])),
                    "lease_expires_at": str(lease["lease_expires_at"]),
                    "held": bool(str(lease["owner_id"] or "")),
                } if lease else None),
            }

    def _validate_lifecycle_ledger(self):
        """Validate every persisted lifecycle relationship before recovery.

        This deliberately reports conflicts without repairing or rewriting
        records. SQLite foreign-key checks catch missing referenced rows;
        these checks cover the state-machine and one-to-one relationships
        that are not encoded by the schema constraints.
        """
        context_rows = self._db.execute(
            "SELECT record_id,kind,parent_record_id,payload_json FROM context_records"
        ).fetchall()
        contexts = {}
        for item in context_rows:
            try:
                payload = json.loads(item["payload_json"])
            except (TypeError, ValueError) as exc:
                raise LifecycleConflict("PAPER context payload is malformed") from exc
            if not isinstance(payload, dict):
                raise LifecycleConflict("PAPER context payload must be an object")
            contexts[item["record_id"]] = {
                "kind": item["kind"],
                "parent_record_id": item["parent_record_id"],
                "payload": payload,
            }

        candles = self._db.execute("SELECT * FROM candles").fetchall()
        candles_by_id = {}
        for candle in candles:
            if candle["status"] not in {"IN_PROGRESS", "COMPLETED", "UNRESOLVED"}:
                raise LifecycleConflict("PAPER candle has an unsupported status")
            policy = contexts.get(candle["policy_record_id"])
            gate = contexts.get(candle["gate_record_id"])
            decision_context = contexts.get(candle["decision_context_id"])
            if (not policy or policy["kind"] != "TRADING_POLICY_STATE" or
                    policy["parent_record_id"] is not None or
                    not gate or gate["kind"] != "EXECUTION_GATE_ATTESTATION" or
                    gate["parent_record_id"] != candle["policy_record_id"] or
                    not decision_context or
                    decision_context["kind"] != "PAPER_DECISION_CONTEXT" or
                    decision_context["parent_record_id"] != candle["policy_record_id"]):
                raise LifecycleConflict("PAPER candle context references are missing or incompatible")
            research_id = candle["research_run_context_id"]
            if research_id is not None:
                research_context = contexts.get(research_id)
                if (not research_context or
                        research_context["kind"] != "BOUNDED_RESEARCH_RUN_CONTEXT"):
                    raise LifecycleConflict("PAPER research-run context reference is incompatible")
            candles_by_id[candle["candle_id"]] = candle

        positions = self._db.execute("SELECT * FROM positions").fetchall()
        positions_by_decision = {}
        for position in positions:
            if position["status"] not in {"OPEN", "CLOSED"}:
                raise LifecycleConflict("PAPER position has an unsupported status")
            if position["decision_id"] in positions_by_decision:
                raise LifecycleConflict("PAPER decision has duplicate position records")
            try:
                snapshot = json.loads(position["trade_json"])
            except (TypeError, ValueError) as exc:
                raise LifecycleConflict("PAPER position Trade snapshot is malformed") from exc
            if not isinstance(snapshot, dict):
                raise LifecycleConflict("PAPER position Trade snapshot must be an object")
            raw_origin = position["origin_json"]
            if not raw_origin:
                raise LifecycleConflict(
                    "legacy PAPER position lacks a trustworthy opening baseline; operator review required"
                )
            try:
                origin = json.loads(raw_origin)
            except (TypeError, ValueError) as exc:
                raise LifecycleConflict("PAPER opening baseline is malformed") from exc
            if (not isinstance(origin, dict) or origin.get("version") != 1 or
                    not isinstance(origin.get("fields"), dict) or
                    set(origin["fields"]) != set(_ORIGIN_FIELDS)):
                raise LifecycleConflict("PAPER opening baseline schema is unsupported")
            if any(snapshot.get(key) != origin["fields"][key] for key in _ORIGIN_FIELDS):
                raise LifecycleConflict("PAPER Trade origin or opening baseline was modified")
            positions_by_decision[position["decision_id"]] = (position, snapshot)

        decisions = self._db.execute(
            "SELECT d.*,o.order_id AS linked_order_id,o.status AS order_status,"
            "o.trade_id AS order_trade_id,c.candle_id AS linked_candle_id,"
            "c.status AS candle_status,c.policy_record_id,c.gate_record_id,"
            "c.decision_context_id FROM decisions d "
            "LEFT JOIN orders o ON o.decision_id=d.decision_id "
            "LEFT JOIN candles c ON c.candle_id=d.candle_id"
        ).fetchall()
        decisions_by_id = {}
        for decision in decisions:
            decision_id = decision["decision_id"]
            if decision_id in decisions_by_id:
                raise LifecycleConflict("PAPER decision identity is duplicated")
            decisions_by_id[decision_id] = decision
            if (not decision["linked_order_id"] or
                    decision["linked_order_id"] != decision["order_id"]):
                raise LifecycleConflict("PAPER decision/order relationship is missing or inconsistent")
            resolved_no_effect = bool(decision["linked_candle_id"] and
                decision["candle_status"] == "UNRESOLVED" and self._db.execute(
                    "SELECT 1 FROM lifecycle_resolutions WHERE target_kind='CANDLE' "
                    "AND target_id=? AND disposition='CONFIRM_NO_EFFECT'",
                    (decision["linked_candle_id"],)).fetchone())
            if (not decision["linked_candle_id"] or
                    (decision["candle_status"] != "COMPLETED" and not resolved_no_effect)):
                raise LifecycleConflict("PAPER decision references a missing or incomplete candle")
            status = decision["status"]
            if resolved_no_effect and status == "UNRESOLVED":
                position_entry = positions_by_decision.get(decision_id)
                if (decision["order_status"] != "UNRESOLVED" or
                        decision["trade_id"] not in (None, "") or
                        decision["order_trade_id"] not in (None, "") or
                        position_entry is not None):
                    raise LifecycleConflict("resolved no-effect decision has economic or conflicting evidence")
                continue
            if status not in {"FILLED", "REJECTED"} or decision["order_status"] != status:
                raise LifecycleConflict("PAPER decision/order terminal states disagree")

            position_entry = positions_by_decision.get(decision_id)
            if status == "REJECTED":
                if (decision["trade_id"] not in (None, "") or
                        decision["order_trade_id"] not in (None, "") or
                        position_entry is not None):
                    raise LifecycleConflict("rejected PAPER order has fill or position evidence")
                continue

            trade_id = str(decision["trade_id"] or "")
            if (not trade_id or decision["order_trade_id"] != trade_id or
                    position_entry is None):
                raise LifecycleConflict("filled PAPER order lacks matching Trade/position evidence")
            position, snapshot = position_entry
            expected_position_status = "OPEN" if position["status"] == "OPEN" else "CLOSED"
            if (position["trade_id"] != trade_id or
                    snapshot.get("trade_id") != trade_id or
                    snapshot.get("status") != expected_position_status or
                    snapshot.get("order_id") != decision["order_id"] or
                    snapshot.get("setup_id") != decision["setup_id"] or
                    position["policy_record_id"] != decision["policy_record_id"] or
                    position["gate_record_id"] != decision["gate_record_id"] or
                    position["decision_context_id"] != decision["decision_context_id"]):
                raise LifecycleConflict("PAPER filled Trade does not match its decision/position context")
            policy = contexts.get(position["policy_record_id"])
            if (not policy or
                    policy["payload"].get("capture_id") != snapshot.get("policy_capture_id")):
                raise LifecycleConflict("PAPER Trade policy capture does not match its context")

        orders = self._db.execute(
            "SELECT o.order_id,o.decision_id,o.status,o.trade_id,"
            "d.decision_id AS linked_decision_id,d.order_id AS decision_order_id "
            "FROM orders o LEFT JOIN decisions d ON d.decision_id=o.decision_id"
        ).fetchall()
        for order in orders:
            if (not order["linked_decision_id"] or
                    order["decision_order_id"] != order["order_id"] or
                    order["decision_id"] not in decisions_by_id):
                raise LifecycleConflict("PAPER order is orphaned or linked to a different decision")
            if order["status"] not in {"IN_PROGRESS", "FILLED", "REJECTED", "UNRESOLVED"}:
                raise LifecycleConflict("PAPER order has an unsupported status")

        for decision_id in positions_by_decision:
            decision = decisions_by_id.get(decision_id)
            if not decision or decision["status"] != "FILLED":
                raise LifecycleConflict("PAPER Trade/position lacks a compatible filled decision")

    def _integrity_check(self):
        result = self._db.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise LifecycleConflict("PAPER lifecycle database integrity check failed")
        foreign = self._db.execute("PRAGMA foreign_key_check").fetchall()
        if foreign:
            raise LifecycleConflict("PAPER lifecycle database has broken record references")

    def archive_unreferenced_policy_state(self, *, record_id: str,
                                          owner_approved_retention_ref: str = "",
                                          retention_due_at: str = ""):
        """Archive only after an owner-approved period is externally recorded.

        The repository has no selected retention duration today. Missing
        approval reference or due date therefore fails closed.
        """
        if not owner_approved_retention_ref or not retention_due_at:
            raise LifecycleStoreError(
                "policy archival requires an owner-approved retention reference and due date"
            )
        try:
            due = datetime.fromisoformat(retention_due_at.replace("Z", "+00:00"))
            if due.tzinfo is None or due > datetime.now(timezone.utc):
                raise ValueError("retention period is not due")
        except ValueError as exc:
            raise LifecycleStoreError("invalid or not-yet-due retention date") from exc
        with self.transaction() as db:
            row = db.execute(
                "SELECT kind,archived,created_at FROM context_records WHERE record_id=?",
                (record_id,),
            ).fetchone()
            if not row or row["kind"] != "TRADING_POLICY_STATE":
                raise LifecycleConflict("policy-state record is missing or has the wrong type")
            created_at = datetime.fromisoformat(row["created_at"])
            if created_at.tzinfo is None:
                raise LifecycleConflict("policy record creation timestamp has no timezone")
            if due < created_at:
                raise LifecycleStoreError("retention due date predates the policy record")
            active = db.execute(
                "SELECT 1 FROM positions WHERE policy_record_id=? AND status='OPEN' LIMIT 1",
                (record_id,),
            ).fetchone()
            unresolved = db.execute(
                "SELECT 1 FROM candles c WHERE c.policy_record_id=? "
                "AND (c.status='IN_PROGRESS' OR (c.status='UNRESOLVED' AND NOT EXISTS "
                "(SELECT 1 FROM lifecycle_resolutions r WHERE r.target_kind='CANDLE' "
                "AND r.target_id=c.candle_id AND r.disposition='CONFIRM_NO_EFFECT'))) LIMIT 1",
                (record_id,),
            ).fetchone()
            if active or unresolved:
                raise LifecycleConflict("policy state is still referenced by active or unresolved work")
            db.execute("UPDATE context_records SET archived=1 WHERE record_id=?", (record_id,))
            self._event(db, "POLICY_STATE_ARCHIVED", record_id,
                        {"deleted": False,
                         "owner_approved_retention_ref": owner_approved_retention_ref,
                         "retention_due_at": retention_due_at})


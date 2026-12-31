"""Isolated tests for durable SQLite PAPER lifecycle writer fencing."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import multiprocessing
import os
import sqlite3
import time

import pytest

from core.paper_trading.paper_lifecycle_store import (
    LifecycleWriterBusy,
    LifecycleWriterFenced,
    PaperLifecycleStore,
)


def _contender(db_path, start, release, output):
    start.wait(10)
    try:
        store = PaperLifecycleStore(db_path, writer_lease_seconds=5)
    except LifecycleWriterBusy:
        output.put("BUSY")
        return
    output.put(("ACQUIRED", store._writer_epoch))
    release.wait(10)
    store.close()


def _crash_holding_writer(db_path, output):
    store = PaperLifecycleStore(db_path, writer_lease_seconds=60)
    output.send(store._writer_epoch)
    os._exit(0)


def _crash_during_supported_write(db_path, output):
    store = PaperLifecycleStore(db_path, writer_lease_seconds=60)
    with store.transaction() as db:
        db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                   "VALUES('interrupted-write','TRADING_POLICY_STATE','{}','now')")
        output.send(store._writer_epoch)
        os._exit(74)


def _stale_process_writer(db_path, proceed, output):
    store = PaperLifecycleStore(db_path, writer_lease_seconds=60)
    output.put(("READY", store._writer_epoch))
    proceed.wait(15)
    try:
        with store.transaction() as db:
            db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                       "VALUES('stale-process-write','TRADING_POLICY_STATE','{}','now')")
    except LifecycleWriterFenced:
        output.put("FENCED")
    else:
        output.put("WROTE")
    store.close()


def test_second_live_store_instance_is_refused(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    owner = PaperLifecycleStore(db_path)
    epoch = owner._writer_epoch
    try:
        with pytest.raises(LifecycleWriterBusy):
            PaperLifecycleStore(db_path)
    finally:
        owner.close()
    successor = PaperLifecycleStore(db_path)
    try:
        assert successor._writer_epoch > epoch
    finally:
        successor.close()


def test_genuine_process_contention_has_only_one_writer(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    initialized = PaperLifecycleStore(db_path)
    initialized.close()
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    release = context.Event()
    output = context.Queue()
    workers = [context.Process(target=_contender,
                               args=(str(db_path), start, release, output))
               for _ in range(2)]
    for worker in workers:
        worker.start()
    start.set()
    results = [output.get(timeout=15) for _ in workers]
    release.set()
    for worker in workers:
        worker.join(15)
        assert worker.exitcode == 0
    assert sum(isinstance(result, tuple) and result[0] == "ACQUIRED"
               for result in results) == 1
    assert results.count("BUSY") == 1


def test_stale_epoch_cannot_write_after_takeover(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    stale = PaperLifecycleStore(db_path, writer_lease_seconds=60)
    old_epoch = stale._writer_epoch
    external = sqlite3.connect(db_path, isolation_level=None)
    try:
        external.execute("BEGIN IMMEDIATE")
        expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        external.execute("UPDATE writer_lease SET lease_expires_at=? WHERE singleton=1", (expired,))
        external.execute("COMMIT")
        successor = PaperLifecycleStore(db_path, writer_lease_seconds=60)
        try:
            assert successor._writer_epoch > old_epoch
            with pytest.raises(LifecycleWriterFenced):
                with stale.transaction() as db:
                    db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                               "VALUES('stale-write','TRADING_POLICY_STATE','{}','now')")
            with successor.transaction() as db:
                db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                           "VALUES('current-write','TRADING_POLICY_STATE','{}','now')")
            assert successor._db.execute(
                "SELECT count(*) FROM context_records WHERE record_id='stale-write'"
            ).fetchone()[0] == 0
        finally:
            successor.close()
    finally:
        external.close()
        stale.close()


def test_stale_process_is_fenced_after_successor_acquires_new_epoch(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    initialized = PaperLifecycleStore(db_path)
    initialized.close()
    context = multiprocessing.get_context("spawn")
    proceed = context.Event()
    output = context.Queue()
    old_process = context.Process(target=_stale_process_writer,
                                  args=(str(db_path), proceed, output))
    old_process.start()
    ready = output.get(timeout=15)
    assert ready[0] == "READY"

    external = sqlite3.connect(db_path, isolation_level=None)
    try:
        external.execute("BEGIN IMMEDIATE")
        expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        external.execute("UPDATE writer_lease SET lease_expires_at=? WHERE singleton=1", (expired,))
        external.execute("COMMIT")
    finally:
        external.close()

    successor = PaperLifecycleStore(db_path, writer_lease_seconds=60)
    try:
        proceed.set()
        assert output.get(timeout=15) == "FENCED"
        old_process.join(15)
        assert old_process.exitcode == 0
        assert successor._db.execute(
            "SELECT count(*) FROM context_records WHERE record_id='stale-process-write'"
        ).fetchone()[0] == 0
    finally:
        proceed.set()
        successor.close()
        old_process.join(5)


def test_crashed_process_lease_can_be_taken_over_and_old_epoch_fenced(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    initialized = PaperLifecycleStore(db_path)
    old_epoch = initialized._writer_epoch
    initialized.close()
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    worker = context.Process(target=_crash_holding_writer, args=(str(db_path), child))
    worker.start()
    child.close()
    assert parent.poll(15)
    crashed_epoch = parent.recv()
    worker.join(15)
    assert worker.exitcode == 0
    assert crashed_epoch > old_epoch

    recovered = PaperLifecycleStore(db_path, writer_lease_seconds=60)
    try:
        assert recovered._writer_epoch > crashed_epoch
        with recovered.transaction() as db:
            db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                       "VALUES('after-crash','TRADING_POLICY_STATE','{}','now')")
    finally:
        recovered.close()
    parent.close()


def test_process_termination_inside_supported_write_rolls_back(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    initialized = PaperLifecycleStore(db_path)
    initialized.close()
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    worker = context.Process(target=_crash_during_supported_write,
                             args=(str(db_path), child))
    worker.start()
    child.close()
    assert parent.poll(15)
    assert parent.recv() > 0
    worker.join(15)
    assert worker.exitcode == 74

    recovered = PaperLifecycleStore(db_path)
    try:
        assert recovered._db.execute(
            "SELECT count(*) FROM context_records WHERE record_id='interrupted-write'"
        ).fetchone()[0] == 0
    finally:
        recovered.close()
        parent.close()


def test_v1_migration_creates_verified_non_overwriting_backup(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    store = PaperLifecycleStore(db_path)
    store.close()
    raw = sqlite3.connect(db_path, isolation_level=None)
    raw.execute("BEGIN IMMEDIATE")
    raw.execute("DROP TABLE writer_lease")
    raw.execute("PRAGMA user_version=1")
    raw.execute("COMMIT")
    raw.close()
    original_digest = hashlib.sha256(db_path.read_bytes()).hexdigest()

    migrated = PaperLifecycleStore(db_path)
    try:
        assert migrated._db.execute("PRAGMA user_version").fetchone()[0] == 5
        assert "origin_json" in {
            row[1] for row in migrated._db.execute("PRAGMA table_info(positions)")
        }
        backups = list(tmp_path.glob("paper.sqlite.pre-v2-*.sqlite"))
        assert len(backups) == 1
        backup_digest = hashlib.sha256(backups[0].read_bytes()).hexdigest()
        assert backups[0].name == "paper.sqlite.pre-v2-%s.sqlite" % backup_digest
        backup_db = sqlite3.connect(backups[0])
        try:
            assert backup_db.execute("PRAGMA user_version").fetchone()[0] == 1
        finally:
            backup_db.close()
        assert original_digest != backup_digest
        assert len(list(tmp_path.glob("paper.sqlite.pre-v4-*.sqlite"))) == 1
        assert len(list(tmp_path.glob("paper.sqlite.pre-v5-*.sqlite"))) >= 1
    finally:
        migrated.close()
    reopened = PaperLifecycleStore(db_path)
    try:
        assert reopened._db.execute("PRAGMA user_version").fetchone()[0] == 5
        assert len(list(tmp_path.glob("paper.sqlite.pre-v2-*.sqlite"))) == 1
        assert hashlib.sha256(backups[0].read_bytes()).hexdigest() == backup_digest
    finally:
        reopened.close()


def test_v2_migration_adds_opening_origin_column_and_verified_backup(tmp_path):
    db_path = tmp_path / "paper-v2.sqlite"
    initial = PaperLifecycleStore(db_path)
    initial.close()
    raw = sqlite3.connect(db_path, isolation_level=None)
    raw.execute("BEGIN IMMEDIATE")
    raw.execute("ALTER TABLE positions DROP COLUMN origin_json")
    raw.execute("PRAGMA user_version=2")
    raw.execute("COMMIT")
    raw.close()

    migrated = PaperLifecycleStore(db_path)
    try:
        assert migrated._db.execute("PRAGMA user_version").fetchone()[0] == 5
        assert "origin_json" in {
            row[1] for row in migrated._db.execute("PRAGMA table_info(positions)")
        }
        backups = list(tmp_path.glob("paper-v2.sqlite.pre-v3-*.sqlite"))
        assert len(backups) == 1
        digest = hashlib.sha256(backups[0].read_bytes()).hexdigest()
        assert backups[0].name == "paper-v2.sqlite.pre-v3-%s.sqlite" % digest
        assert len(list(tmp_path.glob("paper-v2.sqlite.pre-v4-*.sqlite"))) == 1
        assert len(list(tmp_path.glob("paper-v2.sqlite.pre-v5-*.sqlite"))) >= 1
    finally:
        migrated.close()

    reopened = PaperLifecycleStore(db_path)
    try:
        assert reopened._db.execute("PRAGMA user_version").fetchone()[0] == 5
        assert len(list(tmp_path.glob("paper-v2.sqlite.pre-v3-*.sqlite"))) == 1
    finally:
        reopened.close()


def test_lease_renews_inside_same_transaction_as_write(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    store = PaperLifecycleStore(db_path, writer_lease_seconds=1)
    try:
        before = store._db.execute(
            "SELECT lease_expires_at FROM writer_lease WHERE singleton=1"
        ).fetchone()[0]
        time.sleep(1.05)
        with store.transaction() as db:
            db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                       "VALUES('renewed','TRADING_POLICY_STATE','{}','now')")
            inside = db.execute(
                "SELECT lease_expires_at FROM writer_lease WHERE singleton=1"
            ).fetchone()[0]
        assert inside > before
        assert store._db.execute(
            "SELECT count(*) FROM context_records WHERE record_id='renewed'"
        ).fetchone()[0] == 1
    finally:
        store.close()


def test_sqlite_lock_contention_fails_without_partial_write(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    store = PaperLifecycleStore(db_path)
    blocker = sqlite3.connect(db_path, isolation_level=None, timeout=1)
    try:
        store._db.execute("PRAGMA busy_timeout=100")
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            with store.transaction() as db:
                db.execute("INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                           "VALUES('contended-write','TRADING_POLICY_STATE','{}','now')")
        blocker.execute("ROLLBACK")
        assert store._db.execute(
            "SELECT count(*) FROM context_records WHERE record_id='contended-write'"
        ).fetchone()[0] == 0
    finally:
        if blocker.in_transaction:
            blocker.execute("ROLLBACK")
        blocker.close()
        store.close()


def test_release_and_reacquire_increments_epoch(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    first = PaperLifecycleStore(db_path)
    epoch = first._writer_epoch
    assert first.release_writer()
    second = PaperLifecycleStore(db_path)
    try:
        assert second._writer_epoch == epoch + 1
        with pytest.raises(LifecycleWriterFenced):
            with first.transaction():
                pass
    finally:
        second.close()
        first.close()


def test_paper_trading_engine_close_releases_its_lifecycle_writer(tmp_path):
    from core.paper_trading.paper_trading_engine import PaperTradingEngine
    from tests.test_paper_trading import FakePipeline

    db_path = tmp_path / "paper-engine.sqlite"
    engine = PaperTradingEngine(
        FakePipeline({}), event_bus=None, lifecycle_store_path=db_path
    )
    epoch = engine._lifecycle_store._writer_epoch
    engine.close()
    assert engine.lifecycle_store is None
    with pytest.raises(RuntimeError, match="engine is closed"):
        engine.run_candle(object())
    reopened = PaperLifecycleStore(db_path)
    try:
        assert reopened._writer_epoch == epoch + 1
    finally:
        reopened.close()


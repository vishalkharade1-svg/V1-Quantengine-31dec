import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from dataclasses import asdict

from core.paper_trading.paper_lifecycle_store import (
    LifecycleConflict,
    LifecycleRecoveryRequired,
    LifecycleStoreError,
    PaperLifecycleStore,
)
from core.risk.trading_policy import TradingPolicy, TradingPolicyManager
from core.backtesting.accounting import risk_reward_allowed
from core.paper_trading.paper_trading_engine import PaperTradingEngine
from core.pipeline.pipeline_context import PipelineContext
from core.market_state import MarketState
from core.risk.order_intent import OrderIntent
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


STRATEGY_ID = INSTITUTIONAL_PIPELINE_STRATEGY_ID


def _paper_manager(monkeypatch, tmp_path, denominator=3):
    manager = TradingPolicyManager(tmp_path / "active-policy.json")
    manager.register_definition(
        strategy_id=STRATEGY_ID, name="PAPER lifecycle test",
        strategy_version="test-v1", symbols=["TEST", "TESTUSD"], timeframes=["1m"],
        status="CONFIGURATION_REQUIRED", denominator=denominator,
    )
    definition = manager.definition_for(STRATEGY_ID)
    definition = manager.transition_status(STRATEGY_ID, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(STRATEGY_ID, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.trading_policy_manager",
        lambda: manager,
    )
    return manager


def _active_order(intent):
    intent.strategy_id = STRATEGY_ID
    intent.strategy_version = "test-v1"
    intent.policy_version = 1
    intent.metadata_version = 3
    from core.identity.instrument_identity import build_setup_identity
    setup_id = intent.setup_id or "PAPER-TEST-SETUP"
    intent.canonical_id = build_setup_identity(
        "TEST", "TEST-INSTRUMENT", "1m", intent.direction,
        "PAPER_TEST", setup_id,
    )
    intent.take_profit = intent.entry + abs(intent.entry - intent.stop_loss) * 2 * 3
    return intent


def _candle(store):
    return store.begin_candle(
        bar_key="2026-01-01T00:00:00Z",
        policy_state={
            "capture_id": "capture-1",
            "strategy_id": STRATEGY_ID,
            "strategy_version": "test-v1",
            "policy_version": 1,
            "metadata_version": 3,
            "symbol": "TESTUSD",
            "values": asdict(TradingPolicy(rr_denominator=3)),
        },
        execution_gate={"paper_mode": True, "kill_switch_active": False},
        decision_context={"symbol": "TESTUSD", "timeframe": "1m"},
    )


def _prior_checkpoint(store):
    candle_id = _candle(store)
    store.finish_candle(
        candle_id=candle_id, total_bars=1,
        account={"balance": 100.0}, open_trade=None, closed_trades=[],
    )
    return {"account": {"balance": 100.0}, "trade": None}


def test_authenticated_no_effect_resolution_records_audit_without_economic_changes(tmp_path):
    store = PaperLifecycleStore(tmp_path / "resolution.sqlite")
    runtime_state = _prior_checkpoint(store)
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id="unresolved-order", setup_id="setup-no-effect"
    )
    store.finish_order(decision_id=decision_id, status="UNRESOLVED",
                       reason="ambiguous operation")
    before_ledger = store.account_ledger_snapshot()

    resolution = store.resolve_candle_no_effect(
        candle_id=candle_id,
        reason="Independent local audit confirms the operation had no effect.",
        evidence_references=["audit:case-204", "log:run-17/line-38"],
        operator_id="operator-from-auth-test",
        operator_role="PAPER_RESOLVER",
        runtime_state=runtime_state,
    )
    assert resolution["resulting_state"] == "RESOLVED_NO_EFFECT"
    assert resolution["operator_id"] == "operator-from-auth-test"
    assert store.account_ledger_snapshot() == before_ledger
    state = store.load_state()
    assert state["account"] == runtime_state["account"]
    assert state["trade"] is None
    assert state["total_bars"] == 1
    diagnostics = store.diagnostics_snapshot()
    candle = next(item for item in diagnostics["unresolved_candles"]
                  if item["candle_id"] == candle_id)
    assert candle["resulting_state"] == "RESOLVED_NO_EFFECT"
    event = next(item for item in diagnostics["events"]
                 if item["event_type"] == "PAPER_CANDLE_RESOLVED_NO_EFFECT")
    assert event["payload"]["operator_id"] == "operator-from-auth-test"
    assert event["payload"]["evidence_references"] == [
        "audit:case-204", "log:run-17/line-38",
    ]
    with pytest.raises(LifecycleConflict, match="already has a resolution"):
        store.resolve_candle_no_effect(
            candle_id=candle_id, reason="duplicate", evidence_references=["audit:case-204"],
            operator_id="operator-from-auth-test", operator_role="PAPER_RESOLVER",
            runtime_state=runtime_state,
        )
    store.close()


def test_no_effect_resolution_rejects_durable_account_effect(tmp_path):
    store = PaperLifecycleStore(tmp_path / "resolution-effect.sqlite")
    runtime_state = _prior_checkpoint(store)
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id="unresolved-with-ledger", setup_id="setup-ledger"
    )
    store.finish_order(decision_id=decision_id, status="UNRESOLVED",
                       reason="ambiguous operation")
    with store.transaction() as db:
        db.execute(
            "INSERT INTO paper_account_ledger(entry_id,entry_type,candle_id,trade_id,"
            "amount,balance_after,source,created_at) VALUES(?,?,?,?,?,?,?,?)",
            ("effect-entry", "BASELINE", candle_id, None, "1", "1", "test", "test-time"),
        )
    with pytest.raises(LifecycleConflict, match="account-ledger effect exists"):
        store.resolve_candle_no_effect(
            candle_id=candle_id, reason="reviewed", evidence_references=["audit:effect"],
            operator_id="resolver", operator_role="PAPER_RESOLVER",
            runtime_state=runtime_state,
        )
    assert store.diagnostics_snapshot()["unresolved_candles"][0]["resulting_state"] is None
    store.close()


def test_completed_fill_recovers_only_with_consistent_linked_records(tmp_path):
    store = PaperLifecycleStore(tmp_path / "paper.sqlite")
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id="order-1", setup_id="setup-1"
    )
    trade = {
        "trade_id": "trade-1", "policy_capture_id": "capture-1", "status": "OPEN",
        "setup_id": "setup-1", "order_id": "order-1", "symbol": "TESTUSD",
        "strategy_id": STRATEGY_ID,
        "strategy_version": "test-v1", "policy_version": 1, "metadata_version": 3,
        "canonical_id": "TEST:TEST-INSTRUMENT:1m:PAPER_TEST",
        "direction": "BULLISH", "entry_time": 1,
        "entry": 100.0, "initial_stop_loss": 90.0,
        "take_profit": 160.0, "quantity": 1.0,
        "risk_amount": 10.0, "commission": 0.0, "slippage": 0.0,
    }
    store.finish_order(decision_id=decision_id, status="FILLED", trade=trade)
    store.finish_candle(
        candle_id=candle_id, total_bars=1, account={"balance": 100.0},
        open_trade=trade,
    )
    assert store.load_state()["trade"] == trade
    store.close()


def test_unresolved_candle_blocks_restart_and_retry(tmp_path):
    store = PaperLifecycleStore(tmp_path / "paper.sqlite")
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id="order-1", setup_id="setup-1"
    )
    store.finish_order(decision_id=decision_id, status="UNRESOLVED", reason="ambiguous")
    store.close()
    reopened = PaperLifecycleStore(tmp_path / "paper.sqlite")
    with pytest.raises(LifecycleRecoveryRequired):
        reopened.load_state()
    with pytest.raises(LifecycleRecoveryRequired):
        _candle(reopened)
    reopened.close()


def test_cross_record_trade_conflict_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "paper.sqlite")
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id="order-1", setup_id="setup-1"
    )
    trade = {
        "trade_id": "trade-1", "policy_capture_id": "capture-1", "status": "OPEN",
        "setup_id": "setup-1", "order_id": "order-1", "symbol": "TESTUSD",
        "strategy_id": STRATEGY_ID,
        "strategy_version": "test-v1", "policy_version": 1, "metadata_version": 3,
        "canonical_id": "TEST:TEST-INSTRUMENT:1m:PAPER_TEST",
        "direction": "BULLISH", "entry_time": 1,
        "entry": 100.0, "initial_stop_loss": 90.0,
        "take_profit": 160.0, "quantity": 1.0,
        "risk_amount": 10.0, "commission": 0.0, "slippage": 0.0,
    }
    store.finish_order(decision_id=decision_id, status="FILLED", trade=trade)
    store.finish_candle(
        candle_id=candle_id, total_bars=1, account={"balance": 100.0},
        open_trade=trade,
    )
    with store.transaction() as db:
        db.execute("UPDATE paper_state SET open_trade_json='{}' WHERE singleton=1")
    with pytest.raises(LifecycleConflict):
        store.load_state()
    store.close()


def test_mid_transaction_exception_rolls_back_all_records(tmp_path):
    store = PaperLifecycleStore(tmp_path / "paper.sqlite")
    with pytest.raises(RuntimeError):
        with store.transaction() as db:
            db.execute(
                "INSERT INTO context_records(record_id,kind,payload_json,created_at) "
                "VALUES('partial','TRADING_POLICY_STATE','{}','now')"
            )
            raise RuntimeError("injected write failure")
    assert store._db.execute("SELECT count(*) FROM context_records").fetchone()[0] == 0
    store.close()


def test_process_crash_before_commit_rolls_back_uncommitted_record(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    initialized = PaperLifecycleStore(db_path)
    initialized.close()
    child_code = (
        "import os,sqlite3,sys; "
        "db=sqlite3.connect(sys.argv[1],isolation_level=None); "
        "db.execute('BEGIN IMMEDIATE'); "
        "db.execute(\"INSERT INTO context_records(record_id,kind,payload_json,created_at) "
        "VALUES('crashed','TRADING_POLICY_STATE','{}','now')\"); "
        "os._exit(73)"
    )
    result = subprocess.run([sys.executable, "-c", child_code, str(db_path)], check=False)
    assert result.returncode == 73
    reopened = PaperLifecycleStore(db_path)
    assert reopened._db.execute(
        "SELECT count(*) FROM context_records WHERE record_id='crashed'"
    ).fetchone()[0] == 0
    reopened.close()


def test_process_crash_after_candle_start_requires_operator_resolution(tmp_path):
    db_path = tmp_path / "paper.sqlite"
    script = tmp_path / "start_then_crash.py"
    script.write_text(
        "from core.paper_trading.paper_lifecycle_store import PaperLifecycleStore\n"
        "import os, sys\n"
        "s=PaperLifecycleStore(sys.argv[1])\n"
        "s.begin_candle(bar_key='crash', "
        "policy_state={'capture_id':'crash','strategy_id':'" + STRATEGY_ID + "','symbol':'TEST',"
        "'values':{'rr_numerator':0.5,'rr_denominator':3,'trailing_enabled':True,"
        "'trailing_activation_r':1.0,'trailing_distance_r':0.5,"
        "'trailing_method':'R_DISTANCE','trailing_step_r':0.0,"
        "'auto_exit_on_opposite_signal':False}}, "
        "execution_gate={'paper_mode':True}, decision_context={'symbol':'TEST'})\n"
        "os._exit(74)\n",
        encoding="utf-8",
    )
    child_env = os.environ.copy()
    child_env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]) + os.pathsep + child_env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, str(script), str(db_path)], check=False,
        cwd=Path(__file__).resolve().parents[1],
        env=child_env,
    )
    assert result.returncode == 74
    reopened = PaperLifecycleStore(db_path)
    with pytest.raises(LifecycleRecoveryRequired):
        reopened.load_state()
    reopened.close()


def test_secret_like_context_and_unapproved_retention_fail_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "paper.sqlite")
    with pytest.raises(LifecycleStoreError):
        store.create_research_run_context({"api_token": "redacted"})
    record = store.create_research_run_context({"run_label": "paper"})
    with pytest.raises(LifecycleStoreError):
        store.archive_unreferenced_policy_state(record_id=record)
    store.close()


def test_policy_capture_is_immutable_across_manager_update(tmp_path):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    manager.register_definition(
        strategy_id=STRATEGY_ID, name="PAPER lifecycle test",
        strategy_version="test-v1", symbols=["TESTUSD"], timeframes=["1m"],
        status="CONFIGURATION_REQUIRED",
    )
    manager.set_strategy(STRATEGY_ID, 20)
    definition = manager.definition_for(STRATEGY_ID)
    definition = manager.transition_status(STRATEGY_ID, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(STRATEGY_ID, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    original = manager.capture(STRATEGY_ID, "TEST/USD")
    manager.set_strategy(STRATEGY_ID, 4, values={"trailing_enabled": False})
    assert original.policy == TradingPolicy().validate()
    replacement = manager.capture(STRATEGY_ID, "TEST-USD").policy
    assert replacement.trailing_enabled is False
    assert not risk_reward_allowed(8.0, symbol="TESTUSD", policy=original.policy)
    assert risk_reward_allowed(8.0, symbol="TESTUSD", policy=replacement)
    assert original.capture_id != manager.capture(STRATEGY_ID, "TESTUSD").capture_id


def test_policy_update_persistence_failure_keeps_old_effective_value(tmp_path, monkeypatch):
    manager = TradingPolicyManager(tmp_path / "policy.json")
    definition = manager.register_definition(
        strategy_id=STRATEGY_ID, name="PAPER lifecycle test",
        strategy_version="1.0.0", symbols=["TESTUSD"], timeframes=["1m"],
        status="CONFIGURATION_REQUIRED", denominator=20,
    )
    definition = manager.transition_status(STRATEGY_ID, "REGISTERED",
        expected_metadata_version=definition.metadata_version)
    manager.transition_status(STRATEGY_ID, "PAPER_READY",
        expected_metadata_version=definition.metadata_version)
    before = manager.get(STRATEGY_ID)

    def fail_persist():
        raise OSError("injected persistence failure")

    monkeypatch.setattr(manager, "_persist", fail_persist)
    with pytest.raises(OSError):
        manager.set_strategy(STRATEGY_ID, 4, values={"trailing_enabled": False})
    assert manager.get(STRATEGY_ID) is before


def test_paper_engine_recovers_open_trade_from_authoritative_store(tmp_path, monkeypatch):
    from tests.test_paper_trading import Candle, FakePipeline, SAFE, order

    _paper_manager(monkeypatch, tmp_path)
    intent = _active_order(order())
    intent.setup_id = "setup-paper-store"
    pipeline = FakePipeline({0: intent})
    pipeline.context.order_registry.create(intent, bar=1, timestamp=1)
    engine = PaperTradingEngine(
        pipeline, event_bus=None, lifecycle_store_path=tmp_path / "paper.sqlite"
    )
    engine.run_candle(Candle(**SAFE, timestamp=1))
    assert engine.simulator.current_trade is not None
    assert engine.simulator.current_trade.policy_capture_id
    expected_trade_id = engine.simulator.current_trade.trade_id
    original_stop = engine._simulator.current_trade.stop_loss
    engine.simulator.current_trade.stop_loss = 1.0
    assert engine._simulator.current_trade.stop_loss == original_stop
    origin_row = engine._lifecycle_store._db.execute(
        "SELECT origin_json FROM positions WHERE trade_id=?", (expected_trade_id,)
    ).fetchone()
    origin = __import__("json").loads(origin_row["origin_json"])
    assert origin["version"] == 1
    assert origin["fields"]["trade_id"] == expected_trade_id
    assert origin["fields"]["strategy_id"] == STRATEGY_ID
    assert origin["fields"]["policy_capture_id"] == engine.simulator.current_trade.policy_capture_id
    engine._lifecycle_store.close()

    resumed = PaperTradingEngine(
        FakePipeline({}), event_bus=None,
        lifecycle_store_path=tmp_path / "paper.sqlite",
    )
    assert resumed.total_bars == 1
    assert resumed.simulator.current_trade.trade_id == expected_trade_id
    assert resumed.simulator.current_trade.policy_capture_id
    resumed.run_candle(Candle(high=104.0, low=100.0, close=102.0, timestamp=2))
    assert resumed.simulator.current_trade is None
    recovered_state = resumed._lifecycle_store.load_state()
    assert recovered_state["trade"] is None
    closed_snapshot = resumed._lifecycle_store._db.execute(
        "SELECT status,trade_json FROM positions WHERE trade_id=?",
        (expected_trade_id,),
    ).fetchone()
    assert closed_snapshot["status"] == "CLOSED"
    assert __import__("json").loads(closed_snapshot["trade_json"])["status"] == "CLOSED"
    assert resumed._lifecycle_store._db.execute(
        "SELECT origin_json FROM positions WHERE trade_id=?", (expected_trade_id,)
    ).fetchone()["origin_json"] == origin_row["origin_json"]
    with pytest.raises(RuntimeError, match="operator reconciliation"):
        resumed.reset()
    resumed._lifecycle_store.close()


def test_paper_engine_without_fenced_store_is_unsupported():
    with pytest.raises(ValueError, match="authoritative fenced lifecycle store"):
        PaperTradingEngine(object(), event_bus=None)


def test_closed_paper_engine_cannot_reenter_and_releases_writer_lease(tmp_path, monkeypatch):
    from tests.test_paper_trading import Candle, FakePipeline

    _paper_manager(monkeypatch, tmp_path)
    store_path = tmp_path / "closed-engine.sqlite"
    engine = PaperTradingEngine(
        FakePipeline({}), event_bus=None, lifecycle_store_path=store_path
    )

    engine.close()
    with pytest.raises(RuntimeError, match="engine is closed"):
        engine.run_candle(Candle(high=101.0, low=99.0, close=100.0, timestamp=1))

    replacement = PaperTradingEngine(
        FakePipeline({}), event_bus=None, lifecycle_store_path=store_path
    )
    replacement.close()


def test_normal_paper_refusal_is_persisted_as_terminal(tmp_path, monkeypatch):
    from tests.test_paper_trading import Candle, FakePipeline, SAFE, order
    from core.risk.account import Account

    _paper_manager(monkeypatch, tmp_path)
    intent = _active_order(order())
    intent.setup_id = "setup-refused"
    pipeline = FakePipeline({0: intent})
    pipeline.context.order_registry.create(intent, bar=1, timestamp=1)
    account = Account()
    account.state.kill_switch = True
    engine = PaperTradingEngine(
        pipeline, event_bus=None, account=account,
        lifecycle_store_path=tmp_path / "paper.sqlite",
    )
    engine.run_candle(Candle(**SAFE, timestamp=1))
    assert intent.status == "REJECTED"
    status = engine._lifecycle_store._db.execute(
        "SELECT status FROM orders WHERE order_id=?", (intent.order_id,)
    ).fetchone()[0]
    assert status == "REJECTED"
    engine._lifecycle_store.close()


def test_policy_update_during_candle_does_not_change_fill_decision(monkeypatch, tmp_path):
    from tests.test_paper_trading import Candle, FakePipeline, SAFE, order
    from core.risk.costs import CostSpec

    manager = _paper_manager(monkeypatch, tmp_path)
    captured = manager.get(STRATEGY_ID)

    class UpdatingPipeline(FakePipeline):
        def on_candle(self, event):
            super().on_candle(event)
            manager.set_strategy(STRATEGY_ID, 4, values={"trailing_enabled": False})

    intent = order(tp=110.0, stop=98.5)
    intent.order_id = "policy-update-order"
    intent.setup_id = "policy-update-setup"
    intent = _active_order(intent)
    pipeline = UpdatingPipeline({0: intent})
    pipeline.context.order_registry.create(intent, bar=1, timestamp=1)
    engine = PaperTradingEngine(
        pipeline, event_bus=None,
        lifecycle_store_path=tmp_path / "policy-update.sqlite",
    )
    monkeypatch.setattr(
        "core.paper_trading.paper_trading_engine.paper_cost_profile",
        lambda: CostSpec(per_trade=0.0, rate=0.0, slippage_bps=0.0),
    )
    engine.run_candle(Candle(**SAFE, timestamp=1))
    assert engine.current_trade is not None
    assert manager.get(STRATEGY_ID).rr_denominator == 4
    assert captured.rr_denominator == 3


@pytest.mark.parametrize("use_store", [True], ids=["sqlite"])
@pytest.mark.parametrize(
    "refusal",
    ["expired", "kill_switch", "geometry", "risk_reward", "simulator"],
)
def test_all_normal_refusals_terminalize_registered_intent(
    tmp_path, monkeypatch, use_store, refusal
):
    from tests.test_paper_trading import Candle, FakePipeline, SAFE, order
    from core.risk.account import Account

    intent = _active_order(order())
    intent.setup_id = "setup-refusal-%s-%s" % (refusal, use_store)
    pipeline = FakePipeline({0: intent})
    registered, _ = pipeline.context.order_registry.create(
        intent, bar=1, timestamp=1
    )
    assert registered is intent

    _paper_manager(monkeypatch, tmp_path,
                   denominator=4 if refusal == "risk_reward" else 3)

    account = Account()
    if refusal == "kill_switch":
        account.state.kill_switch = True
    elif refusal == "geometry":
        intent.stop_loss = intent.entry
    elif refusal == "expired":
        intent.created_bar = 0

    kwargs = {}
    if use_store:
        kwargs["lifecycle_store_path"] = tmp_path / ("%s.sqlite" % refusal)
    if refusal == "simulator":
        kwargs["fill_slippage_bps"] = 10.0
    engine = PaperTradingEngine(
        pipeline, event_bus=None, account=account, **kwargs
    )
    if refusal == "simulator":
        monkeypatch.setattr(engine._simulator, "open_trade", lambda *a, **k: None)

    candle = Candle(**SAFE, timestamp=1)
    try:
        engine.run_candle(candle)
        assert registered.status == "REJECTED"
        assert registered.reason
        if refusal in {"risk_reward", "simulator"}:
            assert registered.exit_mode == "TRAILING_STOP"
        assert pipeline.context.order_registry.get(registered.order_id) is registered
        assert engine.simulator.current_trade is None
        if use_store:
            row = engine._lifecycle_store._db.execute(
                "SELECT d.status,o.status FROM decisions d JOIN orders o USING(decision_id)"
            ).fetchone()
            assert tuple(row) == ("REJECTED", "REJECTED")
            assert engine._lifecycle_store._db.execute(
                "SELECT count(*) FROM positions"
            ).fetchone()[0] == 0

        # An explicit second fill-entry call is a no-op for a terminal intent.
        engine._execute_signal(candle)
        assert registered.status == "REJECTED"
        assert engine.simulator.current_trade is None
        if use_store:
            assert engine._lifecycle_store._db.execute(
                "SELECT count(*) FROM decisions"
            ).fetchone()[0] == 1
    finally:
        if engine._lifecycle_store is not None:
            engine._lifecycle_store.close()


@pytest.mark.parametrize("use_store", [True], ids=["sqlite"])
def test_failed_registry_rejection_transition_halts_as_unresolved(
    tmp_path, monkeypatch, use_store
):
    from tests.test_paper_trading import Candle, FakePipeline, SAFE, order

    intent = _active_order(order())
    intent.setup_id = "setup-reject-transition-failure"
    pipeline = FakePipeline({0: intent})
    registered, _ = pipeline.context.order_registry.create(intent, bar=1, timestamp=1)
    _paper_manager(monkeypatch, tmp_path, denominator=4)
    kwargs = {"lifecycle_store_path": tmp_path / "reject-transition.sqlite"} if use_store else {}
    engine = PaperTradingEngine(pipeline, event_bus=None, **kwargs)
    monkeypatch.setattr(pipeline.context.order_registry, "mark_rejected", lambda *a, **k: False)
    try:
        with pytest.raises(RuntimeError, match="could not terminalize"):
            engine.run_candle(Candle(**SAFE, timestamp=1))
        assert registered.status == "UNRESOLVED"
        assert engine.simulator.current_trade is None
        with pytest.raises(RuntimeError, match="operator resolution"):
            engine._execute_signal(Candle(**SAFE, timestamp=1))
        if use_store:
            status = engine._lifecycle_store._db.execute(
                "SELECT d.status,o.status,c.status FROM decisions d "
                "JOIN orders o USING(decision_id) JOIN candles c USING(candle_id)"
            ).fetchone()
            assert tuple(status) == ("UNRESOLVED", "UNRESOLVED", "UNRESOLVED")
    finally:
        if engine._lifecycle_store is not None:
            engine._lifecycle_store.close()


def _finish_rejected_lifecycle(store, order_id="order-rejected", setup_id="setup-rejected"):
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id=order_id, setup_id=setup_id
    )
    store.finish_order(decision_id=decision_id, status="REJECTED", reason="test")
    store.finish_candle(
        candle_id=candle_id, total_bars=1, account={"balance": 100.0},
        open_trade=None,
    )
    return candle_id, decision_id


def _finish_filled_lifecycle(store, trade_id="trade-filled"):
    candle_id = _candle(store)
    decision_id = store.begin_order(
        candle_id=candle_id, order_id="order-filled", setup_id="setup-filled"
    )
    trade = {
        "trade_id": trade_id, "policy_capture_id": "capture-1", "status": "OPEN",
        "setup_id": "setup-filled", "order_id": "order-filled", "symbol": "TESTUSD",
        "strategy_id": STRATEGY_ID,
        "strategy_version": "test-v1", "policy_version": 1, "metadata_version": 3,
        "canonical_id": "TEST:TEST-INSTRUMENT:1m:PAPER_TEST",
        "direction": "BULLISH", "entry_time": 1,
        "entry": 100.0, "initial_stop_loss": 90.0,
        "take_profit": 160.0, "quantity": 1.0,
        "risk_amount": 10.0, "commission": 0.0, "slippage": 0.0,
    }
    store.finish_order(decision_id=decision_id, status="FILLED", trade=trade)
    store.finish_candle(
        candle_id=candle_id, total_bars=1, account={"balance": 100.0},
        open_trade=trade,
    )
    return candle_id, decision_id, trade


def test_h2_rejected_decision_with_tampered_filled_order_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "rejected-filled-order.sqlite")
    try:
        _finish_rejected_lifecycle(store)
        with store.transaction() as db:
            db.execute(
                "UPDATE orders SET status='FILLED',trade_id='phantom' WHERE order_id='order-rejected'"
            )
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_filled_decision_order_without_position_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "filled-no-position.sqlite")
    try:
        _finish_filled_lifecycle(store)
        with store.transaction() as db:
            db.execute("DELETE FROM positions WHERE trade_id='trade-filled'")
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_filled_order_with_missing_trade_identity_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "filled-missing-trade.sqlite")
    try:
        _finish_filled_lifecycle(store)
        with store.transaction() as db:
            db.execute("UPDATE positions SET trade_json='{}' WHERE trade_id='trade-filled'")
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_position_without_filled_order_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "position-no-order.sqlite")
    try:
        _finish_filled_lifecycle(store)
        store._db.execute("PRAGMA foreign_keys=OFF")
        with store.transaction() as db:
            db.execute("DELETE FROM orders WHERE order_id='order-filled'")
        store._db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_rejected_order_with_phantom_trade_reference_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "rejected-phantom-trade.sqlite")
    try:
        _, decision_id = _finish_rejected_lifecycle(store)
        with store.transaction() as db:
            db.execute("UPDATE decisions SET trade_id='phantom' WHERE decision_id=?", (decision_id,))
            db.execute("UPDATE orders SET trade_id='phantom' WHERE decision_id=?", (decision_id,))
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_decision_with_missing_candle_fails_closed(tmp_path):
    store = PaperLifecycleStore(tmp_path / "decision-no-candle.sqlite")
    try:
        candle_id, _ = _finish_rejected_lifecycle(store)
        store._db.execute("PRAGMA foreign_keys=OFF")
        with store.transaction() as db:
            db.execute("DELETE FROM candles WHERE candle_id=?", (candle_id,))
        store._db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


@pytest.mark.parametrize("damage", ["missing", "wrong_kind"])
def test_h2_context_missing_or_wrong_kind_fails_closed(tmp_path, damage):
    store = PaperLifecycleStore(tmp_path / ("context-%s.sqlite" % damage))
    try:
        candle_id, _ = _finish_rejected_lifecycle(store)
        context_id = store._db.execute(
            "SELECT decision_context_id FROM candles WHERE candle_id=?", (candle_id,)
        ).fetchone()[0]
        if damage == "missing":
            store._db.execute("PRAGMA foreign_keys=OFF")
            with store.transaction() as db:
                db.execute("DELETE FROM context_records WHERE record_id=?", (context_id,))
            store._db.execute("PRAGMA foreign_keys=ON")
        else:
            with store.transaction() as db:
                db.execute(
                    "UPDATE context_records SET kind='EXECUTION_GATE_ATTESTATION' WHERE record_id=?",
                    (context_id,),
                )
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_rejected_decision_with_position_fails_closed_as_conflicting_terminal_records(tmp_path):
    store = PaperLifecycleStore(tmp_path / "rejected-position.sqlite")
    try:
        candle_id, decision_id = _finish_rejected_lifecycle(store)
        candle = store._db.execute(
            "SELECT policy_record_id,gate_record_id,decision_context_id FROM candles WHERE candle_id=?",
            (candle_id,),
        ).fetchone()
        trade = {"trade_id": "phantom", "status": "OPEN", "setup_id": "setup-rejected",
                 "order_id": "order-rejected", "policy_capture_id": "capture-1",
                 "symbol": "TESTUSD"}
        with store.transaction() as db:
            db.execute(
                "INSERT INTO positions(trade_id,decision_id,status,policy_record_id,gate_record_id,"
                "decision_context_id,trade_json,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("phantom", decision_id, "OPEN", candle["policy_record_id"],
                 candle["gate_record_id"], candle["decision_context_id"],
                 __import__("json").dumps(trade), "now"),
            )
        with pytest.raises(LifecycleConflict):
            store.load_state()
    finally:
        store.close()


def test_h2_valid_rejected_lifecycle_recovers(tmp_path):
    store = PaperLifecycleStore(tmp_path / "valid-rejected.sqlite")
    try:
        _finish_rejected_lifecycle(store)
        assert store.load_state()["trade"] is None
    finally:
        store.close()


def test_h2_valid_filled_open_lifecycle_recovers(tmp_path):
    store = PaperLifecycleStore(tmp_path / "valid-filled-open.sqlite")
    try:
        _finish_filled_lifecycle(store)
        assert store.load_state()["trade"]["trade_id"] == "trade-filled"
    finally:
        store.close()


def test_h2_valid_filled_closed_lifecycle_recovers(tmp_path):
    store = PaperLifecycleStore(tmp_path / "valid-filled-closed.sqlite")
    try:
        _finish_filled_lifecycle(store)
        candle_id = _candle(store)
        closed_trade = {
            "trade_id": "trade-filled", "policy_capture_id": "capture-1", "status": "CLOSED",
            "setup_id": "setup-filled", "order_id": "order-filled", "symbol": "TESTUSD",
            "strategy_id": STRATEGY_ID,
            "strategy_version": "test-v1", "policy_version": 1, "metadata_version": 3,
            "canonical_id": "TEST:TEST-INSTRUMENT:1m:PAPER_TEST",
            "direction": "BULLISH", "entry_time": 1,
            "entry": 100.0, "initial_stop_loss": 90.0,
            "take_profit": 160.0, "quantity": 1.0,
            "risk_amount": 10.0, "commission": 0.0, "slippage": 0.0,
            "pnl": 0.0,
        }
        store.finish_candle(
            candle_id=candle_id, total_bars=2, account={"balance": 100.0},
            open_trade=None, closed_trades=[closed_trade],
        )
        assert store.load_state()["trade"] is None
        snapshot = store._db.execute(
            "SELECT status FROM positions WHERE trade_id='trade-filled'"
        ).fetchone()[0]
        assert snapshot == "CLOSED"
    finally:
        store.close()


def _complete_account_candle(store, *, total_bars, account, open_trade=None,
                             closed_trades=()):
    candle_id = _candle(store)
    store.finish_candle(
        candle_id=candle_id, total_bars=total_bars, account=account,
        open_trade=open_trade, closed_trades=closed_trades,
    )
    return candle_id


def _closed_trade(trade_id="ledger-trade", pnl=7.5):
    return {
        "trade_id": trade_id, "policy_capture_id": "capture-1", "status": "CLOSED",
        "setup_id": "setup-ledger", "order_id": "order-ledger", "symbol": "TESTUSD",
        "strategy_id": STRATEGY_ID, "strategy_version": "test-v1",
        "policy_version": 1, "metadata_version": 3,
        "canonical_id": "TEST:TEST-INSTRUMENT:1m:PAPER_TEST",
        "direction": "BULLISH", "entry_time": 1, "exit_time": 2,
        "entry": 100.0, "exit_price": 110.0, "initial_stop_loss": 90.0,
        "take_profit": 160.0, "quantity": 1.0, "risk_amount": 10.0,
        "commission": 1.0, "slippage": 1.5, "pnl": pnl,
    }


def test_account_ledger_records_starting_capital_and_net_close_pnl_once(tmp_path):
    db_path = tmp_path / "account-ledger.sqlite"
    store = PaperLifecycleStore(db_path)
    try:
        _complete_account_candle(
            store, total_bars=1,
            account={"starting_balance": 100.0, "balance": 100.0,
                     "equity": 100.0, "unrealized_pnl": 0.0},
        )
        opened = _closed_trade(pnl=0.0)
        opened["status"] = "OPEN"
        opened.pop("exit_time")
        opened.pop("exit_price")
        candle_id = _candle(store)
        decision_id = store.begin_order(
            candle_id=candle_id, order_id="order-ledger", setup_id="setup-ledger"
        )
        store.finish_order(decision_id=decision_id, status="FILLED", trade=opened)
        store.finish_candle(
            candle_id=candle_id, total_bars=2,
            account={"starting_balance": 100.0, "balance": 100.0,
                     "equity": 130.0, "unrealized_pnl": 30.0},
            open_trade=opened,
        )
        assert store.account_ledger_snapshot()["entry_count"] == 1
        closed = _closed_trade(pnl=7.5)
        close_candle = _complete_account_candle(
            store, total_bars=3,
            account={"starting_balance": 100.0, "balance": 107.5,
                     "equity": 107.5, "realized_pnl": 7.5},
            closed_trades=[closed],
        )
        snapshot = store.account_ledger_snapshot()
        assert snapshot["coverage_status"] == "COMPLETE_FROM_INITIAL_CAPITAL"
        assert snapshot["entry_count"] == 2
        assert [row["entry_type"] for row in snapshot["entries"]] == [
            "INITIAL_CAPITAL", "REALIZED_TRADE_PNL"
        ]
        assert snapshot["entries"][1]["trade_id"] == "ledger-trade"
        assert snapshot["entries"][1]["amount"] == 7.5
        assert snapshot["balance_reconciled"] is True
        with pytest.raises(LifecycleConflict, match="not active"):
            store.finish_candle(
                candle_id=close_candle, total_bars=3,
                account={"starting_balance": 100.0, "balance": 107.5},
                open_trade=None, closed_trades=[closed],
            )
        assert store.account_ledger_snapshot()["entry_count"] == 2
        view = store.account_ledger_snapshot()
        assert view["current_balance"] == 107.5
    finally:
        store.close()
    reopened = PaperLifecycleStore(db_path)
    try:
        restored = reopened.account_ledger_snapshot()
        assert restored["entry_count"] == 2
        assert restored["balance_reconciled"] is True
    finally:
        reopened.close()


def test_account_ledger_is_append_only_and_transactional(tmp_path, monkeypatch):
    store = PaperLifecycleStore(tmp_path / "account-ledger-rollback.sqlite")
    try:
        candle_id = _candle(store)
        original_append = store._append_account_ledger_entries

        def fail_after_ledger_insert(db, **kwargs):
            original_append(db, **kwargs)
            raise RuntimeError("injected post-ledger failure")

        monkeypatch.setattr(store, "_append_account_ledger_entries", fail_after_ledger_insert)
        with pytest.raises(RuntimeError, match="injected post-ledger failure"):
            store.finish_candle(
                candle_id=candle_id, total_bars=1,
                account={"starting_balance": 100.0, "balance": 100.0},
                open_trade=None,
            )
        assert store._db.execute(
            "SELECT count(*) FROM paper_account_ledger"
        ).fetchone()[0] == 0
        assert store._db.execute(
            "SELECT status FROM candles WHERE candle_id=?", (candle_id,)
        ).fetchone()[0] == "IN_PROGRESS"
        monkeypatch.undo()
        store.finish_candle(
            candle_id=candle_id, total_bars=1,
            account={"starting_balance": 100.0, "balance": 100.0},
            open_trade=None,
        )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with store.transaction() as db:
                db.execute("UPDATE paper_account_ledger SET amount='0'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with store.transaction() as db:
                db.execute("DELETE FROM paper_account_ledger")
    finally:
        store.close()


def test_account_ledger_pages_are_ordered_bounded_and_cursor_safe(tmp_path):
    store = PaperLifecycleStore(tmp_path / "account-ledger-pages.sqlite")
    try:
        _complete_account_candle(
            store, total_bars=1,
            account={"starting_balance": 100.0, "balance": 100.0,
                     "equity": 100.0, "unrealized_pnl": 0.0},
        )
        opened = _closed_trade("ledger-page-trade", pnl=7.5)
        opened["status"] = "OPEN"
        opened.pop("exit_time")
        opened.pop("exit_price")
        candle_id = _candle(store)
        decision_id = store.begin_order(
            candle_id=candle_id, order_id="ledger-page-order",
            setup_id="ledger-page-setup",
        )
        store.finish_order(decision_id=decision_id, status="FILLED", trade=opened)
        store.finish_candle(
            candle_id=candle_id, total_bars=2,
            account={"starting_balance": 100.0, "balance": 100.0,
                     "equity": 130.0, "unrealized_pnl": 30.0},
            open_trade=opened,
        )
        closed = _closed_trade("ledger-page-trade", pnl=7.5)
        _complete_account_candle(
            store, total_bars=3,
            account={"starting_balance": 100.0, "balance": 107.5,
                     "equity": 107.5, "realized_pnl": 7.5},
            closed_trades=[closed],
        )

        first = store.account_ledger_page(before_sequence=3, limit=1)
        assert [row["sequence"] for row in first["entries"]] == [2]
        assert first["entry_count"] == 2
        assert first["has_older_entries"] is True
        assert first["next_before_sequence"] == 2

        second = store.account_ledger_page(
            before_sequence=first["next_before_sequence"], limit=1,
        )
        assert [row["sequence"] for row in second["entries"]] == [1]
        assert second["has_older_entries"] is False
        assert second["next_before_sequence"] is None
        with pytest.raises(ValueError, match="cursor"):
            store.account_ledger_page(before_sequence=True)
        with pytest.raises(ValueError, match="greater than one"):
            store.account_ledger_page(before_sequence=1)
    finally:
        store.close()


def test_account_ledger_v3_migration_uses_labeled_baseline_and_verified_backup(tmp_path):
    db_path = tmp_path / "legacy-ledger.sqlite"
    store = PaperLifecycleStore(db_path)
    _complete_account_candle(
        store, total_bars=1, account={"balance": 250.0},
    )
    with store.transaction() as db:
        db.execute("DROP TRIGGER paper_account_ledger_no_update")
        db.execute("DROP TRIGGER paper_account_ledger_no_delete")
        db.execute("DROP INDEX paper_account_opening_entry_unique")
        db.execute("DROP TABLE paper_account_ledger")
        db.execute("PRAGMA user_version=3")
    store.close()

    migrated = PaperLifecycleStore(db_path)
    try:
        backups = list(tmp_path.glob("legacy-ledger.sqlite.pre-v4-*.sqlite"))
        assert len(backups) == 1
        backup_hash = backups[0].name.removeprefix("legacy-ledger.sqlite.pre-v4-").removesuffix(".sqlite")
        from hashlib import sha256
        assert sha256(backups[0].read_bytes()).hexdigest() == backup_hash
        assert migrated.account_ledger_snapshot()["entry_count"] == 0
        _complete_account_candle(
            migrated, total_bars=2,
            account={"starting_balance": 250.0, "balance": 250.0},
        )
        snapshot = migrated.account_ledger_snapshot()
        assert snapshot["coverage_status"] == "PARTIAL_FROM_MIGRATION_BASELINE"
        assert snapshot["entries"][0]["entry_type"] == "BASELINE"
        assert "not reconstructed" in snapshot["entries"][0]["source"]
    finally:
        migrated.close()

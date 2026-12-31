"""Adversarial integrity tests (BT/PF/AC/RP) against canonical components.

Synthetic fixtures only -- mechanism evidence, not market evidence.
Genuine-data verification lives in the audit documents.
"""
import hashlib
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from core.analytics.performance import PerformanceAnalytics
from core.backtesting.accounting import gross_pnl, net_pnl
from core.backtesting.trade_simulator import TradeSimulator
from core.monitoring.research_backtest_service import ResearchBacktestService
from core.research.autonomous_discovery.qualification_engine import evaluate
from core.risk.account import Account
from core.risk.order_intent import OrderIntent
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


def _intent(**kw):
    base = dict(direction="BULLISH", entry=100.0, stop_loss=98.0,
                take_profit=110.0, quantity=1.0, commission=0.0,
                slippage=0.0, confidence=85.0, score=85.0,
                symbol="BTCUSDT", valid=True, risk_amount=2.0)
    base.update(kw)
    return OrderIntent(**base)


def _candle(ts, open_=100.0, high=100.0, low=100.0, close=100.0, volume=10.0):
    return SimpleNamespace(timestamp=ts, open=open_, high=high, low=low,
                           close=close, volume=volume)


def _open_close(commission=0.0, slippage=0.0, exit_high=111.0, exit_low=99.0,
                exit_ts=2, take_profit=110.0):
    from core.risk.trading_policy import TradingPolicy

    sim = TradeSimulator()
    trade = sim.open_trade(_intent(take_profit=take_profit), 1, quantity=1.0,
                           commission=commission, slippage=slippage,
                           policy=TradingPolicy(rr_denominator=2))
    assert trade is not None
    sim.update(_candle(exit_ts, high=exit_high, low=exit_low, close=105.0))
    return sim, trade


# BT-01/BT-02: HTF causality -------------------------------------------

def _htf_bars(n=60, step=300):
    bars = []
    price = 100.0
    for i in range(n):
        price += (1.0 if i % 7 else -2.0) + i * 0.01
        bars.append(SimpleNamespace(
            timestamp=1800000000 + i * step, open=price, high=price + 1.0,
            low=price - 1.0, close=price + 0.5, volume=10.0))
    return bars


def test_bt01_future_mutation_cannot_change_past_htf_snapshots():
    bars = _htf_bars()
    before = ResearchBacktestService._htf_feature_snapshots(bars, 300)
    mutated = [SimpleNamespace(timestamp=b.timestamp, open=b.open,
                               high=b.high * 10, low=b.low * 0.1,
                               close=b.close * 10, volume=b.volume)
               if i >= 40 else b for i, b in enumerate(bars)]
    after = ResearchBacktestService._htf_feature_snapshots(mutated, 300)

    def strip(snaps):
        return [{k: v for k, v in s.items() if k != "htf_dataset_fingerprint"}
                for s in snaps]

    assert strip(before[:40]) == strip(after[:40])
    assert strip(before[40:41]) != strip(after[40:41])


def test_bt02_htf_duplicate_timestamps_fail_closed():
    bars = _htf_bars(10)
    bars.append(SimpleNamespace(timestamp=bars[-1].timestamp, open=1.0,
                                high=1.0, low=1.0, close=1.0, volume=1.0))
    with pytest.raises(ValueError):
        ResearchBacktestService._htf_feature_snapshots(bars, 300)


# BT-03: candle ordering ------------------------------------------------

def test_bt03_builder_collapses_identical_duplicates_and_sorts():
    from data.candle_builder import CandleBuilder

    def row(ts, close=100.0):
        return {"time": ts, "open": close, "high": close + 1,
                "low": close - 1, "close": close, "volume": 5}

    builder = CandleBuilder(max_history=100, timeframe="1m")
    builder.load_history([row(180, 102.0), row(60, 100.0),
                          row(120, 101.0), row(60, 100.0)])
    stamps = [c.timestamp for c in builder.history]
    assert stamps == sorted(stamps)
    assert len(stamps) == 3


def test_bt03_builder_rejects_conflicting_duplicates():
    from data.candle_builder import CandleBuilder

    def row(ts, close):
        return {"time": ts, "open": close, "high": close + 1,
                "low": close - 1, "close": close, "volume": 5}

    builder = CandleBuilder(max_history=100, timeframe="1m")
    with pytest.raises(ValueError):
        builder.load_history([row(60, 100.0), row(60, 999.0)])


# BT-04/BT-05: intrabar ambiguity + cost exactly once -------------------

def test_bt04_same_candle_sl_tp_resolves_stop_first_conservatively():
    sim, trade = _open_close(exit_high=111.0, exit_low=97.0)
    assert trade.status == "CLOSED"
    assert trade.exit_reason.startswith("INITIAL_STOP")
    assert "AMBIGUOUS" in trade.exit_reason
    assert trade.ambiguous is True
    assert trade.exit_price == 98.0  # stop price (open inside range)
    assert trade.pnl == pytest.approx(-2.0)


def test_bt05_entry_exit_costs_applied_exactly_once():
    # TP 108 = reward 8 = 4x risk 2, the selected 0.5:2 policy target.
    sim, trade = _open_close(commission=2.0, slippage=1.0, take_profit=108.0)
    gross = gross_pnl("BULLISH", 100.0, 108.0, 1.0)
    assert trade.pnl == pytest.approx(net_pnl(gross, 2.0, 1.0))
    assert trade.pnl == pytest.approx(5.0)


def test_bt06_zero_cost_result_cannot_qualify():
    sim, trade = _open_close(commission=0.0, slippage=0.0)
    report = PerformanceAnalytics.analyze(Account(starting_balance=2000.0),
                                          sim.registry)
    assert report.total_modeled_costs == 0.0
    result = evaluate(
        integrity_ok=True, timing_class="CLASS_B_HISTORICAL_FINALIZED",
        metrics={"closed_trades": report.total_trades,
                 "processed_bars": 1000,
                 "total_modeled_costs": report.total_modeled_costs,
                 "net_profit": report.net_profit,
                 "expectancy": report.expectancy,
                 "profit_factor": report.profit_factor},
        stressed_metrics=None,
        oos_summary={"completed": False, "folds": 0},
        reproduction_verdict="NOT_RUN",
        policy=__import__("core.research.autonomous_discovery.qualification_engine",
                          fromlist=["QualificationPolicy"]).QualificationPolicy(),
    )
    costs_gate = next(g for g in result["gates"] if g["gate"] == "costs_modelled")
    assert costs_gate["passed"] is False
    assert result["qualified"] is False


# PF-01..04: fill realism ------------------------------------------------

def test_pf01_post_cost_rr_refusal_creates_no_position():
    sim = TradeSimulator()
    intent = _intent(take_profit=100.5, stop_loss=99.0)
    trade = sim.open_trade(intent, 1, quantity=1.0,
                           commission=50.0, slippage=0.0)
    assert trade is None
    assert sim.current_trade is None
    assert sim.registry.count() == 0


def test_pf02_all_or_nothing_no_partial_state():
    sim = TradeSimulator()
    first = sim.open_trade(_intent(quantity=2.5), 1, quantity=2.5)
    assert first is not None
    assert first.quantity == pytest.approx(2.5)
    # A second open while positioned is refused wholesale (no partial add).
    assert sim.open_trade(_intent(), 2, quantity=1.0) is None
    assert sim.registry.count() == 0  # nothing closed/partial booked


def test_pf03_gap_through_stop_fills_at_open_not_stop():
    sim = TradeSimulator()
    trade = sim.open_trade(_intent(), 1, quantity=1.0)
    assert trade is not None
    sim.update(_candle(2, open_=95.0, high=96.0, low=94.0, close=95.5))
    assert trade.exit_price == 95.0  # conservative gap fill at open
    assert trade.pnl == pytest.approx(-5.0)


def test_pf04_duplicate_and_stale_updates_do_not_advance_trade():
    sim = TradeSimulator()
    trade = sim.open_trade(_intent(), 10, quantity=1.0)
    assert trade is not None
    candle = _candle(20, high=101.0, low=99.0, close=100.5)
    sim.update(candle)
    held_after_first = trade.bars_held
    sim.update(candle)  # exact replay
    assert trade.bars_held == held_after_first
    assert trade.stale_update_count >= 1
    sim.update(_candle(15, high=101.0, low=99.0, close=100.5))  # older
    assert trade.bars_held == held_after_first


# AC-01/AC-02: accounting reconciliation --------------------------------

def test_ac01_ac02_registry_pnl_reconciles_with_analytics():
    sim = TradeSimulator()
    from core.risk.trading_policy import TradingPolicy

    account = Account(starting_balance=2000.0)
    for entry_ts in (1, 10):
        trade = sim.open_trade(_intent(take_profit=108.0), entry_ts, quantity=1.0,
                               commission=0.5, slippage=0.25,
                               policy=TradingPolicy(rr_denominator=2))
        assert trade is not None
        sim.update(_candle(entry_ts + 1, high=111.0, low=99.0, close=105.0))
        # Canonical booking (Backtester._book_closed_trades).
        if trade.pnl > 0:
            account.book_profit(trade.pnl)
        elif trade.pnl < 0:
            account.book_loss(-trade.pnl)
        else:
            account.book_breakeven()
    trades = sim.registry.all()
    assert len(trades) == 2
    recomputed = sum(net_pnl(gross_pnl(t.direction, t.entry, t.exit_price,
                                       t.quantity), t.commission, t.slippage)
                     for t in trades)
    assert recomputed == pytest.approx(sum(t.pnl for t in trades))
    report = PerformanceAnalytics.analyze(account, sim.registry)
    assert report.net_profit == pytest.approx(recomputed)
    assert report.final_balance == pytest.approx(2000.0 + recomputed)
    assert report.total_modeled_costs == pytest.approx(
        sum(t.commission + t.slippage for t in trades))


# RP-01/RP-02: determinism + provenance ----------------------------------

def test_rp01_simulator_sequence_is_deterministic():
    import copy

    from core.risk.trading_policy import TradingPolicy

    def run():
        sim = TradeSimulator()
        trade = sim.open_trade(_intent(take_profit=108.0), 1, quantity=1.0,
                               commission=1.0, slippage=0.5,
                               policy=TradingPolicy(rr_denominator=2))
        assert trade is not None
        sim.update(_candle(2, high=105.0, low=99.0, close=104.0))
        sim.update(_candle(3, high=111.0, low=100.0, close=110.0))
        fields = ("direction", "entry", "stop_loss", "take_profit", "quantity",
                  "commission", "slippage", "funding", "pnl", "exit_price",
                  "exit_reason", "exit_time", "status", "bars_held",
                  "mfe_r", "mae_r", "result", "ambiguous")
        return {f: copy.deepcopy(getattr(trade, f, None)) for f in fields}

    assert run() == run()


def test_rp02_submitted_job_records_full_provenance(tmp_path):
    payload = {"schema_version": "gate-a-raw-v1", "symbol": "BTCUSDT",
               "timeframe": "1m", "raw": []}
    price = 100.0
    for i in range(300):
        price += 0.1
        payload["raw"].append({"time": 1800000000 + i * 60, "open": price,
                               "high": price + 1, "low": price - 1,
                               "close": price, "volume": 10})
    content = json.dumps(payload, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    data_root = tmp_path / "data"
    data_root.mkdir()
    (data_root / f"dataset-{digest}.json").write_bytes(content)
    service = ResearchBacktestService(state_root=tmp_path / "state",
                                      data_root=data_root)
    job = service.submit(
        strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
        dataset_sha256=digest,
        start_timestamp=1800000000,
        end_timestamp=1800000000 + 300 * 60,
    )
    assert job["dataset_sha256"] == digest
    assert job["config_fingerprint"]
    assert job["policy_snapshot"]["rr_denominator"] == 2
    assert job["execution_assumptions"]["cost_provenance"]
    assert job["software_environment"]["replay_source_sha256"]
    assert job["data_timing_class"]

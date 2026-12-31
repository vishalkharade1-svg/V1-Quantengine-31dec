from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.paper_trading.quote_fill_model import DeltaPublicPaperBook, evaluate_book_fill


def book():
    return {"symbol": "BTCUSD", "last_updated_at": 1_000_010,
            "buy": [{"price": "99", "size": 3}],
            "sell": [{"price": "101", "size": 4}]}


def order(direction="BULLISH", entry=101, quantity=2):
    return SimpleNamespace(direction=direction, entry=entry, quantity=quantity)


def evaluate(intent=None, snapshot=None, **overrides):
    arguments = dict(symbol="BTCUSD", region="INDIA", decision_us=1_000_000,
                     observed_us=1_000_020, quantity_unit="CONTRACTS")
    arguments.update(overrides)
    return evaluate_book_fill(intent or order(), book() if snapshot is None else snapshot,
                              **arguments)


@pytest.mark.parametrize("intent,side,price", [
    (order(), "BUY", "101"), (order("BEARISH", 99), "SELL", "99"),
])
def test_full_size_marketable_limit_records_evidence(intent, side, price):
    result = evaluate(intent)
    assert result.accepted
    assert result.details["side"] == side
    assert result.details["opposite_price"] == price
    assert result.details["book_updated_us"] > result.details["decision_us"]


@pytest.mark.parametrize("intent,changes,reason", [
    (order(entry=100), {}, "PAPER_BOOK_LIMIT_NOT_MARKETABLE"),
    (order("BEARISH", 100), {}, "PAPER_BOOK_LIMIT_NOT_MARKETABLE"),
    (order(quantity=5), {}, "PAPER_BOOK_INSUFFICIENT_DISPLAYED_SIZE"),
    (order(quantity=1.5), {}, "PAPER_BOOK_CONTRACT_COUNT_INVALID"),
    (order("UNKNOWN"), {}, "PAPER_BOOK_SIDE_UNSUPPORTED"),
    (order(), {"quantity_unit": None}, "PAPER_BOOK_QUANTITY_UNIT_UNVERIFIED"),
    (order(), {"symbol": "ETHUSD"}, "PAPER_BOOK_IDENTITY_UNAVAILABLE"),
    (order(), {"decision_us": 1_000_010}, "PAPER_BOOK_NOT_FRESH_AFTER_DECISION"),
    (order(), {"observed_us": 1_000_009}, "PAPER_BOOK_NOT_FRESH_AFTER_DECISION"),
    (order(), {"observed_us": 7_000_000}, "PAPER_BOOK_NOT_FRESH_AFTER_DECISION"),
])
def test_refusals(intent, changes, reason):
    result = evaluate(intent, **changes)
    assert not result.accepted
    assert result.reason == reason


@pytest.mark.parametrize("change,reason", [
    ({"buy": []}, "PAPER_BOOK_MALFORMED"),
    ({"sell": [{"price": "98", "size": 2}]}, "PAPER_BOOK_CROSSED"),
    ({"sell": [{"price": "NaN", "size": 2}]}, "PAPER_BOOK_MALFORMED"),
    ({"last_updated_at": None}, "PAPER_BOOK_MALFORMED"),
])
def test_invalid_snapshot(change, reason):
    snapshot = book()
    snapshot.update(change)
    assert evaluate(snapshot=snapshot).reason == reason


def test_provider_uses_region_and_observation_clock():
    fetch = Mock(return_value=book())
    clock = iter([1_000_000, 1_000_020]).__next__
    provider = DeltaPublicPaperBook(symbol="BTCUSD", region="INDIA",
                                    quantity_unit="CONTRACTS", fetch=fetch, clock_us=clock)
    assert provider.evaluate(order()).accepted
    fetch.assert_called_once_with("INDIA", "BTCUSD")


def test_linear_base_quantity_is_converted_to_contracts():
    result = evaluate(order(quantity="0.002"), quantity_unit="LINEAR_BASE",
                      multiplier="0.001", contract_step=1, minimum_contracts=1)
    assert result.accepted
    assert result.details["quantity_contracts"] == "2"
    for quantity in ("0.0005", "0.005"):
        result = evaluate(order(quantity=quantity), quantity_unit="LINEAR_BASE",
                          multiplier="0.001", contract_step=1, minimum_contracts=1)
        assert not result.accepted


def test_provider_failure_and_unverified_unit_do_not_create_fills():
    fetch = Mock(side_effect=TimeoutError())
    provider = DeltaPublicPaperBook(symbol="BTCUSD", region="INDIA",
                                    quantity_unit="CONTRACTS", fetch=fetch)
    assert provider.evaluate(order()).reason == "PAPER_BOOK_FETCH_UNAVAILABLE"
    fetch.reset_mock()
    provider.quantity_unit = None
    assert provider.evaluate(order()).reason == "PAPER_BOOK_QUANTITY_UNIT_UNVERIFIED"
    fetch.assert_not_called()


def exit_trade(direction="BULLISH", stop=95, target=105, quantity=2):
    return SimpleNamespace(direction=direction, stop_loss=stop, take_profit=target,
                           quantity=quantity, exit_mode="FIXED_TARGET",
                           trailing_activated=False, initial_stop_loss=stop)


def exit_provider(bid, ask, size=4):
    snapshot = book()
    snapshot.update(buy=[{"price": bid, "size": size}],
                    sell=[{"price": ask, "size": size}])
    return DeltaPublicPaperBook(symbol="BTCUSD", region="INDIA", quantity_unit="CONTRACTS",
                                fetch=lambda *_: snapshot,
                                clock_us=iter([1_000_000, 1_000_020]).__next__)


@pytest.mark.parametrize("trade,bid,ask,reason,price", [
    (exit_trade(), 94, 95, "INITIAL_STOP", "94"),
    (exit_trade(), 106, 107, "TAKE_PROFIT", "105"),
    (exit_trade("BEARISH", 105, 95), 105, 106, "INITIAL_STOP", "106"),
    (exit_trade("BEARISH", 105, 95), 93, 94, "TAKE_PROFIT", "95"),
])
def test_exit_uses_executable_quote_and_records_model(trade, bid, ask, reason, price):
    result = exit_provider(bid, ask).evaluate_exit(trade)
    assert result.accepted and result.reason == reason
    assert result.details["modeled_exit_price"] == price
    assert result.details["model"] == "PAPER_EXIT_TOP_OF_BOOK_V1"


def test_exit_requires_full_displayed_size_and_does_not_trigger_on_last_price():
    assert exit_provider(94, 95, size=1).evaluate_exit(exit_trade()).reason == (
        "PAPER_BOOK_INSUFFICIENT_DISPLAYED_SIZE"
    )
    result = exit_provider(99, 101).evaluate_exit(exit_trade())
    assert not result.accepted and result.reason == "PAPER_EXIT_NOT_TRIGGERED"
    assert result.details["observed_price"] == "99"


def test_requested_strategy_exit_uses_fresh_executable_quote():
    result = exit_provider(99, 101).evaluate_exit(
        exit_trade(), requested_exit_reason="STRATEGY_EXIT")
    assert result.accepted and result.reason == "STRATEGY_EXIT"
    assert result.details["modeled_exit_price"] == "99"
    assert result.details["side"] == "SELL"

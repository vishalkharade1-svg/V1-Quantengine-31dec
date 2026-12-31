"""Synthetic book evidence for deterministic PAPER lifecycle tests only."""
import time

from core.paper_trading.quote_fill_model import DeltaPublicPaperBook, evaluate_book_fill


class FixturePaperBook:
    def __init__(self):
        # Candle-less exit polls (external position monitor) advance a
        # deterministic synthetic walk entry -> target so lifecycle
        # tests can close trades without a candle feed. Candle-based
        # exits keep the exact stop/target/close semantics below.
        self._exit_polls = {}

    def evaluate(self, order):
        from types import SimpleNamespace

        buy = str(order.direction).upper() in ("BULLISH", "LONG", "BUY")
        price = float(order.entry)
        book = {
            "symbol": "FIXTURE", "last_updated_at": 999_999_999,
            "buy": [{"price": price - 0.5 if buy else price, "size": 1_000_000}],
            "sell": [{"price": price if buy else price + 0.5, "size": 1_000_000}],
        }
        # The production sizer emits full-float quantities and the
        # simulator rounds them to QUANTITY_PRECISION (8) decimals at
        # fill time; evaluate the book at that same sized quantity.
        sized = SimpleNamespace(
            direction=order.direction, entry=order.entry,
            quantity=round(float(order.quantity), 8),
        )
        return evaluate_book_fill(sized, book, symbol="FIXTURE", region="INDIA",
                                  decision_us=999_999_998, observed_us=1_000_000_000,
                                  quantity_unit="LINEAR_BASE", multiplier="1",
                                  contract_step="0.00000001",
                                  minimum_contracts="0.00000001")

    def evaluate_exit(self, trade, candle=None, *, requested_exit_reason=""):
        # Synthetic quotes for deterministic lifecycle tests only. Production
        # obtains an independent public book and never derives it from OHLC.
        long = trade.direction == "BULLISH"
        if candle is None:
            steps = 10
            polls = self._exit_polls.get(trade.trade_id, 0) + 1
            self._exit_polls[trade.trade_id] = polls
            fraction = min(1.0, polls / steps)
            target = float(trade.take_profit or trade.entry)
            price = float(trade.entry) + (target - float(trade.entry)) * fraction
            stopped = False
            targeted = fraction >= 1.0
        else:
            stopped = bool(candle.low <= trade.stop_loss if long else candle.high >= trade.stop_loss)
            targeted = (candle and trade.take_profit and
                        (candle.high >= trade.take_profit if long else candle.low <= trade.take_profit))
            price = trade.stop_loss if stopped else trade.take_profit if targeted else (candle.close if candle else trade.entry)
        # Candle-less monitor polls are freshness-checked against the
        # wall clock by PaperRuntime.poll_position_quote, so stamp them
        # from the real clock; candle-based exits keep candle time.
        stamp = (
            int(candle.timestamp) * 1_000_000
            if candle is not None
            else time.time_ns() // 1000 - 20
        )
        book = {"symbol": "FIXTURE", "last_updated_at": stamp + 5,
                "buy": [{"price": price if long else price - 0.5, "size": 1_000_000}],
                "sell": [{"price": price + 0.5 if long else price, "size": 1_000_000}]}
        clock = iter([stamp, stamp + 10]).__next__
        return DeltaPublicPaperBook(symbol="FIXTURE", region="INDIA", quantity_unit="LINEAR_BASE",
                                    multiplier="1", contract_step="0.00000001",
                                    minimum_contracts="0.00000001",
                                    fetch=lambda *_: book, clock_us=clock).evaluate_exit(
                                        trade, requested_exit_reason=requested_exit_reason)

"""Conservative, full-size PAPER fill evidence from a post-decision book.

The model assumes a marketable limit can execute at its limit when the
observed opposite top level covers the whole quantity. It does not establish
an actual fill, queue position, or hidden liquidity.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import time


@dataclass(frozen=True, slots=True)
class FillEvidence:
    accepted: bool
    reason: str
    details: dict | None = None


def _positive(value):
    if isinstance(value, bool):
        raise ValueError("invalid number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid number") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError("invalid number")
    return number


def evaluate_book_fill(order, book, *, symbol, region, decision_us, observed_us,
                       quantity_unit, multiplier=None, contract_step=None,
                       minimum_contracts=None, max_age_us=5_000_000,
                       earliest_update_us=None):
    """Evaluate a public L2 snapshot using verified quantity conventions."""
    if quantity_unit not in ("CONTRACTS", "LINEAR_BASE"):
        return FillEvidence(False, "PAPER_BOOK_QUANTITY_UNIT_UNVERIFIED")
    if (not isinstance(book, dict) or book.get("symbol") != symbol
            or region not in ("GLOBAL", "INDIA")):
        return FillEvidence(False, "PAPER_BOOK_IDENTITY_UNAVAILABLE")
    try:
        stamp = int(book["last_updated_at"])
        if isinstance(book["last_updated_at"], bool):
            raise ValueError("invalid timestamp")
        lower_bound = decision_us if earliest_update_us is None else earliest_update_us
        if stamp <= lower_bound or stamp > observed_us or observed_us - stamp > max_age_us:
            return FillEvidence(False, "PAPER_BOOK_NOT_FRESH_AFTER_DECISION")
        side = str(getattr(order, "direction", "")).upper()
        if side not in ("BULLISH", "BEARISH", "LONG", "SHORT", "BUY", "SELL"):
            return FillEvidence(False, "PAPER_BOOK_SIDE_UNSUPPORTED")
        buy = side in ("BULLISH", "LONG", "BUY")
        bids, asks = book["buy"], book["sell"]
        bid, ask = _positive(bids[0]["price"]), _positive(asks[0]["price"])
        if bid >= ask:
            return FillEvidence(False, "PAPER_BOOK_CROSSED")
        level = asks[0] if buy else bids[0]
        price, available = _positive(level["price"]), _positive(level["size"])
        limit, quantity = _positive(getattr(order, "entry", None)), _positive(getattr(order, "quantity", None))
        if quantity_unit == "LINEAR_BASE":
            quantity /= _positive(multiplier)
            step = _positive(contract_step)
            minimum = _positive(minimum_contracts)
            if quantity < minimum or quantity % step != 0:
                return FillEvidence(False, "PAPER_BOOK_CONTRACT_COUNT_INVALID")
        if quantity_unit == "CONTRACTS" and (
            available != available.to_integral_value()
            or quantity != quantity.to_integral_value()
        ):
            # Contract-count venues trade whole contracts. LINEAR_BASE
            # quantities were already step-aligned above (step may be
            # fractional), so integrality must not be re-imposed there.
            return FillEvidence(False, "PAPER_BOOK_CONTRACT_COUNT_INVALID")
        if (buy and price > limit) or (not buy and price < limit):
            return FillEvidence(False, "PAPER_BOOK_LIMIT_NOT_MARKETABLE")
        if quantity > available:
            return FillEvidence(False, "PAPER_BOOK_INSUFFICIENT_DISPLAYED_SIZE")
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        return FillEvidence(False, "PAPER_BOOK_MALFORMED")
    return FillEvidence(True, "PAPER_TOP_OF_BOOK_LIMIT_V1", {
        "model": "PAPER_TOP_OF_BOOK_LIMIT_V1", "region": region, "symbol": symbol,
        "decision_us": decision_us, "book_updated_us": stamp, "observed_us": observed_us,
        "earliest_update_us": lower_bound,
        "side": "BUY" if buy else "SELL", "opposite_price": str(price),
        "displayed_contracts": str(available), "quantity_contracts": str(quantity),
        "modeled_limit_price": str(limit),
    })


class DeltaPublicPaperBook:
    """Fetch an on-demand public snapshot for an explicitly identified region."""
    URLS = {"GLOBAL": "https://api.delta.exchange", "INDIA": "https://api.india.delta.exchange"}

    def __init__(self, *, symbol, region, quantity_unit, multiplier=None,
                 contract_step=None, minimum_contracts=None, fetch=None, clock_us=None):
        self.symbol = symbol
        self.region = region
        self.quantity_unit = quantity_unit
        self.multiplier = multiplier
        self.contract_step = contract_step
        self.minimum_contracts = minimum_contracts
        self.fetch = fetch or self._fetch
        self.clock_us = clock_us or (lambda: time.time_ns() // 1000)

    @classmethod
    def _fetch(cls, region, symbol):
        from urllib.parse import quote
        from core.exchanges.delta.delta_rest import DeltaREST
        client = DeltaREST(base_url=cls.URLS[region], max_retries=0, timeout=3)
        try:
            response = client.get("/v2/l2orderbook/" + quote(symbol, safe=""),
                                  params={"depth": 1})
            if not isinstance(response, dict) or response.get("success") is not True:
                raise ValueError("public order book unavailable")
            return response.get("result")
        finally:
            client.client.close()

    def evaluate(self, order):
        if self.region not in self.URLS or not self.symbol:
            return FillEvidence(False, "PAPER_BOOK_IDENTITY_UNAVAILABLE")
        if self.quantity_unit not in ("CONTRACTS", "LINEAR_BASE"):
            return FillEvidence(False, "PAPER_BOOK_QUANTITY_UNIT_UNVERIFIED")
        decision_us = self.clock_us()
        try:
            book = self.fetch(self.region, self.symbol)
            observed_us = self.clock_us()
        except Exception:
            return FillEvidence(False, "PAPER_BOOK_FETCH_UNAVAILABLE")
        return evaluate_book_fill(order, book, symbol=self.symbol, region=self.region,
                                  decision_us=decision_us, observed_us=observed_us,
                                  quantity_unit=self.quantity_unit, multiplier=self.multiplier,
                                  contract_step=self.contract_step,
                                  minimum_contracts=self.minimum_contracts)

    def evaluate_exit(self, trade, _candle=None, *, requested_exit_reason=""):
        """Model an exit only against a fresh executable opposite-side quote.

        Stops execute at the observed quote, including adverse gaps. Targets
        execute at the target limit when the quote covers the full size.
        """
        if self.region not in self.URLS or not self.symbol:
            return FillEvidence(False, "PAPER_BOOK_IDENTITY_UNAVAILABLE")
        if self.quantity_unit not in ("CONTRACTS", "LINEAR_BASE"):
            return FillEvidence(False, "PAPER_BOOK_QUANTITY_UNIT_UNVERIFIED")
        from types import SimpleNamespace
        decision_us = self.clock_us()
        try:
            book = self.fetch(self.region, self.symbol)
            observed_us = self.clock_us()
            long = str(trade.direction).upper() == "BULLISH"
            if not long and str(trade.direction).upper() != "BEARISH":
                return FillEvidence(False, "PAPER_BOOK_SIDE_UNSUPPORTED")
            price = _positive(book["buy" if long else "sell"][0]["price"])
            stop = _positive(trade.stop_loss)
            target = _positive(trade.take_profit) if trade.take_profit else None
            stopped = price <= stop if long else price >= stop
            targeted = target is not None and (price >= target if long else price <= target)
            limit = price if requested_exit_reason or stopped or not targeted else target
            intent = SimpleNamespace(direction="SELL" if long else "BUY",
                                     entry=limit, quantity=trade.quantity)
            evidence = evaluate_book_fill(
                intent, book, symbol=self.symbol, region=self.region,
                decision_us=decision_us, observed_us=observed_us,
                quantity_unit=self.quantity_unit, multiplier=self.multiplier,
                contract_step=self.contract_step, minimum_contracts=self.minimum_contracts,
                earliest_update_us=int(max(getattr(trade, "entry_time", 0) or 0,
                                          getattr(trade, "last_update_timestamp", 0) or 0)) * 1_000_000,
            )
            if not evidence.accepted:
                return evidence
            if not requested_exit_reason and not stopped and not targeted:
                return FillEvidence(False, "PAPER_EXIT_NOT_TRIGGERED", dict(
                    evidence.details, observed_price=str(price)))
            reason = requested_exit_reason or (("TRAILING_STOP" if trade.exit_mode == "TRAILING_STOP" and
                      (trade.trailing_activated or trade.stop_loss != trade.initial_stop_loss)
                      else "INITIAL_STOP") if stopped else "TAKE_PROFIT")
            details = dict(evidence.details, model="PAPER_EXIT_TOP_OF_BOOK_V1",
                           exit_reason=reason, modeled_exit_price=str(limit))
            return FillEvidence(True, reason, details)
        except Exception:
            return FillEvidence(False, "PAPER_BOOK_FETCH_UNAVAILABLE")

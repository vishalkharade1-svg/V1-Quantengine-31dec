"""Read-only, versioned market-terminal datasets built from provider candles.

This module never feeds the execution pipeline. Times are UTC epoch seconds,
and ranges are half-open. Provider rows are never filled or interpolated.
"""
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

from core.indicators.technical_series import TechnicalPeriods, technical_series
from data.candle_builder import TIMEFRAME_SECONDS

CONTRACT_VERSION = "market-candles/1"
INDICATOR_VERSION = "technical-series/1"
# Intersection of the documented Delta history resolutions and local intervals.
HISTORY_INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "1d")
SOURCES = frozenset(("LIVE_PROVIDER", "HISTORICAL_PROVIDER", "PERSISTED_PROVIDER",
                     "CACHE_PROVIDER", "SYNTHETIC_TEST"))
MAX_PAGE = 1000


class TerminalRequestError(ValueError):
    """An invalid terminal request, distinct from an invalid provider response."""


@dataclass(frozen=True)
class TerminalCandle:
    symbol: str
    timeframe: str
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None
    closed: bool
    source: str
    provider: str
    received_at: int
    validation_status: str = "VALID"

    def __post_init__(self):
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("candle symbol is required")
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise ValueError("candle provider is required")
        if self.timeframe not in HISTORY_INTERVALS:
            raise ValueError("unsupported candle timeframe")
        if (type(self.timestamp) is not int or self.timestamp <= 0
                or self.timestamp % TIMEFRAME_SECONDS[self.timeframe]):
            raise ValueError("candle timestamp must be aligned UTC epoch seconds")
        if type(self.received_at) is not int or self.received_at <= 0:
            raise ValueError("candle receipt time must be positive UTC epoch seconds")
        if self.timestamp > self.received_at:
            raise ValueError("candle timestamp cannot be after its observation")
        if type(self.closed) is not bool:
            raise ValueError("candle finality must be explicit")
        if self.closed and self.timestamp + TIMEFRAME_SECONDS[self.timeframe] > self.received_at:
            raise ValueError("closed candle has not ended by observation time")
        if not isinstance(self.source, str) or self.source not in SOURCES:
            raise ValueError("unsupported candle provenance")
        if self.validation_status != "VALID":
            raise ValueError("only validated candles are accepted")
        values = (self.open, self.high, self.low, self.close)
        if any(isinstance(value, bool) for value in values):
            raise ValueError("candle prices must be finite positive numbers")
        try:
            prices = tuple(float(value) for value in values)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("candle prices must be finite positive numbers") from error
        if not all(math.isfinite(value) and value > 0 for value in prices):
            raise ValueError("candle prices must be finite positive numbers")
        opening, high, low, closing = prices
        if high < max(opening, closing, low) or low > min(opening, closing, high):
            raise ValueError("invalid OHLC geometry")
        if self.volume is not None:
            if isinstance(self.volume, bool):
                raise ValueError("candle volume must be finite and nonnegative")
            try:
                volume = float(self.volume)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("candle volume must be finite and nonnegative") from error
            if not math.isfinite(volume) or volume < 0:
                raise ValueError("candle volume must be finite and nonnegative")

    def __post_init__(self):
        # Direct construction must satisfy the same invariants as
        # normalize_candle(); validation_status is an outcome of those
        # checks, never a caller-supplied claim.
        if self.timeframe not in HISTORY_INTERVALS or self.source not in SOURCES:
            raise ValueError("unsupported timeframe or source")
        if (not isinstance(self.symbol, str) or not self.symbol
                or not isinstance(self.provider, str) or not self.provider
                or type(self.received_at) is not int or self.received_at <= 0):
            raise ValueError("complete provenance is required")
        if type(self.closed) is not bool:
            raise ValueError("finality must be explicit")
        step = TIMEFRAME_SECONDS[self.timeframe]
        if type(self.timestamp) is not int or self.timestamp <= 0 or self.timestamp % step:
            raise ValueError("invalid timestamp")
        values = (self.open, self.high, self.low, self.close)
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError("invalid OHLCV")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError("invalid OHLCV")
        if self.volume is not None and (isinstance(self.volume, bool)
                                         or not isinstance(self.volume, (int, float))
                                         or not math.isfinite(self.volume) or self.volume < 0):
            raise ValueError("invalid OHLCV")
        if self.closed and self.timestamp + step > self.received_at:
            raise ValueError("closed candle has not ended")
        if self.validation_status != "VALID":
            raise ValueError("validation_status must be computed by validation")

    def serialize(self):
        return {**asdict(self), "open_time": self.timestamp,
                "close_time": self.timestamp + TIMEFRAME_SECONDS[self.timeframe]}


def epoch_seconds(value, unit="s"):
    factors = {"s": 1, "ms": 1000, "us": 1000000}
    if unit not in factors or isinstance(value, bool):
        raise ValueError("invalid timestamp unit or value")
    try:
        seconds = Decimal(str(value)) / factors[unit]
        if not seconds.is_finite() or seconds <= 0 or seconds != seconds.to_integral_value():
            raise ValueError("timestamp must be a positive whole second")
        return int(seconds)
    except (InvalidOperation, TypeError, OverflowError) as error:
        raise ValueError("invalid timestamp") from error


def normalize_candle(row, *, symbol, timeframe, source, provider, received_at, closed,
                     timestamp_unit="s"):
    if not isinstance(row, dict):
        raise ValueError("candle must be an object")
    if timeframe not in HISTORY_INTERVALS or source not in SOURCES:
        raise ValueError("unsupported timeframe or source")
    if not symbol or not provider or type(received_at) is not int or received_at <= 0:
        raise ValueError("complete provenance is required")
    if type(closed) is not bool:
        raise ValueError("finality must be explicit")
    for field, expected in (("symbol", symbol), ("timeframe", timeframe)):
        if field in row and row[field] != expected:
            raise ValueError("candle identity mismatch")
    stamp = row.get("timestamp", row.get("time"))
    try:
        parsed = epoch_seconds(stamp, timestamp_unit)
        if parsed > received_at or parsed % TIMEFRAME_SECONDS[timeframe]:
            raise ValueError("invalid timestamp")
        values = [row[k] for k in ("open", "high", "low", "close")]
        if any(isinstance(v, bool) for v in values):
            raise ValueError("invalid prices")
        o, h, l, c = map(float, values)
        volume = row.get("volume")
        if isinstance(volume, bool):
            raise ValueError("invalid volume")
        volume = None if volume is None else float(volume)
    except (KeyError, TypeError, OverflowError) as error:
        raise ValueError("invalid candle") from error
    if (not all(math.isfinite(v) and v > 0 for v in (o, h, l, c))
            or h < max(o, c) or l > min(o, c)
            or (volume is not None and (not math.isfinite(volume) or volume < 0))):
        raise ValueError("invalid OHLCV")
    if closed and parsed + TIMEFRAME_SECONDS[timeframe] > received_at:
        raise ValueError("closed candle has not ended")
    return TerminalCandle(symbol, timeframe, parsed, o, h, l, c, volume, closed,
                          source, provider, received_at)


def merge_candles(*groups):
    """Merge one identity. Closed wins, then live, then latest receipt.

    Equal-priority conflicts use a stable content hash. A changed closed row
    changes the dataset reference, so corrections remain detectable.
    """
    merged = {}
    identity = None
    synthetic = None
    rank = {"SYNTHETIC_TEST": 0, "CACHE_PROVIDER": 1, "PERSISTED_PROVIDER": 2,
            "HISTORICAL_PROVIDER": 3, "LIVE_PROVIDER": 4}
    def priority(c):
        digest = hashlib.sha256(json.dumps(asdict(c), sort_keys=True).encode()).hexdigest()
        return c.closed, rank[c.source], c.received_at, digest
    for group in groups:
        for candle in group:
            is_test = candle.source == "SYNTHETIC_TEST"
            if synthetic is not None and synthetic != is_test:
                raise ValueError("cannot mix synthetic and provider candles")
            synthetic = is_test
            key = (candle.symbol, candle.timeframe, candle.provider)
            if identity is not None and identity != key:
                raise ValueError("cannot merge different candle identities")
            identity = key
            previous = merged.get(candle.timestamp)
            if previous is None or priority(candle) > priority(previous):
                merged[candle.timestamp] = candle
    return tuple(merged[t] for t in sorted(merged))


def dataset_reference(candles, *, content_only=False):
    # The full reference includes observation time for reproducible availability.
    rows = [{k: v for k, v in c.serialize().items()
             if not content_only or k != "received_at"} for c in candles]
    encoded = json.dumps([CONTRACT_VERSION, rows], sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def write_dataset_archive(directory, candles):
    """Explicit research export. Existing content-addressed files are immutable."""
    candles = tuple(candles)
    if not candles or any(not c.closed or c.source == "SYNTHETIC_TEST" for c in candles):
        raise ValueError("only nonempty closed provider datasets can be archived")
    candles = tuple(normalize_candle(c.serialize(), symbol=c.symbol, timeframe=c.timeframe,
                                    source=c.source, provider=c.provider,
                                    received_at=c.received_at, closed=c.closed) for c in candles)
    candles = merge_candles(candles)
    reference = dataset_reference(candles)
    payload = {"contract_version": CONTRACT_VERSION, "reference": reference,
               "candles": [c.serialize() for c in candles]}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (reference.split(":")[1] + ".json")
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(encoded)
    except FileExistsError:
        if path.read_text(encoding="utf-8") != encoded:
            raise ValueError("existing dataset archive does not match its reference")
    return reference


def read_dataset_archive(directory, reference):
    """Read and verify a previously exported provider dataset."""
    import re
    if not isinstance(reference, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", reference):
        raise ValueError("invalid dataset reference")
    path = Path(directory) / (reference.split(":")[1] + ".json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("contract_version") != CONTRACT_VERSION or payload.get("reference") != reference:
        raise ValueError("unsupported or mismatched dataset archive")
    candles = tuple(normalize_candle(
        row, symbol=row["symbol"], timeframe=row["timeframe"], source=row["source"],
        provider=row["provider"], received_at=row["received_at"], closed=row["closed"])
        for row in payload["candles"])
    if (not candles or any(not c.closed or c.source == "SYNTHETIC_TEST" for c in candles)
            or merge_candles(candles) != candles or dataset_reference(candles) != reference):
        raise ValueError("dataset archive failed validation")
    return candles


def missing_ranges(candles, timeframe):
    step = TIMEFRAME_SECONDS[timeframe]
    return [{"start": a.timestamp + step, "end": b.timestamp,
             "missing": (b.timestamp - a.timestamp) // step - 1}
            for a, b in zip(candles, candles[1:]) if b.timestamp > a.timestamp + step]


def indicator_registry(periods=None):
    p = periods or TechnicalPeriods()
    # Descriptions refer to technical_series, the shared calculation path used
    # by the terminal and research exports. They are JSON-serializable so a
    # research consumer can discover the same definitions as the chart.
    definitions = {
        "sma": {"name": "Simple moving average", "inputs": ["close"],
                "parameters": {"average": p.average}, "outputs": ["sma"],
                "formula": "sum of the last N closes / N", "display": "overlay"},
        "ema": {"name": "Exponential moving average", "inputs": ["close"],
                "parameters": {"average": p.average}, "outputs": ["ema"],
                "formula": "SMA seed; EMA = 2/(N+1) * close + (1-2/(N+1)) * prior EMA",
                "display": "overlay"},
        "rsi": {"name": "Relative strength index", "inputs": ["close"],
                "parameters": {"rsi": p.rsi}, "outputs": ["rsi"],
                "formula": "100 - 100/(1 + Wilder average gain / Wilder average loss); zero loss gives 100",
                "display": "panel"},
        "macd": {"name": "Moving average convergence divergence", "inputs": ["close"],
                 "parameters": {"macd_fast": p.macd_fast, "macd_slow": p.macd_slow,
                                "macd_signal": p.macd_signal},
                 "outputs": ["macd", "macd_signal", "macd_histogram"],
                 "formula": "fast EMA - slow EMA; signal is EMA of MACD; histogram is MACD - signal",
                 "display": "panel"},
        "bollinger": {"name": "Bollinger bands", "inputs": ["close"],
                      "parameters": {"bollinger": p.bollinger, "bollinger_width": p.bollinger_width},
                      "outputs": ["bollinger_lower", "bollinger_middle", "bollinger_upper"],
                      "formula": "SMA +/- width * population standard deviation of N closes",
                      "display": "overlay"},
        "atr": {"name": "Average true range", "inputs": ["high", "low", "close"],
                "parameters": {"atr": p.atr}, "outputs": ["atr"],
                "formula": "Wilder average of max(high-low, abs(high-prior close), abs(low-prior close)); first TR is high-low",
                "display": "panel"},
        "vwap": {"name": "UTC-day volume weighted average price", "inputs": ["high", "low", "close", "volume"],
                 "parameters": {}, "outputs": ["vwap"],
                 "formula": "sum(typical price * volume) / sum(volume) since observed UTC midnight",
                 "display": "overlay"},
        "obv": {"name": "On-balance volume", "inputs": ["close", "volume"],
                "parameters": {}, "outputs": ["obv"],
                "formula": "cumulative signed volume (+vol on up close, -vol on down close, 0 on flat); missing volume makes it unavailable thereafter",
                "display": "panel"},
        "roc": {"name": "Rate of change", "inputs": ["close"],
                "parameters": {"roc": p.roc}, "outputs": ["roc"],
                "formula": "(close / close N bars ago - 1) * 100",
                "display": "panel"},
        "donchian": {"name": "Donchian channels", "inputs": ["high", "low"],
                     "parameters": {"donchian": p.donchian},
                     "outputs": ["donchian_upper", "donchian_lower"],
                     "formula": "max high / min low of the last N bars",
                     "display": "overlay"},
        "stochastic": {"name": "Stochastic %K", "inputs": ["high", "low", "close"],
                       "parameters": {"stochastic": p.stochastic},
                       "outputs": ["stochastic_k"],
                       "formula": "(close - min low N) / (max high N - min low N) * 100; zero range gives null",
                       "display": "panel"},
    }
    for key, definition in definitions.items():
        definition.update({"calculation": "technical_series/" + key,
                           "warmup_bars": ({"sma": p.average, "ema": p.average,
                                            "rsi": p.rsi + 1, "macd": p.macd_slow,
                                            "bollinger": p.bollinger, "atr": p.atr,
                                            "obv": 1, "roc": p.roc + 1,
                                            "donchian": p.donchian,
                                            "stochastic": p.stochastic,
                                            "vwap": "complete UTC-day prefix"})[key],
                           "closed_only": True, "gap_behavior": "restart warm-up",
                           "unavailable_value": None})
        definition["parameter_schema"] = {
            name: ({"type": "number", "minimum": 0.5, "maximum": 5.0}
                   if name == "bollinger_width" else
                   {"type": "integer", "minimum": 2, "maximum": 200})
            for name in definition["parameters"]
        }
    definitions["macd"]["constraints"] = ["macd_fast < macd_slow"]
    definitions["macd"]["output_warmup_bars"] = {
        "macd": p.macd_slow,
        "macd_signal": p.macd_slow + p.macd_signal - 1,
        "macd_histogram": p.macd_slow + p.macd_signal - 1,
    }
    definitions["vwap"]["requirements"] = ["observed UTC midnight", "continuous candles", "reported volume"]
    return {
        "version": INDICATOR_VERSION, "parameters": asdict(p), "definitions": definitions,
        "warmup_bars": {"sma": p.average, "ema": p.average, "rsi": p.rsi + 1,
                        "atr": p.atr, "macd": p.macd_slow,
                        "macd_signal": p.macd_slow + p.macd_signal - 1,
                        "bollinger": p.bollinger, "vwap": "UTC session from midnight",
                        "obv": 1, "roc": p.roc + 1, "donchian": p.donchian,
                        "stochastic": p.stochastic},
        "alignment": "candle open timestamp; availability bounded by observed receipt",
        "missing_data": "reset on gaps; null during warm-up",
        "vwap_basis": "UTC day, typical price weighted by reported volume",
    }


def indicator_dataset(candles, timeframe, periods=None):
    p = periods or TechnicalPeriods()
    closed = tuple(c for c in candles if c.closed)
    if any(c.timeframe != timeframe for c in closed) or len({
            (c.symbol, c.provider) for c in closed}) > 1:
        raise ValueError("indicator candle identity mismatch")
    if any(c.source == "SYNTHETIC_TEST" for c in closed):
        raise ValueError("synthetic data cannot enter a provider dataset")
    step = TIMEFRAME_SECONDS[timeframe]
    bars = [SimpleNamespace(**c.serialize()) for c in closed]
    values = technical_series(bars, p, continuous_interval_seconds=step,
                              utc_day_interval_seconds=step if 86400 % step == 0 else None)
    available = 0
    aligned = []
    for candle, value in zip(closed, values):
        available = max(available, candle.received_at, candle.timestamp + step)
        aligned.append({**value, "bar_close_time": candle.timestamp + step,
                        "available_at": available, "status": "CLOSED"})
    return {"dataset_reference": dataset_reference(closed),
            "content_reference": dataset_reference(closed, content_only=True),
            "registry": indicator_registry(p),
            "values": aligned}


def load_history_page(history, *, symbol, timeframe, end, count, now, period=20,
                      macd=(12, 26, 9), band_width=2.0, rsi_period=14,
                      atr_period=14, band_period=20, clock=None):
    if timeframe not in HISTORY_INTERVALS:
        raise TerminalRequestError("unsupported timeframe")
    if type(count) is not int or not 1 <= count <= MAX_PAGE:
        raise TerminalRequestError("invalid page size")
    if type(end) is not int or end < 0 or type(now) is not int or now <= 0:
        raise TerminalRequestError("invalid range")
    if any(type(n) is not int or not 2 <= n <= 200
           for n in (period, rsi_period, atr_period, band_period)):
        raise TerminalRequestError("invalid indicator period")
    if (not isinstance(macd, (tuple, list)) or len(macd) != 3 or
            any(type(n) is not int or not 2 <= n <= 200 for n in macd)
            or macd[0] >= macd[1] or isinstance(band_width, bool)
            or not isinstance(band_width, (int, float)) or not math.isfinite(band_width)
            or not 0.5 <= band_width <= 5):
        raise TerminalRequestError("invalid MACD or Bollinger parameters")
    step = TIMEFRAME_SECONDS[timeframe]
    # end is an exclusive UTC boundary. Zero requests the latest closed bar.
    stop = min(end or now, now) // step * step
    start = max(step, stop - count * step)
    if stop <= start:
        raise TerminalRequestError("empty requested range")
    raw = history.candle_rows(symbol, resolution=timeframe, start=start, end=stop - 1)
    fallback_attempts = 0
    if not raw:
        # Delta can return an empty narrow window while a wider range contains
        # the same recent rows. Keep only rows inside the original request.
        widths = [min(2000, max(count * 3, 1440)) * step]
        if timeframe == "1m":
            widths.extend((2 * 86400, 3 * 86400))
        for width in sorted(set(widths)):
            wider_start = max(step, stop - width)
            if wider_start >= start:
                continue
            fallback_attempts += 1
            wider = history.candle_rows(symbol, resolution=timeframe,
                                        start=wider_start, end=stop - 1)
            raw = [row for row in wider if isinstance(row, dict)
                   and str(row.get("time", "")).isdigit()
                   and start <= int(row["time"]) < stop]
            if raw:
                break
    observed = int(clock()) if clock is not None else now
    if observed < now:
        raise ValueError("observation clock moved backwards")
    valid, rejected = [], 0
    for row in raw:
        try:
            candle = normalize_candle(row, symbol=symbol, timeframe=timeframe,
                                      source="HISTORICAL_PROVIDER", provider="DELTA",
                                      received_at=observed, closed=True)
            if not start <= candle.timestamp < stop:
                raise ValueError("outside requested range")
            valid.append(candle)
        except (ValueError, TypeError):
            rejected += 1
    candles = merge_candles(valid)
    duplicate_rows = len(valid) - len(candles)
    original_gaps = missing_ranges(candles, timeframe)
    backfill = {"attempted": 0, "recovered": 0, "errors": []}
    for gap in original_gaps[:3]:
        backfill["attempted"] += 1
        try:
            recovered = history.candle_rows(symbol, resolution=timeframe,
                                            start=gap["start"], end=gap["end"] - 1)
            additions = []
            for row in recovered:
                try:
                    c = normalize_candle(row, symbol=symbol, timeframe=timeframe,
                                         source="HISTORICAL_PROVIDER", provider="DELTA",
                                         received_at=int(clock()) if clock else observed,
                                         closed=True)
                    if gap["start"] <= c.timestamp < gap["end"]:
                        additions.append(c)
                except (ValueError, TypeError):
                    continue
            before = len(candles)
            candles = merge_candles(candles, additions)
            backfill["recovered"] += len(candles) - before
        except Exception as error:
            backfill["errors"].append(type(error).__name__)
    remaining_gaps = missing_ranges(candles, timeframe)
    backfill["status"] = ("NOT_NEEDED" if not original_gaps else
                          "RECOVERED" if not remaining_gaps else "INCOMPLETE")
    periods = TechnicalPeriods(average=period, rsi=rsi_period, atr=atr_period, bollinger=band_period,
                               bollinger_width=band_width, macd_fast=macd[0],
                               macd_slow=macd[1], macd_signal=macd[2])
    indicators = indicator_dataset(candles, timeframe, periods)
    return {"contract_version": CONTRACT_VERSION, "symbol": symbol, "timeframe": timeframe,
            "provider": "DELTA", "source": "HISTORICAL_PROVIDER",
            "requested_start": start, "requested_end": stop,
            "received_at": max([observed] + [c.received_at for c in candles]),
            "earliest": candles[0].timestamp if candles else None,
            "latest": candles[-1].timestamp if candles else None,
            "older_end": start if start > step else None,
            "rejected_rows": rejected, "duplicate_rows": duplicate_rows,
            "wider_window_retry": bool(fallback_attempts), "fallback_attempts": fallback_attempts,
            "gaps": remaining_gaps, "original_gaps": original_gaps, "backfill": backfill,
            "incomplete": len(candles) != (stop - start) // step or rejected > 0,
            "candles": [c.serialize() for c in candles], "indicators": indicators}


def terminal_latest_snapshot(transport, symbol, now, instrument=None):
    """Read the selected transport's existing state without subscribing or polling."""
    stats = transport.stats(symbol).get(symbol, {})
    state = transport.stream.store.snapshot("DELTA", symbol)
    current = state.candles.get(transport.resolution) if state else None
    candle = None
    if current is not None:
        try:
            candle = normalize_candle(
                {"timestamp": current.candle_start_timestamp, "open": current.open,
                 "high": current.high, "low": current.low, "close": current.close,
                 "volume": current.volume},
                symbol=symbol, timeframe=transport.resolution, source="LIVE_PROVIDER",
                provider="DELTA", received_at=current.provenance.receipt_timestamp,
                closed=current.closed,
            ).serialize()
        except (ValueError, TypeError):
            candle = None
    last = stats.get("last_market_data")
    step = TIMEFRAME_SECONDS[transport.resolution]
    age = now - candle["close_time"] if candle else None
    fresh = (isinstance(last, int) and 0 <= now - last <= transport.expected_delivery_idle_seconds
             and not stats.get("last_error") and age is not None
             and -step <= age <= transport.max_candle_age_seconds)
    # A stopped/blocked poller is not "connecting": no fresh data can
    # arrive until the subscription owner resubscribes the symbol.
    blocked_symbols = getattr(transport, "_blocked_symbols", None) or set()
    stopped_map = getattr(transport, "_stopped", None) or {}
    blocked = symbol in blocked_symbols
    stopped = bool(stopped_map.get(symbol, False)) if isinstance(stopped_map, dict) else False
    if blocked or stopped or bool(getattr(transport, "_closed", False)):
        connection_state = "DISCONNECTED"
    elif fresh:
        connection_state = "LIVE"
    elif stats.get("failures"):
        connection_state = "RECONNECTING"
    elif last is None and not stats.get("last_ok"):
        connection_state = "CONNECTING"
    else:
        connection_state = "STALE"
    return {"symbol": symbol, "timeframe": transport.resolution,
            "transport": "DELTA_PUBLIC_REST", "fresh": bool(fresh),
            "connection_state": connection_state,
            "polls": stats.get("polls"), "failures": stats.get("failures"),
            "blocked": blocked, "stopped": stopped,
            "last_error_detail": stats.get("last_error_detail"),
            "instrument": {"display_symbol": symbol, "provider_symbol": symbol,
                           "provider": "DELTA",
                           "base_asset": getattr(instrument, "underlying_asset", None) or None,
                           "quote_asset": getattr(instrument, "quote_asset", None) or None,
                           "product_type": getattr(instrument, "product_type", None),
                           "availability": "FRESH" if fresh else "STALE_OR_UNAVAILABLE"},
            "last_received": last, "last_successful_poll": stats.get("last_ok"),
            "last_provider_response": stats.get("last_provider_response_at"),
            "delivered_closed_candles": stats.get("delivered", 0),
            "provider_rows_received": stats.get("provider_rows_received", 0),
            "provider_rows_rejected": stats.get("provider_rows_rejected", 0),
            "last_error": stats.get("last_error"), "watermark": stats.get("watermark"),
            "max_idle_seconds": transport.expected_delivery_idle_seconds,
            "candle": candle, "observed_at": now,
            "documented_history_intervals": list(HISTORY_INTERVALS)}

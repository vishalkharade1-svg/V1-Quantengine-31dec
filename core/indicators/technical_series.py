"""Causal, aligned technical series for charting and research.

Callers supply one instrument's already admitted, closed bars in chronological
order. This module performs calculations only and never registers a strategy.
UTC-day measures require an explicit interval and a complete observed session.
"""

from dataclasses import dataclass
import math

from core.indicators.adx import ADX
from core.indicators.atr import ATR
from core.indicators.ema import EMA
from core.indicators.rsi import RSI
from core.indicators.sma import SMA


@dataclass(frozen=True)
class TechnicalPeriods:
    average: int = 20
    rsi: int = 14
    atr: int = 14
    adx: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    bollinger: int = 20
    bollinger_width: float = 2.0
    supertrend_width: float = 3.0
    volume_average: int = 20
    donchian: int = 20
    stochastic: int = 14
    roc: int = 10

    def __post_init__(self):
        for name in ("average", "rsi", "atr", "adx", "macd_fast",
                     "macd_slow", "macd_signal", "bollinger", "volume_average",
                     "donchian", "stochastic", "roc"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.macd_fast >= self.macd_slow:
            raise ValueError("MACD fast period must be smaller than slow period")
        for name in ("bollinger_width", "supertrend_width"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class _Bar:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("OHLCV values must be numeric")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("OHLCV values must be finite")
    return value


def _bars(source):
    bars = []
    instrument = None
    for item in source:
        symbol = getattr(item, "symbol", None)
        if symbol:
            if instrument is not None and symbol != instrument:
                raise ValueError("candles must belong to one instrument")
            instrument = symbol
        if getattr(item, "closed", False) is not True:
            raise ValueError("only closed candles may be calculated")
        stamp = getattr(item, "timestamp", None)
        if isinstance(stamp, bool) or not isinstance(stamp, int) or stamp <= 0:
            raise ValueError("candle timestamp must be positive epoch seconds")
        if bars and stamp <= bars[-1].timestamp:
            raise ValueError("candle timestamps must be strictly increasing")
        o, h, l, c = (_number(getattr(item, key, None)) for key in ("open", "high", "low", "close"))
        if l > min(o, c) or h < max(o, c) or h < l:
            raise ValueError("invalid candle OHLC geometry")
        volume = getattr(item, "volume", None)
        volume = None if volume is None else _number(volume)
        if volume is not None and volume < 0:
            raise ValueError("volume must be nonnegative")
        bars.append(_Bar(stamp, o, h, l, c, volume))
    return bars


def _ema_values(values, period):
    """SMA-seeded EMA of an uninterrupted numeric series."""
    result = [None] * len(values)
    if len(values) < period:
        return result
    current = sum(values[:period]) / period
    result[period - 1] = current
    alpha = 2 / (period + 1)
    for i in range(period, len(values)):
        current += alpha * (values[i] - current)
        result[i] = current
    return result


def technical_series(source, periods=None, *, utc_day_interval_seconds=None,
                     continuous_interval_seconds=None):
    """Return one result per closed bar, with None during warm-up.

    Set utc_day_interval_seconds only for a venue where UTC-day sessions are
    appropriate. VWAP uses typical price (H+L+C)/3. Missing volume makes that
    day's VWAP unavailable. Previous-day levels require a complete UTC day.
    When a continuity interval is supplied, a gap restarts indicator warm-up.
    """
    p = periods or TechnicalPeriods()
    if not isinstance(p, TechnicalPeriods):
        raise TypeError("periods must be TechnicalPeriods")
    continuity = continuous_interval_seconds
    if continuity is not None:
        if isinstance(continuity, bool) or not isinstance(continuity, int) or continuity <= 0:
            raise ValueError("continuity interval must be a positive integer")
        source = tuple(source)
        checked = _bars(source)
        if any(bar.timestamp % continuity for bar in checked):
            raise ValueError("candles must align to the continuity interval")
        boundaries = [0] + [i for i in range(1, len(checked))
                            if checked[i].timestamp - checked[i - 1].timestamp != continuity]
        boundaries.append(len(checked))
        return tuple(row for start, end in zip(boundaries, boundaries[1:])
                     for row in technical_series(source[start:end], p,
                         utc_day_interval_seconds=utc_day_interval_seconds))
    interval = utc_day_interval_seconds
    if interval is not None and (isinstance(interval, bool) or not isinstance(interval, int)
                                 or interval <= 0 or 86400 % interval):
        raise ValueError("UTC day interval must be a positive divisor of 86400")
    bars = _bars(source)
    if not bars:
        return ()
    if interval is not None and any(b.timestamp % interval for b in bars):
        raise ValueError("candles must align to the UTC day interval")

    sma = SMA(p.average).calculate(bars)
    ema = EMA(p.average).calculate(bars)
    rsi = RSI(p.rsi).calculate(bars)
    atr = ATR(p.atr).calculate(bars)
    adx = ADX(p.adx).calculate(bars)
    fast = EMA(p.macd_fast).calculate(bars)
    slow = EMA(p.macd_slow).calculate(bars)
    macd = [a - b if a is not None and b is not None else None for a, b in zip(fast, slow)]
    signal_tail = _ema_values([v for v in macd if v is not None], p.macd_signal)
    signal = [None] * (len(bars) - len(signal_tail)) + signal_tail

    rows = []
    obv_running = None
    obv_broken = False
    upper_band = lower_band = trend = None
    day = None
    day_count = 0
    day_complete = False
    day_high = day_low = cumulative_value = cumulative_volume = None
    previous_high = previous_low = None
    last_stamp = None
    for i, bar in enumerate(bars):
        band_middle = band_upper = band_lower = None
        if i + 1 >= p.bollinger:
            closes = [b.close for b in bars[i + 1 - p.bollinger:i + 1]]
            band_middle = sum(closes) / p.bollinger
            deviation = math.sqrt(sum((v - band_middle) ** 2 for v in closes) / p.bollinger)
            band_upper = band_middle + p.bollinger_width * deviation
            band_lower = band_middle - p.bollinger_width * deviation
        volumes = [b.volume for b in bars[max(0, i + 1 - p.volume_average):i + 1]]
        volume_average = (sum(volumes) / p.volume_average
                          if len(volumes) == p.volume_average and None not in volumes else None)

        # OBV: cumulative signed volume; any missing volume makes the
        # series unavailable from that bar onward (never zero-filled).
        if bar.volume is None:
            obv_broken = True
            obv_value = None
        elif obv_broken:
            obv_value = None
        elif i == 0:
            obv_running = bar.volume
            obv_value = obv_running
        else:
            previous_close = bars[i - 1].close
            if bar.close > previous_close:
                obv_running += bar.volume
            elif bar.close < previous_close:
                obv_running -= bar.volume
            obv_value = obv_running
        roc_value = ((bar.close / bars[i - p.roc].close - 1.0) * 100.0
                     if i >= p.roc else None)
        donchian_upper = donchian_lower = None
        if i + 1 >= p.donchian:
            window = bars[i + 1 - p.donchian:i + 1]
            donchian_upper = max(b.high for b in window)
            donchian_lower = min(b.low for b in window)
        stochastic_k = None
        if i + 1 >= p.stochastic:
            window = bars[i + 1 - p.stochastic:i + 1]
            highest = max(b.high for b in window)
            lowest = min(b.low for b in window)
            stochastic_k = (None if highest == lowest
                            else (bar.close - lowest) / (highest - lowest) * 100.0)

        supertrend = None
        if atr[i] is not None:
            midpoint = (bar.high + bar.low) / 2
            basic_upper = midpoint + p.supertrend_width * atr[i]
            basic_lower = midpoint - p.supertrend_width * atr[i]
            if upper_band is None:
                upper_band, lower_band, trend = basic_upper, basic_lower, -1
            else:
                prev_close = bars[i - 1].close
                upper_band = basic_upper if basic_upper < upper_band or prev_close > upper_band else upper_band
                lower_band = basic_lower if basic_lower > lower_band or prev_close < lower_band else lower_band
                if trend == -1 and bar.close > upper_band:
                    trend = 1
                elif trend == 1 and bar.close < lower_band:
                    trend = -1
            supertrend = lower_band if trend == 1 else upper_band

        vwap = session_high = session_low = None
        if interval is not None:
            current_day = bar.timestamp // 86400
            if current_day != day:
                complete_previous = (day is not None and current_day == day + 1
                                     and day_complete and day_count * interval == 86400)
                previous_high = day_high if complete_previous else None
                previous_low = day_low if complete_previous else None
                day, day_count = current_day, 0
                day_complete = bar.timestamp % 86400 == 0
                day_high, day_low = bar.high, bar.low
                cumulative_value = cumulative_volume = 0.0
                last_stamp = None
            if last_stamp is not None and bar.timestamp != last_stamp + interval:
                day_complete = False
            day_count += 1
            day_high, day_low = max(day_high, bar.high), min(day_low, bar.low)
            if bar.volume is None or cumulative_volume is None:
                cumulative_value = cumulative_volume = None
            else:
                cumulative_value += (bar.high + bar.low + bar.close) / 3 * bar.volume
                cumulative_volume += bar.volume
            if day_complete:
                session_high, session_low = day_high, day_low
                if cumulative_volume:
                    vwap = cumulative_value / cumulative_volume
            last_stamp = bar.timestamp

        rows.append({
            "timestamp": bar.timestamp, "sma": sma[i], "ema": ema[i],
            "rsi": rsi[i], "atr": atr[i], "adx": adx[i],
            "macd": macd[i], "macd_signal": signal[i],
            "macd_histogram": macd[i] - signal[i] if signal[i] is not None else None,
            "bollinger_middle": band_middle, "bollinger_upper": band_upper,
            "bollinger_lower": band_lower, "supertrend": supertrend,
            "supertrend_direction": trend, "volume": bar.volume,
            "obv": obv_value, "roc": roc_value,
            "donchian_upper": donchian_upper, "donchian_lower": donchian_lower,
            "stochastic_k": stochastic_k,
            "volume_average": volume_average, "vwap": vwap,
            "session_high": session_high, "session_low": session_low,
            "previous_day_high": previous_high, "previous_day_low": previous_low,
        })
    return tuple(rows)


def technical_at(candles, decision_bar, periods=None, *, utc_day_interval_seconds=None):
    """Research/backtest snapshot using only bars strictly before decision_bar."""
    if isinstance(decision_bar, bool) or not isinstance(decision_bar, int):
        raise ValueError("decision_bar must be an integer")
    if not 0 <= decision_bar <= len(candles):
        raise ValueError("decision_bar is outside the candle sequence")
    rows = technical_series(candles[:decision_bar], periods,
                            utc_day_interval_seconds=utc_day_interval_seconds)
    return rows[-1] if rows else None

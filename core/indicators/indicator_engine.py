"""
====================================================

Indicator Engine

Canonical Institutional Indicator Engine

Owner of IndicatorCache.

Pipeline publishes ONLY the IndicatorCache
through PipelineContext.indicators.

====================================================
"""

from core.common.base_engine import BaseEngine
from core.indicators.indicator_cache import IndicatorCache
from core.common.logging_config import get_logger

import math

log = get_logger(__name__)


def _validate_indicator_bars(bars):
    """Shared admission for the pipeline indicator path.

    Reject forming bars, non-increasing timestamps, and non-finite or
    geometrically impossible OHLCV instead of smoothing them into
    strategy inputs. Fields a bar does not carry (minimal test fakes)
    are not invented: only present values are checked.
    """
    previous = None
    for index, bar in enumerate(bars):
        stamp = getattr(bar, "timestamp", None)
        if (
            isinstance(stamp, bool)
            or not isinstance(stamp, (int, float))
            or not math.isfinite(stamp)
            or stamp < 0
        ):
            raise ValueError(
                "indicator bar {} has an invalid timestamp".format(index)
            )
        if previous is not None and stamp <= previous:
            raise ValueError(
                "indicator bars must have strictly increasing timestamps "
                "(bar {})".format(index)
            )
        previous = stamp
        if getattr(bar, "closed", True) is not True:
            raise ValueError(
                "indicator bar {} is not closed; forming candles are "
                "excluded from indicator calculation".format(index)
            )
        prices = {}
        for field in ("open", "high", "low", "close"):
            value = getattr(bar, field, None)
            if value is None:
                if field == "close":
                    raise ValueError(
                        "indicator bar {} is missing close".format(index)
                    )
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(
                    "indicator bar {} has non-finite {}".format(index, field)
                )
            prices[field] = value
        if len(prices) == 4 and (
            prices["high"] < max(prices["open"], prices["close"])
            or prices["low"] > min(prices["open"], prices["close"])
            or prices["high"] < prices["low"]
        ):
            raise ValueError(
                "indicator bar {} has impossible OHLC geometry".format(index)
            )
        volume = getattr(bar, "volume", None)
        if volume is not None and (
            isinstance(volume, bool)
            or not isinstance(volume, (int, float))
            or not math.isfinite(volume)
            or volume < 0
        ):
            raise ValueError(
                "indicator bar {} has invalid volume".format(index)
            )


class IndicatorEngine(BaseEngine):

    priority = 10

    dependencies = []

    enabled = True

    # -------------------------------------------------

    def __init__(self):

        super().__init__()

        self.cache = IndicatorCache()

        self.indicators = []

    # -------------------------------------------------

    def register(
        self,
        indicator,
    ):

        name = getattr(indicator, "name", None)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("indicator requires a non-empty name")
        if not callable(getattr(indicator, "calculate", None)) or not callable(
            getattr(indicator, "update", None)
        ):
            raise ValueError("indicator requires calculate/update callables")
        for existing in self.indicators:
            if existing is not indicator and getattr(existing, "name", None) == name:
                raise ValueError(
                    "duplicate indicator registration for %r" % name
                )

        if indicator not in self.indicators:

            self.indicators.append(indicator)

    # -------------------------------------------------

    def unregister(
        self,
        indicator,
    ):

        if indicator in self.indicators:

            self.indicators.remove(indicator)

            self.cache.data.pop(
                indicator.name,
                None,
            )

    # -------------------------------------------------

    def calculate(
        self,
        bars,
    ):

        _validate_indicator_bars(bars)

        self.cache.clear()

        for indicator in self.indicators:

            values = indicator.calculate(bars)

            log.debug(
                "%s calculated: %d values, last5=%s",
                indicator.name,
                len(values),
                values[-5:] if len(values) >= 5 else values,
            )

            self.cache.set(
                indicator.name,
                values,
            )

        return self.cache

    # -------------------------------------------------

    def update(
        self,
        bars,
    ):

        if not bars:

            # No new data: leave the existing cache intact.
            # Feeding an empty window would recompute every
            # indicator to zero length, wipe the series, and
            # make latest() return None for a cache that
            # already holds valid values.
            return self.cache

        _validate_indicator_bars(bars)

        for indicator in self.indicators:

            values = indicator.update(bars)

            log.debug(
                "%s updated: bars=%d values=%d last=%s",
                indicator.name,
                len(bars),
                len(values),
                values[-1] if values else None,
            )

            self.cache.set(
                indicator.name,
                values,
            )

        log.debug(
            "Indicator cache updated: keys=%s",
            list(self.cache.data.keys()),
        )

        return self.cache

    # -------------------------------------------------

    def analyze(
        self,
        context,
    ):
        """
        Calculate every registered indicator and publish
        the IndicatorCache into the PipelineContext.

        IndicatorEngine owns the cache. InstitutionalPipeline
        drives the engine directly through update()/calculate()
        and publishes the shared cache itself, so analyze() is
        normally NOT reached through the engine registry.

        If analyze() is still invoked (an IndicatorEngine was
        accidentally registered into the engine list), it MUST
        converge on the exact same shared cache instead of
        publishing a fresh or empty one -- otherwise
        context.indicators silently detaches from
        IndicatorEngine.cache and downstream engines all see an
        empty key set (the historical "Cache keys = []" bug).
        """

        if not self.indicators:

            log.error(
                "IndicatorEngine.analyze() called with no "
                "registered indicators. Refusing to publish an "
                "empty/detached cache -- register indicators "
                "first (InstitutionalPipeline does this "
                "automatically)."
            )

            return None

        cache = self.update(
            list(context.candles),
        )

        context.indicators = self.cache

        return cache

    # -------------------------------------------------

    def latest(
        self,
        name,
    ):

        return self.cache.latest(name)

    # -------------------------------------------------

    def validate(
        self,
        context,
    ):

        return context.candle_count > 0

    # -------------------------------------------------

    def reset(
        self,
    ):

        for indicator in self.indicators:

            indicator.clear()

        self.cache.clear()
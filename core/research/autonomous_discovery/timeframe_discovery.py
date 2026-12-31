"""Automatic timeframe discovery and data-eligibility assessment."""
from __future__ import annotations

from core.research.strategy_lab import classify_timing_class

SUPPORTED_INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d")
MIN_ELIGIBLE_BARS = 200


def assess_timeframes(service, symbol, *, min_bars=MIN_ELIGIBLE_BARS):
    """Assess every supported interval for one symbol from real datasets."""
    datasets = []
    if service is not None and callable(getattr(service, "list_datasets", None)):
        datasets = service.list_datasets(symbol)
    by_timeframe = {}
    for dataset in datasets:
        by_timeframe.setdefault(dataset["timeframe"], dataset)
    out = []
    for timeframe in SUPPORTED_INTERVALS:
        dataset = by_timeframe.get(timeframe)
        if dataset is None:
            out.append({
                "timeframe": timeframe, "eligible": False,
                "status": "NO_DATASET",
                "reasons": ["no local dataset for %s %s" % (symbol, timeframe)],
            })
            continue
        reasons = []
        if dataset["rows"] < min_bars:
            reasons.append("only %d closed bars (<%d warm-up minimum)"
                           % (dataset["rows"], min_bars))
        if dataset.get("misaligned_timestamps"):
            reasons.append("%d misaligned timestamps" % dataset["misaligned_timestamps"])
        timing = dataset.get("data_timing_class") or classify_timing_class(
            {"source": "UNVERIFIED_LOCAL_CACHE"})
        gaps = dataset.get("estimated_missing_candles", 0)
        # Gaps do not block discovery/backtesting; they are recorded and
        # fail the stricter qualification integrity gate instead.
        if gaps:
            reasons.append("%d estimated missing candles (recorded; blocks qualification, not discovery)" % gaps)
            gap_blocking = False
        else:
            gap_blocking = False
        blocking = [r for r in reasons if "warm-up" in r or "misaligned" in r]
        out.append({
            "timeframe": timeframe,
            "eligible": not blocking,
            "status": "ELIGIBLE" if not blocking else "INELIGIBLE",
            "dataset_sha256": dataset["sha256"],
            "rows": dataset["rows"],
            "first_timestamp": dataset["first_timestamp"],
            "last_timestamp": dataset["last_timestamp"],
            "gap_intervals": dataset.get("gap_interval_count", 0),
            "estimated_missing_candles": gaps,
            "misaligned_timestamps": dataset.get("misaligned_timestamps", 0),
            "data_timing_class": timing,
            "reasons": reasons,
        })
    return out


def eligible_timeframes(service, symbol, *, min_bars=MIN_ELIGIBLE_BARS):
    return [row for row in assess_timeframes(service, symbol, min_bars=min_bars)
            if row["eligible"]]

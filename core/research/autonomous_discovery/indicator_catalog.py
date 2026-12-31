"""Inventory of genuinely implemented indicators and scanners.

Every entry is verified against the actual repository at catalog-build
time (import check). Families that are not implemented are recorded
as NOT_IMPLEMENTED opportunities — never dressed up as available.
Indicator math itself lives in `core/indicators/technical_series.py`
(contract `technical-series/1`) and the legacy classes; this catalog
only describes them.
"""
from __future__ import annotations

import importlib

from core.research.strategy_lab import ENGINE_VERSION

CATALOG_SCHEMA = "quantengine.autonomous-catalog.v1"


def _available(module_path, symbol):
    try:
        module = importlib.import_module(module_path)
        return hasattr(module, symbol)
    except Exception:
        return False


# id, name, category, module, symbol, inputs, parameters, min_history, warmup, notes
_INDICATORS = (
    ("sma", "Simple moving average", "trend", "core.indicators.sma", "SMA",
     ("close",), {"period": (2, 200)}, 2, "period",
     "Arithmetic mean of last N closes; null during warm-up."),
    ("ema", "Exponential moving average", "trend", "core.indicators.ema", "EMA",
     ("close",), {"period": (2, 200)}, 2, "period",
     "SMA-seeded EMA, alpha=2/(N+1)."),
    ("rsi", "Relative strength index", "momentum", "core.indicators.rsi", "RSI",
     ("close",), {"period": (2, 200)}, 3, "period+1",
     "Wilder smoothing; flat series returns 100 (documented convention)."),
    ("macd", "MACD", "momentum", "core.indicators.technical_series", "technical_series",
     ("close",), {"fast": (2, 100), "slow": (3, 200), "signal": (2, 100)}, 26, "slow+signal-1",
     "Fast EMA minus slow EMA; SMA-seeded signal EMA; histogram derived."),
    ("bollinger", "Bollinger Bands", "volatility", "core.indicators.technical_series", "technical_series",
     ("close",), {"period": (2, 200), "width": (0.5, 5.0)}, 2, "period",
     "SMA ± width × population standard deviation."),
    ("atr", "Average true range", "volatility", "core.indicators.atr", "ATR",
     ("high", "low", "close"), {"period": (2, 200)}, 2, "period",
     "Wilder average of true range; first TR is high−low."),
    ("adx", "Average directional index", "trend", "core.indicators.adx", "ADX",
     ("high", "low", "close"), {"period": (2, 200)}, 28, "2*period",
     "Legacy pipeline indicator (not in technical-series/1 registry)."),
    ("vwap", "UTC-day VWAP", "volume", "core.indicators.technical_series", "technical_series",
     ("high", "low", "close", "volume"), {}, 1, "complete UTC-day prefix",
     "Typical-price weighted by reported volume since observed UTC midnight; requires continuous reported volume."),
    ("obv", "On-balance volume", "volume", "core.indicators.technical_series", "technical_series",
     ("close", "volume"), {}, 1, "1",
     "Cumulative signed volume; missing volume makes it unavailable thereafter (never zero-filled)."),
    ("roc", "Rate of change", "momentum", "core.indicators.technical_series", "technical_series",
     ("close",), {"period": (2, 200)}, 3, "period+1",
     "(close / close N bars ago - 1) * 100."),
    ("donchian", "Donchian channels", "volatility", "core.indicators.technical_series", "technical_series",
     ("high", "low"), {"period": (2, 200)}, 2, "period",
     "Rolling max high / min low over N bars."),
    ("stochastic", "Stochastic %K", "momentum", "core.indicators.technical_series", "technical_series",
     ("high", "low", "close"), {"period": (2, 200)}, 2, "period",
     "(close-min low N)/(max high N-min low N)*100; zero range gives null."),
)

# Not implemented anywhere in the repository (verified by module search):
# recorded honestly as engineering opportunities, never offered to candidates.
_NOT_IMPLEMENTED_INDICATORS = (
    ("cci", "Commodity channel index", "momentum"),
    ("mfi", "Money flow index", "volume"),
    ("keltner", "Keltner channels", "volatility"),
    ("supertrend_standalone", "Supertrend (standalone indicator)", "trend"),
    ("historical_volatility", "Historical volatility", "volatility"),
)

_SCANNERS = (
    ("trend", "Trend engine", "core.trend.trend_engine", "TrendEngine"),
    ("swing", "Swing engine", "core.market_structure.swing_engine", "SwingEngine"),
    ("structure", "Structure engine", "core.market_structure.structure_engine", "StructureEngine"),
    ("bos", "Break of structure", "core.market_structure.bos_engine", "BOSEngine"),
    ("choch", "Change of character", "core.market_structure.choch_engine", "CHoCHEngine"),
    ("market_structure", "Market structure", "core.market_structure.engine", "MarketStructureEngine"),
    ("liquidity_pool", "Liquidity pool", "core.liquidity.liquidity_pool_engine", "LiquidityPoolEngine"),
    ("liquidity_target", "Liquidity target", "core.liquidity.liquidity_target_engine", "LiquidityTargetEngine"),
    ("displacement", "Displacement scanner", "core.displacement.displacement_scanner", "DisplacementScanner"),
    ("fvg", "Fair-value gap scanner", "core.fvg.fvg_scanner", "FVGScanner"),
    ("order_block", "Order block scanner", "core.order_blocks.order_block_scanner", "OrderBlockScanner"),
    ("order_block_lifecycle", "Order block lifecycle", "core.order_blocks.order_block_lifecycle_engine", "OrderBlockLifecycleEngine"),
    ("breaker", "Breaker engine", "core.breaker.breaker_engine", "BreakerEngine"),
    ("mitigation", "Mitigation engine", "core.mitigation.mitigation_engine", "MitigationEngine"),
    ("regime", "Market regime engine", "core.regime.regime_engine", "RegimeEngine"),
)


def indicator_catalog():
    entries = []
    for ident, name, category, module, symbol, inputs, params, min_hist, warmup, notes in _INDICATORS:
        entries.append({
            "id": ident, "name": name, "category": category,
            "implementation": "%s.%s" % (module, symbol),
            "version": "technical-series/1" if module.endswith("technical_series") else "legacy-class/1",
            "inputs": list(inputs),
            "parameters": {k: {"minimum": lo, "maximum": hi} for k, (lo, hi) in params.items()},
            "minimum_history_bars": min_hist,
            "warmup": warmup,
            "causality": "causal prefix (closed bars only)",
            "availability": "AVAILABLE_VERIFIED" if _available(module, symbol) else "UNAVAILABLE",
            "notes": notes,
            "test_coverage": "tests/test_technical_series.py + tests/test_market_terminal.py",
        })
    for ident, name, category in _NOT_IMPLEMENTED_INDICATORS:
        entries.append({
            "id": ident, "name": name, "category": category,
            "implementation": None, "version": None,
            "inputs": [], "parameters": {}, "minimum_history_bars": None,
            "warmup": None, "causality": None,
            "availability": "NOT_IMPLEMENTED",
            "notes": "Future engineering opportunity; not offered to candidate generation.",
            "test_coverage": None,
        })
    return {"schema": CATALOG_SCHEMA, "engine_version": ENGINE_VERSION,
            "indicators": entries}


def scanner_catalog():
    entries = []
    for ident, name, module, symbol in _SCANNERS:
        entries.append({
            "id": ident, "name": name, "category": "scanner",
            "implementation": "%s.%s" % (module, symbol),
            "availability": "AVAILABLE" if _available(module, symbol) else "UNAVAILABLE",
            "role": "pipeline stage in InstitutionalPipeline (setup discovery)",
            "notes": "Consumed via the canonical pipeline; discovery candidates do not re-implement scanner logic.",
        })
    return {"schema": CATALOG_SCHEMA, "engine_version": ENGINE_VERSION,
            "scanners": entries}

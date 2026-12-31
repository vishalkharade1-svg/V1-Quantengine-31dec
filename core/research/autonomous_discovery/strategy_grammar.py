"""Declarative strategy grammar and deterministic candidate generation.

Candidates are validated StrategySpecs over approved components only.
A candidate's `pipeline_variant` selects which scanner/engine stages
the canonical pipeline keeps (core decision chain always retained), so
different families genuinely generate different setups through the
same canonical Backtester. Specs that reference unavailable components
are rejected before any backtest. Multi-timeframe candidates execute
through a point-in-time higher-timeframe gate in the service layer.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from core.research.autonomous_discovery.indicator_catalog import (
    indicator_catalog, scanner_catalog,
)
from core.research.strategy_lab import ENGINE_VERSION, canonical_sha256

GRAMMAR_VERSION = "autonomous-grammar/4"

COST_SCENARIOS = {
    "base": {"commission_rate": 0.0005, "slippage_bps": 2.0},
    "stressed": {"commission_rate": 0.001, "slippage_bps": 5.0},
}

CORE_ENGINES = ("TradeSetupBuilder", "DecisionEngine", "ExecutionEngine", "RiskEngine")

# Mandatory executable core: the full input chain TradeSetupBuilder
# needs to produce any candidate — trend and regime (builder guard),
# liquidity_target (LiquidityTargetEngine <- LiquidityPoolEngine <-
# SwingEngine), and order blocks (OrderBlockScanner mints blocks only
# from strong DisplacementScanner events matched to active
# FVGScanner gaps; without those scanners the block registry stays
# forever empty). TradeSetupBuilder returns zero candidates if any
# link is missing, so a family without them is dead on any data. The
# research service also retains these unconditionally; listing them
# here keeps each spec self-describing. Families differ in the seven
# OPTIONAL stages beyond this core:
#   * Structure/BOS/CHoCH/MarketStructure — structure flags feeding
#     RegimeEngine structure + liquidity sub-scores
#   * OrderBlockLifecycleEngine — updates block lifecycle in place
#     (touched/mitigated blocks leave the active set)
#   * Breaker/MitigationEngine — breaker/mitigation regime sub-scores
_MANDATORY_KEEP = (
    "TrendEngine", "SwingEngine", "RegimeEngine",
    "LiquidityPoolEngine", "LiquidityTargetEngine",
    "DisplacementScanner", "FVGScanner", "OrderBlockScanner",
)

_STRUCTURE_CHAIN = (
    "StructureEngine", "BOSEngine", "CHoCHEngine", "MarketStructureEngine",
)

# family -> (hypothesis, indicators, scanners, engine_keep, required_history)
_FAMILIES = (
    ("full_pipeline", "Canonical full pipeline (control)",
     ("ema", "rsi", "atr"),
     ("trend", "market_structure", "displacement", "fvg", "order_block", "regime"),
     _MANDATORY_KEEP + _STRUCTURE_CHAIN + (
      "OrderBlockLifecycleEngine", "BreakerEngine", "MitigationEngine"), 200),
    ("trend", "Trend continuation with momentum and volatility confirmation",
     ("ema", "adx", "atr"), ("trend", "market_structure", "regime"),
     _MANDATORY_KEEP + _STRUCTURE_CHAIN, 200),
    ("breakout", "Structure breakout with volatility expansion",
     ("ema", "atr", "vwap"), ("bos", "choch", "market_structure",
                              "order_block_lifecycle"),
     _MANDATORY_KEEP + (
      "BOSEngine", "CHoCHEngine", "MarketStructureEngine",
      "OrderBlockLifecycleEngine"), 120),
    ("order_block", "Order-block lifecycle entries with mitigation context",
     ("ema", "atr"), ("order_block", "order_block_lifecycle", "mitigation", "breaker"),
     _MANDATORY_KEEP + (
      "OrderBlockLifecycleEngine", "MitigationEngine", "BreakerEngine"), 120),
    ("liquidity", "Liquidity pool sweep with displacement confirmation",
     ("ema", "vwap", "atr"), ("liquidity_pool", "liquidity_target", "mitigation", "breaker"),
     _MANDATORY_KEEP + ("MitigationEngine", "BreakerEngine"), 120),
    ("mean_reversion", "Bollinger re-entry with RSI and mitigation context",
     ("bollinger", "rsi", "atr"), ("regime", "order_block_lifecycle"),
     _MANDATORY_KEEP + ("OrderBlockLifecycleEngine",), 60),
)

_ENTRY_MODEL = "canonical TradeSetupBuilder setups from kept scanner stages"
_EXIT_MODEL = "structural stop / selected-policy target via TradeSimulator"
_STOP_MODEL = "setup structural stop (RiskEngine geometry-validated)"
_TARGET_MODEL = "selected-policy target price (0.5:N captured policy)"


class GrammarError(ValueError):
    pass


@dataclass(frozen=True)
class CandidateSpec:
    candidate_id: str
    symbol: str
    timeframe: str
    family: str
    hypothesis: str
    indicator_ids: tuple
    scanner_ids: tuple
    cost_scenario: str
    window_offset_bars: int
    window_bars: object  # int | None (full dataset window)
    policy_denominator: object  # int | None (must match captured policy to run)
    required_history_bars: int
    robustness_group: str
    pipeline_variant: str = "full_pipeline"
    engine_keep: tuple = ()
    entry_model: str = _ENTRY_MODEL
    exit_model: str = _EXIT_MODEL
    stop_model: str = _STOP_MODEL
    target_model: str = _TARGET_MODEL
    higher_timeframe: object = None  # str | None; HTF-gated execution in service
    grammar_version: str = GRAMMAR_VERSION
    engine_version: str = ENGINE_VERSION
    executable_basis: str = "canonical_builtin_pipeline"

    def fingerprint(self) -> str:
        return canonical_sha256(asdict(self))

    def to_dict(self):
        payload = asdict(self)
        payload["fingerprint"] = self.fingerprint()
        return payload


def _available_ids():
    indicators = {e["id"]: e for e in indicator_catalog()["indicators"]}
    scanners = {e["id"]: e for e in scanner_catalog()["scanners"]}
    return indicators, scanners


def validate_candidate(spec: CandidateSpec) -> None:
    indicators, scanners = _available_ids()
    for ident in spec.indicator_ids:
        entry = indicators.get(ident)
        if entry is None:
            raise GrammarError("unknown indicator: %s" % ident)
        if entry["availability"] != "AVAILABLE" \
                and not str(entry["availability"]).startswith("AVAILABLE"):
            raise GrammarError("indicator not available: %s (%s)"
                               % (ident, entry["availability"]))
    for ident in spec.scanner_ids:
        entry = scanners.get(ident)
        if entry is None:
            raise GrammarError("unknown scanner: %s" % ident)
        if not str(entry["availability"]).startswith("AVAILABLE"):
            raise GrammarError("scanner not available: %s" % ident)
    known_engines = set(CORE_ENGINES) | {
        str(e["implementation"]).rsplit(".", 1)[-1]
        for e in scanners.values() if e.get("implementation")
    }
    for engine_name in spec.engine_keep or ():
        if engine_name not in known_engines:
            raise GrammarError("unknown pipeline engine: %s" % engine_name)
    if spec.cost_scenario not in COST_SCENARIOS:
        raise GrammarError("unknown cost scenario: %s" % spec.cost_scenario)
    if spec.window_offset_bars < 0:
        raise GrammarError("window_offset_bars must be non-negative")
    if spec.window_bars is not None and (
            isinstance(spec.window_bars, bool)
            or not isinstance(spec.window_bars, int) or spec.window_bars < 1):
        raise GrammarError("window_bars must be a positive integer or None")
    if spec.policy_denominator is not None and (
            isinstance(spec.policy_denominator, bool)
            or not isinstance(spec.policy_denominator, int)
            or not 1 <= spec.policy_denominator <= 20):
        raise GrammarError("policy_denominator must be an integer from 1 through 20")
    if spec.required_history_bars < 1:
        raise GrammarError("required_history_bars must be positive")
    if spec.higher_timeframe is not None:
        steps = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
                 "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600,
                 "12h": 43200, "1d": 86400}
        if spec.higher_timeframe not in steps or spec.timeframe not in steps:
            raise GrammarError("unsupported multi-timeframe combination")
        if steps[spec.higher_timeframe] <= steps[spec.timeframe] \
                or steps[spec.higher_timeframe] % steps[spec.timeframe]:
            raise GrammarError(
                "higher_timeframe must be a strict multiple of timeframe")


def family_names():
    return [family for family, *_rest in _FAMILIES]


def generate_candidates(*, symbol, timeframe, policy_denominator=None,
                        max_candidates=6, window_bars=None, higher_timeframe=None):
    """Deterministic bounded generation.

    Order (grammar v4): the first family's base+stressed pair, then
    the multi-timeframe candidate (when a higher timeframe is given),
    then the remaining families' base+stressed pairs. The MTF
    candidate is a distinct evidence axis (HTF-gated execution), so
    it is guaranteed inclusion ahead of later redundant family twins
    instead of being crowded out by the candidate budget; at the
    default budget of 6 the generated set is full_pipeline
    (base+stressed), multi_timeframe, trend (base+stressed),
    breakout (base). Fingerprints are unchanged in construction;
    the grammar version participates via robustness-group seeds and
    the spec's grammar_version field.
    """
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int) \
            or not 1 <= max_candidates <= 64:
        raise GrammarError("max_candidates must be an integer from 1 through 64")
    specs = []
    seen = set()

    def _emit(spec):
        fingerprint = spec.fingerprint()
        if fingerprint in seen:
            return False
        seen.add(fingerprint)
        specs.append(spec)
        return True

    def _family_pair(family, hypothesis, indicators, scanners, keep,
                     required, group_seed):
        from dataclasses import replace

        pair = []
        for scenario in ("base", "stressed"):
            draft = CandidateSpec(
                candidate_id="pending", symbol=symbol, timeframe=timeframe,
                family=family, hypothesis=hypothesis,
                indicator_ids=tuple(indicators), scanner_ids=tuple(scanners),
                cost_scenario=scenario, window_offset_bars=0,
                window_bars=window_bars, policy_denominator=policy_denominator,
                required_history_bars=required, robustness_group=group_seed,
                pipeline_variant=family, engine_keep=tuple(keep),
            )
            spec = replace(draft, candidate_id="cand-" + draft.fingerprint()[:24])
            validate_candidate(spec)
            pair.append(spec)
        return pair

    def _mtf_spec():
        from dataclasses import replace

        draft = CandidateSpec(
            candidate_id="pending", symbol=symbol, timeframe=timeframe,
            family="multi_timeframe",
            hypothesis=("Direction-aware higher-timeframe (%s) trend "
                        "alignment with lower-timeframe entry" % higher_timeframe),
            indicator_ids=("ema", "adx", "atr"),
            scanner_ids=("trend", "regime"),
            cost_scenario="base", window_offset_bars=0,
            window_bars=window_bars, policy_denominator=policy_denominator,
            required_history_bars=200,
            robustness_group=canonical_sha256({
                "symbol": symbol, "timeframe": timeframe,
                "higher": higher_timeframe, "family": "multi_timeframe",
            })[:16],
            pipeline_variant="trend",
            engine_keep=_MANDATORY_KEEP + (
                "StructureEngine", "BOSEngine", "CHoCHEngine",
                "MarketStructureEngine"),
            higher_timeframe=higher_timeframe,
        )
        spec = replace(draft, candidate_id="cand-" + draft.fingerprint()[:24])
        validate_candidate(spec)
        return spec

    def _take(pair):
        for spec in pair:
            if len(specs) >= max_candidates:
                return False
            _emit(spec)
        return len(specs) < max_candidates

    for index, (family, hypothesis, indicators, scanners, keep,
                required) in enumerate(_FAMILIES):
        group_seed = canonical_sha256({
            "symbol": symbol, "timeframe": timeframe, "family": family,
            "policy_denominator": policy_denominator,
            "window_bars": window_bars, "grammar": GRAMMAR_VERSION,
        })[:16]
        if not _take(_family_pair(family, hypothesis, indicators, scanners,
                                  keep, required, group_seed)):
            return specs
        if index == 0 and higher_timeframe is not None \
                and len(specs) < max_candidates:
            # MTF inclusion ahead of later family twins (see docstring).
            _emit(_mtf_spec())
            if len(specs) >= max_candidates:
                return specs
    return specs

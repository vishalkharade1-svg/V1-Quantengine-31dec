"""
====================================================

QuantEngine

Counterfactual Simulation -- configuration (Phase 9C)

An immutable configuration describing EXACTLY what is being
counterfactually simulated (entry model / RR / expiry / entry
offset / stop / target geometry) plus an EXPLICIT trade-outcome
horizon.

It wraps the deterministic ExperimentConfig (9B) machinery and adds
an explicit validation contract: unknown or unsupported parameters
fail loudly rather than silently inventing behavior. Unsupported
entry models (canonical FVG_RETRACE / DISPLACEMENT_RETEST, which
are MEASURED but NOT implemented as decisers) raise at construction
so a caller can prove it has no decider instead of guessing.

outcome_bars defines the trade-outcome horizon -- the max number of
bars evaluated AFTER a fill. None means "to the end of the supplied
series" (an explicit, documented contract); any integer caps the
evaluation. This prevents an opportunity from silently scanning the
whole dataset when that is not intended.

Deterministic identity: reuses the 9B experiment_id_for hash scheme
over the exact params + outcome_bars + baseline id -- NO random
UUIDs, no timestamps.
====================================================
"""

from dataclasses import dataclass, field
import math
from types import SimpleNamespace

from core.execution.entry_model import (
    ENTRY_MODE_LIMIT_RETEST,
    ENTRY_MODE_MARKET_CONFIRMATION,
    ENTRY_MODE_BREAKOUT_CONTINUATION,
)
from core.research.lab.experiment_config import ExperimentConfig
from core.research.lab.experiment_runner import experiment_id_for

# Entry modes with explicit deterministic counterfactual semantics.
# Production entry routing is not modified by this research-only model.
SUPPORTED_ENTRY_MODELS = (
    ENTRY_MODE_LIMIT_RETEST,
    ENTRY_MODE_MARKET_CONFIRMATION,
    ENTRY_MODE_BREAKOUT_CONTINUATION,
    "SMA_MEAN_REVERSION",
    "SMA_BAND_REVERSAL",
)

KNOWN_UNSUPPORTED_ENTRY_MODELS = ("FVG_RETRACE", "DISPLACEMENT_RETEST")

# ExperimentConfig fields a counterfactual is allowed to change.
_SUPPORTED_FIELDS = frozenset(ExperimentConfig.__dataclass_fields__)


@dataclass(frozen=True)
class _IdCarrier:
    """Tiny frozen record whose to_params() feeds experiment_id_for
    with the FULL deterministic identity (params + outcome horizon +
    baseline). Reuses the 9B hash scheme with no duplication."""

    merged: dict = field(default_factory=dict)

    def to_params(self):
        return dict(self.merged)

    def to_dict(self):
        return dict(self.merged)


@dataclass(frozen=True)
class CounterfactualConfig:
    """Immutable counterfactual configuration.

    params:       supported experiment fields (ExperimentConfig)
    outcome_bars: explicit trade-outcome horizon after a fill
                  (None = to end of series; else max bars evaluated)
    baseline_id:  the frozen production baseline measured against
    """

    params: dict = field(default_factory=dict)
    outcome_bars: object = None
    baseline_id: str = "baseline"

    # -------------------------------------------------

    def __post_init__(self):
        unknown = set(self.params) - _SUPPORTED_FIELDS
        if unknown:
            raise ValueError(
                "Unknown counterfactual parameter(s): "
                f"{sorted(unknown)}. Supported: {sorted(_SUPPORTED_FIELDS)}"
            )
        mode = self.params.get("entry_model", ENTRY_MODE_BREAKOUT_CONTINUATION)
        if mode not in SUPPORTED_ENTRY_MODELS:
            raise ValueError(
                f"Unsupported entry model {mode!r}: "
                f"supported={SUPPORTED_ENTRY_MODELS} "
                f"(known-unimplemented: {KNOWN_UNSUPPORTED_ENTRY_MODELS}). "
                "Refusing to invent behavior for a non-decidable model."
            )
        timeframe = self.params.get("timeframe")
        if timeframe is not None:
            from data.candle_builder import TIMEFRAME_SECONDS
            if not isinstance(timeframe, str) or timeframe not in TIMEFRAME_SECONDS:
                raise ValueError("timeframe must name a supported candle interval")
        mr_period = self.params.get("mean_reversion_period", 20)
        mr_z = self.params.get("mean_reversion_z_threshold", 2.0)
        if (isinstance(mr_period, bool) or not isinstance(mr_period, int)
                or not 2 <= mr_period <= 500):
            raise ValueError("mean_reversion_period must be an integer between 2 and 500")
        if (isinstance(mr_z, bool) or not isinstance(mr_z, (int, float))
                or not math.isfinite(float(mr_z)) or not 0.5 <= mr_z <= 5):
            raise ValueError("mean_reversion_z_threshold must be finite and between 0.5 and 5")
        if mode not in {"SMA_MEAN_REVERSION", "SMA_BAND_REVERSAL"} and (
                mr_period != 20 or mr_z != 2.0):
            raise ValueError(
                "rolling SMA deviation parameters require SMA_MEAN_REVERSION or SMA_BAND_REVERSAL"
            )
        atr_period = self.params.get("atr_period", 14)
        if (isinstance(atr_period, bool) or not isinstance(atr_period, int)
                or not 1 <= atr_period <= 500):
            raise ValueError("atr_period must be an integer between 1 and 500")
        volume_ratio = self.params.get("volume_filter_min_ratio")
        volume_lookback = self.params.get("volume_filter_lookback", 20)
        if (isinstance(volume_lookback, bool) or not isinstance(volume_lookback, int)
                or not 2 <= volume_lookback <= 500):
            raise ValueError("volume_filter_lookback must be an integer between 2 and 500")
        if volume_ratio is None and volume_lookback != 20:
            raise ValueError("volume_filter_lookback requires volume_filter_min_ratio")
        if volume_ratio is not None and (
                isinstance(volume_ratio, bool)
                or not isinstance(volume_ratio, (int, float))
                or not math.isfinite(float(volume_ratio))
                or not 0 < volume_ratio <= 1000):
            raise ValueError("volume_filter_min_ratio must be finite and between 0 and 1000")
        regime_filter = self.params.get("volatility_regime_filter")
        if regime_filter not in (None, "LOW", "NORMAL", "HIGH"):
            raise ValueError("volatility_regime_filter must be LOW, NORMAL, HIGH, or None")
        filter_spec = self.params.get("regime_filter")
        if filter_spec is not None:
            if not isinstance(filter_spec, dict) or set(filter_spec) != {"dimension", "label"}:
                raise ValueError("regime_filter must contain exactly dimension and label")
            from core.research.regime.detector import dimension_vocabulary
            dimension = filter_spec.get("dimension")
            label = filter_spec.get("label")
            allowed = dimension_vocabulary().get(dimension)
            if allowed is None or label not in allowed:
                raise ValueError("regime_filter dimension/label is outside the detector vocabulary")
        for name in ("commission_bps_per_side", "slippage_bps_per_side", "spread_bps_full"):
            value = self.params.get(name, 0.0)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(float(value)) or not 0 <= value <= 1000):
                raise ValueError("%s must be finite and between 0 and 1000 bps" % name)
        sma_relation = self.params.get("sma_filter_relation")
        sma_period = self.params.get("sma_filter_period", 20)
        sma_distance = self.params.get("sma_filter_min_distance_atr", 0.0)
        if sma_relation not in (None, "ABOVE", "BELOW"):
            raise ValueError("sma_filter_relation must be ABOVE, BELOW, or None")
        if (isinstance(sma_period, bool) or not isinstance(sma_period, int)
                or not 2 <= sma_period <= 500):
            raise ValueError("sma_filter_period must be an integer between 2 and 500")
        if sma_relation is None and (sma_period != 20 or sma_distance != 0.0):
            raise ValueError("SMA period and distance require sma_filter_relation")
        if (isinstance(sma_distance, bool) or not isinstance(sma_distance, (int, float))
                or not math.isfinite(float(sma_distance)) or not 0 <= sma_distance <= 20):
            raise ValueError("sma_filter_min_distance_atr must be finite and between 0 and 20")
        if self.outcome_bars is not None and (
            not isinstance(self.outcome_bars, int) or self.outcome_bars <= 0
        ):
            raise ValueError(
                f"outcome_bars must be a positive int or None, got {self.outcome_bars!r}"
            )

    # -------------------------------------------------

    def to_config(self):
        """Materialize the underlying deterministic 9B ExperimentConfig
        (from the validated experiment params ONLY -- outcome horizon
        is a 9C concept and stays out of the 9B config)."""
        return ExperimentConfig(**self.params)

    def experiment_id(self):
        """Deterministic identity including the outcome horizon."""
        merged = {
            **self.to_config().to_params(),
            "outcome_bars": self.outcome_bars,
        }
        return experiment_id_for(_IdCarrier(merged), self.baseline_id)

    def to_dict(self):
        return {
            "baseline_id": self.baseline_id,
            "params": dict(self.params),
            "effective_atr_period": self.params.get("atr_period", 14),
            "effective_volume_filter_min_ratio": self.params.get("volume_filter_min_ratio"),
            "effective_volume_filter_lookback": self.params.get("volume_filter_lookback", 20),
            "effective_volatility_regime_filter": self.params.get("volatility_regime_filter"),
            "effective_regime_filter": self.params.get("regime_filter"),
            "cost_assumptions": {
                "commission_bps_per_side": self.params.get("commission_bps_per_side", 0.0),
                "slippage_bps_per_side": self.params.get("slippage_bps_per_side", 0.0),
                "spread_bps_full": self.params.get("spread_bps_full", 0.0),
                "source_status": "USER_ASSUMED_NOT_VENUE_VERIFIED",
            },
            "effective_sma_filter": {
                "relation": self.params.get("sma_filter_relation"),
                "period": self.params.get("sma_filter_period", 20),
                "min_distance_atr": self.params.get("sma_filter_min_distance_atr", 0.0),
            },
            "effective_mean_reversion": {
                "period": self.params.get("mean_reversion_period", 20),
                "z_threshold": self.params.get("mean_reversion_z_threshold", 2.0),
            },
            "outcome_bars": self.outcome_bars,
            "experiment_id": self.experiment_id(),
        }

    def __repr__(self):
        return (
            f"CounterfactualConfig(entry={self.params.get('entry_model')},"
            f" rr={self.params.get('rr')}, expiry={self.params.get('expiry')},"
            f" outcome_bars={self.outcome_bars}, baseline={self.baseline_id})"
        )


# Convenience: a minimal setup-like view the canonical entry models
# read via getattr -- used to hand them the EXPERIMENTAL levels without
# mutating any production or journal object.
def setup_view(experimental_entry, experimental_stop, experimental_target,
               direction, setup_id=""):
    return SimpleNamespace(
        setup_id=setup_id,
        structural_id=setup_id,
        economic_fingerprint="",
        direction=direction,
        entry=experimental_entry,
        stop_loss=experimental_stop,
        take_profit=experimental_target,
    )

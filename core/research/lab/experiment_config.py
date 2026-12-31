"""
====================================================

QuantEngine

Research Lab -- experiment configuration (Phase 9B)

Immutable experiment configuration. Describes ONE alternative
rule set the lab will replay against historical candles.

It is deliberately frozen (frozen dataclass): an experiment can
never be mutated in place, so a sweep is always a fresh config
and a recorded result always identifies exactly the parameters
that produced it.

Counterfactual nature: these are experiment parameters. They are
NOT production defaults and never touch the production strategy /
risk configuration (see Section 15 / 26 of the Phase 9B brief).

====================================================
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ExperimentConfig:
    """One immutable alternative rule set for a replay.

    entry_model:      LIMIT_RETEST / BREAKOUT_CONTINUATION /
                      MARKET_CONFIRMATION
    stop_mode:        EXISTING_STOP / ATR / STRUCTURAL / SWING / CUSTOM
    target_mode:      EXISTING_TARGET / FIXED_RR / ATR / STRUCTURAL /
                      FIBONACCI / CUSTOM
    rr:               target / risk ratio (RISK = |entry - stop|)
    expiry:           max bars from the decision bar to seek an entry;
                      None means no expiry (replay to end of series)
    changed_filters:  filters (rejection conditions) that this
                      experiment removes / toggles vs baseline
    """

    # entry model + params
    entry_model: str = "BREAKOUT_CONTINUATION"
    entry_offset: float = 0.0
    entry_offset_atr: float = 0.0
    confirmation_distance: float = 0.0
    breakout_buffer: float = 0.0
    retest_tolerance: float = 0.0
    max_entry_distance: float = 0.0
    expiry: object = None

    # stop / target
    stop_mode: str = "EXISTING_STOP"
    target_mode: str = "FIXED_RR"
    custom_stop_ratio: float = 0.0
    custom_target_ratio: float = 0.0
    rr: float = 2.0
    # The implicit 14-period default is omitted from to_params() so historic
    # default experiment fingerprints remain byte-for-byte stable.
    atr_period: int = 14
    # Optional research-only filter: decision-bar volume divided by the
    # mean volume of the preceding completed bars. None disables it.
    volume_filter_min_ratio: object = None
    volume_filter_lookback: int = 20
    # Optional causal filter from the existing bounded regime detector.
    volatility_regime_filter: object = None
    # General explicit dimension/label pair from the existing causal
    # regime vocabulary, e.g. {dimension: trend_vs_range, label: TREND}.
    regime_filter: object = None
    # Explicit hypothetical one-way costs; zero keeps legacy gross replay.
    commission_bps_per_side: float = 0.0
    slippage_bps_per_side: float = 0.0
    spread_bps_full: float = 0.0
    sma_filter_relation: object = None
    sma_filter_period: int = 20
    sma_filter_min_distance_atr: float = 0.0
    mean_reversion_period: int = 20
    mean_reversion_z_threshold: float = 2.0
    # Optional campaign dimension bound to a matching content-addressed
    # candle and opportunity source pair by ResearchBacktestService.
    timeframe: object = None

    # which production rejection filters this experiment toggles
    changed_filters: tuple = field(default_factory=tuple)

    # -------------------------------------------------

    def with_filter(self, name):
        """Return a NEW config with `name` toggled in
        changed_filters (immutable; pipe only)."""
        return ExperimentConfig(
            **{
                **self.to_params(),
                "changed_filters": tuple(sorted(set(self.changed_filters) | {name})),
            }
        )

    def with_removed_filter(self, name):
        """Return a NEW config with `name` removed from
        changed_filters (immutable; pipe only)."""
        return ExperimentConfig(
            **{
                **self.to_params(),
                "changed_filters": tuple(
                    sorted(f for f in self.changed_filters if f != name)
                ),
            }
        )

    # -------------------------------------------------

    def to_params(self):
        """Plain dict of all scalar config fields. Used for
        deterministic experiment-id derivation and grid sweeps."""
        params = {
            "entry_model": self.entry_model,
            "entry_offset": self.entry_offset,
            "entry_offset_atr": self.entry_offset_atr,
            "confirmation_distance": self.confirmation_distance,
            "breakout_buffer": self.breakout_buffer,
            "retest_tolerance": self.retest_tolerance,
            "max_entry_distance": self.max_entry_distance,
            "expiry": self.expiry,
            "stop_mode": self.stop_mode,
            "target_mode": self.target_mode,
            "custom_stop_ratio": self.custom_stop_ratio,
            "custom_target_ratio": self.custom_target_ratio,
            "rr": self.rr,
            "changed_filters": self.changed_filters,
        }
        if self.atr_period != 14:
            params["atr_period"] = self.atr_period
        if self.volume_filter_min_ratio is not None:
            params["volume_filter_min_ratio"] = self.volume_filter_min_ratio
            params["volume_filter_lookback"] = self.volume_filter_lookback
        if self.volatility_regime_filter is not None:
            params["volatility_regime_filter"] = self.volatility_regime_filter
        if self.regime_filter is not None:
            params["regime_filter"] = self.regime_filter
        if (self.commission_bps_per_side or self.slippage_bps_per_side
                or self.spread_bps_full):
            params["commission_bps_per_side"] = self.commission_bps_per_side
            params["slippage_bps_per_side"] = self.slippage_bps_per_side
            params["spread_bps_full"] = self.spread_bps_full
        if self.sma_filter_relation is not None:
            params["sma_filter_relation"] = self.sma_filter_relation
            params["sma_filter_period"] = self.sma_filter_period
            params["sma_filter_min_distance_atr"] = self.sma_filter_min_distance_atr
        if self.entry_model in {"SMA_MEAN_REVERSION", "SMA_BAND_REVERSAL"}:
            params["mean_reversion_period"] = self.mean_reversion_period
            params["mean_reversion_z_threshold"] = self.mean_reversion_z_threshold
        if self.timeframe is not None:
            params["timeframe"] = self.timeframe
        return params

    def to_dict(self):
        return {
            **self.to_params(),
            "atr_period": self.atr_period,
            "volume_filter_min_ratio": self.volume_filter_min_ratio,
            "volume_filter_lookback": self.volume_filter_lookback,
            "volatility_regime_filter": self.volatility_regime_filter,
            "regime_filter": self.regime_filter,
            "commission_bps_per_side": self.commission_bps_per_side,
            "slippage_bps_per_side": self.slippage_bps_per_side,
            "spread_bps_full": self.spread_bps_full,
            "sma_filter_relation": self.sma_filter_relation,
            "sma_filter_period": self.sma_filter_period,
            "sma_filter_min_distance_atr": self.sma_filter_min_distance_atr,
            "mean_reversion_period": self.mean_reversion_period,
            "mean_reversion_z_threshold": self.mean_reversion_z_threshold,
            "timeframe": self.timeframe,
            "changed_filters": list(self.changed_filters),
        }

    # -------------------------------------------------

    def __repr__(self):
        return (
            f"ExperimentConfig(entry={self.entry_model},"
            f" stop={self.stop_mode}, target={self.target_mode},"
            f" rr={self.rr}, expiry={self.expiry})"
        )

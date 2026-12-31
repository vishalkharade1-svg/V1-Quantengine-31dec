"""
====================================================

QuantEngine

Counterfactual Simulation -- opportunity simulator (Phase 9C)

Deterministic facade that takes an original OpportunityRecord +
historical candles + a CounterfactualConfig and evaluates what
would have happened under that explicit alternative configuration.

FROZEN ENTRY ROUTING: entry is decided ONLY by the canonical
production deciders (core/execution/entry_model.get_entry_model)
for LIMIT_RETEST / MARKET_CONFIRMATION / BREAKOUT_CONTINUATION.
No entry semantics are reimplemented here. A mode with no canonical
decider is rejected at config construction and here defensively
reported NON_EVALUABLE -- never invented.

CAUSALITY (no lookahead):
    decision candle -> canonical entry decision -> executable fill
    -> future candles only -> stop/target outcome.
For BREAKOUT_CONTINUATION: trigger at N -> next executable bar ->
NEXT_BAR_OPEN fill. The trigger candle's future is never used to
derive the execution price.

OUTCOME HORIZON: after a fill, the trade is walked forward with the
EXPLICIT CounterfactualConfig.outcome_bars horizon. The default
(None) walks until stop/target or the end of the supplied series --
exactly the production TradeSimulator holding contract
(MAX_WAIT_BARS only bounds the ENTRY window, never post-fill
holding). So the default counterfactual holding horizon == production.

EXPERIMENTAL LEVELS are computed independently and validated; the
source OpportunityRecord is NEVER mutated and is reusable for any
number of experiments.

LEDGER BOUNDARY: output provenance === COUNTERFACTUAL; the result
never enters TradeRegistry / Account / PortfolioState / SharedCapital
/ paper / live / production ledger.
====================================================
"""

import math

from core.execution.entry_model import get_entry_model
from core.research.counterfactual import opportunity_categories as _cat
from core.research.lab.counterfactual import CounterfactualOutcome
from core.research.lab.entry_models import _atr_at_decision
from core.research.lab.exit_models import derive_stop, derive_target

LONG = "BULLISH"
SHORT = "BEARISH"
_EVALUABLE_DIRECTIONS = (LONG, SHORT)

_exit_reason_no_entry = "ENTRY_NOT_REACHED"
_exit_reason_no_exec_bar = "NO_EXECUTABLE_BAR"
_exit_reason_unsettled = "UNSETTLED_END_OF_SERIES"
_exit_reason_stop = "STOP"
_exit_reason_target = "TARGET"


def _window_end(candles, start, expiry):
    """Entry search window end (expiry-aware)."""
    if expiry is None:
        return len(candles) - 1
    return min(len(candles) - 1, start + int(expiry) - 1)


def _derive_experimental_entry(cfg, source_entry, atr, direction):
    offset = cfg.entry_offset + (cfg.entry_offset_atr * (atr or 0.0))
    if offset == 0.0:
        return float(source_entry)
    return (
        float(source_entry) + offset
        if direction == LONG
        else float(source_entry) - offset
    )


def _finite(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return False
    return math.isfinite(f)


def _validate_geometry(entry, stop, target, direction):
    """Validate experimental geometry. Returns a reason string if
    invalid, else None."""
    if not (_finite(entry) and _finite(stop) and _finite(target)):
        return "non-finite experimental geometry"
    risk = abs(entry - stop)
    if risk <= 0:
        return "zero-risk geometry (|entry - stop| == 0)"
    if direction == LONG and not (stop < entry < target):
        return f"invalid geometry: need stop<entry<target for {LONG}"
    if direction == SHORT and not (target < entry < stop):
        return f"invalid geometry: need target<entry<stop for {SHORT}"
    return None


class OpportunitySimulator:
    """Deterministic counterfactual replay of one opportunity."""

    def _source(self, record):
        """Source extraction with EXPLICIT None checks -- a present
        zero-like value is NOT treated as missing."""
        setup = record.setup or {}
        order = record.order or {}

        def first(*keys):
            for k in keys:
                if k in order and order[k] is not None:
                    return order[k]
            for k in keys:
                if k in setup and setup[k] is not None:
                    return setup[k]
            return None

        created_bar = order.get("created_bar")
        if created_bar is None:
            created_bar = setup.get("bar")
        reasons = setup.get("rejection_reasons") or []
        rejection = ""
        if isinstance(reasons, (list, tuple)):
            rejection = ";".join(str(r) for r in reasons if r)

        return {
            "direction": (record.direction or "").upper(),
            "strategy": record.strategy or "",
            "setup_id": record.setup_id or "",
            "canonical_id": record.canonical_id,
            "exchange": record.exchange,
            "instrument_id": record.instrument_id,
            "timeframe": record.timeframe,
            "entry": first("entry", "entry_price"),
            "stop": first("stop_loss"),
            "target": first("take_profit"),
            "atr": first("atr"),
            "decision_bar": created_bar,
            "rejection": rejection,
            "baseline_terminal": record.terminal_outcome or "",
        }

    # -------------------------------------------------

    def simulate(self, record, config, candles, experiment_id=None):
        """Replay `record` under `config` through `candles`.
        Returns CounterfactualOutcome."""
        cfg = config.to_config()
        src = self._source(record)

        o = CounterfactualOutcome(
            opportunity_id=src["canonical_id"] or src["setup_id"],
            config=cfg,
        )
        o.experiment_id = experiment_id or config.experiment_id()
        assumed_costs = any((getattr(cfg, key, 0.0) or 0.0) for key in (
            "commission_bps_per_side", "slippage_bps_per_side", "spread_bps_full",
        ))
        o.cost_assumptions_status = (
            "USER_ASSUMED_NOT_VENUE_VERIFIED" if assumed_costs
            else "ZERO_COST_GROSS_ONLY"
        )
        o.baseline_terminal = src["baseline_terminal"]
        o.baseline_rejection = src["rejection"]
        for k in ("canonical_id", "exchange", "instrument_id", "timeframe",
                  "direction", "strategy", "setup_id"):
            setattr(o, k, src[k])
        o.category = _cat.classify_opportunity(record)

        # ---- direction validation ----
        direction = src["direction"]
        if direction not in _EVALUABLE_DIRECTIONS:
            o.warnings.append(
                f"invalid direction {src['direction']!r} -- not evaluable"
            )
            o.category = _cat.NON_EVALUABLE
            return o

        # ---- canonical decider availability ----
        model = get_entry_model(cfg.entry_model)
        if model is None and cfg.entry_model not in {
                "SMA_MEAN_REVERSION", "SMA_BAND_REVERSAL"}:
            o.warnings.append(
                f"no canonical decider for entry model {cfg.entry_model!r}"
            )
            o.category = _cat.NON_EVALUABLE
            return o

        # ---- decision bar bounds ----
        decision_bar = src["decision_bar"]
        o.decision_bar = int(decision_bar or 0)
        o.n_bars_available = len(candles) - (o.decision_bar + 1)
        if o.decision_bar < 0 or o.decision_bar >= len(candles):
            o.warnings.append("decision bar outside candle series")
            o.category = _cat.NON_EVALUABLE
            return o

        # Optional causal filter. The decision candle is the numerator;
        # only strictly preceding completed candles form the baseline.
        if cfg.volume_filter_min_ratio is not None:
            lookback = cfg.volume_filter_lookback
            start_volume = o.decision_bar - lookback
            if start_volume < 0:
                o.warnings.append(
                    "insufficient completed decision-time bars for volume filter lookback %d"
                    % lookback
                )
                o.category = _cat.NON_EVALUABLE
                return o
            volumes = [getattr(candles[i], "volume", None)
                       for i in range(start_volume, o.decision_bar + 1)]
            if any(not _finite(v) or float(v) < 0 for v in volumes):
                o.warnings.append("invalid decision-time volume history for volume filter")
                o.category = _cat.NON_EVALUABLE
                return o
            baseline = sum(float(v) for v in volumes[:-1]) / lookback
            if baseline <= 0:
                o.warnings.append("zero preceding mean volume for volume filter")
                o.category = _cat.NON_EVALUABLE
                return o
            o.decision_volume_ratio = float(volumes[-1]) / baseline
            if o.decision_volume_ratio < cfg.volume_filter_min_ratio:
                o.warnings.append(
                    "decision-time volume ratio %.6g below minimum %.6g"
                    % (o.decision_volume_ratio, cfg.volume_filter_min_ratio)
                )
                o.category = _cat.REJECTED
                return o

        if cfg.volatility_regime_filter is not None:
            from core.research.regime.detector import detect_regime
            try:
                regime = detect_regime(
                    candles, o.decision_bar, lookback=40,
                    atr_period=cfg.atr_period, direction=direction,
                ).volatility_regime
            except (AttributeError, TypeError, ValueError, OverflowError):
                regime = None
            if regime is None:
                o.warnings.append(
                    "volatility regime is unavailable at decision time; filter is non-evaluable"
                )
                o.category = _cat.NON_EVALUABLE
                return o
            o.decision_volatility_regime = regime
            if regime != cfg.volatility_regime_filter:
                o.warnings.append(
                    "decision-time volatility regime %s does not match required %s"
                    % (regime, cfg.volatility_regime_filter)
                )
                o.category = _cat.REJECTED
                return o

        if cfg.regime_filter is not None:
            from core.research.regime.detector import detect_regime
            dimension = cfg.regime_filter["dimension"]
            expected_label = cfg.regime_filter["label"]
            try:
                detected = detect_regime(
                    candles, o.decision_bar, lookback=40,
                    atr_period=cfg.atr_period,
                    stop_level=src["stop"], direction=direction,
                ).available().get(dimension)
            except (AttributeError, TypeError, ValueError, OverflowError):
                detected = None
            if detected is None:
                o.warnings.append(
                    "regime %s is unavailable at decision time; filter is non-evaluable"
                    % dimension
                )
                o.category = _cat.NON_EVALUABLE
                return o
            o.decision_regime_label = {"dimension": dimension, "label": detected}
            if detected != expected_label:
                o.warnings.append(
                    "decision-time regime %s=%s does not match required label %s"
                    % (dimension, detected, expected_label)
                )
                o.category = _cat.REJECTED
                return o

        if cfg.sma_filter_relation is not None:
            from core.research.features.indicators import sma as calculate_sma, atr as calculate_atr
            sma_start = o.decision_bar - cfg.sma_filter_period + 1
            if sma_start < 0:
                o.warnings.append("insufficient completed decision-time bars for SMA filter")
                o.category = _cat.NON_EVALUABLE
                return o
            sma_candles = candles[sma_start:o.decision_bar + 1]
            closes = [getattr(item, "close", None) for item in sma_candles]
            if (len(closes) != cfg.sma_filter_period
                    or any(not _finite(value) for value in closes)):
                o.warnings.append("invalid completed decision-time close history for SMA filter")
                o.category = _cat.NON_EVALUABLE
                return o
            sma_value = calculate_sma(closes, cfg.sma_filter_period)
            decision_close = float(closes[-1])
            if sma_value is None or not _finite(sma_value):
                o.warnings.append("SMA value is unavailable at decision time")
                o.category = _cat.NON_EVALUABLE
                return o
            signed_distance = (decision_close - float(sma_value)
                               if cfg.sma_filter_relation == "ABOVE"
                               else float(sma_value) - decision_close)
            o.decision_sma_value = float(sma_value)
            if cfg.sma_filter_min_distance_atr > 0:
                atr_start = o.decision_bar - cfg.atr_period
                if atr_start < 0:
                    o.warnings.append("insufficient completed decision-time bars for SMA ATR threshold")
                    o.category = _cat.NON_EVALUABLE
                    return o
                atr_candles = candles[atr_start:o.decision_bar + 1]
                highs = [getattr(item, "high", None) for item in atr_candles]
                lows = [getattr(item, "low", None) for item in atr_candles]
                atr_closes = [getattr(item, "close", None) for item in atr_candles]
                atr_value = calculate_atr(highs, lows, atr_closes, cfg.atr_period)
                if atr_value is None or not _finite(atr_value) or float(atr_value) <= 0:
                    o.warnings.append("SMA ATR threshold is unavailable at decision time")
                    o.category = _cat.NON_EVALUABLE
                    return o
                o.decision_sma_distance_atr = signed_distance / float(atr_value)
                passed = o.decision_sma_distance_atr >= cfg.sma_filter_min_distance_atr
            else:
                passed = signed_distance > 0
            if not passed:
                o.warnings.append(
                    "decision close failed SMA %s period %d with minimum distance %.6g ATR"
                    % (cfg.sma_filter_relation, cfg.sma_filter_period,
                       cfg.sma_filter_min_distance_atr)
                )
                o.category = _cat.REJECTED
                return o

        # ---- experimental levels (independent, decision-time only) ----
        atr = src["atr"]
        if cfg.atr_period != 14 or atr is None or not _finite(atr):
            atr = _atr_at_decision(
                candles, o.decision_bar, period=cfg.atr_period
            )
            if cfg.atr_period != 14 and (not _finite(atr) or float(atr) <= 0):
                o.warnings.append(
                    "insufficient completed decision-time bars for ATR period %d"
                    % cfg.atr_period
                )
                o.category = _cat.NON_EVALUABLE
                return o
        atr = float(atr or 0.0)

        source_entry = float(src["entry"] or 0.0)
        source_stop = float(src["stop"] or 0.0)
        source_target = float(src["target"] or 0.0)

        experimental_entry = _derive_experimental_entry(
            cfg, source_entry, atr, direction
        )
        # These are explicit 9B experiment parameters. The canonical
        # production deciders intentionally do not consume them, so apply
        # them to this research-only setup snapshot. Defaults remain exactly
        # on the canonical source entry level.
        model_entry_adjustment = 0.0
        if cfg.entry_model == "MARKET_CONFIRMATION":
            model_entry_adjustment = float(cfg.confirmation_distance or 0.0)
        elif cfg.entry_model == "BREAKOUT_CONTINUATION":
            model_entry_adjustment = float(cfg.breakout_buffer or 0.0)
        if model_entry_adjustment:
            experimental_entry += (model_entry_adjustment if direction == LONG
                                   else -model_entry_adjustment)
        experimental_stop = derive_stop(
            cfg, experimental_entry, source_stop, atr, direction
        )
        experimental_target = derive_target(
            cfg, experimental_entry, experimental_stop,
            source_target, atr, direction,
        )

        geo_err = _validate_geometry(
            experimental_entry, experimental_stop, experimental_target, direction
        )
        if geo_err:
            o.warnings.append(f"invalid experimental geometry: {geo_err}")
            o.category = _cat.NON_EVALUABLE
            return o

        risk = abs(experimental_entry - experimental_stop)
        experimental_rr = abs(experimental_target - experimental_entry) / risk
        if not math.isfinite(experimental_rr) or experimental_rr <= 0:
            o.warnings.append(f"invalid experimental RR: {experimental_rr!r}")
            o.category = _cat.NON_EVALUABLE
            return o

        o.experimental_entry = experimental_entry
        o.experimental_stop = experimental_stop
        o.experimental_target = experimental_target
        o.experimental_rr = experimental_rr

        from core.research.counterfactual.counterfactual_config import setup_view
        view = setup_view(
            experimental_entry, experimental_stop, experimental_target,
            direction, src["setup_id"],
        )

        # ---- canonical entry routing over the entry window ----
        start = o.decision_bar + 1
        end = _window_end(candles, start, cfg.expiry)
        model_mode = cfg.entry_model
        fill_bar = None
        fill_price = None
        if model_mode == "SMA_MEAN_REVERSION":
            from core.research.features.indicators import sma as calculate_sma
            from core.research.features.indicators import rolling_volatility
            period = cfg.mean_reversion_period
            decision_start = o.decision_bar - period + 1
            if decision_start < 0:
                o.warnings.append(
                    "insufficient completed decision-time bars for mean-reversion signal"
                )
                o.category = _cat.NON_EVALUABLE
                return o
            closes = [getattr(candles[i], "close", None)
                      for i in range(decision_start, o.decision_bar + 1)]
            if len(closes) != period or any(not _finite(value) for value in closes):
                o.warnings.append("invalid decision-time closes for mean-reversion signal")
                o.category = _cat.NON_EVALUABLE
                return o
            mean = calculate_sma(closes, period)
            deviation = rolling_volatility(closes, period)
            if (mean is None or deviation is None or not _finite(mean)
                    or not _finite(deviation) or float(deviation) <= 0):
                o.warnings.append("mean-reversion SMA or volatility is unavailable at decision time")
                o.category = _cat.NON_EVALUABLE
                return o
            o.decision_mean_reversion_z = (
                (float(closes[-1]) - float(mean)) / float(deviation)
            )
            signal = (
                o.decision_mean_reversion_z <= -cfg.mean_reversion_z_threshold
                if direction == LONG else
                o.decision_mean_reversion_z >= cfg.mean_reversion_z_threshold
            )
            if signal and start <= end:
                fill_bar = start
                open_price = getattr(candles[start], "open", None)
                if _finite(open_price) and float(open_price) > 0:
                    fill_price = float(open_price)
                else:
                    o.warnings.append("next-bar open is unavailable for mean-reversion fill")
                    o.category = _cat.NON_EVALUABLE
                    return o
            else:
                o.category = _cat.ENTRY_NOT_REACHED
        elif model_mode == "SMA_BAND_REVERSAL":
            from core.research.features.indicators import sma as calculate_sma
            from core.research.features.indicators import rolling_volatility
            period = cfg.mean_reversion_period
            threshold = cfg.mean_reversion_z_threshold
            # The previous close must be outside the band. The current
            # completed close must cross back inside it in the candidate
            # direction. Fill is the following bar's open.
            evaluated_windows = 0
            for trigger_bar in range(start, end):
                previous_start = trigger_bar - period
                current_start = trigger_bar - period + 1
                if previous_start < 0 or current_start < 0:
                    continue
                prior_closes = [getattr(candles[i], "close", None)
                                for i in range(previous_start, trigger_bar)]
                current_closes = [getattr(candles[i], "close", None)
                                  for i in range(current_start, trigger_bar + 1)]
                if (len(prior_closes) != period or len(current_closes) != period
                        or any(not _finite(value)
                               for value in prior_closes + current_closes)):
                    continue
                prior_mean = calculate_sma(prior_closes, period)
                prior_deviation = rolling_volatility(prior_closes, period)
                current_mean = calculate_sma(current_closes, period)
                current_deviation = rolling_volatility(current_closes, period)
                if any(value is None or not _finite(value) or float(value) <= 0
                       for value in (prior_mean, prior_deviation,
                                     current_mean, current_deviation)):
                    continue
                evaluated_windows += 1
                prior_z = (float(prior_closes[-1]) - float(prior_mean)) / float(prior_deviation)
                current_z = (float(current_closes[-1]) - float(current_mean)) / float(current_deviation)
                reversed_inside = (
                    prior_z <= -threshold and current_z > -threshold
                    and float(current_closes[-1]) > float(prior_closes[-1])
                    if direction == LONG else
                    prior_z >= threshold and current_z < threshold
                    and float(current_closes[-1]) < float(prior_closes[-1])
                )
                if not reversed_inside:
                    continue
                fill_bar = trigger_bar + 1
                open_price = getattr(candles[fill_bar], "open", None)
                if not _finite(open_price) or float(open_price) <= 0:
                    o.warnings.append("next-bar open is unavailable for reversal fill")
                    o.category = _cat.NON_EVALUABLE
                    return o
                fill_price = float(open_price)
                o.entry_signal_prior_z = prior_z
                o.entry_confirmation_z = current_z
                break
            if fill_bar is None:
                if evaluated_windows == 0:
                    o.warnings.append(
                        "insufficient valid rolling history for reversal confirmation"
                    )
                    o.category = _cat.NON_EVALUABLE
                else:
                    o.category = _cat.ENTRY_NOT_REACHED
        else:
            for i in range(start, end + 1):
                if (model_mode == "LIMIT_RETEST" and cfg.retest_tolerance
                        and getattr(candles[i], "low", None) is not None
                        and getattr(candles[i], "high", None) is not None):
                # The canonical limit decider checks a touch at the exact
                # resting price. Research tolerance broadens that band only
                # for this counterfactual run; the resting fill remains the
                # same explicit experimental entry price.
                    tolerance = float(cfg.retest_tolerance)
                    if (float(candles[i].low) <= experimental_entry + tolerance
                            and float(candles[i].high) >= experimental_entry - tolerance):
                        fill_bar = i
                        fill_price = experimental_entry
                        break
                decision = model.decide(view, candles[i], i)
                if not decision.triggered:
                    continue
                if model_mode == "BREAKOUT_CONTINUATION":
                    eb = decision.entry_bar
                    if eb is None or eb >= len(candles):
                        # canonical trigger existed but no executable bar
                        o.entry_reached = False
                        o.filled = False
                        o.exit_reason = _exit_reason_no_exec_bar
                        o.mae = 0.0
                        o.mfe = 0.0
                        return o
                    fill_bar = eb
                    fill_price = float(candles[eb].open)  # NEXT_BAR_OPEN
                else:
                    fill_bar = decision.entry_bar
                    fill_price = float(decision.entry_price or 0.0)
                break

        if fill_bar is None or fill_price is None or fill_price <= 0:
            o.entry_reached = False
            o.filled = False
            o.exit_reason = _exit_reason_no_entry
            o.mae = 0.0
            o.mfe = 0.0
            return o

        o.entry_reached = True
        o.filled = True
        o.fill_price = float(fill_price)
        o.fill_bar = fill_bar
        o.bars_to_entry = fill_bar - o.decision_bar
        entry_price = fill_price
        # the ACTUAL executed fill price (parity: production uses the
        # fill price as the trade's entry price).
        o.entry_price = fill_price
        # R multiple uses the ACTUAL fill price for risk, in parity
        # with the canonical _r_multiple contract: risk = |fill - stop|.
        fill_risk = abs(entry_price - experimental_stop)
        o.fill_risk = fill_risk

        # ---- outcome walk (TradeSimulator parity: stop-before-target)
        #      within the EXPLICIT outcome horizon ----
        horizon_end = (
            len(candles)
            if config.outcome_bars is None
            else min(len(candles), fill_bar + int(config.outcome_bars))
        )
        exit_i = None
        exit_price = None
        result = ""
        reason_exit = ""
        mae = 0.0
        mfe = 0.0
        for i in range(fill_bar, horizon_end):
            c = candles[i]
            if direction == LONG:
                mae = max(mae, entry_price - c.low)
                mfe = max(mfe, c.high - entry_price)
            else:
                mae = max(mae, c.high - entry_price)
                mfe = max(mfe, entry_price - c.low)

            if direction == LONG:
                if c.low <= experimental_stop:
                    exit_i, exit_price, result, reason_exit = (
                        i, experimental_stop, "LOSS", _exit_reason_stop
                    )
                    break
                if c.high >= experimental_target:
                    exit_i, exit_price, result, reason_exit = (
                        i, experimental_target, "WIN", _exit_reason_target
                    )
                    break
            else:
                if c.high >= experimental_stop:
                    exit_i, exit_price, result, reason_exit = (
                        i, experimental_stop, "LOSS", _exit_reason_stop
                    )
                    break
                if c.low <= experimental_target:
                    exit_i, exit_price, result, reason_exit = (
                        i, experimental_target, "WIN", _exit_reason_target
                    )
                    break

        if exit_i is None:
            o.exit_reason = _exit_reason_unsettled
            o.mae = mae
            o.mfe = mfe
            o.bars_in_trade = horizon_end - fill_bar
            return o

        o.exit_bar = exit_i
        o.exit_price = exit_price
        o.result = result
        o.gross_result = result
        o.exit_reason = reason_exit
        o.mae = mae
        o.mfe = mfe
        # bars the trade lived, counting the fill bar through the exit
        # bar, mirroring production bars_held (the fill candle is the
        # first update candle).
        o.bars_in_trade = exit_i - fill_bar + 1

        pnl_points = (
            (exit_price - entry_price)
            if direction == LONG
            else (entry_price - exit_price)
        )
        commission_bps = float(getattr(cfg, "commission_bps_per_side", 0.0) or 0.0)
        slippage_bps = float(getattr(cfg, "slippage_bps_per_side", 0.0) or 0.0)
        spread_bps = float(getattr(cfg, "spread_bps_full", 0.0) or 0.0)
        # Commission and slippage are each charged on both sides. A full
        # quoted spread is paid half at entry and half at exit.
        cost_rate = (commission_bps + slippage_bps + spread_bps / 2.0) / 10000.0
        estimated_cost = (entry_price + exit_price) * cost_rate
        net_pnl = pnl_points - estimated_cost
        if not all(math.isfinite(value) for value in
                   (pnl_points, estimated_cost, net_pnl)):
            o.warnings.append("non-finite settled PnL or cost estimate; outcome is non-evaluable")
            o.category = _cat.NON_EVALUABLE
            o.result = ""
            o.gross_result = ""
            return o
        o.gross_pnl = pnl_points
        o.gross_r = (pnl_points / fill_risk) if fill_risk > 0 else 0.0
        o.estimated_cost_per_unit = estimated_cost
        o.pnl = net_pnl
        o.r = (net_pnl / fill_risk) if fill_risk > 0 else 0.0
        o.net_result = "WIN" if net_pnl > 0 else "LOSS" if net_pnl < 0 else "BREAK_EVEN"
        o.cost_assumptions_status = (
            "USER_ASSUMED_NOT_VENUE_VERIFIED"
            if commission_bps or slippage_bps or spread_bps
            else "ZERO_COST_GROSS_ONLY"
        )
        o.result = o.net_result
        return o

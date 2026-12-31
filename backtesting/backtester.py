"""
====================================================

QuantEngine

Canonical Institutional Backtester

Architecture Version 4.0

The Backtester is ONLY responsible for replaying
historical candles through the Event Bus.

Pipeline execution is entirely event-driven.

====================================================
"""

from config import risk_settings

from copy import copy
from decimal import Decimal
from numbers import Real
import math

from core.events.candle_event import CandleEvent
from core.common.logging_config import get_logger
from core.execution.entry_mode import active_entry_modes
from core.execution.entry_model import (
    EXECUTION_LIMIT,
    EXECUTION_NEXT_BAR_OPEN,
    ENTRY_MODE_MARKET_CONFIRMATION,
    BreakoutContinuationEntryModel,
    get_entry_model,
)
from core.risk.account import Account
from core.research.strategy_identity import (
    FROZEN_ERA_MIN_RR,
    frozen_runtime_requested,
)
from core.execution.order_registry import FILLED
from core.backtesting.accounting import (
    risk_reward_allowed,
    directional_geometry_ok,
    order_rr,
    realized_rr,
)
from core.risk.risk_engine import kill_switch_active

log = get_logger(__name__)


class BacktestCancelled(Exception):
    """Raised when a cooperative cancel check stops a replay between candles."""


class Backtester:
    """
    Canonical event-driven replay engine.

        Historical Candle
                │
                ▼
            CandleEvent
                │
                ▼
             EventBus
                │
                ▼
      Institutional Pipeline
                │
                ▼
        Decision / Execution
                │
                ▼
           Risk Engine
                │
                ▼
         Trade Simulator
                │
                ▼
          Account Booking
    """

    def __init__(
        self,
        pipeline,
        event_bus,
        simulator,
        account=None,
        portfolio_gate=None,
        portfolio_release=None,
        cost_spec=None,
        funding_schedule=None,
    ):

        self.pipeline = pipeline

        self.event_bus = event_bus

        self.simulator = simulator

        if funding_schedule is not None:
            from core.execution.economics import FundingSchedule
            if not isinstance(funding_schedule, FundingSchedule):
                raise TypeError("funding_schedule must be a FundingSchedule")
            self.simulator.funding_schedule = funding_schedule
        self.funding_schedule = funding_schedule

        # Optional portfolio-level risk hooks (see
        # PortfolioBacktester). portfolio_gate(order) -> bool is
        # consulted right before a new trade would open; a False
        # verdict drops the order. portfolio_release(closed_trade)
        # is invoked after a closed trade is booked, so a portfolio
        # cap can release its exposure. Both default to None and are
        # then never called -- behavior is unchanged without a gate.
        self.portfolio_gate = portfolio_gate

        self.portfolio_release = portfolio_release

        # Phase 4 verified correction (opt-in cost seam): when a
        # CostSpec-like object (`.compute(position_value) ->
        # (commission, slippage)`) is supplied, breakout-resized
        # fills re-mint costs from the resized notional so the
        # booked trade cannot carry setup-quantity costs. When None
        # (default) order costs pass through verbatim -- legacy
        # behavior is byte-identical.
        # When no explicit backtest cost spec is supplied, consume the
        # canonical production cost authority if it is configured with
        # non-zero economics.  Preserve the explicit-zero legacy baseline
        # as ``None`` so hand-authored order costs remain byte-identical
        # under the documented zero-cost mode.
        if cost_spec is None:
            from core.risk.costs import from_settings
            configured_costs = from_settings()
            if (configured_costs.per_trade != 0.0
                    or configured_costs.rate != 0.0
                    or configured_costs.slippage_bps != 0.0):
                self.cost_spec = configured_costs
            else:
                self.cost_spec = None
        else:
            self.cost_spec = cost_spec

        self._starting_balance = (
            account.state.starting_balance
            if account is not None
            else risk_settings.STARTING_BALANCE
        )

        self.account = (
            account
            if account is not None
            else Account(
                starting_balance=self._starting_balance
            )
        )

        self.total_bars = 0

        # Phase 4E pending-order capacity metrics (regression
        # report): average + maximum live pending orders per bar.
        self._pending_max = 0

        self._pending_sum = 0

        self._pending_samples = 0

        # Phase 4F STEP 8 explanation: the bar (and the per-direction
        # breakdown AT that bar) on which the pending-order maximum
        # was measured, so the report can DEBATE WHY the funnel
        # peaked there.
        self._pending_max_bar = 0

        self._pending_max_directions = {}

        self._fill_halted_reason = None

    # ==================================================
    # Lifecycle
    # ==================================================

    def reset(self):

        self.total_bars = 0

        self._pending_max = 0

        self._pending_sum = 0

        self._pending_samples = 0

        self._pending_max_bar = 0

        self._pending_max_directions = {}

        self._fill_halted_reason = None

        self.pipeline.reset()

        self.simulator.reset()

        # Phase 11B: reset IN PLACE so the caller's Account
        # object (passed at construction) is the one booked
        # into -- replacing it here used to leave callers
        # reading a stale, never-booked account.
        self.account.reset(self._starting_balance)

    # ==================================================
    # Replay
    # ==================================================

    def run(
        self,
        candles,
        journal=None,
        cancel_check=None,
        progress_callback=None,
    ):

        self.reset()

        context = self.pipeline.context

        total_candles = len(candles) if hasattr(candles, "__len__") else 0
        for index, candle in enumerate(candles):
            if cancel_check is not None and cancel_check():
                raise BacktestCancelled(
                    "backtest replay cancelled between candles")
            if progress_callback is not None:
                progress_callback(index + 1, total_candles)

            # ---------------------------------------------
            # New pipeline cycle
            # ---------------------------------------------

            context.reset_cycle()

            # ---------------------------------------------
            # Update market state
            # ---------------------------------------------

            context.market.timestamp = candle.timestamp

            context.market.symbol = getattr(
                candle,
                "symbol",
                context.market.symbol,
            )

            context.market.timeframe = getattr(
                candle,
                "timeframe",
                context.market.timeframe,
            )

            context.market.mark_price = candle.close

            context.market.best_bid = candle.close

            context.market.best_ask = candle.close

            context.market.spread = 0.0

            # ---------------------------------------------
            # Publish the account's live state into the
            # pipeline context so RiskEngine sizes from the
            # current equity, never a default AccountState.
            # ---------------------------------------------

            context.account = self.account.state

            # ---------------------------------------------
            # Publish Candle Event
            # publish() performs dispatch().
            # ---------------------------------------------

            self.event_bus.publish(

                CandleEvent(

                    candle=candle,

                    symbol=context.market.symbol,

                    timeframe=context.market.timeframe,

                )

            )

            # ---------------------------------------------
            # Pending-order pass (Phase 4D STEP 4): for every
            # eligible pending order -- eligibility (no same-candle
            # look-ahead) -> invalidation (structural stop breach)
            # -> entry touch fill. Runs AFTER the pipeline created
            # this candle's orders but BEFORE open positions are
            # managed.
            # ---------------------------------------------

            self._execute_signal(candle)

            if self._fill_halted_reason:
                break

            before = self.simulator.registry.count()

            self.simulator.update(
                candle,
            )

            self._book_closed_trades(before)

            # ---------------------------------------------
            # Phase 4D STEP 4 (10) / STEP 5: expire at the very
            # END of the candle processing pass, bar-anchored. A
            # pending order whose current bar >= expires_at_bar is
            # terminaled here -- AFTER this candle's fill and
            # invalidation checks, so the expiry candle itself is
            # still the fill's last chance. The ORDER_EXPIRED
            # diagnostics carry the full bar metadata.
            # ---------------------------------------------

            order_registry = getattr(
                context, "order_registry", None
            )

            if order_registry is not None:

                expired = order_registry.advance(
                    bar=context.current_index,
                    timestamp=candle.timestamp,
                )

                for order in expired:

                    # Phase 4E excursion diagnostics: the expiry
                    # log must reflect the order's WHOLE eligible
                    # lifetime (init on the first eligible candle,
                    # rolled every eligible candle) so the reader
                    # can verify whether the market ever reached
                    # the entry. entry_distance_from_nearest_price
                    # is 0.0 whenever min_low <= entry <= max_high,
                    # otherwise the distance to the nearer extreme.
                    min_low = getattr(
                        order, "min_low_since_creation", None
                    )

                    max_high = getattr(
                        order, "max_high_since_creation", None
                    )

                    entry = float(getattr(order, "entry", 0.0))

                    entry_distance = None

                    if (
                        min_low is not None
                        and max_high is not None
                    ):

                        if min_low <= entry <= max_high:

                            entry_distance = 0.0

                        else:

                            entry_distance = min(
                                abs(entry - min_low),
                                abs(entry - max_high),
                            )

                    order.entry_distance_from_nearest_price = (
                        entry_distance
                    )

                    log.info(
                        "ORDER_EXPIRED setup_id=%s order_id=%s "
                        "created_bar=%s eligible_from_bar=%s "
                        "expired_bar=%s waited_bars=%s "
                        "max_wait_bars=%s entry=%.2f "
                        "min_low_since_creation=%s "
                        "max_high_since_creation=%s "
                        "bars_pending=%s "
                        "entry_distance_from_nearest_price=%s",
                        getattr(order, "setup_id", "") or "",
                        getattr(order, "order_id", "") or "",
                        getattr(order, "created_bar", None),
                        getattr(order, "eligible_from_bar", None),
                        context.current_index,
                        getattr(order, "waited_bars", 0),
                        order_registry.max_wait_bars,
                        entry,
                        min_low,
                        max_high,
                        getattr(order, "bars_pending", 0),
                        entry_distance,
                    )

            # ---------------------------------------------
            # Phase 4F STEP 9: reconcile the economic lifecycle
            # against terminal orders (a fingerprint that just
            # EXPIRED / INVALIDATED enters its re-entry COOLDOWN
            # before the next candle's structural discoveries are
            # funneled). Then Phase 4F STEP 3: roll the entry
            # tracker's post-creation retracement / continuation
            # measurements. Both are DIAGNOSTIC -- they never
            # influence orders or fills.
            # ---------------------------------------------

            economic_registry = getattr(
                context, "economic_registry", None
            )

            if (
                economic_registry is not None
                and order_registry is not None
            ):

                economic_registry.sync_lifecycles(
                    order_registry,
                    bar=context.current_index,
                )

            entry_tracker = getattr(
                context, "entry_tracker", None
            )

            if entry_tracker is not None:

                entry_tracker.advance(
                    candle,
                    bar=context.current_index,
                    order_registry=order_registry,
                )

            # Phase 4G extension STEP: roll the entry shadow's three-model
            # comparison (LIMIT_RETEST / MARKET_CONFIRMATION /
            # BREAKOUT_CONTINUATION) on the same one-candle cadence
            # as the tracker. DIAGNOSTIC ONLY -- gated on
            # ENABLE_ENTRY_SHADOW, never consulted by an engine.
            entry_shadow = getattr(
                context, "entry_shadow", None
            )

            if entry_shadow is not None:

                entry_shadow.advance(
                    candle,
                    bar=context.current_index,
                    order_registry=order_registry,
                )

            # Phase 4H STEP: roll the CausalValidator (frozen-setup
            # breakout validation + MARKET_CONFIRMATION rejection
            # diagnosis) on the same one-candle cadence as the shadow.
            # DIAGNOSTIC ONLY -- gated on ENABLE_CAUSAL_VALIDATION,
            # never consulted by an engine, and produces NO order.
            causal_validation = getattr(
                context, "causal_validation", None
            )

            if causal_validation is not None:

                causal_validation.advance(
                    candle,
                    bar=context.current_index,
                    order_registry=order_registry,
                )

            self.total_bars += 1

            # ---------------------------------------------
            # Phase 4E pending-order capacity metrics (for the
            # regression report): average / maximum live pending
            # orders, measured right after the expiry pass so the
            # current candle's terminal events have settled.
            # ---------------------------------------------

            if order_registry is not None:

                live = len(order_registry.pending())

                if live > self._pending_max:

                    self._pending_max = live

                    self._pending_max_bar = context.current_index

                    self._pending_max_directions = {}

                    for o in order_registry.pending():

                        d = (o.direction or "").upper()

                        self._pending_max_directions[d] = (
                            self._pending_max_directions.get(d, 0)
                            + 1
                        )

                self._pending_sum += live

                self._pending_samples += 1

            # ---------------------------------------------
            # Phase 9A research journal: OBSERVER OF THE
            # SETTLED BAR. When a ResearchJournal is attached,
            # read the authoritative context + trade registry
            # and append research events. Purely observational --
            # default None keeps behaviour identical; failures are
            # swallowed + logged by the journal itself (never
            # raises into the trading path).
            # ---------------------------------------------
            if journal is not None:

                journal.on_bar_observed(
                    context,
                    candle,
                    registry=self.simulator.registry,
                    provenance="BACKTEST",
                    bar=context.current_index,
                )

        if journal is not None:
            journal.finalize()

        return self.simulator.registry

    # ==================================================
    # Signal -> Order
    # ==================================================

    def _execute_signal(
        self,
        candle,
    ):

        context = self.pipeline.context

        bar = context.current_index

        order_registry = getattr(
            context, "order_registry", None
        )

        # Registry-managed pending orders own the primary path
        # (Phase 4D STEP 4: eligibility -> invalidation -> fill).
        # Phase 4E: this pass runs EVERY candle -- including while
        # a position is open -- so pending orders keep rolling
        # their lifetime excursion (min/max since creation) and
        # their invalidation checks; only the FILL is gated on the
        # single-position model. (Before, _execute_signal returned
        # immediately when a trade was open, freezing every pending
        # order's excursion at whatever the last candle recorded --
        # the source of identical stale min/max diagnostics.)
        if order_registry is not None:

            if self._process_pending_orders(
                candle, order_registry, bar,
                policy_capture=getattr(context, "policy_capture", None),
            ):
                return

            # No registered order filled this candle. Fall through
            # to the legacy branch for scripted orders that carry
            # no registered order_id (the legacy harness scripts
            # orders onto a real PipelineContext whose registry is
            # simply unused by them).

        # Single-position model: the legacy scripted path may only
        # open a trade when no position is already live.
        if self.simulator.current_trade is not None:

            return

        # =====================================================
        # Legacy scripted path (no persistent registry): the
        # risk-validated order / execution signal produced this
        # candle fills on the SAME candle it was authored for,
        # exactly as pre-Phase-4C. Scripted candles in the legacy
        # test harness are authored around the order, so there is
        # no bias to remove here -- the no-look-ahead eligibility
        # delay applies only to the registry-managed lifecycle.
        # =====================================================

        order = getattr(
            context,
            "order",
            None,
        )

        if order is None:

            order = getattr(
                context,
                "execution_signal",
                None,
            )

        if order is None:

            return

        # A registered order with an order_id is exclusively
        # handled by the pending-order pass above -- it can never
        # also fill through this legacy branch (consume-once).
        order_id = getattr(order, "order_id", "") or ""

        if order_registry is not None and order_id:

            return

        # Phase 12 legacy-path gate: scripted orders that carry
        # no registered order_id historically bypassed every
        # safety check (RR, kill switch, geometry). The
        # canonical reported backtest must never silently use
        # an ungated path, so the mandatory gates run here
        # too -- a hand-injected order that fails them simply
        # never fills. (Exposure/portfolio gating below is
        # unchanged.)
        if kill_switch_active(
            getattr(self.account, "state", None)
        ):

            log.error(
                "LEGACY_FILL_BLOCKED_KILL_SWITCH setup_id=%s",
                getattr(order, "setup_id", "") or "",
            )

            return

        if not directional_geometry_ok(
            getattr(order, "direction", ""),
            getattr(order, "entry", 0.0),
            getattr(order, "stop_loss", 0.0),
            getattr(order, "take_profit", 0.0),
        ):

            log.error(
                "LEGACY_FILL_BLOCKED_GEOMETRY setup_id=%s",
                getattr(order, "setup_id", "") or "",
            )

            return

        legacy_rr = order_rr(
            getattr(order, "entry", 0.0),
            getattr(order, "stop_loss", 0.0),
            getattr(order, "take_profit", 0.0),
        )

        if frozen_runtime_requested():
            # Frozen OOS replay semantics (Phase-14 era artifacts): the
            # runtime policy layer does not apply; the era RR floor is
            # enforced verbatim. See core/research/strategy_identity.py.
            frozen_rr_blocked = (
                legacy_rr is None
                or legacy_rr < FROZEN_ERA_MIN_RR
            )
        else:
            exit_mode = getattr(order, "exit_mode", risk_settings.EXIT_MODE_FIXED_TARGET)
            frozen_rr_blocked = (
                legacy_rr is None
                or not risk_reward_allowed(legacy_rr, exit_mode=exit_mode,
                                           symbol=getattr(order, "symbol", None),
                                           strategy_id=getattr(order, "strategy_id", ""))
            )

        if frozen_rr_blocked:

            log.error(
                "LEGACY_FILL_BLOCKED_RR setup_id=%s rr=%s",
                getattr(order, "setup_id", "") or "",
                legacy_rr,
            )

            return

        if not self._candle_touches_entry(candle, order):

            return

        if self.portfolio_gate is not None and not self.portfolio_gate(order):

            return

        trade = self.simulator.open_trade(
            order,
            candle.timestamp,
            quantity=getattr(order, "quantity", 1.0),
            commission=getattr(order, "commission", 0.0),
            slippage=getattr(order, "slippage", 0.0),
        )

        if trade is not None:

            self._log_order_filled(order, None, candle, bar)

    # ==================================================
    # Pending-order pass (Phase 4D STEP 4)
    # ==================================================

    def _process_pending_orders(
        self,
        candle,
        order_registry,
        bar,
        policy_capture=None,
    ):

        """
        Per-candle order processing, executed in the documented
        order for every registry-managed pending order:

            1. skip ineligible -- a PENDING order may only be
               checked on bars in
               [eligible_from_bar, expires_at_bar]; on the creation
               candle itself it is skipped (no same-candle
               look-ahead). Excursion tracking never includes the
               creation candle.
            2. update pending  -- Phase 4E lifetime excursion:
               initialized on the FIRST eligible candle from this
               candle's range, then rolled every eligible candle
               (min_low_since_creation = min(..., candle.low);
               max_high_since_creation = max(..., candle.high);
               bars_pending += 1). Runs even while a position is
               open -- the diagnostics must reflect the WHOLE
               eligible lifetime, not the last candle before a
               position opened.
            3. invalidation    -- a bullish order invalidates when
               candle.low <= stop_loss (bearish: candle.high >=
               stop_loss). The structural stop IS the invalidation
               level, so a thesis break is INVALIDATED, never
               counted as an expiration. Same-candle ambiguity
               resolves to the conservative side: invalidation
               before entry-fill, so a candle that both reaches
               entry and breaks the stop does NOT fill;
            4. entry reached   -- low <= entry <= high (inclusive);
            5. fill            -- gated on the single-position
               model (at most one live trade, at most one PENDING
               order fills per candle); the order is consumed
               exactly once via mark_filled.

        Returns True when a fill happened this candle.
        """

        filled = False

        if self._fill_halted_reason:
            return False

        low = getattr(candle, "low", None)

        high = getattr(candle, "high", None)

        for order in sorted(
            order_registry.pending(),
            key=lambda o: -float(getattr(o, "score", 0.0)),
        ):

            fill_candidate = order

            # ---- 1. skip ineligible ----------------------------

            eligible_from = getattr(
                order, "eligible_from_bar", None
            )

            if (
                eligible_from is not None
                and bar < eligible_from
            ):

                continue

            # ---- 2. lifetime excursion (Phase 4E) -------------
            #
            # Eligible candle only: the creation candle is
            # ineligible under the no-look-ahead rule and must
            # contribute nothing to the highs/lows. Init on the
            # first eligible candle, then roll every eligible
            # candle -- never computed only at expiry.

            if low is not None and high is not None:

                order.bars_pending = (
                    getattr(order, "bars_pending", 0) + 1
                )

                minim = getattr(
                    order, "min_low_since_creation", None
                )

                order.min_low_since_creation = (
                    min(minim, low)
                    if minim is not None
                    else low
                )

                maxim = getattr(
                    order, "max_high_since_creation", None
                )

                order.max_high_since_creation = (
                    max(maxim, high)
                    if maxim is not None
                    else high
                )

            # ---- 3. invalidation -------------------------------

            if low is not None or high is not None:

                stop = float(getattr(order, "stop_loss", 0.0))

                if getattr(
                    order, "direction", ""
                ).upper() == "BEARISH":

                    breached = (
                        high is not None and high >= stop
                    )

                    reason = (
                        "bearish structural stop (OB high) "
                        "breached"
                    )

                    price = high

                else:

                    breached = (
                        low is not None and low <= stop
                    )

                    reason = (
                        "bullish structural stop (OB low) "
                        "breached"
                    )

                    price = low

                if breached:

                    order_registry.invalidate(
                        order,
                        reason=reason,
                        bar=bar,
                        price=price,
                        level=stop,
                    )

                    log.info(
                        "ORDER_INVALIDATED setup_id=%s "
                        "order_id=%s created_bar=%s "
                        "eligible_from_bar=%s invalidated_bar=%s "
                        "reason=%s price=%s "
                        "invalidation_level=%.2f",
                        getattr(order, "setup_id", "") or "",
                        getattr(order, "order_id", "") or "",
                        getattr(order, "created_bar", None),
                        getattr(order, "eligible_from_bar", None),
                        bar,
                        reason,
                        price,
                        stop,
                    )

                    continue

            # ---- 3b. breakout continuation (Phase 5B) -------
            #
            # A NEXT_BAR_OPEN order (BREAKOUT_CONTINUATION) never
            # fills through the resting-limit touch below. It is
            # decided by the canonical BreakoutContinuationEntryModel
            # under the Phase 4H causal rules:
            #
            #   RULE 2 -- trigger at close on the (eligible) trigger
            #       candle: BULLISH high > E AND close > E / BEARISH
            #       low < E AND close < E. The structural stop breach
            #       already ran above (3.), so a same-bar breach
            #       invalidates instead of triggering -- the exact
            #       backtester step-3-before-step-4 order.
            #   RULE 3 -- a trigger at bar N fills at the OPEN of
            #       bar N+1 (market fill, no range check, executes
            #       even when N+1 gaps against the position).
            #
            # The trigger decision is evaluated once per eligible
            # candle and stamped onto the order; the fill consumes
            # the order exactly once on the entry bar.

            if (
                getattr(order, "entry_execution", "")
                == EXECUTION_NEXT_BAR_OPEN
            ):

                if getattr(order, "breakout_triggered", False):

                    if (
                        getattr(order, "breakout_trigger_bar", None)
                        is not None
                        and bar
                        == order.breakout_trigger_bar + 1
                    ):

                        entry_price = self._next_bar_open_price(
                            candle
                        )
                        if entry_price is None:
                            self._reject_pre_fill_order(
                                order_registry, order,
                                "MISSING_OR_INVALID_NEXT_BAR_OPEN",
                            )
                            continue
                        frozen_entry_policy = frozen_runtime_requested()
                        validation_target = float(order.take_profit or 0.0)
                        active_policy = None
                        if not frozen_entry_policy:
                            try:
                                from core.risk.trading_policy import trading_policy
                                from core.backtesting.accounting import selected_target_price
                                # Prefer the policy captured for this run:
                                # re-reading the live singleton mid-replay
                                # would let operator edits after submit
                                # silently change a supposedly captured
                                # experiment. Fall back to the live lookup
                                # only for uncaptured legacy replays.
                                if policy_capture is not None and \
                                        str(getattr(policy_capture, "strategy_id", "") or "") \
                                        == str(getattr(order, "strategy_id", "") or ""):
                                    active_policy = policy_capture.policy
                                else:
                                    active_policy = trading_policy(
                                        getattr(order, "strategy_id", "")
                                    )
                                validation_target = selected_target_price(
                                    getattr(order, "direction", ""), entry_price,
                                    float(order.stop_loss or 0.0), active_policy,
                                )
                            except (TypeError, ValueError) as exc:
                                log.error(
                                    "ORDER_SKIPPED_SELECTED_RR_POLICY_OR_TARGET "
                                    "setup_id=%s order_id=%s reason=%s",
                                    getattr(order, "setup_id", "") or "",
                                    getattr(order, "order_id", "") or "",
                                    self._stable_error(exc),
                                )
                                continue

                        # Erosion gate (configurable active policy): the
                        # market fill moved the entry AFTER the creation
                        # gates ran. An actual executable geometry below
                        # the ACTIVE minimum-R policy must not enter the
                        # trading path: the fill is refused before the
                        # order is resized or restamped (the frozen setup
                        # snapshot stays intact and the order keeps riding
                        # toward expiry/invalidation) and the erosion is
                        # logged. Stops/targets are never moved to
                        # manufacture compliance. No hardcoded floor: the
                        # bound is the effective policy for this stable strategy ID
                        # (global or exact-instrument override).
                        # Phase 13 fix (gap-semantics hole): the
                        # unsigned ratio alone cannot see a fill
                        # that gapped THROUGH the stop (LONG fill
                        # at/below stop, SHORT at/above stop) yet
                        # still reads above the minimum -- an inverted
                        # fill that books perverse economics. The
                        # directional geometry check runs FIRST.
                        if not directional_geometry_ok(
                            getattr(order, "direction", ""),
                            entry_price,
                            float(order.stop_loss or 0.0),
                            validation_target,
                        ):

                            log.error(
                                "ORDER_SKIPPED_INVERTED_FILL "
                                "setup_id=%s order_id=%s "
                                "entry=%.2f stop=%.2f target=%.2f",
                                getattr(order, "setup_id", "") or "",
                                getattr(order, "order_id", "") or "",
                                entry_price,
                                float(order.stop_loss or 0.0),
                                validation_target,
                            )

                            continue

                        actual_rr = order_rr(
                            entry_price,
                            float(order.stop_loss or 0.0),
                            validation_target,
                        )

                        if frozen_entry_policy:
                            # Frozen OOS replay semantics (Phase-14 era
                            # artifacts): the runtime policy layer does
                            # not apply; erosion is skipped below the era
                            # minimum-R floor. See
                            # core/research/strategy_identity.py.
                            policy_min_rr = float(FROZEN_ERA_MIN_RR)
                            policy_max_rr = 0.0
                            if (
                                actual_rr is None
                                or actual_rr < FROZEN_ERA_MIN_RR
                            ):

                                log.error(
                                    "ORDER_SKIPPED_RR_EROSION "
                                    "setup_id=%s order_id=%s "
                                    "actual_rr=%s min_rr=%.2f",
                                    getattr(order, "setup_id", "") or "",
                                    getattr(order, "order_id", "") or "",
                                    actual_rr,
                                    policy_min_rr,
                                )

                                continue
                        else:
                            # Re-derive the selected target from actual entry
                            # and the original stop risk before validating the
                            # executable candidate.
                            order_symbol = getattr(order, "symbol", "")
                            if actual_rr is None or not risk_reward_allowed(
                                actual_rr, exit_mode="FIXED_TARGET", symbol=order_symbol,
                                policy=active_policy,
                                strategy_id=getattr(order, "strategy_id", ""),
                            ):

                                log.error(
                                    "ORDER_SKIPPED_RR_EROSION "
                                    "setup_id=%s order_id=%s "
                                    "actual_rr=%s selected=0.5:%s",
                                    getattr(order, "setup_id", "") or "",
                                    getattr(order, "order_id", "") or "",
                                    actual_rr,
                                    active_policy.rr_denominator,
                                )

                                continue

                        try:
                            fill_candidate = self._resize_for_actual_entry(
                                order, entry_price
                            )
                        except Exception as exc:
                            self._reject_pre_fill_order(
                                order_registry, order,
                                "ACTUAL_ENTRY_SIZING_OR_COST_FAILURE: "
                                + self._stable_error(exc),
                            )
                            continue

                        # Stage 4: the market fill moved the entry
                        # AFTER the creation gates ran (decision + risk
                        # revalidation both saw setup prices). Stamp
                        # the REALIZED RR truthfully (signed by side
                        # via accounting.realized_rr):
                        # `risk_reward` keeps the gated order-time
                        # value; `actual_risk_reward` records what
                        # the fill gave.
                        fill_candidate.actual_risk_reward = realized_rr(
                            getattr(fill_candidate, "direction", ""),
                            entry_price,
                            float(fill_candidate.stop_loss or 0.0),
                            float(fill_candidate.take_profit or 0.0),
                        )

                        fill_candidate.terminal_bar = bar

                        fill_candidate.filled_bar = bar

                        fill_candidate.waited_bars = max(
                            bar
                            - (
                                getattr(
                                    fill_candidate, "eligible_from_bar", None
                                )
                                or bar
                            ),
                            0,
                        )

                        log.info(
                            "BREAKOUT_ENTRY setup_id=%s order_id=%s "
                            "triggered_bar=%s trigger_close=%.2f "
                            "entry_bar=%s entry_open=%.2f "
                            "actual_risk=%.2f realized_rr=%.4f",
                            getattr(order, "setup_id", "") or "",
                            getattr(order, "order_id", "") or "",
                            getattr(order, "breakout_trigger_bar", None),
                            float(
                                getattr(
                                    order,
                                    "breakout_trigger_close",
                                    0.0,
                                )
                                or 0.0
                            ),
                            bar,
                            entry_price,
                            abs(entry_price - fill_candidate.stop_loss),
                            float(getattr(fill_candidate, "actual_risk_reward",
                                          0.0) or 0.0),
                        )

                        # Fall through to the mode gate + fill so the
                        # single-position, active-mode and portfolio
                        # gates still apply to this market fill.
                    else:

                        # Trigger already stamped but the fill bar is
                        # still ahead: keep the order pending.
                        continue

                else:

                    # Not yet triggered: decide this candle with the
                    # canonical model. The order itself is the frozen
                    # setup snapshot (identity + economics carried by
                    # RiskEngine).
                    model = get_entry_model(
                        getattr(order, "entry_mode", "")
                    )

                    if not isinstance(
                        model, BreakoutContinuationEntryModel
                    ):

                        model = BreakoutContinuationEntryModel()

                    decision = model.decide(
                        order, candle, bar, timestamp=candle.timestamp
                    )

                    if not getattr(decision, "triggered", False):

                        continue

                    order.breakout_triggered = True

                    order.breakout_trigger_bar = bar

                    order.breakout_trigger_close = float(
                        getattr(candle, "close", None)
                        or getattr(order, "entry", 0.0)
                    )

                    log.info(
                        "BREAKOUT_TRIGGER setup_id=%s order_id=%s "
                        "bar=%s direction=%s entry_level=%.2f "
                        "close=%.2f stop=%.2f target=%.2f",
                        getattr(order, "setup_id", "") or "",
                        getattr(order, "order_id", "") or "",
                        bar,
                        getattr(order, "direction", "") or "",
                        float(getattr(order, "entry", 0.0) or 0.0),
                        order.breakout_trigger_close,
                        float(getattr(order, "stop_loss", 0.0) or 0.0),
                        float(getattr(order, "take_profit", 0.0) or 0.0),
                    )

                    continue

            # ---- 4. entry reachable ----------------------------

            if not self._candle_touches_entry(candle, fill_candidate):

                continue

            # ---- 4a. canonical trigger gate (Phase 5C) ------
            #
            # MARKET_CONFIRMATION enters through the resting-limit
            # channel (execution_type_for == LIMIT) but must NOT
            # fill on a mere touch: its canonical model requires
            # the trigger candle to CLOSE BEYOND the reference
            # level (reached AND closed beyond E). Without this
            # gate an active MARKET_CONFIRMATION run would silently
            # execute as LIMIT_RETEST -- exactly the research-vs-
            # production mismatch Phase 5C forbids. LIMIT_RETEST
            # (pure resting touch) is untouched.

            # PHASE 5C: a mode-less order (orders created outside
            # the canonical router) is anchored to the LIMIT_RETEST
            # baseline, NEVER silently re-mapped to the currently
            # configured ENTRY_MODE -- routing a stranger into a
            # different execution model would be the exact invisible
            # substitution the router contract forbids.
            mode = getattr(
                order, "entry_mode", ""
            ) or "LIMIT_RETEST"

            if mode == ENTRY_MODE_MARKET_CONFIRMATION:

                if not self._market_confirmation_decided(
                    order, candle, bar
                ):

                    continue

            # ---- 4b. entry-mode gate (Phase 4F STEP 7) ------
            #
            # Only ACTIVE entry modes may actually fill. An order
            # whose (undeployed) mode is not active stays PARKED:
            # its excursions and invalidation check still roll every
            # eligible candle, but the fill primitive is refused --
            # honest diagnostics for a model that is being measured,
            # not executed.

            if mode not in active_entry_modes():

                continue

            # ---- 5. fill (single position, exactly once) -------

            # Phase 4E: while a trade is open no further fill may
            # open a second position; the pending order simply
            # keeps riding (excursions + invalidation above) until
            # the position closes or it expires/invalidates.
            if self.simulator.current_trade is not None:

                continue

            if self.portfolio_gate is not None and not self.portfolio_gate(fill_candidate):

                continue

            # Phase 12 kill-switch coverage (existing
            # exposure): an active kill switch blocks pending
            # fills as well as creation. Excursions and
            # invalidation above still roll (diagnostics stay
            # honest); only the fill is refused. The order
            # keeps riding toward expiry/invalidation while
            # the switch is active.
            if kill_switch_active(
                getattr(self.account, "state", None)
            ):

                log.error(
                    "PENDING_FILL_BLOCKED_KILL_SWITCH "
                    "setup_id=%s order_id=%s",
                    getattr(order, "setup_id", "") or "",
                    getattr(order, "order_id", "") or "",
                )

                continue

            staged_actual_entry = fill_candidate is not order
            before_trade = getattr(self.simulator, "current_trade", None)
            before_trade_count = self.simulator.registry.count()
            simulator_order = fill_candidate if staged_actual_entry else order
            open_kwargs = {
                "quantity": getattr(simulator_order, "quantity", 1.0),
                "commission": getattr(simulator_order, "commission", 0.0),
                "slippage": getattr(simulator_order, "slippage", 0.0),
            }
            if staged_actual_entry:
                open_kwargs["validated_sizing"] = True
            try:
                trade = self.simulator.open_trade(
                    simulator_order,
                    candle.timestamp,
                    **open_kwargs,
                )
            except Exception as exc:
                if self._simulator_proves_no_fill(before_trade, before_trade_count):
                    self._reject_pre_fill_order(
                        order_registry, order,
                        "SIMULATOR_PRE_FILL_EXCEPTION: " + self._stable_error(exc),
                    )
                else:
                    self._mark_unresolved_and_halt(
                        order_registry, order,
                        "SIMULATOR_OUTCOME_AMBIGUOUS_AFTER_MUTATION: "
                        + self._stable_error(exc),
                    )
                continue

            if trade is None:
                if self._simulator_proves_no_fill(before_trade, before_trade_count):
                    self._reject_pre_fill_order(
                        order_registry, order,
                        "SIMULATOR_REFUSED_BEFORE_TRADE_MUTATION",
                    )
                else:
                    self._mark_unresolved_and_halt(
                        order_registry, order,
                        "SIMULATOR_RETURNED_NO_TRADE_AFTER_MUTATION",
                    )
                continue

            if staged_actual_entry and not self._trade_matches_candidate(
                trade, fill_candidate
            ):
                self._mark_unresolved_and_halt(
                    order_registry, order,
                    "SIMULATOR_TRADE_DOES_NOT_MATCH_VALIDATED_CANDIDATE",
                )
                continue

            if staged_actual_entry:
                try:
                    self._publish_candidate(order, fill_candidate)
                except Exception as exc:
                    self._mark_unresolved_and_halt(
                        order_registry, order,
                        "ACTUAL_ENTRY_CANDIDATE_PUBLICATION_AFTER_TRADE: "
                        + self._stable_error(exc),
                    )
                    continue

            try:
                trade_id = order_registry.mark_filled(order, trade)
            except Exception as exc:
                self._mark_unresolved_and_halt(
                    order_registry, order,
                    "REGISTRY_FILL_TRANSITION_FAILED: "
                    + self._stable_error(exc),
                )
                continue
            if not trade_id or getattr(order, "status", None) != FILLED:
                self._mark_unresolved_and_halt(
                    order_registry, order,
                    "REGISTRY_FILL_TRANSITION_NOT_CONFIRMED",
                )
                continue

            order.trade_id = getattr(trade, "trade_id", None)

            order.filled_bar = bar

            order.terminal_bar = bar

            order.waited_bars = max(
                bar - (getattr(order, "eligible_from_bar", None) or bar),
                0,
            )

            setup = getattr(order, "setup", None)

            if setup is not None and getattr(
                setup, "lifecycle", ""
            ) in ("ORDER_CREATED", "ACCEPTED", "NEW", ""):

                setup.lifecycle = FILLED

            self._log_order_filled(order, trade, candle, bar)

            filled = True

            # Phase 4E: do NOT return here. At most one order MAY
            # fill per candle (the single-position gate now blocks
            # every later order), but the REMAINING pending orders
            # must still roll their lifetime excursion and their
            # invalidation check on this candle -- otherwise a fill
            # would freeze every other pending order's diagnostics
            # for one candle.

            continue

        return filled

    # ==================================================
    # Fill diagnostics (Phase 4D STEP 7)
    # ==================================================

    def _log_order_filled(self, order, trade, candle, bar):

        setup_id = getattr(order, "setup_id", "") or ""

        order_id = getattr(order, "order_id", "") or ""

        trade_id = (
            getattr(trade, "trade_id", None)
            if trade is not None
            else None
        )

        low = getattr(candle, "low", None)

        high = getattr(candle, "high", None)

        eligible_from = getattr(order, "eligible_from_bar", None)

        created_bar = getattr(order, "created_bar", None)

        ok = ""

        if (
            order_id
            and created_bar is not None
            and eligible_from is not None
        ):

            # prove low <= entry <= high on the fill bar.
            ok = " ok" if (
                low is not None
                and high is not None
                and low <= order.entry <= high
            ) else ""

        log.info(
            "ORDER_FILLED setup_id=%s order_id=%s "
            "trade_id=%s created_bar=%s filled_bar=%s "
            "waited_bars=%s entry=%.2f candle_low=%s "
            "candle_high=%s ts=%s%s",
            setup_id,
            order_id,
            trade_id or "",
            created_bar,
            bar,
            getattr(order, "waited_bars", 0),
            float(getattr(order, "entry", 0.0)),
            low,
            high,
            candle.timestamp,
            ok,
        )

    # ==================================================
    # Entry Validation (Phase 4C Step 8)
    # ==================================================

    def _candle_touches_entry(self, candle, order):

        entry = getattr(order, "entry", 0.0)

        high = getattr(candle, "high", None)

        low = getattr(candle, "low", None)

        # Unspecified candle range: no OHLC to validate against
        # (e.g. pure tick tests) -- treat as a touch so legacy
        # behavior is unchanged outside the backtester.
        if low is None or high is None:

            return True

        if entry <= 0:

            return True

        return low <= entry <= high

    # --------------------------------------------------

    def _market_confirmation_decided(self, order, candle, bar):
        """
        Phase 5C canonical trigger gate for MARKET_CONFIRMATION:
        the order fills through the resting channel ONLY on a
        candle whose range crossed the reference level AND whose
        close is beyond it in the trade's direction -- the exact
        MarketConfirmationEntryModel semantics. Anything else
        keeps the order parked (measurement, not a LIMIT fill).
        """

        model = get_entry_model(
            ENTRY_MODE_MARKET_CONFIRMATION
        )

        decision = model.decide(
            order, candle, bar, timestamp=getattr(candle, "timestamp", None)
        )

        return bool(getattr(decision, "triggered", False))

    # ==================================================
    # Breakout actual-entry economics (Phase 5B)
    # ==================================================

    @staticmethod
    def _next_bar_open_price(candle):
        """
        The market fill price for a NEXT_BAR_OPEN order: the OPEN of
        the entry bar (the first price reachable after the trigger
        close). Missing or invalid open data returns None so the order
        cannot be filled from a later-observed close.
        """

        open_ = getattr(candle, "open", None)
        if open_ is None or isinstance(open_, bool):
            return None
        try:
            value = float(open_)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) and value > 0 else None

    def _resize_for_actual_entry(self, order, entry_price):
        """
        Build a temporary actual-entry candidate. No registered-order
        fields are changed until sizing, final caps and costs validate.
        """
        candidate = copy(order)
        try:
            entry_price = float(entry_price)
            stop = float(getattr(candidate, "stop_loss", 0.0) or 0.0)
            risk_amount = float(getattr(candidate, "risk_amount", 0.0) or 0.0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("actual-entry sizing inputs are invalid") from exc
        if not (math.isfinite(entry_price) and entry_price > 0
                and math.isfinite(stop) and math.isfinite(risk_amount)
                and risk_amount > 0):
            raise ValueError("actual-entry sizing inputs must be finite and valid")

        distance = abs(entry_price - stop)
        if not math.isfinite(distance) or distance <= 0:
            raise ValueError("actual-entry stop distance must be finite and positive")
        quantity = risk_amount / distance
        if not math.isfinite(quantity) or quantity <= 0:
            raise ValueError("actual-entry quantity must be finite and positive")

        candidate.entry = entry_price
        if not frozen_runtime_requested():
            from core.risk.trading_policy import trading_policy
            from core.backtesting.accounting import selected_target_price
            active_policy = trading_policy(getattr(candidate, "strategy_id", ""))
            candidate.take_profit = selected_target_price(
                getattr(candidate, "direction", ""), entry_price, stop,
                active_policy,
            )
        candidate.quantity = quantity
        candidate.position_value = quantity * entry_price
        balance = (
            self.account.state.equity
            if self.account.state.equity > 0
            else self.account.state.balance
        )
        if balance and balance > 0:
            candidate.risk_percent = risk_amount / balance

        corrected, reasons = self.simulator.position_manager.audit(candidate)
        if (not math.isfinite(float(corrected.quantity))
                or corrected.quantity <= 0
                or not getattr(corrected, "valid", True)):
            raise ValueError("actual-entry quantity rejected: "
                             + ("; ".join(reasons) if reasons else "dust/invalid"))

        # PositionManager.audit may return its private _ManagedOrder
        # adapter for duck-typed orders. Keep our independent candidate
        # object as the publication payload and copy only audited fields;
        # this also keeps the candidate's extra lifecycle fields intact.
        if corrected is not candidate:
            candidate.quantity = corrected.quantity
            candidate.position_value = corrected.position_value
            if hasattr(corrected, "valid"):
                candidate.valid = corrected.valid
            if hasattr(corrected, "reason"):
                candidate.reason = corrected.reason
        candidate.entry = entry_price
        final_quantity = float(candidate.quantity)
        final_notional = float(candidate.position_value)
        manager = self.simulator.position_manager
        allocation_cap = float(manager.max_allocation)
        if final_notional > allocation_cap:
            quantum = Decimal(1).scaleb(-int(manager.quantity_precision))
            exact_cap_quantity = (
                Decimal(str(allocation_cap)) / Decimal(str(entry_price))
            ).quantize(quantum, rounding="ROUND_DOWN")
            entry_decimal = Decimal(str(entry_price))
            cap_decimal = Decimal(str(allocation_cap))
            while exact_cap_quantity > 0 and exact_cap_quantity * entry_decimal > cap_decimal:
                exact_cap_quantity -= quantum
            final_quantity = float(exact_cap_quantity)
            candidate.quantity = final_quantity
            candidate.position_value = final_quantity * entry_price
            if final_quantity < float(manager.min_quantity):
                raise ValueError("final capped quantity is below minimum quantity")
            final_notional = float(candidate.position_value)
        if (not math.isfinite(final_quantity) or final_quantity <= 0
                or not math.isfinite(final_notional) or final_notional <= 0
                or final_notional != final_quantity * entry_price):
            raise ValueError("final actual-entry size is inconsistent")

        actual_risk = final_quantity * distance
        candidate.risk_amount = actual_risk
        candidate.risk_percent = (
            actual_risk / balance if balance and balance > 0 else 0.0
        )
        candidate.expected_loss = actual_risk
        candidate.actual_risk_percent = (
            actual_risk / balance if balance and balance > 0 else 0.0
        )
        candidate.expected_profit = (
            abs(float(getattr(candidate, "take_profit", 0.0) or 0.0)
                - entry_price) * final_quantity
        )

        spec = getattr(self, "cost_spec", None)
        if spec is not None:
            candidate.commission, candidate.slippage = Backtester._validated_cost_pair(
                spec, final_notional
            )
        else:
            # Explicit-zero legacy mode is valid only for zero costs. A
            # nonzero hand-authored amount cannot be proven current at
            # the actual entry/notional without a calculator.
            for name in ("commission", "slippage"):
                value = getattr(candidate, name, 0.0)
                if isinstance(value, bool):
                    raise ValueError("unverifiable nonzero %s" % name)
                try:
                    numeric = float(value)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError("unverifiable %s" % name) from exc
                if not math.isfinite(numeric) or numeric < 0 or numeric != 0.0:
                    raise ValueError("cost calculator unavailable for nonzero %s" % name)
                setattr(candidate, name, numeric)
        return candidate

    @staticmethod
    def _validated_cost_pair(spec, position_value):
        compute = getattr(spec, "compute", None)
        if not callable(compute):
            raise TypeError("cost calculator must expose callable compute(position_value)")
        result = compute(position_value)
        if not isinstance(result, (tuple, list)) or len(result) != 2:
            raise ValueError("cost calculator must return exactly (commission, slippage)")
        values = []
        for name, value in zip(("commission", "slippage"), result):
            if isinstance(value, (bool, complex, str, bytes, bytearray)) or not isinstance(
                value, (Real, Decimal)
            ):
                raise TypeError("%s must be a real numeric scalar" % name)
            try:
                converted = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("%s conversion failed" % name) from exc
            # Accounting stores costs as binary floats. Do not silently
            # turn a positive high-precision amount into a zero-cost fill.
            try:
                is_negative = value < 0
                is_positive = value > 0
            except Exception as exc:
                raise ValueError("%s sign check failed" % name) from exc
            if is_negative:
                raise ValueError("%s must be non-negative" % name)
            if not math.isfinite(converted):
                raise ValueError("%s must be finite" % name)
            if is_positive and converted == 0.0:
                raise ValueError("%s underflows accounting precision" % name)
            values.append(converted)
        return tuple(values)

    @staticmethod
    def _stable_error(exc):
        # Exception text can contain caller-supplied configuration or other
        # sensitive material. Keep refusal reasons stable without echoing it.
        return type(exc).__name__

    @staticmethod
    def _publish_candidate(order, candidate):
        from dataclasses import fields, is_dataclass
        if not is_dataclass(order) or not is_dataclass(candidate):
            raise TypeError("registered order candidate must be a dataclass")
        original = {item.name: getattr(order, item.name) for item in fields(order)}
        try:
            for item in fields(order):
                setattr(order, item.name, getattr(candidate, item.name))
        except Exception:
            for name, value in original.items():
                setattr(order, name, value)
            raise

    def _reject_pre_fill_order(self, order_registry, order, reason):
        try:
            rejected = order_registry.mark_rejected(order, reason=reason)
        except Exception as exc:
            rejected = False
            reason += "; registry error=" + self._stable_error(exc)
        if rejected:
            log.error("BACKTEST_ORDER_REJECTED order_id=%s reason=%s",
                      getattr(order, "order_id", ""), reason)
            return True
        self._mark_unresolved_and_halt(
            order_registry, order, "REGISTRY_REFUSAL_TRANSITION_FAILED: " + reason
        )
        return False

    def _mark_unresolved_and_halt(self, order_registry, order, reason):
        try:
            transitioned = order_registry.mark_unresolved(order, reason=reason)
        except Exception as exc:
            transitioned = False
            reason += "; unresolved_transition=" + self._stable_error(exc)
        if not transitioned:
            reason += "; registry_state_preserved_for_operator_review"
        self._fill_halted_reason = reason
        log.critical("BACKTEST_FILL_LIFECYCLE_UNRESOLVED order_id=%s reason=%s",
                     getattr(order, "order_id", ""), reason)

    def _simulator_proves_no_fill(self, before_trade, before_count):
        return (
            getattr(self.simulator, "current_trade", None) is before_trade
            and self.simulator.registry.count() == before_count
        )

    @staticmethod
    def _trade_matches_candidate(trade, order):
        for name in ("quantity", "entry", "commission", "slippage"):
            try:
                if float(getattr(trade, name)) != float(getattr(order, name)):
                    return False
            except (TypeError, ValueError, OverflowError, AttributeError):
                return False
        return True

    # ==================================================
    # Account Booking
    # ==================================================

    def _book_closed_trades(self, before):

        closed_now = self.simulator.registry.all()[before:]

        if not closed_now:
            return

        # Single-position model: the simulator closes at most
        # one trade per update() pass. Enforce it loudly instead
        # of the old all()[-1]-on-any-growth form, which used to
        # silently under-book if a cycle ever closed more than
        # one trade. The delta slice guarantees exactly the
        # trades closed this cycle are booked -- nothing more.
        if len(closed_now) != 1:
            raise RuntimeError(
                "Backtester: expected exactly one trade closed "
                f"per cycle, got {len(closed_now)}."
            )

        closed = closed_now[0]

        from core.backtesting.accounting import classify_pnl

        kind = classify_pnl(closed.pnl)
        if kind == "WIN":
            self.account.book_profit(closed.pnl)
        elif kind == "LOSS":
            self.account.book_loss(-closed.pnl)
        else:
            self.account.book_breakeven()

        if self.portfolio_release is not None:

            self.portfolio_release(closed)

    # ==================================================
    # Results
    # ==================================================

    @property
    def trades(self):

        return self.simulator.registry

    # --------------------------------------------------

    @property
    def completed_trades(self):

        return self.simulator.registry.all()

    # --------------------------------------------------

    @property
    def processed_bars(self):

        return self.total_bars

    # --------------------------------------------------

    @property
    def pending_orders_average(self):

        if self._pending_samples <= 0:

            return 0.0

        return self._pending_sum / self._pending_samples

    # --------------------------------------------------

    @property
    def pending_orders_max(self):

        return self._pending_max

    # --------------------------------------------------

    @property
    def pending_orders_max_bar(self):

        return self._pending_max_bar

    # --------------------------------------------------

    @property
    def pending_orders_max_directions(self):

        return dict(self._pending_max_directions)

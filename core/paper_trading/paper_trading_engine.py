"""
====================================================

QuantEngine

Live / Replay Paper Trading Engine

Feed-driven paper trading that reuses the canonical
institutional pipeline end-to-end with NO exchange
credentials required.

It mirrors the Backtester's execution flow 1:1:

    Finished Candle (live websocket feed or replay)
              │
              ▼
   PaperTradingEngine.run_candle
              │
              ├── pipeline.on_candle (driven EXPLICITLY,
              │       NOT via EventBus dispatch) so the
              │       institutional flow + RiskEngine ALWAYS
              │       run before the fill. Subscription order
              │       on the bus can never starve the engine.
              │      RiskEngine sizes from the paper account's
              │       live equity (context.account).
              ▼
           paper fill (OrderIntent -> TradeSimulator.open_trade)
              │
              ▼
        TradeSimulator.update   <- SL / TP management
              │
              ▼
           Account booking

This is the canonical "Signal -> Risk -> Order Intent ->
Execution" path that Replay, Paper and Live all share.

====================================================
"""

from config import risk_settings
from copy import deepcopy

from core.backtesting.trade_simulator import TradeSimulator
from core.common.logging_config import get_logger
from core.events.candle_event import CandleEvent
from core.events.event_types import EventType
from core.execution.order_registry import (
    PENDING, FILLED, NEW, REJECTED, CANCELLED, EXPIRED, INVALIDATED,
)
from core.paper_trading.paper_read_views import (
    PaperLifecycleStoreReadView,
    PaperPipelineReadView,
    PaperSimulatorReadView,
    trade_registry_snapshot,
)
from core.backtesting.accounting import (
    directional_geometry_ok,
    order_rr,
    risk_reward_allowed,
)
from core.risk.account import Account
from core.risk.paper_rr_floor import paper_reward_risk_floor_allowed
from core.risk.account_state import AccountState
from core.risk.risk_engine import kill_switch_active
from core.risk.costs import paper_cost_profile, paper_profile_name
from core.risk.trading_policy import trading_policy_manager

import json
import math

from dataclasses import asdict, fields as dataclass_fields
from pathlib import Path
from tempfile import mkstemp
from threading import RLock

log = get_logger(__name__)

_PAPER_STATE_SCHEMA = "quantengine.paper_state.v1"


class _SlippageAdjustedOrder:
    """
    Attribute-adapter that exposes the same protocol
    TradeSimulator.open_trade reads (direction, entry,
    stop_loss, take_profit, risk_amount, score, confidence)
    with an entry price modified by paper fill slippage.
    Works for any producer -- OrderIntent dataclass or a
    plain setup object -- without mutating the original.
    """

    __slots__ = ("_order", "entry")

    def __init__(self, order, entry):
        self._order = order
        self.entry = entry

    def __getattr__(self, name):
        return getattr(self._order, name)


class PaperTradingEngine:
    """
    Feed-driven paper trading engine.

    Parameters
    ----------
    pipeline:
        An InstitutionalPipeline (or pipeline-compatible
        object exposing `.context`, `.on_candle(event)` and
        `.reset()`). The engine drives it explicitly, in the
        same per-candle order as the canonical Backtester.
    event_bus:
        The submitted-to EventBus. Required only when using
        subscribe(); keep it for symmetry with the Backtester.
    simulator:
        A TradeSimulator. Created if not given. Position
        management (SL/TP) always runs inside it, so paper
        and backtest exits are byte-for-byte the same math.
    account:
        An Account. Created from risk_settings.STARTING_BALANCE
        if not given. RiskEngine sizes next orders from its
        live equity via context.account.
    fill_slippage_bps:
        Optional paper-only fill realism. Default 0.0 = fill
        exactly at the intent entry (identical to backtest).
        When > 0 a buy fills WORSE (entry + bps) and a sell
        fills WORSE (entry - bps); stops/targets stay put.
    mark_to_market:
        Default False = account equity only moves on booked
        closes (identical to backtest). True floats the open
        trade's net unrealized P&L into equity every candle.
    """

    def __init__(
        self,
        pipeline,
        event_bus,
        simulator=None,
        account=None,
        fill_slippage_bps=0.0,
        mark_to_market=False,
        state_path=None,
        lifecycle_store_path=None,
    ):

        self._pipeline = pipeline

        self.event_bus = event_bus

        if lifecycle_store_path is None:
            raise ValueError(
                "persistent PAPER execution requires the authoritative fenced lifecycle store"
            )

        if lifecycle_store_path is not None and (state_path is not None or simulator is not None):
            raise ValueError(
                "PAPER lifecycle engine must own its simulator and sole persistence source"
            )
        if lifecycle_store_path is None and state_path is not None:
            raise ValueError(
                "legacy JSON state is unsupported for persistent PAPER execution"
            )
        if (lifecycle_store_path is None and simulator is not None and
                getattr(simulator, "state_path", None) is not None):
            raise ValueError(
                "TradeSimulator JSON persistence cannot establish linked PAPER policy provenance; "
                "configure lifecycle_store_path"
            )

        if simulator is not None:
            if state_path is not None and getattr(simulator, "state_path", None) is not None:
                raise ValueError(
                    "PaperTradingEngine state_path and simulator.state_path "
                    "cannot both be configured"
                )
            self._simulator = simulator
        else:
            self._simulator = TradeSimulator(
                tick_size=risk_settings.ECONOMIC_TICK_SIZE,
            )

        self._starting_balance = (
            account.state.starting_balance
            if account is not None
            else risk_settings.STARTING_BALANCE
        )

        self._account = (deepcopy(account) if account is not None else
                         Account(starting_balance=self._starting_balance))

        self.fill_slippage_bps = float(fill_slippage_bps or 0.0)

        self.mark_to_market = bool(mark_to_market)

        self.total_bars = 0

        self.state_path = Path(state_path) if state_path is not None else None
        self._state_lock = RLock()
        self._run_lock = RLock()
        self._lifecycle_store = None
        self._active_candle_id = None
        self._active_decision_id = None
        self._halted_reason = None
        self._capture_unavailable = False
        self._closed = False
        if lifecycle_store_path is not None:
            from core.paper_trading.paper_lifecycle_store import PaperLifecycleStore
            self._lifecycle_store = PaperLifecycleStore(lifecycle_store_path)
            try:
                stored = self._lifecycle_store.load_state()
                if stored is not None:
                    raw_account = stored["account"]
                    allowed = {f.name for f in dataclass_fields(AccountState)}
                    if set(raw_account) - allowed:
                        raise ValueError("PAPER lifecycle account contains unsupported fields")
                    restored_account = AccountState(**raw_account)
                    for field_name in (
                        "starting_balance", "balance", "equity", "free_margin",
                        "realized_pnl", "daily_pnl", "weekly_pnl", "monthly_pnl",
                        "peak_equity", "drawdown", "drawdown_percent", "max_drawdown",
                    ):
                        if not math.isfinite(float(getattr(restored_account, field_name))):
                            raise ValueError("PAPER lifecycle account has a non-finite field")
                    if restored_account.starting_balance <= 0 or restored_account.balance < 0:
                        raise ValueError("PAPER lifecycle account balances are invalid")
                    self._account.state = restored_account
                    self._starting_balance = self._account.state.starting_balance
                    self.total_bars = stored["total_bars"]
                    if stored["trade"] is not None:
                        self._simulator.restore_trade_state(stored["trade"])
                if self.state_path is not None:
                    self._load_state()
            except BaseException:
                self._lifecycle_store.close()
                self._lifecycle_store = None
                raise

    # ==================================================
    # Durable paper state (open trade + account + bars)
    # ==================================================

    def _load_state(self):
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            if payload.get("schema") != _PAPER_STATE_SCHEMA:
                raise ValueError("unsupported paper state schema")
            self.total_bars = int(payload.get("total_bars", 0) or 0)
            raw_account = payload.get("account")
            if not isinstance(raw_account, dict):
                raise ValueError("paper state account is missing")
            allowed = {f.name for f in dataclass_fields(AccountState)}
            unknown = set(raw_account) - allowed
            if unknown:
                raise ValueError("unknown account state fields: %s"
                                 % ", ".join(sorted(unknown)))
            state = AccountState(**raw_account)
            for field in ("starting_balance", "balance", "equity", "free_margin",
                          "realized_pnl", "daily_pnl", "weekly_pnl", "monthly_pnl",
                          "peak_equity", "drawdown", "drawdown_percent", "max_drawdown"):
                value = float(getattr(state, field))
                if not math.isfinite(value):
                    raise ValueError("non-finite account state field %s" % field)
            if state.starting_balance <= 0 or state.balance < 0:
                raise ValueError("invalid account balances in paper state")
            self._account.state = state
            self._starting_balance = state.starting_balance
            raw_trade = payload.get("trade")
            if raw_trade is not None:
                if not isinstance(raw_trade, dict):
                    raise ValueError(
                        "persisted Trade is malformed; operator resolution required"
                    )
                raise ValueError(
                    "JSON PAPER state cannot establish linked policy provenance; "
                    "operator resolution required"
                )
            elif self._simulator.current_trade is not None:
                self._simulator.current_trade = None
        except Exception as exc:  # noqa: BLE001 (fail closed)
            raise ValueError("invalid paper state: %s" % exc) from exc

    def _persist_state(self):
        if self._lifecycle_store is not None:
            return
        if self.state_path is None:
            return
        with self._state_lock:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema": _PAPER_STATE_SCHEMA,
                "total_bars": int(self.total_bars),
                "account": asdict(self._account.state),
                "trade": self._simulator.export_trade_state(),
            }
            data = json.dumps(payload, sort_keys=True, indent=2) + "\n"
            fd, name = mkstemp(prefix="paper_state.", suffix=".tmp",
                               dir=str(self.state_path.parent))
            try:
                with open(fd, "w", encoding="utf-8", newline="\n", closefd=True) as fh:
                    fh.write(data)
                    fh.flush()
                Path(name).replace(self.state_path)
            finally:
                try:
                    Path(name).unlink()
                except FileNotFoundError:
                    pass

    # ==================================================
    # Lifecycle
    # ==================================================

    def reset(self):

        if self._lifecycle_store is not None:
            raise RuntimeError(
                "reset is unavailable with an authoritative PAPER lifecycle store; "
                "operator reconciliation is required"
            )

        self.total_bars = 0

        self._pipeline.reset()

        self._simulator.reset()

        # Phase 11B: reset IN PLACE (identity preserved --
        # see Backtester.reset).
        self._account.reset(self._starting_balance)

        self._persist_state()

    # ==================================================
    # Wiring
    # ==================================================

    def subscribe(self, event_bus=None):

        bus = event_bus if event_bus is not None else self.event_bus

        if bus is None:
            return

        bus.subscribe(EventType.CANDLE, self.on_candle)

    # ==================================================
    # Feed
    # ==================================================

    def on_candle(self, event):

        self.run_candle(event.candle)

    # --------------------------------------------------

    def run_candle(self, candle):
        # Serialize PAPER candle lifecycles so two callers cannot race
        # through decisions against different captured policy versions.
        with self._run_lock:
            # Recheck after acquiring the lifecycle lock. Otherwise close()
            # could release the writer between this check and the candle run.
            if self._closed:
                raise RuntimeError("PAPER engine is closed and cannot accept more candles")
            return self._run_candle(candle)

    def _run_candle(self, candle):

        if self._halted_reason:
            raise RuntimeError(
                "PAPER lifecycle is unresolved and requires operator resolution: "
                + self._halted_reason
            )
        if self._lifecycle_store is not None and getattr(self._simulator, "state_path", None) is not None:
            self._halted_reason = "competing_simulator_persistence_source"
            raise RuntimeError("PAPER lifecycle has a competing simulator persistence source")

        context = self._pipeline.context
        current_trade = self._simulator.current_trade
        if current_trade is not None:
            try:
                from core.setup.strategy_key import resolve_strategy_id
                resolve_strategy_id(
                    getattr(current_trade, "strategy_id", None),
                    getattr(context, "strategy_id", None),
                )
            except (TypeError, ValueError) as exc:
                self._halted_reason = "open_trade_strategy_identity_mismatch"
                raise RuntimeError(
                    "PAPER open Trade identity differs from pipeline identity"
                ) from exc

        # ---------------------------------------------
        # New pipeline cycle (mirrors Backtester.run)
        # ---------------------------------------------

        context.reset_cycle()
        try:
            policy_capture = trading_policy_manager().capture(
                str(getattr(context, "strategy_id", "") or ""),
                getattr(candle, "symbol", None) or getattr(context.market, "symbol", None),
                getattr(candle, "timeframe", None) or getattr(context.market, "timeframe", None),
            )
        except ValueError:
            # Entry policy not configured (definition missing, not
            # PAPER_READY, or out of scope): entries stay fail-closed
            # (decision policy resolves to None downstream and no
            # lifecycle persistence begins), but candle processing
            # continues and recovery is automatic once the operator
            # configures the strategy. Mirrors PaperRuntimeLifecycle.
            policy_capture = None
            self._capture_unavailable = True
            self._active_candle_id = None
        else:
            self._capture_unavailable = False
        context.policy_capture = policy_capture
        captured_paper_costs = paper_cost_profile()
        context.paper_cost_capture = captured_paper_costs
        if self._lifecycle_store is not None and policy_capture is not None:
            from dataclasses import asdict as _asdict
            from core.risk.risk_engine import kill_switch_active
            symbol = str(getattr(candle, "symbol", None) or context.market.symbol or "")
            bar_key = str(getattr(candle, "timestamp", ""))
            self._active_candle_id = self._lifecycle_store.begin_candle(
                bar_key=bar_key,
                policy_state={"capture_id": policy_capture.capture_id,
                          "strategy_id": policy_capture.strategy_id,
                          "strategy_version": policy_capture.strategy_version,
                          "policy_version": policy_capture.policy_version,
                          "metadata_version": policy_capture.metadata_version,
                          "symbol": policy_capture.symbol,
                              "values": _asdict(policy_capture.policy)},
                execution_gate={
                    "paper_mode": True,
                    "kill_switch_active": bool(kill_switch_active(self._account.state)),
                    "trading_enabled": bool(getattr(self._account.state, "trading_enabled", True)),
                },
                decision_context={
                    "symbol": symbol,
                    "timeframe": str(getattr(candle, "timeframe", "") or ""),
                    "timestamp": str(getattr(candle, "timestamp", "")),
                    "fill_slippage_bps": self.fill_slippage_bps,
                    "mark_to_market": self.mark_to_market,
                    "paper_cost_profile": {
                        "name": paper_profile_name(),
                        "per_trade": float(captured_paper_costs.per_trade),
                        "rate": float(captured_paper_costs.rate),
                        "slippage_bps": float(captured_paper_costs.slippage_bps),
                    },
                },
            )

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
        # current paper equity, never a default
        # AccountState.
        # ---------------------------------------------

        context.account = self._account.state

        # ---------------------------------------------
        # Drive the institutional pipeline EXPLICITLY.
        #
        # This is the ordering guarantee: the pipeline
        # (and the RiskEngine OrderIntent) completes for
        # this candle BEFORE the engine reads context.order
        # in _execute_signal. Unlike event_bus.publish(),
        # it does not depend on callback subscription order.
        # ---------------------------------------------

        try:
            self._pipeline.on_candle(
                CandleEvent(
                    candle=candle,
                    symbol=context.market.symbol,
                    timeframe=context.market.timeframe,
                )
            )

        # ---------------------------------------------
        # Execute simulated paper fills
        # ---------------------------------------------

            self._execute_signal(candle)
            if self._halted_reason:
                raise RuntimeError(
                    "PAPER lifecycle is unresolved and requires operator resolution: "
                    + self._halted_reason
                )

            before = self._simulator.registry.count()

            self._simulator.update(candle)

            closed_trades = self._book_closed_trades(before)

            self._mark_to_market(candle)

            self.total_bars += 1

            if self._lifecycle_store is not None:
                if self._active_candle_id is not None:
                    self._lifecycle_store.finish_candle(
                        candle_id=self._active_candle_id,
                        total_bars=self.total_bars,
                        account=__import__("dataclasses").asdict(self._account.state),
                        open_trade=self._simulator.export_trade_state(),
                        closed_trades=[__import__("dataclasses").asdict(t) for t in closed_trades],
                    )
                    self._active_candle_id = None
            else:
                self._persist_state()
        except BaseException:
            self._halted_reason = self._halted_reason or "exception_during_candle_lifecycle"
            if self._lifecycle_store is not None and self._active_decision_id is not None:
                try:
                    self._lifecycle_store.finish_order(
                        decision_id=self._active_decision_id,
                        status="UNRESOLVED",
                        reason="exception_during_same_candle_attempt",
                    )
                except Exception:
                    pass
            if self._lifecycle_store is not None and self._active_candle_id is not None:
                try:
                    self._lifecycle_store.mark_candle_unresolved(
                        candle_id=self._active_candle_id,
                        reason=self._halted_reason,
                    )
                except Exception:
                    pass
            raise

    # ==================================================
    # Signal -> Fill
    # ==================================================

    def _execute_signal(self, candle):

        if self._halted_reason:
            raise RuntimeError(
                "PAPER lifecycle is unresolved and requires operator resolution: "
                + self._halted_reason
            )

        if self._simulator.current_trade is not None:
            return

        context = self._pipeline.context

        # The risk-validated order takes precedence over the
        # raw setup. When no RiskEngine produced an order this
        # cycle, fall back to the execution signal so pre-risk
        # pipelines still work unchanged (same as Backtester).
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

        order_registry = getattr(context, "order_registry", None)
        order_id = str(getattr(order, "order_id", "") or "")
        if not order_id:
            # Unregistered execution-signal candidate: RiskEngine ran
            # this candle and created no registered order (refusal).
            # Normal outcome -- never fillable, never a lifecycle halt.
            # (Genuine-replay finding, candle 743 of BTCUSDT 1m
            # 2026-12-15 window: first RiskEngine-rejected candidate.)
            return
        if order_registry is not None and order_id:
            registered = order_registry.get(order_id)
            if registered is None:
                self._mark_paper_unresolved(order, "ORDER_REGISTRY_REFERENCE_MISSING")
                return
            # The registry-owned intent is the lifecycle authority. Any
            # transformed view is only an execution adapter, never a second
            # mutable source of order state.
            order = registered

        status = str(getattr(order, "status", "") or "").upper()
        if status not in (NEW, PENDING):
            if status in (FILLED, REJECTED, CANCELLED, EXPIRED, INVALIDATED):
                return
            self._mark_paper_unresolved(order, "ORDER_STATUS_NOT_FILL_ELIGIBLE")
            return

        capture = getattr(context, "policy_capture", None)
        if capture is None and getattr(self, "_capture_unavailable", False):
            # Entry policy unconfigured this candle: terminalize the
            # stray intent as a normal refusal without latching a halt;
            # processing recovers automatically once configured.
            self._reject_paper_order(order, "PAPER_POLICY_UNAVAILABLE")
            return
        capture_id = getattr(capture, "capture_id", "")
        existing_capture_id = getattr(order, "policy_capture_id", "")
        if existing_capture_id and existing_capture_id != capture_id:
            self._mark_paper_unresolved(order, "POLICY_CONTEXT_MISMATCH")
            return
        if capture is None:
            self._mark_paper_unresolved(order, "POLICY_CONTEXT_MISSING")
            return
        if (not getattr(capture, "strategy_id", "") or
                capture.strategy_id != str(getattr(order, "strategy_id", "") or "")):
            self._mark_paper_unresolved(order, "POLICY_STRATEGY_IDENTITY_MISMATCH")
            return
        if (
            str(getattr(order, "strategy_version", "") or "") !=
                str(getattr(capture, "strategy_version", "") or "")
            or int(getattr(order, "policy_version", 0) or 0) !=
                int(getattr(capture, "policy_version", 0) or 0)
            or int(getattr(order, "metadata_version", 0) or 0) !=
                int(getattr(capture, "metadata_version", 0) or 0)
        ):
            self._mark_paper_unresolved(order, "STRATEGY_POLICY_VERSION_MISMATCH")
            return
        order.policy_capture_id = capture_id

        if self._lifecycle_store is not None:
            order_id = str(getattr(order, "order_id", "") or "")
            setup_id = str(getattr(order, "setup_id", "") or "")
            if not order_id or not setup_id:
                raise RuntimeError("PAPER lifecycle persistence requires registered setup/order IDs")
            self._active_decision_id = self._lifecycle_store.begin_order(
                candle_id=self._active_candle_id, order_id=order_id, setup_id=setup_id
            )

        created_bar = getattr(order, "created_bar", None)
        current_bar = getattr(context, "current_index", None)
        if created_bar is not None and current_bar is not None and created_bar != current_bar:
            self._reject_paper_order(order, "PAPER_SAME_CANDLE_WINDOW_EXPIRED")
            return

        # Phase 12 kill-switch coverage (existing exposure):
        # an active kill switch blocks paper fills as well as
        # creation -- a parked paper intent must not open
        # simulated exposure while the switch is active. The
        # SL/TP management below still runs (open state stays
        # observable and reconcilable).
        if kill_switch_active(context.account):
            log.error(
                "PAPER_FILL_BLOCKED_KILL_SWITCH setup_id=%s",
                getattr(order, "setup_id", "") or "",
            )
            self._reject_paper_order(order, "KILL_SWITCH")
            return

        # Phase 13 legacy-path parity (execution-signal
        # fallback is pre-risk, like the backtester legacy
        # branch): the mandatory geometry + RR gates run here
        # too, so a hand-fed signal can never open paper
        # exposure that production gates would refuse.
        if not directional_geometry_ok(
            getattr(order, "direction", ""),
            getattr(order, "entry", 0.0),
            getattr(order, "stop_loss", 0.0),
            getattr(order, "take_profit", 0.0),
            exit_mode=getattr(order, "exit_mode", risk_settings.EXIT_MODE_FIXED_TARGET),
        ):
            log.error(
                "PAPER_FILL_BLOCKED_GEOMETRY setup_id=%s",
                getattr(order, "setup_id", "") or "",
            )
            self._reject_paper_order(order, "INVALID_GEOMETRY")
            return

        symbol = str(getattr(order, "symbol", "") or getattr(context.market, "symbol", "") or "")
        policy = capture.policy
        exit_mode = getattr(order, "exit_mode", risk_settings.EXIT_MODE_FIXED_TARGET)
        if policy.trailing_enabled and exit_mode == risk_settings.EXIT_MODE_FIXED_TARGET:
            # Promote the registered intent itself. A copy would allow a
            # later refusal to terminalize only a transient object.
            exit_mode = risk_settings.EXIT_MODE_TRAILING_STOP
            order.exit_mode = exit_mode
            order.trailing_enabled = True
            order.trailing_activation_r = policy.trailing_activation_r
            order.trailing_distance_r = policy.trailing_distance_r
            order.trailing_method = getattr(policy, "trailing_method", "R_DISTANCE")
            order.trailing_step_r = getattr(policy, "trailing_step_r", 0.0)
        paper_rr = order_rr(
            getattr(order, "entry", 0.0),
            getattr(order, "stop_loss", 0.0),
            getattr(order, "take_profit", 0.0),
        )

        # Single authority: qualify the planned target as FIXED even after
        # trailing promotion (mirrors RiskEngine). Threads per-symbol policy.
        if not paper_reward_risk_floor_allowed(paper_rr):
            log.error("PAPER_FILL_BLOCKED_CONFIGURED_RR_FLOOR setup_id=%s rr=%s min_rr=%s",
                      getattr(order, "setup_id", "") or "", paper_rr,
                      risk_settings.TRADING_MIN_RISK_REWARD)
            self._reject_paper_order(order, "CONFIGURED_RISK_REWARD_FLOOR")
            return
        if paper_rr is None or not risk_reward_allowed(
            paper_rr, exit_mode="FIXED_TARGET", symbol=symbol, policy=policy,
            strategy_id=getattr(order, "strategy_id", ""),
        ):
            log.error(
                "PAPER_FILL_BLOCKED_RR setup_id=%s rr=%s",
                getattr(order, "setup_id", "") or "",
                paper_rr,
            )
            self._reject_paper_order(order, "RISK_REWARD_GATE")
            return

        # Paper fills consume the canonical paper-cost authority rather
        # than the production-cost fields minted on OrderIntent.  This
        # closes the paper-runtime split brain: PAPER_* configuration is
        # now the actual fill economics, while the production defaults
        # remain untouched.  An explicit fill_slippage_bps argument is
        # an additional fill-price model and is kept separate from the
        # round-trip accounting slippage below.
        quantity = float(getattr(order, "quantity", 1.0) or 0.0)
        position_value = abs(float(getattr(order, "entry", 0.0) or 0.0) * quantity)
        paper_costs = getattr(context, "paper_cost_capture", None)
        if paper_costs is None:
            self._mark_paper_unresolved(order, "PAPER_COST_CONTEXT_MISSING")
            return
        commission, slippage = paper_costs.compute(position_value)

        if self.fill_slippage_bps > 0:
            order = _SlippageAdjustedOrder(
                order,
                self._model_fill_price(order),
            )

        trade = self._simulator.open_trade(
            order,
            candle.timestamp,
            quantity=quantity,
            commission=commission,
            slippage=slippage,
            policy=policy,
        )

        if trade is None:
            self._reject_paper_order(order, "SIMULATOR_REFUSED")
            return

        if not self._mark_order_filled(order, trade, candle.timestamp):
            self._mark_paper_unresolved(order, "ORDER_REGISTRY_FILL_TRANSITION_FAILED")
            raise RuntimeError("PAPER fill could not be linked to its registry order")
        if self._lifecycle_store is not None:
            if not getattr(trade, "trade_id", ""):
                raise RuntimeError("filled PAPER order has no authoritative trade ID")
            self._lifecycle_store.finish_order(
                decision_id=self._active_decision_id,
                status="FILLED",
                trade=__import__("dataclasses").asdict(trade),
            )
            self._active_decision_id = None

    def _reject_paper_order(self, order, reason):
        """Record a normal same-candle refusal as terminal and non-retryable."""
        registry = getattr(self._pipeline.context, "order_registry", None)
        order_id = str(getattr(order, "order_id", "") or "")
        registered = registry.get(order_id) if registry is not None and order_id else None
        if registered is not None:
            # Refusal must apply to the canonical registry object, even when
            # the simulator was given an attribute adapter.
            order = registered
            transitioned = registry.mark_rejected(order, reason)
            if not transitioned:
                self._halted_reason = "order_registry_rejection_transition_failed"
                # Preserve the ambiguity and make the intent ineligible for
                # later fill attempts. Never write REJECTED to SQLite if the
                # registry could not establish that terminal outcome.
                registry.mark_unresolved(order, reason)
                raise RuntimeError(
                    "PAPER refusal could not terminalize the registry-owned order"
                )
        else:
            status = str(getattr(order, "status", "") or "").upper()
            if status not in (NEW, PENDING):
                self._halted_reason = "order_registry_rejection_transition_failed"
                raise RuntimeError("PAPER refusal received a non-pending order")
            if hasattr(order, "status"):
                order.status = REJECTED
            if hasattr(order, "reason"):
                order.reason = str(reason)
            setup = getattr(order, "setup", None)
            if setup is not None and getattr(setup, "lifecycle", "") not in ("FILLED", "CLOSED"):
                setup.lifecycle = REJECTED
        if self._lifecycle_store is not None and self._active_decision_id is not None:
            self._lifecycle_store.finish_order(
                decision_id=self._active_decision_id,
                status="REJECTED",
                reason=reason,
            )
            self._active_decision_id = None

    def _mark_paper_unresolved(self, order, reason):
        """Halt automatic PAPER work after ambiguous lifecycle evidence."""
        self._halted_reason = str(reason)
        if hasattr(order, "status"):
            order.status = "UNRESOLVED"
        setup = getattr(order, "setup", None)
        if setup is not None:
            setup.lifecycle = "UNRESOLVED"
        if self._lifecycle_store is not None:
            if self._active_decision_id is not None:
                self._lifecycle_store.finish_order(
                    decision_id=self._active_decision_id,
                    status="UNRESOLVED",
                    reason=reason,
                )
                self._active_decision_id = None
            elif self._active_candle_id is not None:
                self._lifecycle_store.mark_candle_unresolved(
                    candle_id=self._active_candle_id,
                    reason=reason,
                )

    # --------------------------------------------------

    def _mark_order_filled(self, order, trade, timestamp):

        # Phase 4C: consume the registry entry exactly once and
        # complete the setup -> order -> trade identity chain.
        order_registry = getattr(
            self._pipeline.context, "order_registry", None
        )

        order_id = getattr(order, "order_id", "") or ""

        if order_registry is None or not order_id:
            # Legacy unregistered signals may still fill without a registry;
            # callers with a stable registry identity must transition it.
            return not order_id or order_registry is None

        registered = order_registry.get(order_id)
        if registered is None:
            return False
        order = registered

        trade_id = order_registry.mark_filled(registered, trade)
        if trade_id is None:
            return False

        order.trade_id = trade_id
        if hasattr(order, "status"):
            order.status = registered.status

        setup = getattr(order, "setup", None)

        if setup is not None and getattr(
            setup, "lifecycle", ""
        ) in ("ORDER_CREATED", "ACCEPTED", "NEW", ""):

            setup.lifecycle = FILLED

        log.info(
            "ORDER_FILLED setup_id=%s order_id=%s "
            "trade_id=%s ts=%s",
            getattr(order, "setup_id", "") or "",
            order_id,
            trade_id or "",
            timestamp,
        )
        return True

    # --------------------------------------------------

    def _model_fill_price(self, order):

        offset = order.entry * (self.fill_slippage_bps / 10000.0)

        if order.direction.upper() == "BEARISH":

            return order.entry - offset

        return order.entry + offset

    # ==================================================
    # Account Booking
    # ==================================================

    def _book_closed_trades(self, before):

        closed_now = self._simulator.registry.all()[before:]

        if not closed_now:
            return []

        # Single-position model: the simulator closes at most
        # one trade per update() pass. Enforce it loudly --
        # identical guard to the canonical Backtester.
        if len(closed_now) != 1:

            raise RuntimeError(
                "PaperTradingEngine: expected exactly one trade "
                f"closed per candle, got {len(closed_now)}."
            )

        closed = closed_now[0]

        from core.backtesting.accounting import classify_pnl

        kind = classify_pnl(closed.pnl)
        if kind == "WIN":
            self._account.book_profit(closed.pnl)
        elif kind == "LOSS":
            self._account.book_loss(-closed.pnl)
        else:
            self._account.book_breakeven()
        return closed_now

    # ==================================================
    # Paper-only realism (opt-in)
    # ==================================================

    def _mark_to_market(self, candle):

        if not self.mark_to_market:
            return

        trade = self._simulator.current_trade

        if trade is None:

            self._account.update_unrealized(0.0)

            return

        if trade.direction == "BULLISH":

            floating = (
                candle.close - trade.entry
            ) * trade.quantity

        else:

            floating = (
                trade.entry - candle.close
            ) * trade.quantity

        # Net of the round-trip commission + slippage the
        # intent already models.
        floating -= (
            trade.commission + trade.slippage
        )

        self._account.update_unrealized(floating)

    # ==================================================
    # Results
    # ==================================================

    @property
    def account(self):
        return deepcopy(self._account)

    @property
    def simulator(self):
        return PaperSimulatorReadView(self._simulator)

    @property
    def pipeline(self):
        return PaperPipelineReadView(self._pipeline)

    @property
    def lifecycle_store(self):
        store = self._lifecycle_store
        return PaperLifecycleStoreReadView(store) if store is not None else None

    @property
    def trades(self):
        return trade_registry_snapshot(self._simulator.registry)

    # --------------------------------------------------

    @property
    def completed_trades(self):
        return tuple(deepcopy(self._simulator.registry.all()))

    # --------------------------------------------------

    @property
    def current_trade(self):
        trade = self._simulator.current_trade
        return deepcopy(trade) if trade is not None else None

    # --------------------------------------------------

    @property
    def processed_bars(self):

        return self.total_bars

    def close(self):
        """Release the durable PAPER lifecycle writer during normal shutdown."""
        # Wait for any active candle transaction to finish before releasing
        # the writer lease. This keeps shutdown and candle ownership ordered.
        with self._run_lock:
            with self._state_lock:
                self._closed = True
                store = self._lifecycle_store
                if store is None:
                    return
                store.close()
                self._lifecycle_store = None

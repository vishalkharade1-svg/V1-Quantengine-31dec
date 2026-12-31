"""PAPER-only lifecycle coordination for the realtime BrokerEngine route.

This adapter is intentionally opt-in and is supplied only by PaperRuntime.
It does not implement a policy identity digest; persisted capture IDs are
opaque linkage references and the SQLite store remains the lifecycle ledger.
"""

from dataclasses import asdict, fields as dataclass_fields
from threading import RLock
from uuid import uuid4

from core.risk.account_state import AccountState
from core.backtesting.trade import Trade
from core.paper_trading.paper_read_views import PaperLifecycleStoreReadView


class StrategyNotConfiguredError(RuntimeError):
    """Entry policy capture unavailable (definition missing/not PAPER_READY).

    This is a per-candle configuration refusal, not a lifecycle halt:
    no candle or order persistence has begun, entries remain blocked,
    and processing resumes automatically once the operator registers
    the strategy definition and marks it PAPER_READY.
    """


class PaperRuntimeLifecycle:
    def __init__(self, *, store_path, symbol, timeframe, exchange="", instrument_id="",
                 entry_gate=None, evaluation_gate=None,
                 verified_contract_available=False,
                 verified_contract_reason="", fill_evidence=None,
                 position_monitor_external=False, cost_profile=None):
        from core.paper_trading.paper_lifecycle_store import PaperLifecycleStore

        self._store = PaperLifecycleStore(store_path)
        self.symbol = str(symbol or "")
        self.timeframe = str(timeframe or "")
        self.exchange = str(exchange or "").strip()
        self.instrument_id = str(instrument_id or "").strip()
        self._entry_gate = entry_gate
        self._evaluation_gate = evaluation_gate
        self._verified_contract_available = bool(verified_contract_available)
        self._verified_contract_reason = str(verified_contract_reason or "")
        self._fill_evidence = fill_evidence
        self.position_monitor_external = bool(position_monitor_external)
        self._cost_profile = cost_profile
        self._accepted_fill_evidence = None
        self._pending_margin = None
        self._exit_evidence = None
        self.position_quote_status = "NOT_OBSERVED"
        self.position_quote_observed_us = None
        self._pending_exit_request = None
        self._lock = RLock()
        self._candle_id = None
        self._decision_id = None
        self._order = None
        self._registry = None
        self._had_position = False
        self._closed_before = 0
        self._halted = None
        self._capture_unavailable = False
        self.cost_profile_name = ""

    @property
    def store(self):
        """Read-only snapshot view; coordinator writes stay capability-owned."""
        return PaperLifecycleStoreReadView(self._store)

    def monitoring_diagnostics(self):
        """Detached lifecycle diagnostics; never resolves or mutates records."""
        return self._store.diagnostics_snapshot()

    def account_ledger_page(self, *, before_sequence, limit=200):
        """Read one integrity-checked historical ledger page without mutation."""
        return self._store.account_ledger_page(
            before_sequence=before_sequence, limit=limit
        )

    def resolve_no_effect(self, *, auth, principal, candle_id, reason,
                          evidence_references, runtime_state):
        """Resolve only a durably proven no-effect candle for an authenticated resolver.

        The principal is revalidated at the mutation boundary. No caller-provided
        actor identifier is accepted, and the store performs the fenced evidence
        checks and append-only audit write in one transaction.
        """
        from core.paper_trading.operator_auth import ROLE_RESOLVER

        with self._lock:
            trusted = auth.require(principal, ROLE_RESOLVER)
            if (self._halted is None or self._candle_id != candle_id or
                    self._decision_id is not None):
                raise RuntimeError(
                    "resolution requires the matching halted candle and no active decision"
                )
            checkpoint = self._store.resolution_checkpoint()
            if not checkpoint:
                raise RuntimeError("no completed PAPER checkpoint is available for comparison")
            return self._store.resolve_candle_no_effect(
                candle_id=candle_id,
                reason=reason,
                evidence_references=evidence_references,
                operator_id=trusted.operator_id,
                operator_role=trusted.role,
                runtime_state=runtime_state,
            )

    def _instrument_identity_error(self, record):
        """Validate persisted canonical instrument identity without rebinding it."""
        from core.identity.instrument_identity import split_setup_identity, IdentityError
        from core.risk.trading_policy import TradingPolicyManager

        if not self.exchange or not self.instrument_id:
            return "PAPER runtime lacks a stable exchange/instrument ID"
        canonical_id = str(getattr(record, "canonical_id", "") or "")
        if not canonical_id:
            return "persisted PAPER Trade lacks canonical instrument identity"
        try:
            exchange, instrument_id, timeframe, direction, _entry_mode, _setup_id = (
                split_setup_identity(canonical_id)
            )
        except (IdentityError, TypeError, ValueError):
            return "persisted PAPER Trade canonical instrument identity is malformed"
        if exchange != self.exchange or instrument_id != self.instrument_id:
            return "persisted PAPER Trade instrument identity conflicts with runtime"
        symbol = TradingPolicyManager._key(getattr(record, "symbol", None))
        runtime_symbol = TradingPolicyManager._key(self.symbol)
        if not symbol or not runtime_symbol or symbol != runtime_symbol:
            return "persisted PAPER Trade symbol conflicts with runtime instrument identity"
        if direction.upper() != str(getattr(record, "direction", "") or "").upper():
            return "persisted PAPER Trade direction conflicts with canonical identity"
        if self.timeframe and timeframe.casefold() != self.timeframe.casefold():
            return "persisted PAPER Trade timeframe conflicts with runtime identity"
        return None

    def restore(self, engine):
        """Restore only validated SQLite authority; reject conflicting memory."""
        from core.paper_trading.paper_lifecycle_store import LifecycleConflict

        state = self._store.load_state()
        if state is None:
            if (engine._simulator.current_trade is not None or engine._registry.count()
                    or engine._simulator.registry.count()):
                raise LifecycleConflict(
                    "in-memory PAPER state exists without lifecycle-store authority"
                )
            return False

        raw_account = state["account"]
        allowed_account = {item.name for item in dataclass_fields(AccountState)}
        if not isinstance(raw_account, dict) or set(raw_account) - allowed_account:
            raise LifecycleConflict("persisted PAPER account state is unsupported")
        restored_account = AccountState(**raw_account)
        for name in ("starting_balance", "balance", "equity", "free_margin",
                     "realized_pnl", "daily_pnl", "weekly_pnl", "monthly_pnl",
                     "peak_equity", "drawdown", "drawdown_percent", "max_drawdown"):
            import math
            if not math.isfinite(float(getattr(restored_account, name))):
                raise LifecycleConflict("persisted PAPER account contains non-finite values")
        if restored_account.starting_balance <= 0 or restored_account.balance < 0:
            raise LifecycleConflict("persisted PAPER account balances are invalid")

        if state["trade"] is not None:
            if engine.portfolio_release is not None:
                raise LifecycleConflict(
                    "open PAPER Trade recovery cannot prove restoration of the external portfolio reservation"
                )
            raw_trade = state["trade"]
            from types import SimpleNamespace
            scope_error = self._instrument_identity_error(SimpleNamespace(**raw_trade))
            if scope_error:
                raise LifecycleConflict(scope_error)
            current = engine._simulator.current_trade
            if current is not None and asdict(current) != raw_trade:
                raise LifecycleConflict("in-memory Trade conflicts with lifecycle-store authority")
            if current is None:
                engine._simulator.restore_trade_state(raw_trade)
            pending_exit = self._store.pending_exit_request(raw_trade.get("trade_id", ""))
            self._pending_exit_request = pending_exit
        elif engine._simulator.current_trade is not None:
            raise LifecycleConflict("in-memory open Trade is absent from lifecycle-store authority")

        allowed_trade = {item.name for item in dataclass_fields(Trade)}
        closed_rows = list(state.get("closed_trades", ()))
        closed_ledger_loaded = bool(
            engine._registry.count() or engine._simulator.registry.count()
        )
        if closed_ledger_loaded:
            actual_engine = [asdict(item) for item in engine._registry.all()]
            actual_simulator = [asdict(item) for item in engine._simulator.registry.all()]
            if (actual_engine != closed_rows or actual_simulator != closed_rows):
                raise LifecycleConflict(
                    "in-memory completed-trade ledger conflicts with lifecycle-store authority"
                )
        else:
            for raw in closed_rows:
                if not isinstance(raw, dict) or set(raw) - allowed_trade:
                    raise LifecycleConflict("persisted closed Trade is unsupported")
                trade = Trade(**raw)
                if trade.status != "CLOSED":
                    raise LifecycleConflict("persisted closed Trade has a non-closed status")
                engine._registry.add(trade)
                engine._simulator.registry.add(trade)

        engine._account.state = restored_account
        engine.total_bars = state["total_bars"]
        restored_trade = engine._simulator.current_trade
        if restored_trade is not None:
            try:
                from core.setup.strategy_key import (
                    resolve_strategy_id,
                    validate_strategy_id,
                )
                owner_id = validate_strategy_id(
                    getattr(restored_trade, "strategy_id", None)
                )
                configured_id = validate_strategy_id(
                    getattr(engine._pipeline.context, "strategy_id", None)
                )
                resolve_strategy_id(owner_id, configured_id)
            except (TypeError, ValueError):
                # Keep the persisted Trade under its original identity. A
                # changed or malformed pipeline identity blocks processing;
                # it never transfers ownership during restore.
                self._halted = "RESTORED_TRADE_STRATEGY_IDENTITY_MISMATCH"
        return True

    def before_pipeline(self, engine, candle):
        self._exit_evidence = None
        if self._halted:
            raise RuntimeError("PAPER lifecycle requires operator resolution: " + self._halted)
        from core.risk.trading_policy import trading_policy_manager
        from core.risk.costs import paper_cost_profile, paper_profile_name, require_known
        from core.risk.risk_engine import kill_switch_active

        context = engine._pipeline.context
        current_trade = engine.current_trade
        if current_trade is not None:
            scope_error = self._instrument_identity_error(current_trade)
            from core.risk.trading_policy import TradingPolicyManager
            candle_symbol = TradingPolicyManager._key(
                getattr(candle, "symbol", None) or context.market.symbol or self.symbol
            )
            if scope_error or candle_symbol != TradingPolicyManager._key(current_trade.symbol):
                self._halted = "OPEN_TRADE_INSTRUMENT_IDENTITY_MISMATCH"
                raise RuntimeError(
                    scope_error or "PAPER candle instrument differs from open Trade"
                )
            try:
                from core.setup.strategy_key import resolve_strategy_id
                resolve_strategy_id(
                    getattr(current_trade, "strategy_id", None),
                    getattr(context, "strategy_id", None),
                )
            except (TypeError, ValueError) as exc:
                self._halted = "OPEN_TRADE_STRATEGY_IDENTITY_MISMATCH"
                raise RuntimeError(
                    "PAPER open Trade identity differs from pipeline identity"
                ) from exc
        if self._evaluation_gate is not None:
            strategy_id = str(getattr(context, "strategy_id", "") or "")
            # A stopped strategy still evaluates its stages while a position
            # is open so explicit existing management signals are preserved.
            # Flat runtimes need an explicit start action before decisions.
            context.strategy_evaluation_enabled = bool(
                self._evaluation_gate.is_running(strategy_id)
                or current_trade is not None
            )
        try:
            capture = trading_policy_manager().capture(
                str(getattr(context, "strategy_id", "") or ""),
                getattr(candle, "symbol", None) or context.market.symbol or self.symbol,
                getattr(candle, "timeframe", None) or context.market.timeframe,
            )
        except ValueError as error:
            # Entry policy not configured (definition missing, not
            # PAPER_READY, or out of scope): entries stay fail-closed
            # (decision policy resolves to None downstream and no
            # lifecycle persistence begins), but candle processing
            # continues so charts/indicators keep flowing and recovery
            # is automatic once the operator configures the strategy.
            capture = None
            self._capture_unavailable = True
        else:
            self._capture_unavailable = False
        if self._cost_profile is None:
            costs = require_known(paper_cost_profile())
            self.cost_profile_name = paper_profile_name()
        else:
            from core.risk.costs import CostSpec
            profile = self._cost_profile
            costs = require_known(CostSpec(per_trade=profile["per_trade"], rate=profile["rate"],
                                           slippage_bps=profile["slippage_bps"],
                                           venue_source=profile["venue_source"]))
            self.cost_profile_name = profile["name"]
        context.policy_capture = capture
        context.paper_cost_capture = costs
        if capture is None:
            self._candle_id = None
            self._decision_id = None
            self._order = None
            self._registry = None
            self._had_position = engine.current_trade is not None
            self._closed_before = engine._registry.count()
            return
        self._candle_id = self._store.begin_candle(
            bar_key=str(getattr(candle, "timestamp", "")),
            policy_state={"capture_id": capture.capture_id,
                          "strategy_id": capture.strategy_id,
                          "strategy_version": getattr(capture, "strategy_version", ""),
                          "policy_version": int(getattr(capture, "policy_version", 1)),
                          "metadata_version": int(getattr(capture, "metadata_version", 1)),
                          "symbol": capture.symbol,
                          "values": asdict(capture.policy)},
            execution_gate={
                "paper_mode": True,
                "kill_switch_active": bool(kill_switch_active(engine._account.state)),
                "trading_enabled": bool(getattr(engine._account.state, "trading_enabled", True)),
            },
            decision_context={
                "symbol": self.symbol,
                "timeframe": str(getattr(candle, "timeframe", "") or self.timeframe),
                "timestamp": str(getattr(candle, "timestamp", "")),
                "paper_cost_profile": {
                    "name": self.cost_profile_name,
                    "per_trade": float(costs.per_trade),
                    "rate": float(costs.rate),
                    "slippage_bps": float(costs.slippage_bps),
                    "known": bool(costs.known),
                    "venue_source": costs.venue_source,
                },
            },
        )
        self._had_position = engine.current_trade is not None
        self._closed_before = engine._registry.count()
        self._accepted_fill_evidence = None
        self._pending_margin = None
        self._order = None
        self._registry = None
        self._decision_id = None

    def before_route(self, engine):
        if self._had_position:
            return True
        if getattr(self, "_capture_unavailable", False):
            # No policy capture this candle: entries fail closed without
            # beginning persistence or latching a lifecycle halt, so
            # candle processing (charts/indicators) continues. Terminalize
            # a stray registered order defensively; routing stays blocked.
            context = engine._pipeline.context
            order = getattr(context, "order", None) or getattr(context, "execution_signal", None)
            if order is not None:
                registry = getattr(context, "order_registry", None)
                order_id = str(getattr(order, "order_id", "") or "")
                registered = registry.get(order_id) if registry is not None and order_id else None
                if (registered is not None
                        and str(getattr(registered, "status", "")).upper() in {"NEW", "PENDING"}):
                    registry.mark_rejected(registered, "PAPER_POLICY_UNAVAILABLE")
                    if getattr(registered, "setup", None) is not None:
                        registered.setup.lifecycle = "REJECTED"
                context.order = None
                context.execution_signal = None
            return False
        context = engine._pipeline.context
        order = getattr(context, "order", None) or getattr(context, "execution_signal", None)
        if order is None:
            return True
        registry = getattr(context, "order_registry", None)
        order_id = str(getattr(order, "order_id", "") or "")
        setup_id = str(getattr(order, "setup_id", "") or "")
        if not order_id and getattr(context, "order", None) is None:
            # Unregistered execution-signal candidate: the pipeline ran
            # RiskEngine this candle and it created no registered order
            # (refusal). Normal no-route outcome, not an unresolved
            # lifecycle -- an unregistered candidate can never fill.
            return False
        registered = registry.get(order_id) if registry is not None and order_id else None
        if registered is None or not setup_id:
            self._unresolved(engine, order, "REGISTERED_ORDER_REFERENCE_REQUIRED")
            raise RuntimeError("PAPER lifecycle requires a registered setup and order")
        # Route and terminalize exactly the registry-owned object, never a
        # transformed context copy.
        context.order = registered
        if getattr(context, "execution_signal", None) is order:
            context.execution_signal = registered
        if str(getattr(registered, "status", "")).upper() not in {"NEW", "PENDING"}:
            # A pipeline refusal is already terminal and is not a fill attempt.
            return False
        capture = context.policy_capture
        if capture is None:
            self._unresolved(engine, registered, "POLICY_CONTEXT_MISSING")
            raise RuntimeError("PAPER policy context is missing")
        if (not getattr(capture, "strategy_id", "") or
                capture.strategy_id != str(getattr(registered, "strategy_id", "") or "")):
            self._unresolved(engine, registered, "POLICY_STRATEGY_IDENTITY_MISMATCH")
            raise RuntimeError("PAPER order strategy identity mismatches captured policy")
        if (
            str(getattr(registered, "strategy_version", "") or "") !=
                str(getattr(capture, "strategy_version", "") or "")
            or int(getattr(registered, "policy_version", 0) or 0) !=
                int(getattr(capture, "policy_version", 0) or 0)
            or int(getattr(registered, "metadata_version", 0) or 0) !=
                int(getattr(capture, "metadata_version", 0) or 0)
        ):
            self._unresolved(engine, registered, "STRATEGY_POLICY_VERSION_MISMATCH")
            raise RuntimeError("PAPER order strategy/policy version mismatches captured policy")
        existing = str(getattr(registered, "policy_capture_id", "") or "")
        if existing and existing != capture.capture_id:
            self._unresolved(engine, registered, "POLICY_CONTEXT_MISMATCH")
            raise RuntimeError("PAPER order policy context mismatches captured context")
        registered.policy_capture_id = capture.capture_id
        self._decision_id = self._store.begin_order(
            candle_id=self._candle_id,
            order_id=order_id,
            setup_id=setup_id,
        )
        self._order = registered
        self._registry = registry
        scope_error = self._instrument_identity_error(registered)
        if scope_error:
            if not registry.mark_rejected(registered, "PAPER_INSTRUMENT_IDENTITY_MISMATCH"):
                self._unresolved(engine, registered, "ORDER_INSTRUMENT_TRANSITION_FAILED")
                raise RuntimeError("PAPER instrument mismatch could not be terminalized")
            setup = getattr(registered, "setup", None)
            if setup is not None:
                setup.lifecycle = "REJECTED"
            self._store.finish_order(
                decision_id=self._decision_id,
                status="REJECTED",
                reason="PAPER_INSTRUMENT_IDENTITY_MISMATCH",
            )
            self._decision_id = None
            self._order = None
            self._registry = None
            return False
        created_bar = getattr(registered, "created_bar", None)
        current_bar = getattr(context, "current_index", None)
        created_timestamp = getattr(registered, "created_timestamp", None)
        if ((created_bar is not None and current_bar is not None
             and created_bar != current_bar)
                or (created_timestamp is not None
                    and created_timestamp != getattr(context.market, "timestamp", None))):
            if not registry.mark_rejected(registered, "PAPER_SAME_CANDLE_WINDOW_EXPIRED"):
                self._unresolved(engine, registered, "ORDER_EXPIRY_TRANSITION_FAILED")
                raise RuntimeError("PAPER stale order could not be terminalized")
            self._store.finish_order(
                decision_id=self._decision_id,
                status="REJECTED",
                reason="PAPER_SAME_CANDLE_WINDOW_EXPIRED",
            )
            self._decision_id = None
            self._order = None
            self._registry = None
            return False
        if (self._entry_gate is not None
                and not self._entry_gate.is_armed(capture.strategy_id)):
            if not registry.mark_rejected(registered, "PAPER_ENTRIES_DISARMED"):
                self._unresolved(engine, registered, "ENTRY_GATE_REFUSAL_TRANSITION_FAILED")
                raise RuntimeError("disarmed PAPER entry could not be terminalized")
            setup = getattr(registered, "setup", None)
            if setup is not None:
                setup.lifecycle = "REJECTED"
            self._store.finish_order(
                decision_id=self._decision_id,
                status="REJECTED",
                reason="PAPER_ENTRIES_DISARMED",
            )
            self._decision_id = None
            self._order = None
            self._registry = None
            return False
        if (self._entry_gate is not None
                and not self._verified_contract_available):
            if not registry.mark_rejected(registered, "PAPER_VERIFIED_CONTRACT_UNAVAILABLE"):
                self._unresolved(engine, registered, "CONTRACT_REFUSAL_TRANSITION_FAILED")
                raise RuntimeError("unverified PAPER contract refusal could not be terminalized")
            setup = getattr(registered, "setup", None)
            if setup is not None:
                setup.lifecycle = "REJECTED"
            self._store.finish_order(
                decision_id=self._decision_id,
                status="REJECTED",
                reason="PAPER_VERIFIED_CONTRACT_UNAVAILABLE",
            )
            self._decision_id = None
            self._order = None
            self._registry = None
            return False
        # A planned entry price alone cannot establish a simulated fill.
        # Obtain a fresh opposite-side book after the decision.
        try:
            import math
            from core.paper_trading.quote_fill_model import FillEvidence
            leverage = float(registered.leverage)
            margin = (float(registered.entry) * float(registered.quantity) / leverage
                      if leverage > 0 else 0.0)
            available = float(engine._account.state.free_margin)
            if not all(math.isfinite(x) for x in (leverage, margin, available)) or leverage <= 0 or margin <= 0:
                evidence = FillEvidence(False, "PAPER_MARGIN_INVALID")
            elif margin > available:
                evidence = FillEvidence(False, "PAPER_INSUFFICIENT_AVAILABLE_MARGIN")
            else:
                self._pending_margin = (margin, leverage)
                evidence = (self._fill_evidence.evaluate(registered)
                            if self._fill_evidence is not None else None)
        except Exception:
            evidence = None
        if (evidence is not None and evidence.accepted and
                (not isinstance(evidence.details, dict)
                 or type(evidence.details.get("observed_us")) is not int
                 or evidence.details["observed_us"] <= 0)):
            evidence = None
        if evidence is None or not evidence.accepted:
            reason = evidence.reason if evidence is not None else "PAPER_BOOK_UNAVAILABLE"
            if not registry.mark_rejected(registered, reason):
                self._unresolved(engine, registered, "BOOK_REFUSAL_TRANSITION_FAILED")
                raise RuntimeError("PAPER book refusal could not terminalize order")
            setup = getattr(registered, "setup", None)
            if setup is not None:
                setup.lifecycle = "REJECTED"
            self._store.finish_order(decision_id=self._decision_id, status="REJECTED", reason=reason)
            self._decision_id = None
            self._order = None
            self._registry = None
            return False
        self._accepted_fill_evidence = dict(evidence.details, modeled_margin=self._pending_margin[0],
                                            modeled_leverage=self._pending_margin[1])
        return True

    def after_route(self, engine):
        if self._order is None:
            return
        status = str(getattr(self._order, "status", "")).upper()
        if status in {"NEW", "PENDING"}:
            if not self._registry.mark_rejected(self._order, "PAPER_ROUTE_REFUSED"):
                self._unresolved(engine, self._order, "ORDER_REFUSAL_TRANSITION_FAILED")
                raise RuntimeError("PAPER refusal could not terminalize registered order")
            setup = getattr(self._order, "setup", None)
            if setup is not None:
                setup.lifecycle = "REJECTED"
            self._store.finish_order(
                decision_id=self._decision_id,
                status="REJECTED",
                reason="PAPER_ROUTE_REFUSED",
            )
            self._decision_id = None
            return
        if status == "FILLED":
            trade = engine.current_trade
            if trade is None or getattr(trade, "order_id", "") != self._order.order_id:
                self._unresolved(engine, self._order, "FILL_TRADE_LINK_MISMATCH")
                raise RuntimeError("PAPER filled intent lacks its matching Trade")
            import json
            self._store.finish_order(
                decision_id=self._decision_id,
                status="FILLED",
                reason=json.dumps(self._accepted_fill_evidence, sort_keys=True, separators=(",", ":")),
                trade=asdict(trade),
            )
            self._decision_id = None
            return
        if status == "REJECTED":
            self._store.finish_order(decision_id=self._decision_id,
                                    status="REJECTED", reason="PIPELINE_REFUSED")
            self._decision_id = None
            return
        self._unresolved(engine, self._order, "UNSUPPORTED_ORDER_TERMINAL_STATE")
        raise RuntimeError("PAPER order ended in an unsupported state")

    def apply_fill_clock(self, trade, account):
        """Record the actual observation time on the modeled position."""
        observed_us = self._accepted_fill_evidence["observed_us"]
        trade.entry_time = observed_us // 1_000_000
        # Preserve a monotonic position clock for restored state.
        trade.last_update_timestamp = (observed_us + 999_999) // 1_000_000
        self.position_quote_status = "AWAITING_POSITION_QUOTE"
        self.position_quote_observed_us = None
        account.state.used_margin = self._pending_margin[0]
        account.state.free_margin = account.state.equity - account.state.used_margin
        account.state.open_positions = 1
        account.state.exposure = abs(float(trade.entry) * float(trade.quantity))

    def manage_position(self, engine, candle):
        """Manage an existing PAPER position from a fresh executable quote."""
        trade = engine._simulator.current_trade
        if trade is None or self._candle_id is None or self._fill_evidence is None:
            return
        try:
            evidence = self._fill_evidence.evaluate_exit(
                trade, candle,
                requested_exit_reason=(self._pending_exit_request or {}).get("reason", ""),
            )
        except Exception:
            self.position_quote_status = "PAPER_BOOK_FETCH_UNAVAILABLE"
            return
        self.apply_position_quote(engine, evidence)

    def observe_position_quote(self, trade):
        """Fetch outside the runtime mutation lock."""
        try:
            return self._fill_evidence.evaluate_exit(
                trade, requested_exit_reason=(self._pending_exit_request or {}).get("reason", ""),
            )
        except Exception:
            from core.paper_trading.quote_fill_model import FillEvidence
            return FillEvidence(False, "PAPER_BOOK_FETCH_UNAVAILABLE")

    def apply_position_quote(self, engine, evidence):
        trade = engine._simulator.current_trade
        if trade is None:
            return
        self.position_quote_status = evidence.reason
        details = evidence.details or {}
        if details.get("observed_us") is not None:
            self.position_quote_observed_us = int(details["observed_us"])
        if evidence.accepted and details.get("model") == "PAPER_EXIT_TOP_OF_BOOK_V1":
            timestamp = int(details["observed_us"]) // 1_000_000
            if engine._simulator.close_at_observed_price(
                timestamp, details["modeled_exit_price"], details["exit_reason"]
            ):
                request = self._pending_exit_request or {}
                self._exit_evidence = dict(details, trade_id=trade.trade_id,
                                           exit_request_id=request.get("request_id"))
                self._pending_exit_request = None
        elif evidence.reason == "PAPER_EXIT_NOT_TRIGGERED" and details.get("observed_price"):
            timestamp = int(details["observed_us"]) // 1_000_000
            from core.backtesting.accounting import gross_pnl
            mark = gross_pnl(trade.direction, trade.entry, float(details["observed_price"]), trade.quantity)
            engine._account.update_unrealized(mark)
            engine._account.state.free_margin = engine._account.state.equity - engine._account.state.used_margin
            engine._simulator.update_observed_price(timestamp, details["observed_price"])

    def request_exit(self, engine, reason):
        trade = engine._simulator.current_trade
        if trade is None:
            return False
        if self._pending_exit_request is not None:
            return True
        request = {"request_id": str(uuid4()), "trade_id": trade.trade_id,
                   "reason": str(reason or "SIGNAL_EXIT")[:80],
                   "requested_us": __import__("time").time_ns() // 1000}
        self._store.record_exit_request(**request)
        self._pending_exit_request = request
        return True

    def has_pending_exit_request(self):
        return self._pending_exit_request is not None

    def after_candle(self, engine):
        if self._candle_id is None:
            # Unconfigured-policy candle: nothing was begun, nothing to finish.
            return
        closed = [asdict(t) for t in engine._registry.all()[self._closed_before:]]
        self._store.finish_candle(
            candle_id=self._candle_id,
            total_bars=engine.total_bars,
            account=asdict(engine._account.state),
            open_trade=engine._simulator.export_trade_state(),
            closed_trades=closed,
            exit_evidence=self._exit_evidence,
        )
        self._candle_id = None

    def route_authorized(self, order):
        if self._decision_id is None or self._order is None or self._registry is None:
            return False
        order_id = str(getattr(order, "order_id", "") or "")
        registered = self._registry.get(order_id) if order_id else None
        return (
            registered is self._order
            and str(getattr(registered, "status", "")).upper() == "PENDING"
        )

    def on_error(self, engine, error):
        if isinstance(error, StrategyNotConfiguredError):
            # No persistence begun (capture precedes begin_candle) and
            # no entry was authorized. Do not latch _halted: the refusal
            # is per-candle until the operator configures the strategy.
            return
        if self._candle_id is None:
            self._halted = self._halted or "persistence_or_context_start_failure"
            return
        try:
            if self._decision_id is not None:
                self._store.finish_order(
                    decision_id=self._decision_id,
                    status="UNRESOLVED",
                    reason="exception_during_paper_lifecycle",
                )
                self._decision_id = None
            else:
                self._store.mark_candle_unresolved(
                    candle_id=self._candle_id,
                    reason="exception_during_paper_lifecycle",
                )
        except Exception:
            # Preserve the original processing exception; the database may
            # itself be unavailable, which is already a fail-closed halt.
            pass
        finally:
            self._halted = "exception_during_paper_lifecycle"

    def _unresolved(self, engine, order, reason):
        self._halted = str(reason)
        registry = getattr(getattr(engine._pipeline, "context", None), "order_registry", None)
        order_id = str(getattr(order, "order_id", "") or "")
        registered = registry.get(order_id) if registry is not None and order_id else None
        if registered is not None and str(getattr(registered, "status", "")).upper() in {"NEW", "PENDING"}:
            registry.mark_unresolved(registered, reason)
        if self._candle_id is not None:
            try:
                if self._decision_id is not None:
                    self._store.finish_order(decision_id=self._decision_id,
                                            status="UNRESOLVED", reason=reason)
                    self._decision_id = None
                else:
                    self._store.mark_candle_unresolved(candle_id=self._candle_id,
                                                      reason=reason)
            except Exception:
                pass

    def close(self):
        self._store.close()


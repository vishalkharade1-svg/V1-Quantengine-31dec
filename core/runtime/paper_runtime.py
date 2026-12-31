"""
====================================================

QuantEngine

Paper Runtime

Phase 6E -- Real-time integration (paper mode only).

The per-instrument continuous paper unit. Owns ONE frozen
SymbolPipeline and drives it through the canonical Broker
Engine in paper mode (dry_run=True) -- the SAME explicit
per-candle order as the Backtester:

    closed candle
         -> pipeline world (setup -> decision -> RiskEngine
            OrderIntent)
         -> paper fill via TradeSimulator (next-bar-close
            of the signal candle, mirroring the Backtester)
         -> TradeSimulator.update  (SL / TP exits)
         -> TradeRegistry  (the PAPER_TRADE_REGISTRY ledger)

The execution boundary -- the only part that differs for a
future live run -- is the injected ExecutionPort
(PaperExecutionAdapter here). All strategy, risk and
position-management logic is the frozen engine's: nothing
is re-implemented in this runtime. canonical_id (Phase 6C)
flows setup -> OrderIntent -> Trade verbatim.
====================================================
"""

from datetime import datetime, timezone
from copy import deepcopy
from collections import deque
import threading

from config import risk_settings
from core.exchanges.paper_data_quality_gate import evaluate_paper_candle
from core.exchanges.paper_data_gate_policy import validate_paper_data_gate_config

from core.analytics.performance import PerformanceAnalytics
from core.backtesting.trade_registry import TradeRegistry
from core.live.broker_engine import BrokerEngine
from core.paper_trading.paper_read_views import (
    PaperBrokerReadView,
    PaperLifecycleStoreReadView,
    PaperPipelineReadView,
)
from core.risk.account import Account
from core.runtime.execution_port import PaperExecutionAdapter
from core.runtime.pipeline_registry import instrument_identity_key


class PaperRuntime:

    def __init__(
        self,
        instrument,
        pipeline,
        starting_balance=None,
        starting_balance_explicit=True,
        local_starting_capital_required=False,
        portfolio_gate=None,
        portfolio_release=None,
        journal=None,
        market_data_max_age_seconds=None,
        market_data_now_provider=None,
        market_data_gate_required=False,
        lifecycle_store_path=None,
        paper_entry_gate=None,
        paper_evaluation_gate=None,
        paper_fill_evidence=None,
        position_monitor_external=False,
    ):

        self.instrument = instrument

        if lifecycle_store_path is None:
            raise ValueError(
                "persistent PAPER runtime requires the authoritative fenced lifecycle store"
            )
        self._pipeline = pipeline

        # Phase 9A research journal (PAPER provenance). Optional
        # observer over the settled bar; default None keeps the
        # runtime bottleneck behaviouridentical.
        self.journal = journal

        # Phase 205: optional fail-closed market-data gate at the paper intake
        # boundary. None preserves legacy behavior; enabling the gate requires
        # an explicit age tolerance. The clock provider is injectable for tests.
        self.market_data_max_age_seconds = validate_paper_data_gate_config(
            market_data_max_age_seconds,
            required=market_data_gate_required,
            now_provider=market_data_now_provider,
        )
        self.market_data_gate_required = market_data_gate_required
        self.market_data_now_provider = market_data_now_provider or (
            lambda: datetime.now(timezone.utc)
        )
        self.market_data_gate_decisions = []
        self.rejected_market_data_candles = 0
        self.chart_history = None
        self.chart_history_error = None
        self._processed_closed_candles = deque(maxlen=120)
        self._processed_closed_candles_lock = threading.Lock()
        # Serialize PAPER candle mutations with detached persistence checks so
        # the workstation never compares mid-candle account state to a prior
        # committed checkpoint.
        self._account_checkpoint_lock = threading.RLock()

        simulator = getattr(pipeline, "simulator", None)
        if simulator is not None and (
            getattr(simulator, "state_path", None) is not None
            or getattr(simulator, "current_trade", None) is not None
        ):
            raise ValueError(
                "persisted or preloaded PAPER Trade requires a lifecycle store "
                "with linked policy provenance"
            )

        self.starting_balance = (
            starting_balance
            if starting_balance is not None
            else risk_settings.STARTING_BALANCE
        )
        self.starting_balance_explicit = bool(starting_balance_explicit)
        self.local_starting_capital_required = bool(local_starting_capital_required)

        self.port = PaperExecutionAdapter()

        from core.runtime.paper_lifecycle_coordinator import PaperRuntimeLifecycle
        from core.risk.contract_spec_factory import contract_spec_from_instrument
        try:
            contract_status = contract_spec_from_instrument(instrument)
            contract_available = contract_status.spec is not None
            contract_reason = contract_status.reason
        except Exception:
            contract_available = False
            contract_reason = "contract specification validation unavailable"
        if simulator is None:
            raise ValueError("PAPER runtime requires an owned TradeSimulator")
        if getattr(simulator, "state_path", None) is not None:
            raise ValueError(
                "realtime PAPER lifecycle store cannot share authority with simulator JSON state"
            )
        # Do not make a caller-supplied simulator authoritative. The caller or
        # another pipeline component may still hold that object. Start with a
        # fresh simulator carrying only its immutable execution configuration.
        from core.backtesting.trade_simulator import TradeSimulator
        simulator = TradeSimulator(
            position_manager=simulator.position_manager,
            funding_schedule=simulator.funding_schedule,
            tick_size=simulator.tick_size,
            gap_fill_mode=simulator.gap_fill_mode,
        )
        if paper_fill_evidence is None:
            metadata = getattr(instrument, "metadata", {})
            metadata = metadata if isinstance(metadata, dict) else {}
            from core.paper_trading.quote_fill_model import DeltaPublicPaperBook
            # The existing linear PAPER sizer and ledger use base quantity.
            # Delta derivative books report contracts, so compare only after
            # conversion using the verified linear multiplier.
            spec = contract_status.spec if contract_available else None
            quantity_unit = (
                "LINEAR_BASE" if spec is not None and spec.kind.value == "LINEAR"
                and str(getattr(instrument, "exchange", "")).upper() == "DELTA"
                and str(getattr(instrument, "product_type", "")).upper() == "PERPETUAL"
                and metadata.get("provider_catalog") == "DELTA_PUBLIC_V2_PRODUCTS"
                else None
            )
            paper_fill_evidence = DeltaPublicPaperBook(
                symbol=self.symbol, region=metadata.get("provider_region"),
                quantity_unit=quantity_unit,
                multiplier=spec.multiplier if spec else None,
                contract_step=spec.quantity_step if spec else None,
                minimum_contracts=spec.minimum_quantity if spec else None,
            )
        instrument_metadata = getattr(instrument, "metadata", {})
        instrument_metadata = instrument_metadata if isinstance(instrument_metadata, dict) else {}
        self._paper_lifecycle = PaperRuntimeLifecycle(
            store_path=lifecycle_store_path,
            symbol=self.symbol,
            timeframe=(getattr(getattr(pipeline.context, "market", None), "timeframe", "") or ""),
            exchange=getattr(instrument, "exchange", "") or "",
            instrument_id=getattr(instrument, "instrument_id", "") or "",
            entry_gate=paper_entry_gate,
            evaluation_gate=paper_evaluation_gate,
            verified_contract_available=contract_available,
            verified_contract_reason=contract_reason,
            fill_evidence=paper_fill_evidence,
            position_monitor_external=position_monitor_external,
            cost_profile=(instrument_metadata.get("paper_cost_profile")
                          if contract_available and instrument_metadata.get("contract_terms_verified") is True
                          else None),
        )
        try:
            self._engine = BrokerEngine(
                pipeline=pipeline.world,
                event_bus=pipeline.event_bus,
                executor=self.port,
                simulator=simulator,
                account=Account(starting_balance=self.starting_balance),
                dry_run=True,
                portfolio_gate=portfolio_gate,
                portfolio_release=portfolio_release,
                paper_lifecycle=self._paper_lifecycle,
            )
            restored = self._paper_lifecycle.restore(self._engine)
            if restored:
                # The durable lifecycle account is authoritative over any
                # next-launch seed profile, including its recorded balance.
                self.starting_balance_explicit = True
        except BaseException:
            self._paper_lifecycle.close()
            raise

        # Transfer the simulator handle into the runtime owner. The retained
        # pipeline registry may expose its pipeline for inspection, but it no
        # longer carries simulator/backtester references into PAPER state.
        pipeline.simulator = None
        if getattr(pipeline, "backtester", None) is not None:
            pipeline.backtester.simulator = None

        self.retired = False
        self._lifecycle_read_snapshot = None

    @property
    def engine(self):
        """Detached engine state; execution methods remain runtime-owned."""
        return PaperBrokerReadView(self._engine)

    @property
    def pipeline(self):
        """Identity-only pipeline view without mutable strategy/runtime handles."""
        return PaperPipelineReadView(self._pipeline)

    # --------------------------------------------------

    @property
    def key(self):

        return instrument_identity_key(
            getattr(self.instrument, "exchange", "") or "",
            getattr(self.instrument, "instrument_id", "") or "",
        )

    @property
    def symbol(self):

        return getattr(self.instrument, "symbol", "") or ""

    # --------------------------------------------------

    def process_closed_candle(self, candle):
        with self._account_checkpoint_lock:
            return self._process_closed_candle(candle)

    def poll_position_quote(self):
        """Observe a position outside the mutation lock and commit changes atomically."""
        from dataclasses import asdict
        import time

        with self._account_checkpoint_lock:
            if self.retired or self._paper_lifecycle._halted:
                return "UNAVAILABLE"
            trade = self._engine._simulator.current_trade
            if trade is None:
                return "FLAT"
            snapshot = deepcopy(trade)
        evidence = self._paper_lifecycle.observe_position_quote(snapshot)
        with self._account_checkpoint_lock:
            trade = self._engine._simulator.current_trade
            if (self.retired or self._paper_lifecycle._halted or trade is None
                    or asdict(trade) != asdict(snapshot)):
                return "POSITION_CHANGED"
            details = evidence.details or {}
            if details.get("observed_us") is not None:
                age = time.time_ns() // 1000 - int(details["observed_us"])
                if age < 0 or age > 5_000_000:
                    self._paper_lifecycle.position_quote_status = "PAPER_BOOK_NOT_FRESH_AFTER_DECISION"
                    return self._paper_lifecycle.position_quote_status
            try:
                self._paper_lifecycle._exit_evidence = None
                account_before = asdict(self._engine._account.state)
                self._paper_lifecycle.apply_position_quote(self._engine, evidence)
                current = self._engine._simulator.current_trade
                if (current is not None and asdict(current) == asdict(snapshot)
                        and asdict(self._engine._account.state) == account_before):
                    return evidence.reason
                closed = None
                if current is None:
                    closed = self._engine._simulator.registry.all()[-1]
                    self._engine._book_closed([closed], None)
                    quote_record = dict(self._paper_lifecycle._exit_evidence or {})
                else:
                    quote_record = dict(details, model="PAPER_POSITION_QUOTE_V1",
                                        trade_id=trade.trade_id,
                                        unrealized_pnl=self._engine._account.state.unrealized_pnl)
                account_state = self._engine._account.state
                quote_record.update(account_equity=account_state.equity,
                                    account_balance=account_state.balance,
                                    unrealized_pnl=account_state.unrealized_pnl,
                                    drawdown=account_state.drawdown,
                                    drawdown_percent=account_state.drawdown_percent)
                self._paper_lifecycle._store.checkpoint_position_quote(
                    account=asdict(self._engine._account.state),
                    open_trade=asdict(current) if current is not None else None,
                    closed_trade=asdict(closed) if closed is not None else None,
                    evidence=quote_record,
                )
            except Exception:
                # The durable checkpoint remains authoritative after a failure.
                self._paper_lifecycle._halted = "PAPER_QUOTE_CHECKPOINT_FAILED"
                raise
            return evidence.reason

    def has_open_position_for_quote(self):
        with self._account_checkpoint_lock:
            return bool(not self.retired and not self._paper_lifecycle._halted
                        and self._engine._simulator.current_trade is not None)

    def _process_closed_candle(self, candle):

        if self.retired:

            return False if self.market_data_max_age_seconds is not None else None

        if self.market_data_max_age_seconds is not None:
            try:
                decision = evaluate_paper_candle(
                    candle,
                    now=self.market_data_now_provider(),
                    expected_symbol=self.symbol,
                    max_age_seconds=self.market_data_max_age_seconds,
                )
            except Exception:
                # Fail closed: a broken clock/provider cannot let unvalidated
                # market data enter the paper strategy path. Never log payloads.
                from core.exchanges.paper_data_quality_gate import PaperDataGateDecision
                decision = PaperDataGateDecision(False, ("MARKET_DATA_GATE_ERROR",))
            self.market_data_gate_decisions.append(decision)
            if not decision.accepted:
                self.rejected_market_data_candles += 1
                return False

        # Before a new local PAPER account has an operator-selected starting
        # amount, keep candle delivery observable but do not run strategy,
        # create lifecycle records, or allow an implicit legacy balance to
        # become persisted authority. Restored accounts are marked explicit
        # above and continue their normal management path.
        if (self.local_starting_capital_required
                and not self.starting_balance_explicit
                and self.current_trade is None):
            return False

        self._engine.run_candle(candle)

        # Bounded volatile read model for the local workstation. Record only
        # closed candles after the configured gate and PAPER candle path have
        # both completed; this does not alter admission or execution behavior.
        if bool(getattr(candle, "closed", False)):
            row = {
                "symbol": self.symbol,
                "exchange": getattr(self.instrument, "exchange", None),
                "instrument_id": getattr(self.instrument, "instrument_id", None),
                "timestamp": getattr(candle, "timestamp", None),
                "timestamp_semantics": "UTC_EPOCH_SECONDS_CANDLE_START",
                "timeframe": getattr(getattr(self._pipeline.context, "market", None), "timeframe", None),
                "open": getattr(candle, "open", None),
                "high": getattr(candle, "high", None),
                "low": getattr(candle, "low", None),
                "close": getattr(candle, "close", None),
                "volume": getattr(candle, "volume", None),
                "closed": True,
                "freshness_gate_enabled": (
                    self.market_data_max_age_seconds is not None
                ),
            }
            with self._processed_closed_candles_lock:
                self._processed_closed_candles.append(row)
            if self.chart_history is not None:
                market = getattr(self._pipeline.context, "market", None)
                try:
                    self.chart_history.record(
                        getattr(market, "exchange", None),
                        getattr(market, "instrument_id", None),
                        row.get("timeframe"), row)
                    self.chart_history_error = None
                except Exception as exc:
                    # Chart persistence is observational and cannot alter PAPER execution.
                    self.chart_history_error = type(exc).__name__

        # Phase 9A research journal (PAPER): observe the settled
        # bar. Fail-safe -- the journal never raises into the
        # trading path (errors are swallowed + logged internally).
        if self.journal is not None:

            try:

                self.journal.on_bar_observed(
                    self._pipeline.context,
                    candle,
                    registry=self._engine.registry,
                    provenance="PAPER",
                )

            except Exception:

                pass

        return True if self.market_data_max_age_seconds is not None else None

    def account_persistence_snapshot(self):
        """Compare this runtime account with its last lifecycle checkpoint.

        This is a diagnostic comparison only. It does not add an account
        ledger, reservation authority, or broker reconciliation guarantee.
        """
        from dataclasses import asdict

        with self._account_checkpoint_lock:
            lifecycle = getattr(self, "_paper_lifecycle", None)
            if lifecycle is None or getattr(self, "retired", False):
                return {
                    "instrument_id": str(getattr(self.instrument, "instrument_id", "") or ""),
                    "status": "UNAVAILABLE",
                    "reason": "active lifecycle checkpoint is unavailable",
                }
            try:
                state = lifecycle._store.load_state()
                current = asdict(self._engine._account.state)
            except Exception as exc:
                return {
                    "instrument_id": str(getattr(self.instrument, "instrument_id", "") or ""),
                    "status": "UNAVAILABLE",
                    "reason": "lifecycle checkpoint read failed: %s" % type(exc).__name__,
                }
            if state is None:
                return {
                    "instrument_id": str(getattr(self.instrument, "instrument_id", "") or ""),
                    "status": "NOT_PERSISTED",
                    "reason": "no completed-candle account checkpoint exists",
                }
            persisted = state.get("account")
            if not isinstance(persisted, dict):
                return {
                    "instrument_id": str(getattr(self.instrument, "instrument_id", "") or ""),
                    "status": "UNAVAILABLE",
                    "reason": "persisted account checkpoint has an unsupported shape",
                }
            fields = sorted(set(current) | set(persisted))
            mismatched = [
                name for name in fields
                if name not in current or name not in persisted
                or current[name] != persisted[name]
            ]
            return {
                "instrument_id": str(getattr(self.instrument, "instrument_id", "") or ""),
                "status": "MATCH" if not mismatched else "MISMATCH",
                "total_bars": int(state.get("total_bars", 0)),
                "last_candle_id": state.get("last_candle_id"),
                "mismatched_fields": mismatched,
                "current_account": current,
                "persisted_account": dict(persisted),
                "comparison_scope": "PER_INSTRUMENT_LAST_COMMITTED_LIFECYCLE_CHECKPOINT",
            }

    def trade_persistence_snapshot(self):
        """Compare current serialized Trade state to its committed checkpoint."""
        with self._account_checkpoint_lock:
            lifecycle = getattr(self, "_paper_lifecycle", None)
            instrument_id = str(getattr(self.instrument, "instrument_id", "") or "")
            if lifecycle is None or getattr(self, "retired", False):
                return {"instrument_id": instrument_id, "status": "UNAVAILABLE",
                        "reason": "active lifecycle checkpoint is unavailable"}
            try:
                state = lifecycle._store.load_state()
                current = self._engine._simulator.export_trade_state()
            except Exception as exc:
                return {"instrument_id": instrument_id, "status": "UNAVAILABLE",
                        "reason": "lifecycle Trade checkpoint read failed: %s" % type(exc).__name__}
            if state is None:
                return {"instrument_id": instrument_id, "status": "NOT_PERSISTED",
                        "reason": "no completed-candle Trade checkpoint exists"}
            persisted = state.get("trade")
            if (current is not None and not isinstance(current, dict)) or (
                    persisted is not None and not isinstance(persisted, dict)):
                return {"instrument_id": instrument_id, "status": "UNAVAILABLE",
                        "reason": "runtime or persisted Trade checkpoint shape is unsupported"}
            if current is None and persisted is None:
                mismatched = []
            elif current is None or persisted is None:
                mismatched = ["open_trade_presence"]
            else:
                fields = sorted(set(current) | set(persisted))
                mismatched = [field for field in fields
                              if field not in current or field not in persisted
                              or current[field] != persisted[field]]
            return {
                "instrument_id": instrument_id,
                "status": "MATCH" if not mismatched else "MISMATCH",
                "trade_state": "OPEN" if current is not None else "NO_OPEN_TRADE",
                "current_trade_id": current.get("trade_id") if current else None,
                "persisted_trade_id": persisted.get("trade_id") if persisted else None,
                "current_strategy_id": current.get("strategy_id") if current else None,
                "persisted_strategy_id": persisted.get("strategy_id") if persisted else None,
                "mismatched_fields": mismatched,
                "total_bars": int(state.get("total_bars", 0)),
                "last_candle_id": state.get("last_candle_id"),
                "comparison_scope": "PER_INSTRUMENT_LAST_COMMITTED_LIFECYCLE_TRADE_CHECKPOINT",
            }

    def lifecycle_resolution_state(self):
        """Return detached account/Trade state for a halted-candle no-effect check."""
        from dataclasses import asdict

        with self._account_checkpoint_lock:
            if self.retired or self._paper_lifecycle is None:
                raise RuntimeError("active PAPER runtime is unavailable for resolution")
            return {
                "account": asdict(self._engine._account.state),
                "trade": self._engine._simulator.export_trade_state(),
            }

    @property
    def processed_closed_candles(self):
        """Return detached recent successfully processed closed candles."""
        lock = getattr(self, "_processed_closed_candles_lock", None)
        history = getattr(self, "_processed_closed_candles", ())
        if lock is None:
            return tuple(dict(row) for row in history)
        with lock:
            return tuple(dict(row) for row in history)

    # --------------------------------------------------

    def retire(self):
        """Halt candle intake. The ledger stays queryable so
        analytics can still read every retired instrument's
        trades; the subscription was already dropped by the
        manager's universe diff."""
        # Serialize retirement with process_closed_candle so the lifecycle
        # writer cannot be closed halfway through a supported candle write.
        with self._account_checkpoint_lock:
            if self.retired:
                return
            self.retired = True
            if self._paper_lifecycle is not None:
                try:
                    self._lifecycle_read_snapshot = PaperLifecycleStoreReadView(
                        self._paper_lifecycle._store
                    )
                except Exception:
                    # An unresolved record deliberately has no normal restored
                    # state view. Shutdown still has to release the writer lease.
                    self._lifecycle_read_snapshot = None
                finally:
                    self._paper_lifecycle.close()

    # --------------------------------------------------

    @property
    def paper_lifecycle(self):
        """Expose persisted state reads without exposing coordinator writes."""
        lifecycle = self._paper_lifecycle
        if lifecycle is None:
            return self._lifecycle_read_snapshot
        if self.retired:
            return self._lifecycle_read_snapshot
        return PaperLifecycleStoreReadView(lifecycle._store)

    def paper_lifecycle_diagnostics(self):
        """Detached diagnostics for the authenticated read-only workstation."""
        lifecycle = self._paper_lifecycle
        if lifecycle is None:
            return {"availability": "UNAVAILABLE",
                    "reason": "lifecycle store is not attached"}
        return lifecycle.monitoring_diagnostics()

    @property
    def ledger(self):
        """Return a detached registry snapshot for reporting callers.

        Mutations to this copy never publish into the authoritative PAPER
        ledger. The detached registry retains its existing shape for report
        consumers and legacy fixtures.
        """
        snapshot = TradeRegistry()
        for trade in self._engine._registry.all():
            snapshot.add(deepcopy(trade))
        return snapshot

    @property
    def current_trade(self):
        """Return a detached snapshot of the open Trade, if any."""
        trade = self._engine.current_trade
        return deepcopy(trade) if trade is not None else None

    @property
    def account(self):
        """Return a detached account snapshot for read-only reporting."""
        return deepcopy(self._engine.account)

    @property
    def executed_intents(self):

        return tuple(deepcopy(self._engine.placed))

    @property
    def processed_bars(self):

        return self._engine.processed_bars

    # --------------------------------------------------

    def report(self):
        """Canonical per-instrument performance report (Phase 9P-c).

        Returns the SHARED PerformanceReport over this runtime's
        completed (status == "CLOSED") trades. PURE delegation to
        PerformanceAnalytics -- the single canonical PF/expectancy
        calculation -- this runtime never recomputes any metric, so
        the report can never disagree with the backtest / validation
        surfaces. On-demand only: not called in the candle path, so
        it never blocks the event loop. Deterministic for the same
        completed-trade state.

        Account stays a counter-only state holder; no report metric
        is copied into AccountState (no second analytics surface).
        """

        return PerformanceAnalytics.analyze(self.account, self.ledger)

    # --------------------------------------------------

    def state(self):
        """Observable runtime snapshot for the orchestrator /
        analytics. Live subscription state is owned by the
        manager and merged by the engine's statuses()."""

        account = self.account
        account_state = account.state
        metadata = getattr(self.instrument, "metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        return {
            "symbol": self.symbol,
            "exchange": getattr(self.instrument, "exchange", "") or "",
            "instrument_id": (
                getattr(self.instrument, "instrument_id", "") or ""
            ),
            "product_type": str(
                getattr(self.instrument, "product_type", "") or "UNKNOWN"
            ),
            "provider_product_id": (
                str(metadata.get("provider_product_id"))
                if metadata.get("provider_product_id") is not None else None
            ),
            "provider_product_type": (
                str(metadata.get("provider_product_type") or "") or None
            ),
            "provider_product_state": (
                str(metadata.get("provider_product_state") or "") or None
            ),
            "provider_trading_status": (
                str(metadata.get("provider_trading_status") or "") or None
            ),
            "contract_terms_verified": (
                metadata.get("contract_terms_verified") is True
            ),
            "paper_position_quote_status": getattr(
                getattr(self, "_paper_lifecycle", None), "position_quote_status", "UNAVAILABLE"
            ),
            "paper_position_quote_observed_us": getattr(
                getattr(self, "_paper_lifecycle", None), "position_quote_observed_us", None
            ),
            "paper_cost_profile_name": getattr(
                getattr(self, "_paper_lifecycle", None), "cost_profile_name", "UNAVAILABLE"
            ),
            "paper_margin_status": (
                "NO_OPEN_POSITION" if self.current_trade is None else
                "MODELED_LEVERAGE_MARGIN" if account_state.used_margin > 0 else
                "LEGACY_MARGIN_UNAVAILABLE"
            ),
            "retired": self.retired,
            "market_data_gate_enabled": self.market_data_max_age_seconds is not None,
            "rejected_market_data_candles": self.rejected_market_data_candles,
            "processed_bars": self.processed_bars,
            "open_position": self.current_trade is not None,
            "trades": self.ledger.count(),
            "starting_balance": account_state.starting_balance,
            "starting_balance_explicit": self.starting_balance_explicit,
            "strategy_processing_blocked_for_starting_capital": (
                self.local_starting_capital_required
                and not self.starting_balance_explicit
                and self.current_trade is None
            ),
            "balance": account.balance,
            "equity": account.equity,
            "free_margin": account_state.free_margin,
            "used_margin": account_state.used_margin,
            "realized_pnl": account_state.realized_pnl,
            "unrealized_pnl": account_state.unrealized_pnl,
        }

"""Detached read views for PAPER-owned mutable execution objects.

These views preserve the existing read shape without exposing authoritative
Trade or registry objects. They are not substitutes for lifecycle mutation
capabilities or a process security boundary.
"""

from copy import deepcopy
import json
from types import MappingProxyType

from core.backtesting.trade_registry import TradeRegistry


def trade_registry_snapshot(registry):
    snapshot = TradeRegistry()
    for trade in registry.all():
        snapshot.add(deepcopy(trade))
    return snapshot


class PaperSimulatorReadView:
    """Read-only surface whose Trade values are detached copies."""

    __slots__ = ("current_trade", "registry", "tick_size", "gap_fill_mode")

    def __init__(self, simulator):
        trade = getattr(simulator, "current_trade", None)
        self.current_trade = deepcopy(trade) if trade is not None else None
        self.registry = trade_registry_snapshot(simulator.registry)
        self.tick_size = getattr(simulator, "tick_size", None)
        self.gap_fill_mode = getattr(simulator, "gap_fill_mode", None)


class PaperBrokerReadView:
    """Detached BrokerEngine result view with no execution methods or handles."""

    __slots__ = (
        "dry_run", "current_trade", "registry", "simulator", "account",
        "placed", "processed_bars",
    )

    def __init__(self, engine):
        self.dry_run = bool(engine.dry_run)
        trade = engine.current_trade
        self.current_trade = deepcopy(trade) if trade is not None else None
        self.registry = trade_registry_snapshot(engine._registry)
        self.simulator = PaperSimulatorReadView(engine._simulator)
        self.account = deepcopy(engine.account)
        self.placed = tuple(deepcopy(engine.placed))
        self.processed_bars = int(engine.processed_bars)


class PaperPipelineReadView:
    """Identity-only pipeline view; never exposes world, simulator or bus."""

    __slots__ = ("symbol", "exchange", "instrument_id", "timeframe", "strategy_id")

    def __init__(self, pipeline):
        instrument = getattr(pipeline, "instrument", None)
        context = getattr(pipeline, "context", None)
        market = getattr(context, "market", None)
        self.symbol = str(getattr(instrument, "symbol", "") or
                          getattr(market, "symbol", "") or "")
        self.exchange = str(getattr(instrument, "exchange", "") or
                            getattr(market, "exchange", "") or "")
        self.instrument_id = str(getattr(instrument, "instrument_id", "") or
                                 getattr(market, "instrument_id", "") or "")
        self.timeframe = str(getattr(pipeline, "timeframe", "") or
                             getattr(market, "timeframe", "") or "")
        self.strategy_id = str(getattr(pipeline, "strategy_id", "") or
                               getattr(context, "strategy_id", "") or "")


class BrokerPipelineReadView:
    """Read-only summary of a BrokerEngine pipeline, without context/world."""

    __slots__ = ("strategy_id", "symbol", "timeframe")

    def __init__(self, pipeline):
        context = getattr(pipeline, "context", None)
        market = getattr(context, "market", None)
        self.strategy_id = str(getattr(context, "strategy_id", "") or "")
        self.symbol = str(getattr(market, "symbol", "") or "")
        self.timeframe = str(getattr(market, "timeframe", "") or "")


class PipelineRegistryReadView:
    """Snapshot registry surface that cannot return owned pipeline objects."""

    __slots__ = ("_active", "_retired", "keys", "count")

    def __init__(self, registry):
        active = {key: PaperPipelineReadView(value)
                  for key, value in registry._pipelines.items()}
        retired = {key: PaperPipelineReadView(value)
                   for key, value in registry._retired.items()}
        self._active = MappingProxyType(active)
        self._retired = MappingProxyType(retired)
        self.keys = tuple(sorted(active))
        self.count = len(active)

    @property
    def pipelines(self):
        return self._active

    @property
    def retired_pipelines(self):
        return self._retired

    def get(self, key, default=None):
        return self._active.get(key, default)

    def get_retired(self, key, default=None):
        return self._retired.get(key, default)


class PaperRuntimeReadView:
    """Detached runtime observability without candle or shutdown controls."""

    __slots__ = (
        "key", "symbol", "exchange", "instrument_id", "retired",
        "current_trade", "ledger", "account", "processed_bars",
        "market_data_gate_enabled", "rejected_market_data_candles",
        "product_type", "provider_product_id", "provider_product_type",
        "provider_product_state", "provider_trading_status",
        "contract_terms_verified",
    )

    def __init__(self, runtime):
        self.key = tuple(runtime.key)
        self.symbol = str(runtime.symbol)
        self.exchange = str(getattr(runtime.instrument, "exchange", "") or "")
        self.instrument_id = str(getattr(runtime.instrument, "instrument_id", "") or "")
        self.product_type = str(getattr(runtime.instrument, "product_type", "") or "UNKNOWN")
        metadata = getattr(runtime.instrument, "metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        self.provider_product_id = str(metadata.get("provider_product_id") or "")
        self.provider_product_type = str(metadata.get("provider_product_type") or "")
        self.provider_product_state = str(metadata.get("provider_product_state") or "")
        self.provider_trading_status = str(metadata.get("provider_trading_status") or "")
        self.contract_terms_verified = metadata.get("contract_terms_verified") is True
        self.retired = bool(runtime.retired)
        trade = runtime.current_trade
        self.current_trade = deepcopy(trade) if trade is not None else None
        self.ledger = trade_registry_snapshot(runtime.ledger)
        self.account = deepcopy(runtime.account)
        self.processed_bars = int(runtime.processed_bars)
        self.market_data_gate_enabled = runtime.market_data_max_age_seconds is not None
        self.rejected_market_data_candles = int(runtime.rejected_market_data_candles)

    def state(self):
        account = getattr(self.account, "state", self.account)
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "instrument_id": self.instrument_id,
            "product_type": self.product_type,
            "provider_product_id": self.provider_product_id or None,
            "provider_product_type": self.provider_product_type or None,
            "provider_product_state": self.provider_product_state or None,
            "provider_trading_status": self.provider_trading_status or None,
            "contract_terms_verified": self.contract_terms_verified,
            "retired": self.retired,
            "market_data_gate_enabled": self.market_data_gate_enabled,
            "rejected_market_data_candles": self.rejected_market_data_candles,
            "processed_bars": self.processed_bars,
            "open_position": self.current_trade is not None,
            "trades": self.ledger.count(),
            "balance": getattr(account, "balance", 0.0),
        }


class PaperLifecycleStoreReadView:
    """Read-only lifecycle snapshot access; exposes no write/lease methods."""

    __slots__ = ("path", "_state_json", "_account_ledger_json")

    def __init__(self, store):
        self.path = store.path
        state = store.load_state()
        self._state_json = (None if state is None else
                            json.dumps(state, sort_keys=True, separators=(",", ":")))
        ledger = store.account_ledger_snapshot()
        self._account_ledger_json = json.dumps(
            ledger, sort_keys=True, separators=(",", ":")
        )

    def load_state(self):
        return None if self._state_json is None else json.loads(self._state_json)

    def account_ledger_snapshot(self):
        """Return the detached ledger captured when this read view was built."""
        return json.loads(self._account_ledger_json)

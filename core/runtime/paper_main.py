"""
====================================================

QuantEngine

Paper Main (Phase 9P-a)

The canonical PAPER-mode startup bridge between the CLI
entry point (main.py) and the Phase 6E RealTimeEngine
multi-symbol runtime. Before this module existed, main.py
drove only the LEGACY single-symbol PaperTradingEngine /
websocket_client path -- the multi-symbol runtime was
never reachable from the entry point. This bridge closes
that integration gap.

    build_paper_engine(...)  -> assembled RealTimeEngine
    tick(engine, ...)        -> one non-blocking poll step
    run_paper_forever(...)   -> blocking poll loop (main.py)

Design principles (inherited from the 6E orchestrator):

  * canonical runtime -- the SAME RealTimeEngine ->
    PipelineRegistry -> PaperRuntime -> BrokerEngine
    (dry_run) stack that the runtime integration tests
    exercise. No strategy / risk / execution logic is
    re-implemented here.
  * injectable by construction -- every collaborator
    (universe_manager, transport_factory, world_factory,
    clock) is a parameter, so offline tests can drive the
    exact same build path with a fake snapshot universe,
    fake transport and a scripted world. main.py uses the
    production defaults.
  * explicit-symbol universe default -- in the absence of
    live liquidity/history providers (which do not yet
    exist), the manager derives the eligible cut from
    settings.SYMBOLS (UNIVERSE="explicit"), mirroring the
    repository's existing explicit-universe precedent
    (core.market_registry builds one Market per SYMBOLS
    entry). Discovery is a no-op; the engine's
    RefreshScheduler still re-polls the shared manager on
    cadence.
  * paper-only by construction -- every runtime runs the
    BrokerEngine with dry_run=True through the
    PaperExecutionAdapter; zero exchange writes. No
    strategy is ever auto-promoted.
====================================================
"""

import logging
import json
import math
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from config import risk_settings
from config.settings import settings

from core.registry.instrument import Instrument
from core.registry.product_types import PRODUCT_STATE_ELIGIBLE
from core.universe.market_universe import MarketUniverse
from core.universe.universe_policy import UniversePolicy
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID

log = logging.getLogger(__name__)


class ContractUnavailableError(RuntimeError):
    """Verified contract metadata is unavailable for a symbol.

    Raised ONLY in strict-contract mode (see
    ``ExplicitSymbolUniverseManager(strict_contracts=True)`` or
    ``QE_REQUIRE_VERIFIED_CONTRACTS``): unknown contract metadata
    fails closed instead of fabricating SPOT economics for an
    arbitrary symbol.
    """


# =====================================================
# Provider-backed universe thresholds (Phase 9P-d)
# =====================================================


def _configured_float(raw):
    """Parse an operator threshold env value.

    '' / None / whitespace -> None (unconfigured, no numeric
    bound). Any non-empty value must parse to a float else the
    config is INVALID -> raise (fail fast, never silently run
    with a wrong bound)."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = float(text)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Invalid MIN_QUOTE_VOLUME_24H threshold: {!r}".format(raw)
        ) from error
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(
            "Invalid MIN_QUOTE_VOLUME_24H threshold: {!r}".format(raw)
        )
    return value


def _configured_int(raw):
    """Same semantics for the integer history-bar threshold."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(text)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Invalid MIN_HISTORY_BARS threshold: {!r}".format(raw)
        ) from error


def provider_policy():
    """The UniversePolicy for the provider-backed universe, built
    from the Phase 9P-d operator thresholds (settings).

    An unconfigured liquidity threshold still REQUIRES a measured
    volume (the gate denies None); a configured value adds the >=
    bound. `requires_history` is driven by whether the operator set
    MIN_HISTORY_BARS."""
    return UniversePolicy(
        min_quote_volume_24h=_configured_float(
            settings.MIN_QUOTE_VOLUME_24H
        ),
        min_history_bars=_configured_int(
            settings.MIN_HISTORY_BARS
        ),
    )


def build_provider_universe_manager(
    registry=None,
    policy=None,
    liquidity_provider=None,
    history_provider=None,
    timeframe="1m",
):
    """Assemble a canonical Phase 6B UniverseManager backed by the
    real Delta liquidity + history providers (Phase 9P-d).

    This is the provider FEEDING the existing cascade, not a
    second universe manager: the canonical UniverseManager +
    InstrumentRegistry + eligibility pipeline decides the eligible
    cut from REAL provider data. Discovery still populates the
    registry via refresh_discovery(); build_universe() runs the
    gate cascade with quote_volume_24h + history_bars from the
    providers.

    Every collaborator is injectable so offline tests exercise the
    exact same path with fake providers and zero network. When no
    providers are supplied the real Delta-backed ones are used.

    timeframe: the DEFAULT trade timeframe the manager passes to
    the history provider on every build (1m unless overridden by
    the caller's build_universe(timeframe=...)).
    """
    from core.registry.instrument_registry import InstrumentRegistry
    from core.universe.liquidity_provider import DeltaLiquidityProvider
    from core.universe.history_provider import DeltaHistoryProvider
    from core.universe.universe_manager import UniverseManager

    effective_policy = (
        policy if policy is not None else provider_policy()
    )

    provider_registry = (
        registry if registry is not None else InstrumentRegistry()
    )

    liquidity = (
        liquidity_provider
        if liquidity_provider is not None
        else DeltaLiquidityProvider()
    )
    history = (
        history_provider
        if history_provider is not None
        else DeltaHistoryProvider(
            lookback_days=settings.PROVIDER_HISTORY_LOOKBACK_DAYS,
        )
    )

    return UniverseManager(
        registry=provider_registry,
        policy=effective_policy,
        liquidity_provider=liquidity,
        history_provider=history,
    ), provider_registry, liquidity, history


# =====================================================
# Explicit-symbol universe manager (6B duck)
# =====================================================


class ExplicitSymbolUniverseManager:
    """A phase-6B-compatible universe manager whose eligible
    cut is the explicit SYMBOLS list.

    Exposes exactly the two methods the RefreshScheduler /
    RealTimeEngine consume:

        refresh_discovery(client=None, normalizer=None)
        build_universe(timeframe="1m") -> MarketUniverse

    Discovery is a deliberate no-op: the eligible cut is
    declared by configuration, not discovered (UNIVERSE=
    "explicit"). The engine still drives this manager's
    build_universe through the RefreshScheduler on cadence,
    exactly as it would a full discovery-backed manager.
    """

    def __init__(self, symbols=None, timeframe="1m",
                 strict_contracts=None):

        raw = list(symbols if symbols is not None else settings.SYMBOLS)

        # Phase-13 fail-closed contract policy (§14 Option B):
        # None (default) reads QE_REQUIRE_VERIFIED_CONTRACTS, so
        # the default path preserves the explicitly synthetic
        # fallback (labeled, never derivative-realistic) while an
        # operator can require verified contracts and fail closed
        # on unknown metadata instead of fabricating it. Provider
        # discovery (§14 Option A) remains future work.
        if strict_contracts is None:
            strict_contracts = (
                os.getenv("QE_REQUIRE_VERIFIED_CONTRACTS", "")
                or "").strip().lower() in ("1", "true", "yes", "on")
        self.strict_contracts = bool(strict_contracts)

        self.instruments = [
            _eligible_instrument(symbol,
                                 strict=self.strict_contracts)
            for symbol in raw
            if symbol and str(symbol).strip()
        ]

        self.timeframe = timeframe or settings.TIMEFRAME

        self.discovery_attempts = 0

    # -------------------------------------------------

    def refresh_discovery(self, client=None, normalizer=None):
        """Explicit universe: nothing to discover. Records the
        pass (observable) and returns the catalog size."""

        self.discovery_attempts += 1

        return {
            "explicit": True,
            "instruments": len(self.instruments),
        }

    def build_universe(self, timeframe="1m"):
        """The ELIGIBLE cut as a MarketUniverse snapshot."""
        return MarketUniverse(
            policy=UniversePolicy(),
            instruments=self.instruments,
            timeframe=timeframe or self.timeframe,
            captured_at=time.time(),
        )


class PublicCatalogSymbolUniverseManager:
    """Resolve a local REST profile's symbols against Delta's public catalog.

    This is a read-only identity improvement for the local PAPER workstation.
    Provider product identity/type is retained as reported metadata, while the
    legacy symbol-based ``instrument_id`` stays stable so existing per-symbol
    lifecycle-store paths are not silently abandoned. Provider contract fields
    are deliberately NOT promoted to ``verified_*`` facts; the normal PAPER
    contract gate therefore continues to block new entries.
    """

    def __init__(self, symbols=None, timeframe="1m", *, product_loader=None,
                 normalizer=None, clock=None, catalog_cache_seconds=300.0, region="GLOBAL"):
        raw = list(symbols if symbols is not None else settings.SYMBOLS)
        self.symbols = tuple(dict.fromkeys(
            str(symbol).strip().upper() for symbol in raw
            if isinstance(symbol, str) and symbol.strip()
        ))
        self.timeframe = timeframe or settings.TIMEFRAME
        if region not in ("GLOBAL", "INDIA"):
            raise ValueError("unsupported public product region")
        self.region = region
        self._product_loader = product_loader or (lambda client=None: _load_public_delta_products(client, region=region))
        if normalizer is None:
            from data.delta.product_normalizer import DeltaProductNormalizer
            normalizer = DeltaProductNormalizer()
        self._normalizer = normalizer
        self._clock = clock or time.monotonic
        self._catalog_cache_seconds = max(0.0, float(catalog_cache_seconds))
        self._catalog_expires_at = 0.0
        self._catalog_loaded = False
        self.instruments = []
        self.reasons = {symbol: "PUBLIC_PRODUCT_CATALOG_NOT_LOADED"
                        for symbol in self.symbols}

    def refresh_discovery(self, client=None, normalizer=None):
        """Load/refresh public product identity without venue credentials."""
        now = self._clock()
        if self._catalog_loaded and now < self._catalog_expires_at:
            return {"public_catalog": True, "cached": True,
                    "instruments": len(self.instruments)}
        try:
            rows = self._product_loader(client) if client is not None else self._product_loader()
            if not isinstance(rows, list):
                raise ValueError("public product catalog rows are invalid")
            from core.paper_trading.verified_contract_terms import (
                load_contract_terms, verified_linear_terms,
            )
            try:
                declarations = load_contract_terms()
            except (OSError, ValueError, TypeError):
                declarations = []
            by_symbol = {}
            duplicates = set()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                symbol = row.get("symbol")
                product_id = row.get("id")
                if (not isinstance(symbol, str) or not symbol.strip()
                        or isinstance(product_id, bool)
                        or not isinstance(product_id, int) or product_id <= 0):
                    continue
                key = symbol.strip().upper()
                if key in by_symbol:
                    duplicates.add(key)
                else:
                    by_symbol[key] = row
            selected = []
            reasons = {}
            chosen_normalizer = normalizer or self._normalizer
            for symbol in self.symbols:
                if symbol in duplicates:
                    reasons[symbol] = "PUBLIC_PRODUCT_SYMBOL_AMBIGUOUS"
                    continue
                row = by_symbol.get(symbol)
                if row is None:
                    reasons[symbol] = "PUBLIC_PRODUCT_NOT_FOUND"
                    continue
                state = str(row.get("state") or "").strip().lower()
                trading_status = str(row.get("trading_status") or "").strip().lower()
                if state != "live" or trading_status != "operational":
                    reasons[symbol] = "PUBLIC_PRODUCT_NOT_LIVE_AND_OPERATIONAL"
                    continue
                instrument = chosen_normalizer.normalize(row)
                if str(getattr(instrument, "product_type", "")).upper() != "PERPETUAL":
                    reasons[symbol] = "PUBLIC_PRODUCT_TYPE_NOT_SUPPORTED_BY_PROFILE"
                    continue
                # Delta's public /v2/products catalog reports contract_value,
                # which is the contract multiplier, not the order quantity
                # increment. This endpoint currently does not expose a
                # verified quantity_step. Do not let the generic normalizer's
                # legacy contract_value fallback masquerade as executable
                # sizing precision in the local PAPER runtime.
                instrument.quantity_step = 0.0
                # Keep the existing runtime/store identity stable across this
                # integration. The exchange product ID is retained alongside
                # it as a provider reference, never as a verified contract.
                instrument.instrument_id = symbol
                instrument.state = PRODUCT_STATE_ELIGIBLE
                instrument.trading_enabled = True
                metadata = dict(instrument.metadata or {})
                metadata.update({
                    "provider_product_id": row["id"],
                    "provider_product_type": str(
                        row.get("contract_type") or row.get("product_type") or "UNKNOWN"
                    ),
                    "provider_product_state": state,
                    "provider_trading_status": trading_status,
                    "provider_catalog": "DELTA_PUBLIC_V2_PRODUCTS",
                    "provider_region": self.region,
                    "contract_terms_verified": False,
                    "provider_quantity_step_available": False,
                })
                terms = verified_linear_terms(row, declarations, region=self.region)
                if terms is not None:
                    metadata.update(terms)
                    instrument.quantity_step = float(terms["verified_contract_quantity_step"])
                    instrument.minimum_quantity = float(terms["verified_contract_minimum_quantity"])
                instrument.metadata = metadata
                selected.append(instrument)
                reasons[symbol] = ("PUBLIC_PRODUCT_AND_CONTRACT_TERMS_MATCHED" if terms else
                                   "PUBLIC_PRODUCT_IDENTITY_RESOLVED_CONTRACT_UNVERIFIED")
            self.instruments = selected
            self.reasons = reasons
            self._catalog_loaded = True
            self._catalog_expires_at = now + self._catalog_cache_seconds
            return {"public_catalog": True, "cached": False,
                    "instruments": len(selected), "reasons": dict(reasons)}
        except Exception as error:
            # Keep previously resolved identities available for ongoing
            # position management during a transient catalog outage. At cold
            # start there is no fallback: the universe remains empty. The
            # local verified-contract gate is independent and remains closed.
            if not self._catalog_loaded:
                self.instruments = []
                self.reasons = {symbol: "PUBLIC_PRODUCT_CATALOG_UNAVAILABLE"
                                for symbol in self.symbols}
            self._catalog_expires_at = 0.0
            log.warning("LOCAL_PUBLIC_PRODUCT_CATALOG_UNAVAILABLE error_type=%s",
                        type(error).__name__)
            return {"public_catalog": True, "cached": False,
                    "instruments": 0, "error_type": type(error).__name__}

    def build_universe(self, timeframe="1m"):
        return MarketUniverse(
            policy=UniversePolicy(),
            instruments=list(self.instruments),
            timeframe=timeframe or self.timeframe,
            captured_at=time.time(),
            reasons=dict(self.reasons),
        )


def _load_public_delta_products(client=None, *, region="GLOBAL"):
    """Fetch the public Delta product catalog with no credential headers."""
    if client is not None:
        if hasattr(client, "fetch"):
            return list(client.fetch())
        if hasattr(client, "get"):
            return _fetch_public_product_pages(client)
        raise TypeError("public product client is unsupported")
    from core.exchanges.delta.delta_rest import DeltaREST
    # This is a local workstation readiness dependency, not a trading path.
    # Bound each public catalog request so a stalled provider cannot hold
    # local PAPER startup for the REST client's longer general-purpose limit.
    if region not in ("GLOBAL", "INDIA"):
        raise ValueError("unsupported public product region")
    if region == "INDIA":
        rest = DeltaREST(max_retries=0, timeout=5, base_url="https://api.india.delta.exchange")
    else:
        rest = DeltaREST(max_retries=0, timeout=5)
    try:
        return _fetch_public_product_pages(rest, perpetuals_only=region == "INDIA")
    finally:
        rest.client.close()


def _fetch_public_product_pages(client, max_pages=20, *, perpetuals_only=False):
    """Fetch a bounded, cursor-paginated public product catalog."""
    products = []
    cursor = None
    for _ in range(max_pages):
        params = {"page_size": 100}
        if perpetuals_only:
            params.update(contract_types="perpetual_futures", states="live")
        if cursor:
            params["after"] = cursor
        payload = client.get("/v2/products", params=params)
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise ValueError("public product catalog response is invalid")
        rows = payload.get("result")
        if not isinstance(rows, list):
            raise ValueError("public product catalog rows are invalid")
        products.extend(rows)
        meta = payload.get("meta")
        next_cursor = meta.get("after") if isinstance(meta, dict) else None
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
            return products
        cursor = next_cursor
    raise ValueError("public product catalog exceeded pagination limit")


def _eligible_instrument(symbol, strict=False):
    """Build an ELIGIBLE Instrument record for one explicit
    symbol. String ids keep the canonical identity stable
    (exchange, instrument_id) across restarts; precision is
    the minimal printable contract so the eligibility gates
    pass. The explicit path is the documented fallback until
    live providers exist.

    SECOND-PASS FORENSIC WARNING (2026-09-22): this fallback
    FABRICATES contract metadata — ``product_type="SPOT"`` with
    fixed tick/quantity precision is assumed, never discovered
    from the venue.  It is SYNTHETIC metadata, unsafe for
    derivatives/options sizing, and explicitly tagged as such
    via ``metadata["synthetic_fallback"]``.  The verified
    contract factory (``contract_spec_from_instrument``) refuses
    it fail-closed (no verified_* evidence fields), which is
    the intended behavior until real provider discovery lands.
    Paper simulation on this path must never be presented as
    derivative-realistic.

    Phase-13 fail-closed policy: ``strict=True`` (or the
    ``QE_REQUIRE_VERIFIED_CONTRACTS`` environment gate via
    ``ExplicitSymbolUniverseManager``) raises
    ``ContractUnavailableError`` instead of fabricating — a
    derivative symbol with unavailable venue metadata yields
    explicit UNAVAILABLE, never misleading sizing."""

    if strict:
        raise ContractUnavailableError(
            "verified contract metadata is unavailable for "
            "symbol %r; refusing to fabricate SPOT economics "
            "(explicit-universe fallback disabled by strict "
            "contract policy)" % (symbol,))

    instrument = Instrument(
        instrument_id=symbol,
        symbol=symbol,
        exchange="DELTA",
        product_type="SPOT",
        underlying_asset=symbol,
        quote_asset="USDT",
        tick_size=0.01,
        quantity_step=0.001,
        minimum_quantity=0.001,
        trading_enabled=True,
        state=PRODUCT_STATE_ELIGIBLE,
        metadata={
            "synthetic_fallback": True,
            "synthetic_reason": "explicit-universe fallback; no venue "
                                "discovery; SPOT + precision assumed, "
                                "never verified",
        },
    )
    log.warning(
        "SYNTHETIC_INSTRUMENT symbol=%s product_type=SPOT assumed "
        "(unverified fallback; not derivative-realistic)",
        symbol,
    )
    return instrument


# =====================================================
# Builder
# =====================================================


def build_paper_engine(
    universe_manager=None,
    transport_factory=None,
    world_factory=None,
    clock=None,
    timeframe=None,
    strategy="",
    strategy_id=INSTITUTIONAL_PIPELINE_STRATEGY_ID,
    data_source=None,
    refresh_interval_seconds=60,
    starting_balance=None,
    journal=None,
    portfolio_manager=None,
    portfolio_state=None,
    universe_mode=None,
    registry=None,
    liquidity_provider=None,
    history_provider=None,
    lifecycle_store_dir=None,
    starting_balances_by_instrument_id=None,
    local_account_seed_profile_enabled=False,
):
    """Assemble the canonical multi-symbol Phase 6E
    RealTimeEngine in PAPER mode.

    Every collaborator is injectable so the offline tests
    drive this exact build path; main.py uses the defaults:

      * universe_manager -- default selected by universe_mode:
          "provider" -> a canonical Phase 6B UniverseManager fed
                        by the real Delta liquidity/history
                        providers (Phase 9P-d); the eligibility
                        cascade decides the eligible cut.
          anything else / None -> ExplicitSymbolUniverseManager
                        (UNIVERSE="explicit" fallback: the
                        eligible cut is settings.SYMBOLS).
      * transport_factory -- default fails closed and accepts no strategy
        candles. Explicit opt-ins may select the verified socket seam or
        the read-only public REST candle transport.
      * world_factory -- RealTimeEngine default
        (InstitutionalPipeline via default_world_factory)

    Provider-path injection (for offline tests): pass
    registry / liquidity_provider / history_provider to build
    the provider-backed manager without any network.

    Returns (engine, universe_manager) so the caller can
    inspect/`stop()` the engine.
    """

    effective_timeframe = timeframe or settings.TIMEFRAME

    effective_universe_mode = (
        universe_mode
        if universe_mode is not None
        else (getattr(settings, "UNIVERSE", "explicit") or "explicit")
    )

    manager = universe_manager
    if manager is None:
        india_public = (os.getenv("QE_PAPER_VERIFIED_INDIA_SOCKET", "")
                        .strip().lower() in ("1", "true", "yes", "on"))
        if effective_universe_mode == "provider":
            if india_public:
                raise ValueError("India public socket requires the local public product universe")
            manager, _registry, _liq, _hist = (
                build_provider_universe_manager(
                    registry=registry,
                    liquidity_provider=liquidity_provider,
                    history_provider=history_provider,
                    timeframe=effective_timeframe,
                )
            )
        elif india_public or (os.getenv("QE_PAPER_PUBLIC_PRODUCT_UNIVERSE", "")
                              .strip().lower() in ("1", "true", "yes", "on")):
            manager = PublicCatalogSymbolUniverseManager(
                timeframe=effective_timeframe,
                region="INDIA" if india_public else "GLOBAL",
            )
        else:
            manager = ExplicitSymbolUniverseManager(
                timeframe=effective_timeframe
            )

    effective_starting_balance = (
        starting_balance
        if starting_balance is not None
        else risk_settings.STARTING_BALANCE
    )

    local_account_seed_profile_enabled = (
        bool(local_account_seed_profile_enabled)
        or os.environ.get("QE_PAPER_STARTING_BALANCE_PROFILE_ENABLED", "")
        .strip().casefold() == "true"
    )
    if starting_balances_by_instrument_id is None:
        starting_balances_by_instrument_id = {}
        if local_account_seed_profile_enabled:
            try:
                raw_balances = json.loads(
                    os.environ.get("QE_PAPER_STARTING_BALANCES_JSON", "")
                )
                if not isinstance(raw_balances, dict):
                    raise ValueError("account seed profile must be an object")
                from core.local_paper_account_profile import _instrument_id
                for supplied_id, supplied_value in raw_balances.items():
                    instrument_id = _instrument_id(supplied_id)
                    if instrument_id != supplied_id or not isinstance(supplied_value, str):
                        raise ValueError("account seed profile entry is malformed")
                    try:
                        amount = Decimal(supplied_value)
                        numeric_amount = float(amount)
                    except (InvalidOperation, TypeError, ValueError, OverflowError) as exc:
                        raise ValueError("account seed profile amount is invalid") from exc
                    if (not amount.is_finite() or amount <= 0
                            or not math.isfinite(numeric_amount)
                            or numeric_amount <= 0):
                        raise ValueError("account seed profile amount is invalid")
                    starting_balances_by_instrument_id[instrument_id] = numeric_amount
            except Exception as exc:
                raise RuntimeError(
                    "local PAPER starting-capital profile is invalid; startup refused"
                ) from exc

    # Opt-in verified candle transports for the 6D seam. The default factory
    # remains fail-closed. The socket option retains its evidence gate; the
    # separate public REST option uses no exchange credentials. Both are
    # PAPER market-data paths and add no exchange order-write capability.
    paper_market_data_max_age_seconds = None
    paper_market_data_now_provider = None
    market_data_gate_required = False
    if transport_factory is None:
        verified_socket_enabled = (
            os.getenv("QE_PAPER_VERIFIED_TRANSPORT", "").strip().lower()
            in ("1", "true", "yes", "on")
        )
        verified_rest_enabled = (
            os.getenv("QE_PAPER_VERIFIED_REST_TRANSPORT", "").strip().lower()
            in ("1", "true", "yes", "on")
        )
        verified_india_enabled = (
            os.getenv("QE_PAPER_VERIFIED_INDIA_SOCKET", "").strip().lower()
            in ("1", "true", "yes", "on")
        )
        if sum((verified_socket_enabled, verified_rest_enabled, verified_india_enabled)) > 1:
            raise ValueError(
                "select only one verified PAPER market-data transport"
            )
        if verified_socket_enabled or verified_rest_enabled or verified_india_enabled:
            from core.exchanges.paper_data_gate_policy import (
                validate_paper_data_gate_config,
            )

            paper_market_data_now_provider = lambda: datetime.now(timezone.utc)
            try:
                paper_market_data_max_age_seconds = validate_paper_data_gate_config(
                    os.getenv("QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS"),
                    required=True,
                    now_provider=paper_market_data_now_provider,
                )
            except ValueError as error:
                raise ValueError(
                    "verified PAPER market-data transport requires an explicit, "
                    "finite QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS setting"
                ) from error
            market_data_gate_required = True
        if verified_india_enabled:
            from pathlib import Path
            from data.realtime.verified_india_candle_transport import (
                verified_india_candle_transport_factory,
            )

            evidence_dir = os.getenv("QE_PAPER_DELTA_INDIA_EVIDENCE_DIR", "").strip()
            if not evidence_dir:
                raise ValueError("India PAPER transport requires QE_PAPER_DELTA_INDIA_EVIDENCE_DIR")
            configured_data_dir = os.getenv("PAPER_MARKET_DATA_DIR", "").strip()
            if configured_data_dir:
                market_data_dir = Path(configured_data_dir).expanduser()
            elif lifecycle_store_dir is not None:
                market_data_dir = Path(lifecycle_store_dir) / "market-data"
            else:
                raise ValueError("India PAPER transport requires a market-data journal directory")
            transport_factory = verified_india_candle_transport_factory(
                resolution=effective_timeframe,
                evidence_dir=evidence_dir,
                data_dir=market_data_dir,
                max_age_seconds=paper_market_data_max_age_seconds,
            )
            log.info("PAPER Delta India public candle transport enabled")
        elif verified_rest_enabled:
            from pathlib import Path
            from data.realtime.verified_rest_candle_transport import (
                verified_rest_candle_transport_factory,
            )

            configured_data_dir = os.getenv("PAPER_MARKET_DATA_DIR", "").strip()
            if configured_data_dir:
                market_data_dir = Path(configured_data_dir).expanduser()
            elif lifecycle_store_dir is not None:
                market_data_dir = Path(lifecycle_store_dir) / "market-data"
            else:
                raise ValueError(
                    "verified REST transport requires PAPER_MARKET_DATA_DIR "
                    "or lifecycle_store_dir"
                )
            accumulation_store_path = None
            if lifecycle_store_dir is not None:
                lifecycle_path = Path(lifecycle_store_dir)
                app_root = (lifecycle_path.parent
                            if lifecycle_path.name.lower() == "paper-lifecycle"
                            else lifecycle_path)
                accumulation_store_path = (
                    app_root / "research" / "backtests"
                    / "accumulation-sessions.json"
                )
            transport_factory = verified_rest_candle_transport_factory(
                resolution=effective_timeframe,
                data_dir=market_data_dir,
                accumulation_store_path=accumulation_store_path,
            )
            log.warning(
                "PAPER verified public REST candle transport enabled; "
                "read-only market data only, opt-in via "
                "QE_PAPER_VERIFIED_REST_TRANSPORT"
            )
        elif verified_socket_enabled:
            from data.delta.verified_socket_transport import VerifiedSocketPump

            socket_symbols = list(
                getattr(manager, "symbols", None)
                or [getattr(item, "symbol", "")
                    for item in getattr(manager, "instruments", [])]
            )
            socket_symbols = [
                symbol for symbol in socket_symbols
                if isinstance(symbol, str) and symbol
            ]
            if not socket_symbols:
                raise ValueError(
                    "verified socket transport requires a non-empty symbol universe")

            def _verified_socket_factory():
                return VerifiedSocketPump(
                    socket_symbols, resolution=effective_timeframe)

            transport_factory = _verified_socket_factory
            log.info(
                "PAPER verified candle transport ENABLED "
                "(opt-in via QE_PAPER_VERIFIED_TRANSPORT)"
            )

    from core.runtime.realtime_engine import RealTimeEngine

    engine = RealTimeEngine(
        universe_manager=manager,
        world_factory=world_factory,
        transport_factory=transport_factory,
        clock=clock,
        timeframe=effective_timeframe,
        strategy=strategy,
        strategy_id=strategy_id,
        data_source=data_source,
        refresh_interval_seconds=refresh_interval_seconds,
        starting_balance=effective_starting_balance,
        portfolio_manager=portfolio_manager,
        portfolio_state=portfolio_state,
        journal=journal,
        market_data_max_age_seconds=paper_market_data_max_age_seconds,
        market_data_now_provider=paper_market_data_now_provider,
        market_data_gate_required=market_data_gate_required,
        lifecycle_store_dir=lifecycle_store_dir,
        starting_balances_by_instrument_id=starting_balances_by_instrument_id,
        local_account_seed_profile_enabled=local_account_seed_profile_enabled,
    )

    return engine, manager


# =====================================================
# Drive loops
# =====================================================


def tick(engine, client=None, normalizer=None):
    """One non-blocking poll step (refresh-if-due then drain
    the live subscriptions). Returns whatever the poll did
    not (None) so callers can loop."""

    engine.poll(client=client, normalizer=normalizer)


def run_paper_forever(
    engine,
    poll_interval_seconds=10.0,
    client=None,
    normalizer=None,
):
    """Blocking poll loop for main.py: refresh the universe
    on cadence and drain closed-candle subscriptions until
    interrupted. The engine's subscription workers reconnect
    independently; one failure never kills the loop."""

    try:

        while True:

            engine.poll(client=client, normalizer=normalizer)

            time.sleep(poll_interval_seconds)

    except KeyboardInterrupt:

        log.info("paper runtime interrupted")

    finally:

        engine.stop()

"""Separate loopback application API for authenticated workstation operations.

This API uses the local PAPER operator session authority, a default-deny
permission registry, read-only snapshots, and an explicitly authorized,
configuration-only strategy registration/policy path. It has no economic
mutation routes and does not reuse Control API or remote-gateway authorization.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from core.monitoring.workstation_permissions import (
    ALL_PERMISSIONS,
    FUTURE_ECONOMIC_PERMISSIONS,
    LOCAL_DEVELOPMENT_PERMISSIONS,
    LOCAL_MARKET_DATA_PERMISSIONS,
    LOCAL_PAPER_ACCOUNT_PERMISSIONS,
    LOCAL_RESEARCH_PERMISSIONS,
    ROLE_PERMISSIONS,
    permissions_for_source_role,
    permission_catalog,
    STRATEGY_CONFIGURATION_PERMISSION,
)


API_PREFIX = "/api/workstation/v1"
APPLICATION_API_PORT = 8789
MAX_REQUEST_BYTES = 4096
MAX_DATASET_IMPORT_REQUEST_BYTES = 64 * 1024 * 1024 + 65536
_ACTIVE = None
_ACTIVE_LOCK = threading.Lock()


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _request_id():
    return str(uuid4())


def _normalized_research_ranking_weights(weights):
    """Validate and normalize the four explicitly named research dimensions."""
    required = {"performance", "risk", "robustness", "reliability"}
    if not isinstance(weights, dict) or set(weights) != required:
        raise ValueError("all four research ranking weights are required")
    values = []
    for key in sorted(required):
        value = weights[key]
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("research ranking weights must be finite non-negative numbers")
        try:
            numeric = float(value)
        except (OverflowError, ValueError):
            raise ValueError("research ranking weights must be finite non-negative numbers")
        if not math.isfinite(numeric) or numeric < 0:
            raise ValueError("research ranking weights must be finite non-negative numbers")
        values.append((key, numeric))
    total = sum(value for _key, value in values)
    if not math.isfinite(total) or total <= 0:
        raise ValueError("research ranking weights must have a positive finite sum")
    return {key: value / total for key, value in values}


def _local_runtime_source_freshness():
    """Compare the active local PAPER launch with its current source files.

    This is diagnostic only. It does not reload modules or restart the engine.
    A missing or mismatched local instance record remains UNKNOWN.
    """
    root = Path(__file__).resolve().parents[2]
    local_app_data = str(os.environ.get("LOCALAPPDATA", "")).strip()
    if not local_app_data:
        return {"status": "UNKNOWN", "changed_files": [],
                "reason": "local_instance_metadata_unavailable"}
    instance_path = Path(local_app_data) / "QuantEngine" / "local-platform" / "instance.json"
    try:
        if instance_path.is_symlink() or (hasattr(instance_path, "is_junction")
                                          and instance_path.is_junction()):
            raise ValueError("instance_record_is_reparse_point")
        record = json.loads(instance_path.read_text(encoding="utf-8"))
        started_at = record.get("started_at_unix") if isinstance(record, dict) else None
        recorded_root = record.get("repo_root") if isinstance(record, dict) else None
        pid = record.get("pid") if isinstance(record, dict) else None
        if (isinstance(started_at, bool) or not isinstance(started_at, (int, float))
                or not math.isfinite(started_at) or started_at <= 0
                or started_at > time.time() + 60.0
                or isinstance(pid, bool) or pid != os.getpid()
                or not isinstance(recorded_root, str)
                or Path(recorded_root).resolve(strict=True) != root):
            raise ValueError("instance_record_does_not_match_runtime")
    except Exception as exc:
        return {"status": "UNKNOWN", "changed_files": [],
                "reason": type(exc).__name__}

    source_files = (
        "start_quantengine.ps1",
        "scripts/run_local_paper.py",
        "main.py",
        "config/settings.py",
        "core/local_platform_control.py",
        "core/local_platform_backup.py",
        "core/local_market_data_profile.py",
        "core/local_paper_account_profile.py",
        "core/runtime/paper_main.py",
        "core/runtime/paper_runtime.py",
        "core/monitoring/service.py",
        "core/monitoring/paper_workstation.py",
        "core/monitoring/workstation_application_api.py",
        "core/monitoring/research_backtest_service.py",
        "core/monitoring/dashboard.html",
        "core/research/discovery/campaign_registry.py",
        "core/research/discovery/candidate_space.py",
        "core/research/evaluation/ranking.py",
        "core/paper_trading/operator_auth.py",
        "core/paper_trading/operator_acl.py",
        "core/paper_trading/paper_trading_engine.py",
        "core/paper_trading/paper_lifecycle_store.py",
        "core/risk/costs.py",
        "core/risk/trading_policy.py",
        "core/risk/risk_engine.py",
        "backtesting/backtester.py",
    )
    changed = []
    missing = []
    for relative in source_files:
        source = root / relative
        try:
            if source.stat().st_mtime > float(started_at) + 2.0:
                changed.append(relative)
        except OSError:
            missing.append(relative)
    if missing:
        return {"status": "UNKNOWN", "changed_files": changed[:32],
                "missing_files": missing[:32],
                "reason": "source_inventory_incomplete"}
    return {
        "status": "RESTART_REQUIRED" if changed else "CURRENT",
        "changed_files": changed[:32],
        "started_at": record.get("started_at_utc"),
        "reason": "source_newer_than_process" if changed else "no_newer_source_mtime_detected",
    }


def _section(snapshot, key):
    workspaces = snapshot.get("workspaces", {}) if isinstance(snapshot, dict) else {}
    value = workspaces.get(key)
    if isinstance(value, dict):
        return value
    return {
        "availability": "UNAVAILABLE",
        "observed_at": snapshot.get("observed_at") if isinstance(snapshot, dict) else None,
        "source": "workstation read model",
        "reason": "source_unavailable",
        "data": None,
    }


_SECTION_PERMISSIONS = {
    "health": "system.read",
    "runtime": "system.read",
    "data": "market_data.read",
    "market_intelligence": "market_data.read",
    "strategies": "strategies.read",
    "signals": "strategies.read",
    "research": "research.read",
    "trades": "performance.read",
    "risk": "risk.read",
    "positions": "paper_lifecycle.read",
    "orders": "paper_lifecycle.read",
    "lifecycle": "paper_lifecycle.read",
    "audit": "audit.read",
    "operations": "operations.read",
    "capabilities": "capabilities.read",
}


_ROUTES = {
    "/status": ("system.read", ("health", "runtime")),
    "/market-data": ("market_data.read", ("data",)),
    "/market-data/products": ("market_data.read", ("data",)),
    "/instruments": ("instruments.read", ("data",)),
    "/strategies": ("strategies.read", ("strategies",)),
    "/signals": ("strategies.read", ("signals",)),
    "/strategies/configuration": (STRATEGY_CONFIGURATION_PERMISSION, ("strategies",)),
    "/research/archive": ("research.read", ("research",)),
    "/performance": ("performance.read", ("trades",)),
    "/risk": ("risk.read", ("risk",)),
    "/paper/account": ("paper_account.read", ("risk",)),
    "/paper/lifecycle": ("paper_lifecycle.read", ("positions", "orders", "lifecycle")),
    "/audit": ("audit.read", ("audit",)),
    "/operations": ("operations.read", ("operations",)),
    "/capabilities": ("capabilities.read", ("capabilities",)),
    "/security": ("security.read", ()),
}

_STRATEGY_CONFIGURATION_POST_ROUTES = frozenset({
    "/strategies/builtin/register",
    "/strategies/policy",
    "/strategies/evaluation",
})

_LOCAL_EXCHANGE_POST_ROUTES = frozenset({
    "/exchanges/delta/credentials/save",
    "/exchanges/delta/credentials/delete",
    "/exchanges/delta/credentials/test",
    "/exchanges/delta/account/read",
    "/exchanges/delta/public-test",
})

_RESEARCH_BACKTEST_POST_ROUTES = frozenset({
    "/research/backtests", "/research/backtests/cancel", "/research/backtests/retry", "/research/backtests/reproduce",
})
_RESEARCH_CAMPAIGN_POST_ROUTES = frozenset({
    "/research/campaigns", "/research/campaigns/run",
    "/research/campaigns/report", "/research/campaigns/advisory",
    "/research/campaigns/interpret", "/research/candidates/save",
    "/research/candidates/validation-version",
    "/research/candidates/holdout",
    "/research/candidates/validation-suite",
    "/research/ranking",
})
_RESEARCH_OPPORTUNITY_POST_ROUTES = frozenset({
    "/research/opportunities", "/research/opportunities/from-backtest",
})
_RESEARCH_CONFIGURATION_POST_ROUTES = frozenset({
    "/research/configurations", "/research/configurations/delete",
})
_RESEARCH_DATASET_POST_ROUTES = frozenset({"/research/datasets", "/research/datasets/archive"})
_RESEARCH_RUNTIME_ADMISSION_POST_ROUTES = frozenset({
    "/research/runtime-admissions/assess",
    "/research/runtime-admissions/bind",
    "/research/runtime-admissions/revoke",
    "/research/accumulation/reconcile",
    "/research/admission/live-preview",
})
_AI_OPERATOR_POST_ROUTES = frozenset({"/research/ai/tasks", "/research/ai/tasks/cancel"})
_DISCOVERY_POST_ROUTES = frozenset({
    "/research/discovery/start", "/research/discovery/cancel",
    "/research/discovery/reconcile",
})
_RESEARCH_EXPIRY_SQUEEZE_POST_ROUTES = frozenset({
    "/research/expiry-squeeze/journals",
    "/research/expiry-squeeze/evaluate",
    "/research/expiry-squeeze/labels",
    "/research/expiry-squeeze/recorder/start",
    "/research/expiry-squeeze/recorder/stop",
})
_LOCAL_MARKET_DATA_POST_ROUTES = frozenset({
    "/market-data/profile",
    "/market-data/public-candle-check",
})
_LOCAL_PAPER_ACCOUNT_POST_ROUTES = frozenset({
    "/paper/account/starting-capital",
})
_PAPER_LIFECYCLE_RESOLUTION_POST_ROUTES = frozenset({
    "/paper/lifecycle/resolve",
})


def _delta_public_product_catalog(region="GLOBAL"):
    """Fetch a bounded public Delta Global product catalog without credentials.

    The response is intentionally a selection catalog only. In particular,
    it does not add ``verified_*`` contract metadata and cannot satisfy the
    PAPER contract gate.
    """
    from core.exchanges.delta.delta_rest import DeltaREST

    if region not in ("GLOBAL", "INDIA"):
        raise ValueError("unsupported public product region")
    rest = (DeltaREST(max_retries=0, base_url="https://api.india.delta.exchange")
            if region == "INDIA" else DeltaREST(max_retries=0))
    try:
        products = []
        cursor = None
        for _page in range(20):
            params = {"page_size": 100}
            if region == "INDIA":
                params.update(contract_types="perpetual_futures", states="live")
            if cursor:
                params["after"] = cursor
            payload = rest.get("/v2/products", params=params)
            if not isinstance(payload, dict) or payload.get("success") is not True:
                raise ValueError("public product catalog response is invalid")
            rows = payload.get("result")
            if not isinstance(rows, list):
                raise ValueError("public product catalog rows are invalid")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                symbol = row.get("symbol")
                product_id = row.get("id")
                if (not isinstance(symbol, str)
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,32}", symbol)
                        or isinstance(product_id, bool)
                        or not isinstance(product_id, int)
                        or product_id <= 0):
                    continue
                underlying = row.get("underlying_asset")
                quoting = row.get("quoting_asset")
                settling = row.get("settling_asset")
                # Keep provider-reported contract fields visible for operator
                # inspection, but do not turn them into local sizing facts.
                # In particular, contract_value is not assumed to be a
                # quantity step or a settlement multiplier.
                terms = {
                    "contract_value": _public_catalog_scalar(row.get("contract_value")),
                    "contract_value_precision": _public_catalog_scalar(
                        row.get("contract_value_precision")),
                    "minimum_order_size": _public_catalog_scalar(
                        row.get("minimum_order_size")),
                    "quantity_step": _public_catalog_scalar(row.get("quantity_step")),
                    "tick_size": _public_catalog_scalar(row.get("tick_size")),
                    "contract_unit_currency": _public_catalog_scalar(
                        row.get("contract_unit_currency")),
                    "notional_type": _public_catalog_scalar(row.get("notional_type")),
                    "is_quanto": _public_catalog_scalar(row.get("is_quanto")),
                }
                products.append({
                    "symbol": symbol.upper(),
                    "product_id": product_id,
                    "product_type": str(row.get("contract_type") or row.get("product_type") or "UNKNOWN"),
                    "state": str(row.get("state") or "UNKNOWN"),
                    "trading_status": str(row.get("trading_status") or "UNKNOWN"),
                    "underlying_asset": underlying.get("symbol") if isinstance(underlying, dict) else underlying,
                    "quote_asset": quoting.get("symbol") if isinstance(quoting, dict) else quoting,
                    "settlement_asset": settling.get("symbol") if isinstance(settling, dict) else settling,
                    "provider_reported_contract_terms": terms,
                    "contract_terms_verified": False,
                })
            meta = payload.get("meta")
            next_cursor = meta.get("after") if isinstance(meta, dict) else None
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        else:
            raise ValueError("public product catalog exceeded pagination limit")
        unique = {item["symbol"]: item for item in products}
        return sorted(unique.values(), key=lambda item: item["symbol"])
    finally:
        rest.client.close()


def _public_catalog_scalar(value):
    """Bound provider metadata to safe JSON scalars for the local UI."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        if any(ord(char) < 32 for char in value):
            return None
        text = value.strip()
        if not text or len(text) > 80:
            return None
        return text
    return None


def _resolve_delta_profile(environment):
    """Resolve an explicit Delta endpoint profile, or None (fail closed)."""
    from core.exchanges.delta.delta_environments import resolve_delta_profile
    try:
        return resolve_delta_profile(environment)
    except Exception:
        return None


def _delta_profile_fields(profile):
    from urllib.parse import urlsplit
    return {
        "profile_id": profile["profile_id"],
        "endpoint_host": urlsplit(profile["rest_url"]).hostname,
        "endpoint_profile": profile["label"],
    }


def _sanitized_delta_auth_status(classified, http_status):
    """Map provider auth classification to the sanitized status set."""
    if http_status == 429:
        return "RATE_LIMITED"
    mapping = {
        "INVALID_API_KEY": "INVALID_API_KEY",
        "INVALID_SIGNATURE": "INVALID_SIGNATURE",
        "TIMESTAMP_ERROR": "INVALID_SIGNATURE",
        "IP_NOT_WHITELISTED": "IP_NOT_WHITELISTED",
        "PERMISSION_DENIED": "PERMISSION_DENIED",
    }
    if classified in mapping:
        return mapping[classified]
    if not http_status:
        return "NETWORK_ERROR"
    return "UNKNOWN_PROVIDER_ERROR"


def _delta_public_api_check(environment):
    """Check only the configured public products endpoint, without credentials.

    This reports public REST reachability. It does not verify a private API key
    or the permissions attached to it.
    """
    from urllib.parse import urlsplit
    from core.exchanges.delta.delta_auth import DeltaSignedREST

    profile = _resolve_delta_profile(environment)
    if profile is None:
        return {
            "environment": str(environment).strip().upper(),
            "endpoint_host": None,
            "public_api_state": "UNSUPPORTED_PROFILE",
            "http_status": None,
            "retry_count": None,
            "credential_authentication": "NOT_TESTED",
            "provider_permissions": "NOT_VERIFIED",
        }
    client = None
    try:
        endpoint = profile["rest_url"]
        client = DeltaSignedREST(api_key="", api_secret="", base_url=endpoint)
        payload, retry_count, status = client.get_with_policy(
            "/v2/products", params={"page_size": 1},
            timeout_seconds=8, retry_budget=1,
        )
        valid = (
            isinstance(payload, dict)
            and payload.get("success") is True
            and isinstance(payload.get("result"), list)
        )
        return {
            "environment": str(environment).strip().upper(),
            "endpoint_host": urlsplit(endpoint).hostname,
            "profile_id": profile["profile_id"],
            "public_api_state": "REACHABLE" if valid else "INVALID_RESPONSE",
            "http_status": status if isinstance(status, int) else None,
            "retry_count": retry_count if isinstance(retry_count, int) else None,
            "credential_authentication": "NOT_TESTED",
            "provider_permissions": "NOT_VERIFIED",
        }
    except Exception as exc:
        # Error text can contain provider or request details. Return only a
        # stable exception class and never the raw message or request headers.
        return {
            "environment": str(environment).strip().upper(),
            "endpoint_host": None,
            "profile_id": profile["profile_id"],
            "public_api_state": "UNAVAILABLE",
            "http_status": None,
            "retry_count": getattr(exc, "retry_count", None),
            "error_type": type(exc).__name__,
            "credential_authentication": "NOT_TESTED",
            "provider_permissions": "NOT_VERIFIED",
        }
    finally:
        if client is not None:
            try:
                client.client.close()
            except Exception:
                pass


def _delta_credential_auth_check(credential_vault, environment):
    """Perform one signed read-only account-preferences request with a saved key.

    Delta removed API-key access to /v2/profile in August 2026. The
    trading-preferences response is intentionally discarded. This verifies
    that the endpoint accepted the signed request; it does not certify the
    key's provider-side permission scope.
    """
    from urllib.parse import urlsplit
    from core.exchanges.delta.delta_auth import DeltaSignedREST, classify_auth_error

    profile = (environment if isinstance(environment, dict)
               else _resolve_delta_profile(environment))
    if profile is None:
        return {
            "environment": str(environment).strip().upper(),
            "credential_authentication": "WRONG_ENVIRONMENT",
            "provider_permissions": "NOT_VERIFIED",
            "read_only_check": "GET_TRADING_PREFERENCES",
        }
    normalized = profile["storage_environment"]
    credentials = credential_vault.load_delta(normalized)
    if credentials is None:
        other_configured = False
        for other_storage in ("DELTA_INDIA_PRODUCTION", "PRODUCTION",
                              "DELTA_TESTNET", "SANDBOX"):
            if other_storage == normalized:
                continue
            try:
                if credential_vault.metadata(other_storage).get("configured"):
                    other_configured = True
                    break
            except Exception:
                continue
        return {
            "environment": normalized,
            **_delta_profile_fields(profile),
            "credential_authentication": (
                "WRONG_ENVIRONMENT" if other_configured else "NOT_CONFIGURED"),
            "provider_permissions": "NOT_VERIFIED",
            "read_only_check": "GET_TRADING_PREFERENCES",
        }

    endpoint = profile["rest_url"]
    client = None
    try:
        client = DeltaSignedREST(
            api_key=credentials["api_key"],
            api_secret=credentials["api_secret"],
            base_url=endpoint,
        )
        payload, retry_count, status = client.get_with_policy(
            "/v2/users/trading_preferences", timeout_seconds=8, retry_budget=0,
        )
        valid = (isinstance(payload, dict) and payload.get("success") is True
                 and isinstance(payload.get("result"), dict))
        return {
            "environment": normalized,
            "endpoint_host": urlsplit(endpoint).hostname,
            "profile_id": profile["profile_id"],
            "credential_authentication": "AUTHENTICATED" if valid else "INVALID_RESPONSE",
            "provider_permissions": "NOT_VERIFIED",
            "read_only_check": "GET_TRADING_PREFERENCES",
            "http_status": status if isinstance(status, int) else None,
            "retry_count": retry_count if isinstance(retry_count, int) else None,
        }
    except Exception as exc:
        status = None
        code = None
        response = getattr(exc, "response", None)
        if response is not None:
            status = getattr(response, "status_code", None)
            try:
                body = response.json()
                error = body.get("error") if isinstance(body, dict) else None
                code = error.get("code") if isinstance(error, dict) else error
            except Exception:
                code = None
        return {
            "environment": normalized,
            "endpoint_host": urlsplit(endpoint).hostname,
            "profile_id": profile["profile_id"],
            "credential_authentication": _sanitized_delta_auth_status(
                classify_auth_error(code, status), status),
            "provider_permissions": "NOT_VERIFIED",
            "read_only_check": "GET_TRADING_PREFERENCES",
            "http_status": status if isinstance(status, int) else None,
            "error_code": classify_auth_error(code, status),
            "error_type": type(exc).__name__,
        }
    finally:
        transport = getattr(client, "client", None)
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass


def _delta_wallet_balance_snapshot(credential_vault, environment):
    """Return one bounded, sanitized signed wallet-balance GET snapshot."""
    from urllib.parse import urlsplit
    from core.exchanges.delta.delta_auth import DeltaSignedREST, classify_auth_error

    profile = (environment if isinstance(environment, dict)
               else _resolve_delta_profile(environment))
    if profile is None:
        return {"environment": str(environment).strip().upper(),
                "status": "INVALID_ENVIRONMENT", "balances": []}
    normalized = profile["storage_environment"]
    credentials = credential_vault.load_delta(normalized)
    if credentials is None:
        return {"environment": profile["profile_id"], "profile_id": profile["profile_id"],
                "status": "NOT_CONFIGURED", "balances": []}

    endpoint = profile["rest_url"]
    client = None
    try:
        client = DeltaSignedREST(
            api_key=credentials["api_key"],
            api_secret=credentials["api_secret"],
            base_url=endpoint,
        )
        payload, retry_count, status = client.get_with_policy(
            "/v2/wallet/balances", timeout_seconds=8, retry_budget=0,
        )
        if (not isinstance(payload, dict) or payload.get("success") is not True
                or not isinstance(payload.get("result"), list)):
            return {
                "environment": profile["profile_id"],
                "profile_id": profile["profile_id"],
                "endpoint_host": urlsplit(endpoint).hostname,
                "status": "INVALID_RESPONSE",
                "http_status": status if isinstance(status, int) else None,
                "retry_count": retry_count if isinstance(retry_count, int) else None,
                "read_only_operation": "GET_WALLET_BALANCES",
                "provider_permissions": "NOT_VERIFIED",
                "balances": [],
            }
        allowed_fields = (
            "asset_symbol", "asset_id", "balance", "available_balance",
            "position_margin", "order_margin", "unrealized_pnl",
        )
        balances = []
        for row in payload["result"][:500]:
            if not isinstance(row, dict):
                continue
            safe = {}
            for key in allowed_fields:
                value = row.get(key)
                if (isinstance(value, (str, int, float))
                        and not isinstance(value, bool)
                        and (not isinstance(value, float) or math.isfinite(value))):
                    safe[key] = value
            if safe:
                balances.append(safe)
        return {
            "environment": profile["profile_id"],
            "profile_id": profile["profile_id"],
            "endpoint_host": urlsplit(endpoint).hostname,
            "status": "AVAILABLE",
            "http_status": status if isinstance(status, int) else None,
            "retry_count": retry_count if isinstance(retry_count, int) else None,
            "read_only_operation": "GET_WALLET_BALANCES",
            "provider_permissions": "NOT_VERIFIED",
            "balances": balances,
        }
    except Exception as exc:
        response = getattr(exc, "response", None)
        http_status = getattr(response, "status_code", None)
        code = None
        if response is not None:
            try:
                body = response.json()
                error = body.get("error") if isinstance(body, dict) else None
                code = error.get("code") if isinstance(error, dict) else error
            except Exception:
                code = None
        classified = classify_auth_error(code, http_status)
        return {
            "environment": profile["profile_id"],
            "profile_id": profile["profile_id"],
            "endpoint_host": urlsplit(endpoint).hostname,
            "status": "FAILED" if http_status else "UNAVAILABLE",
            "http_status": http_status if isinstance(http_status, int) else None,
            "error_code": classified,
            "error_type": type(exc).__name__,
            "wallet_requires_trading_permission": classified == "PERMISSION_DENIED",
            "read_only_operation": "GET_WALLET_BALANCES",
            "provider_permissions": "NOT_VERIFIED",
            "balances": [],
        }
    finally:
        transport = getattr(client, "client", None)
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass


def _delta_public_candle_check(symbol):
    """Fetch one bounded public 1m history window and return shape metadata.

    No exchange credentials are loaded. This is an operator-triggered
    diagnostic only: row availability and OHLC shape do not establish candle
    finality, source authenticity, interval completeness, or strategy
    admission.
    """
    from urllib.parse import urlsplit
    from core.exchanges.delta.delta_history import DeltaHistory
    from core.exchanges.delta.delta_rest import DeltaREST

    history = None
    rest = None
    try:
        # This is an operator-triggered one-shot diagnostic. Do not inherit
        # DeltaREST's retry policy here: retries could turn one confirmation
        # into repeated outbound requests during throttling or server errors.
        rest = DeltaREST(max_retries=0)
        history = DeltaHistory(rest=rest)
        rows = history.candle_rows(symbol, resolution="1m", days=1)
        if not rows:
            return {
                "symbol": symbol,
                "resolution": "1m",
                "endpoint_host": urlsplit(DeltaREST.BASE_URL).hostname,
                "public_api_state": "REACHABLE",
                "candle_state": "NO_ROWS",
                "row_count": 0,
                "valid_ohlc_rows": 0,
                "invalid_ohlc_rows": 0,
                "internal_gap_intervals": None,
                "latest_timestamp": None,
                "candle_finality": "NOT_ESTABLISHED",
                "credentials_used": False,
                "provider_permissions": "NOT_VERIFIED",
            }

        timestamps = []
        valid_rows = 0
        invalid_rows = 0
        for row in rows:
            try:
                stamp = Decimal(str(row.get("time", "")).strip())
                if (not stamp.is_finite() or stamp <= 0 or
                        stamp != stamp.to_integral_value() or int(stamp) % 60):
                    raise ValueError("invalid candle timestamp")
                timestamps.append(int(stamp))
                values = [Decimal(str(row[name]).strip())
                          for name in ("open", "high", "low", "close")]
                if any(not value.is_finite() or value <= 0 for value in values):
                    raise ValueError("invalid candle values")
                opened, high, low, closed = values
                if high < max(opened, closed) or low > min(opened, closed) or low > high:
                    raise ValueError("invalid candle geometry")
                valid_rows += 1
            except (KeyError, InvalidOperation, TypeError, ValueError, OverflowError):
                invalid_rows += 1

        duplicates = len(timestamps) != len(set(timestamps))
        ordered = timestamps == sorted(timestamps)
        unique_sorted = sorted(set(timestamps))
        internal_gap_intervals = sum(
            max(0, (later - earlier) // 60 - 1)
            for earlier, later in zip(unique_sorted, unique_sorted[1:])
        )
        return {
            "symbol": symbol,
            "resolution": "1m",
            "endpoint_host": urlsplit(DeltaREST.BASE_URL).hostname,
            "public_api_state": "REACHABLE",
            "candle_state": ("ROWS_AVAILABLE" if valid_rows and not duplicates
                             else "INVALID_ROWS"),
            "row_count": len(rows),
            "valid_ohlc_rows": valid_rows,
            "invalid_ohlc_rows": invalid_rows,
            "timestamps_ordered": ordered,
            "duplicate_timestamps": duplicates,
            "internal_gap_intervals": internal_gap_intervals,
            "latest_timestamp": max(timestamps) if timestamps else None,
            "candle_finality": "NOT_ESTABLISHED",
            "credentials_used": False,
            "provider_permissions": "NOT_VERIFIED",
        }
    finally:
        client = getattr(rest, "client", None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def _strategy_registry_service(engine):
    """Build the existing registry authority with fail-closed trade evidence."""
    from core.risk.strategy_registry import StrategyRegistryService
    from core.risk.trading_policy import trading_policy_manager

    # The public ``runtimes`` property intentionally contains detached views
    # without the authoritative TradeRegistry. This backend service uses the
    # engine-owned runtimes internally only to prove open-trade state; no
    # runtime handle is returned to the client.
    runtimes = getattr(engine, "_runtimes", None)
    runtimes = runtimes if isinstance(runtimes, dict) else {}
    symbols = sorted({
        str(getattr(runtime, "symbol", "")).strip().upper()
        for runtime in runtimes.values()
        if getattr(runtime, "symbol", None)
    })
    timeframe = str(getattr(engine, "timeframe", "") or "").strip().lower()
    if not timeframe:
        timeframe = next((str(getattr(getattr(runtime, "_pipeline", None), "timeframe", "") or "").strip().lower()
                          for runtime in runtimes.values()
                          if getattr(getattr(runtime, "_pipeline", None), "timeframe", None)), "")
    timeframes = [timeframe] if timeframe else []

    if not symbols or not timeframes:
        from config.settings import settings
        if not symbols:
            configured = getattr(settings, "SYMBOLS", ())
            if isinstance(configured, str):
                symbols = sorted({item.strip().upper() for item in configured.split(",") if item.strip()})
            else:
                symbols = sorted({str(item).strip().upper() for item in configured if str(item).strip()})
        if not timeframes:
            configured_timeframe = str(getattr(settings, "TIMEFRAME", "") or "").strip().lower()
            if configured_timeframe:
                timeframes = [configured_timeframe]

    def open_trades():
        if not runtimes:
            return None
        found = []
        for runtime in runtimes.values():
            broker = getattr(runtime, "_engine", None)
            registry = getattr(broker, "_registry", None)
            reader = getattr(registry, "all", None)
            if not callable(reader):
                return None
            found.extend(reader())
        return found

    return StrategyRegistryService(
        trading_policy_manager(), open_trades_provider=open_trades,
        runtime_symbols=symbols, runtime_timeframes=timeframes,
    )


def _paper_entry_runtime_status(engine, strategy_id):
    gate = getattr(engine, "paper_entry_gate", None)
    if gate is None:
        return {"available": False, "armed": False, "runtime_count": 0,
                "reason": "paper_entry_control_unavailable"}
    matched = []
    contract_readiness = []
    contract_details = []
    account_capital_details = []
    for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
        pipeline = getattr(runtime, "_pipeline", None)
        context = getattr(pipeline, "context", None)
        runtime_id = str(getattr(context, "strategy_id", "") or "")
        if runtime_id == strategy_id:
            broker = getattr(runtime, "_engine", None)
            if not bool(getattr(broker, "dry_run", False)):
                return {"available": False, "armed": False, "runtime_count": 0,
                        "reason": "non_paper_runtime_refused"}
            matched.append(runtime)
            lifecycle = getattr(runtime, "_paper_lifecycle", None)
            contract_available = bool(getattr(
                lifecycle, "_verified_contract_available", False))
            contract_readiness.append(contract_available)
            contract_details.append({
                "symbol": str(getattr(runtime, "symbol", "") or ""),
                "instrument_id": str(getattr(
                    lifecycle, "instrument_id", "") or ""),
                "verified_contract_available": contract_available,
                "reason": str(getattr(
                    lifecycle, "_verified_contract_reason", "") or
                    "contract verification evidence unavailable"),
            })
            account_capital_details.append({
                "instrument_id": str(getattr(lifecycle, "instrument_id", "") or ""),
                "exchange": str(getattr(lifecycle, "exchange", "") or ""),
                "explicit_starting_capital_available": bool(getattr(
                    runtime, "starting_balance_explicit", False)),
            })
    contracts_ready = bool(contract_readiness) and all(contract_readiness)
    capital_required = bool(getattr(engine, "local_account_seed_profile_enabled", False))
    capital_ready = (bool(account_capital_details) and all(
        item["explicit_starting_capital_available"] for item in account_capital_details
    )) if capital_required else True
    return {
        "available": bool(matched),
        "armed": bool(gate.is_armed(strategy_id)),
        "runtime_count": len(matched),
        "verified_contracts_available": contracts_ready,
        "contract_details": contract_details,
        "starting_capital_required": capital_required,
        "starting_capital_available": capital_ready,
        "starting_capital_details": account_capital_details,
        "reason": (None if matched and contracts_ready and capital_ready else
                   "strategy_not_in_active_paper_runtime" if not matched else
                   "verified_contract_specification_unavailable" if not contracts_ready else
                   "explicit_starting_capital_required"),
    }


def _paper_evaluation_runtime_status(engine, strategy_id):
    gate = getattr(engine, "paper_evaluation_gate", None)
    if gate is None:
        return {"available": False, "running": False, "runtime_count": 0,
                "mode": "UNAVAILABLE", "reason": "paper_evaluation_control_unavailable"}
    matched = []
    open_positions = 0
    for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
        pipeline = getattr(runtime, "_pipeline", None)
        context = getattr(pipeline, "context", None)
        if str(getattr(context, "strategy_id", "") or "") != strategy_id:
            continue
        broker = getattr(runtime, "_engine", None)
        if not bool(getattr(broker, "dry_run", False)):
            return {"available": False, "running": False, "runtime_count": 0,
                    "mode": "UNAVAILABLE", "reason": "non_paper_runtime_refused"}
        matched.append(runtime)
        if getattr(broker, "current_trade", None) is not None:
            open_positions += 1
    if not matched:
        return {"available": False, "running": False, "runtime_count": 0,
                "open_position_count": 0, "mode": "UNAVAILABLE",
                "reason": "strategy_not_in_active_paper_runtime"}
    running = bool(gate.is_running(strategy_id))
    mode = "RUNNING" if running else ("MANAGEMENT_ONLY" if open_positions else "STOPPED")
    return {"available": True, "running": running,
            "runtime_count": len(matched), "open_position_count": open_positions,
            "mode": mode, "reason": None}


def _envelope(request_id, *, data=None, availability="AVAILABLE",
              data_source=None, data_timestamp=None, verification_state="LIMITED",
              freshness_state="UNKNOWN", environment="PAPER"):
    return {
        "api_version": "1",
        "correlation_id": request_id,
        "response_at": _utc_now(),
        "environment": environment,
        "availability": availability,
        "data_source": data_source,
        "data_timestamp": data_timestamp,
        "freshness_state": freshness_state,
        "verification_state": verification_state,
        "data": data,
    }


def _error(request_id, code, *, detail=None):
    return _envelope(
        request_id,
        availability="ERROR",
        verification_state="NOT_APPLICABLE",
        data={"error": code, "detail": detail or code},
    )


def _application_snapshot(engine, lifecycle, permissions, *,
                          local_diagnostic_backtest_available=False):
    from core.monitoring.paper_workstation import build_workstation_snapshot

    snapshot = build_workstation_snapshot(
        engine, lifecycle,
        local_exchange_credentials_available=(
            "exchange_credentials.manage" in permissions),
        local_diagnostic_backtest_available=(
            local_diagnostic_backtest_available),
        local_operator_auth_audit_available=(
            "security.read" in permissions),
    )
    visible = {}
    for key, permission in _SECTION_PERMISSIONS.items():
        if permission in permissions:
            visible[key] = _section(snapshot, key)
        else:
            visible[key] = {
                "availability": "BLOCKED",
                "observed_at": snapshot.get("observed_at"),
                "source": "workstation role authorization",
                "reason": "permission_denied",
                "data": None,
            }
    return {
        "mode": "PAPER_READ_ONLY",
        "observed_at": snapshot.get("observed_at"),
        "runtime_freshness": _local_runtime_source_freshness(),
        "workspaces": visible,
    }


def _build_handler(engine, lifecycle, auth, *, ui_origin,
                   allow_initial_admin_setup=False, credential_vault=None,
                   delta_connection_tester=None, delta_credential_tester=None,
                   backtest_service=None, ai_operator=None,
                   discovery_scheduler=None,
                   market_data_profile_store=None,
                   paper_account_profile_store=None,
                   delta_candle_tester=None, option_workstation=None):
    from core.options.public_workstation import OptionSelectionUnavailable, PublicOptionWorkstation
    if option_workstation is None:
        option_workstation = PublicOptionWorkstation()
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, status, payload, *, request_id, cors=False):
            body = json.dumps(payload, ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Request-ID", request_id)
            if cors:
                self.send_header("Access-Control-Allow-Origin", ui_origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)

        def _local_host(self):
            expected = "127.0.0.1:%d" % self.server.server_address[1]
            return self.headers.get("Host", "").casefold() == expected.casefold()

        def _origin_ok(self, *, required=False):
            origin = self.headers.get("Origin")
            if origin is None:
                return not required
            return origin == ui_origin

        def _record_event(self, event_type, request_id, *, principal=None,
                          permission=None, reason=None, method=None, route=None):
            details = {"request_id": request_id}
            if permission:
                details["permission"] = permission
            if reason:
                details["reason"] = reason
            if method:
                details["method"] = method
            if route:
                details["route"] = route
            try:
                auth.record_security_event(event_type, principal=principal,
                                           details=details)
            except Exception:
                # Audit recording must never break request handling.
                logging.getLogger(__name__).warning(
                    "workstation security event recording failed: %s",
                    event_type)

        def _respond_error(self, status, code, request_id, *, detail=None,
                           cors=False):
            self._send(status, _error(request_id, code, detail=detail),
                       request_id=request_id, cors=cors)

        def _route_path(self):
            if "?" in self.path:
                return None
            if not self.path.startswith(API_PREFIX + "/"):
                return None
            return self.path[len(API_PREFIX):]

        def _principal(self, request_id, *, route):
            value = self.headers.get("Authorization", "")
            scheme, separator, token = value.partition(" ")
            if not separator or scheme.casefold() != "bearer" or not token.strip():
                return None, (401, "authentication_required")
            try:
                principal = auth.authenticate_session(token.strip())
            except Exception:
                self._record_event("PAPER_APP_API_INVALID_SESSION", request_id,
                                   reason="invalid_or_expired_session", route=route)
                return None, (401, "authentication_required")
            mapped = permissions_for_source_role(principal.role)
            if mapped is None:
                self._record_event("PAPER_APP_API_PERMISSION_DENIED", request_id,
                                   principal=principal, reason="unmapped_source_role",
                                   route=route)
                return None, (403, "role_not_mapped")
            application_role, permissions = mapped
            if (allow_initial_admin_setup and
                    application_role == "RESOLVER_ADMIN"):
                permissions = frozenset(permissions) | LOCAL_RESEARCH_PERMISSIONS
                permissions = permissions | LOCAL_MARKET_DATA_PERMISSIONS
                permissions = permissions | LOCAL_PAPER_ACCOUNT_PERMISSIONS
                if credential_vault is not None:
                    permissions = permissions | LOCAL_DEVELOPMENT_PERMISSIONS
            return (principal, application_role, permissions), None

        def _body(self, request_id, *, max_bytes=MAX_REQUEST_BYTES):
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                return None, (415, "unsupported_media_type")
            if self.headers.get("Transfer-Encoding"):
                return None, (400, "invalid_request")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except (TypeError, ValueError):
                return None, (411, "content_length_required")
            if length < 0:
                return None, (400, "invalid_request")
            if length > max_bytes:
                return None, (413, "request_too_large")
            raw = self.rfile.read(length)

            def unique_object(pairs):
                value = {}
                for key, item in pairs:
                    if key in value:
                        raise ValueError("duplicate_json_key")
                    value[key] = item
                return value
            try:
                body = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                return None, (400, "invalid_json")
            if not isinstance(body, dict):
                return None, (400, "json_object_required")
            return body, None

        def _snapshot_endpoint(self, request_id, route, permissions):
            if route == "/security":
                if "security.read" not in permissions:
                    return 403, _error(request_id, "permission_denied")
                events = tuple({
                    key: event[key] for key in (
                        "event_id", "event_type", "operator_id", "role", "occurred_at"
                    ) if key in event
                } for event in auth.audit_events())
                return 200, _envelope(
                    request_id,
                    data={"operator_auth": "CONFIGURED", "events": events},
                    data_source="local operator authentication audit",
                    data_timestamp=_utc_now(),
                )
            if route == "/overview":
                if "workstation.read" not in permissions:
                    return 403, _error(request_id, "permission_denied")
                data = _application_snapshot(
                    engine, lifecycle, permissions,
                    local_diagnostic_backtest_available=(
                        allow_initial_admin_setup and backtest_service is not None),
                )
                return 200, _envelope(request_id, data=data,
                                      data_source="authorized PAPER workstation snapshots",
                                      data_timestamp=data["observed_at"])
            if route == "/strategies/configuration":
                if STRATEGY_CONFIGURATION_PERMISSION not in permissions:
                    return 403, _error(request_id, "permission_denied")
                manager = _strategy_registry_service(engine)
                preview = manager.builtin_preview()
                policy_snapshot = manager.manager.snapshot()
                policy_records = policy_snapshot.get("strategies", {})
                registered_controls = []
                for definition in manager.manager.list_definitions():
                    strategy_id = str(definition.get("strategy_id", ""))
                    policy = policy_records.get(strategy_id)
                    registered_controls.append({
                        "strategy_id": strategy_id,
                        "name": str(definition.get("name", strategy_id)),
                        "definition": definition,
                        "policy_available": isinstance(policy, dict),
                        "policy": dict(policy) if isinstance(policy, dict) else None,
                        "paper_entry_control": _paper_entry_runtime_status(
                            engine, strategy_id),
                        "paper_evaluation_control": _paper_evaluation_runtime_status(
                            engine, strategy_id),
                    })
                trades = manager.open_trades_provider()
                if trades is None or any(
                        str(getattr(trade, "status", "")).upper() == "OPEN"
                        for trade in trades):
                    preview["registration_safe"] = False
                    preview["missing_information"] = list(preview.get("missing_information", ()))
                    if "verified no-open-trade runtime state" not in preview["missing_information"]:
                        preview["missing_information"].append("verified no-open-trade runtime state")
                return 200, _envelope(
                    request_id,
                    data={"builtin_preview": preview,
                          "registered_strategies": registered_controls,
                          "activation_available": False,
                          "paper_entry_control": _paper_entry_runtime_status(
                              engine, preview["strategy_id"]),
                          "paper_evaluation_control": _paper_evaluation_runtime_status(
                              engine, preview["strategy_id"]),
                          "note": "Strategy decision evaluation requires a separate explicit process-local start. Entry arming is independent; open-position management continues while evaluation is stopped."},
                    data_source="strategy registry preview and active policy manager",
                    data_timestamp=_utc_now(),
                )
            if route == "/research/override-replication":
                if "research.read" not in permissions:
                    return 403, _error(request_id, "permission_denied")
                evidence_path = (Path(__file__).resolve().parents[2]
                                 / "docs" / "research" / "evidence_v2_group4.json")
                try:
                    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    return 200, _envelope(
                        request_id,
                        data={"available": False,
                              "reason": "no persisted Group-4 replication evidence"},
                        data_source="persisted Group-4 evidence file (absent)",
                        data_timestamp=_utc_now(),
                    )
                rows = []
                analysis_units = ((evidence.get("analysis") or {}).get("units") or {})
                for unit_name, unit in sorted((evidence.get("units") or {}).items()):
                    base = (analysis_units.get(unit_name) or {}).get("base") or {}
                    rows.append({
                        "unit": unit_name,
                        "window": unit.get("window"),
                        "off_trades": base.get("trades_off"),
                        "on_trades": base.get("trades_on"),
                        "shared": base.get("shared"),
                        "added": base.get("added"),
                        "removed": base.get("removed"),
                        "net_off": base.get("net_off"),
                        "net_on": base.get("net_on"),
                        "net_delta": base.get("net_delta"),
                        "expectancy_delta": base.get("exp_delta"),
                    })
                return 200, _envelope(
                    request_id,
                    data={"available": True,
                          "experiment_group": "Group 4 HTF trend-override replication",
                          "preregistration": "docs/research/HTF_TREND_OVERRIDE_REPLICATION_PREREGISTRATION.md",
                          "evidence": "docs/research/evidence_v2_group4.json",
                          "units": rows,
                          "summary": (evidence.get("analysis") or {}).get("summary") or {}},
                    data_source="persisted Group-4 replication evidence (evidence_v2_group4.json)",
                    data_timestamp=_utc_now(),
                )
            if route == "/research/coverage":
                if "research.read" not in permissions:
                    return 403, _error(request_id, "permission_denied")
                if backtest_service is None:
                    return 200, _envelope(
                        request_id,
                        data={"available": False,
                              "reason": "research backtest service unavailable"},
                        data_source="research coverage inventory (unavailable)",
                        data_timestamp=_utc_now(),
                    )
                from core.research.coverage_inventory import build_coverage

                admission_current = backtest_service.runtime_admission_current()
                coverage = build_coverage(backtest_service.list_datasets(),
                                          admissions=admission_current)
                providers = backtest_service.nse_provider_status()
                return 200, _envelope(
                    request_id,
                    data={"available": True, "coverage": coverage,
                          "providers": providers,
                          "admission": {"available": bool(admission_current),
                                        "decisions": admission_current},
                          "accumulation": backtest_service.accumulation_status()},
                    data_source="persisted dataset catalogue (list_datasets)",
                    data_timestamp=_utc_now(),
                )
            rule = _ROUTES.get(route)
            if rule is None:
                return 404, _error(request_id, "not_found")
            required, keys = rule
            if required not in permissions:
                return 403, _error(request_id, "permission_denied")
            snapshot = _application_snapshot(engine, lifecycle, permissions)
            workspaces = snapshot["workspaces"]
            if route == "/instruments":
                section = workspaces["data"]
                value = section.get("data") if section.get("availability") == "AVAILABLE" else None
                data = ({key: value.get(key) for key in (
                    "universe", "instrument_master_version", "unresolved_instrument_identities"
                ) if isinstance(value, dict) and key in value}) if value is not None else None
                availability = section.get("availability", "UNAVAILABLE")
                timestamp = section.get("observed_at")
                source = section.get("source")
            else:
                values = {key: workspaces[key] for key in keys}
                data = values[keys[0]] if len(keys) == 1 else values
                states = [item.get("availability", "UNKNOWN") for item in values.values()]
                availability = (
                    "AVAILABLE" if "AVAILABLE" in states else
                    "BLOCKED" if "BLOCKED" in states else
                    "UNAVAILABLE"
                )
                timestamp = next((item.get("observed_at") for item in values.values()
                                  if item.get("observed_at")), None)
                source = "; ".join(sorted({str(item.get("source"))
                                           for item in values.values() if item.get("source")})) or None
            return 200, _envelope(request_id, data=data,
                                  availability=availability, data_source=source,
                                  data_timestamp=timestamp)

        def do_OPTIONS(self):  # noqa: N802
            request_id = _request_id()
            if (not self._local_host() or not self._origin_ok(required=True)
                    or self._route_path() is None):
                self._record_event("PAPER_APP_API_INVALID_ORIGIN", request_id,
                                   reason="host_or_origin_rejected", method="OPTIONS")
                self._respond_error(403, "origin_or_host_rejected", request_id)
                return
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", ui_origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Vary", "Origin")
            self.end_headers()

        def do_GET(self):  # noqa: N802
            request_id = _request_id()
            route = self._route_path()
            if not self._local_host():
                self._respond_error(403, "loopback_host_required", request_id)
                return
            if not self._origin_ok():
                self._record_event("PAPER_APP_API_INVALID_ORIGIN", request_id,
                                   reason="origin_rejected", method="GET", route=route or "invalid")
                self._respond_error(403, "origin_rejected", request_id)
                return
            if route is None:
                code = "query_parameters_not_supported" if "?" in self.path else "not_found"
                self._respond_error(400 if "?" in self.path else 404, code, request_id)
                return
            if route == "/setup/status":
                if not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id)
                    return
                self._send(200, _envelope(
                    request_id,
                    data={
                        "initial_admin_required": auth.initial_admin_required(),
                        "runtime_freshness": _local_runtime_source_freshness(),
                    },
                    data_source="local first-run setup state",
                ), request_id=request_id, cors=self._origin_ok())
                return
            identity, failure = self._principal(request_id, route=route)
            if failure:
                self._respond_error(failure[0], failure[1], request_id,
                                    cors=self._origin_ok())
                return
            principal, application_role, permissions = identity
            terminal_route = re.fullmatch(
                r"/market-data/terminal-series/([A-Za-z0-9_.-]{1,64})/"
                r"([A-Za-z0-9]{1,4})/([0-9]{1,12})/([0-9]{1,4})/([0-9]{1,3})"
                r"(?:/([0-9]{1,3})-([0-9]{1,3})-([0-9]{1,3})-([0-9]{1,2})"
                r"(?:-([0-9]{1,3})-([0-9]{1,3})-([0-9]{1,3}))?)?", route)
            terminal_latest = re.fullmatch(
                r"/market-data/terminal-latest/([A-Za-z0-9_.-]{1,64})", route)
            if terminal_route or terminal_latest:
                if "market_data.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id, cors=self._origin_ok())
                    return
                from data.market_terminal import (TerminalRequestError, load_history_page,
                                                  terminal_latest_snapshot)
                from data.realtime.verified_rest_candle_transport import VerifiedRestCandleTransport
                transport = getattr(getattr(engine, "subscriptions", None), "transport", None)
                symbol = (terminal_route or terminal_latest).group(1)
                if not isinstance(transport, VerifiedRestCandleTransport) or symbol not in transport.stats():
                    self._respond_error(404, "terminal_instrument_unavailable", request_id,
                                        cors=self._origin_ok())
                    return
                try:
                    now = int(transport.clock())
                    if terminal_route:
                        (_, timeframe, end, count, period, fast, slow, signal, width,
                         rsi, atr, bands) = terminal_route.groups()
                        macd = (int(fast), int(slow), int(signal)) if fast else (12, 26, 9)
                        data = load_history_page(transport.history, symbol=symbol, timeframe=timeframe,
                                                 end=int(end), count=int(count), now=now,
                                                 period=int(period), macd=macd,
                                                 band_width=int(width) / 10 if width else 2.0,
                                                 rsi_period=int(rsi) if rsi else 14,
                                                 atr_period=int(atr) if atr else 14,
                                                 band_period=int(bands) if bands else int(period),
                                                 clock=transport.clock)
                        data["endpoint"] = getattr(transport.history.rest, "base_url", None)
                    else:
                        matches = [r for r in (getattr(engine, "_runtimes", {}) or {}).values()
                                   if getattr(r, "symbol", None) == symbol]
                        instrument = getattr(matches[0], "instrument", None) if len(matches) == 1 else None
                        data = terminal_latest_snapshot(transport, symbol, now, instrument)
                    self._send(200, _envelope(request_id, data=data,
                                              data_source="Delta public market data",
                                              verification_state="READ_ONLY_MARKET_DATA"),
                               request_id=request_id, cors=self._origin_ok())
                except TerminalRequestError:
                    self._respond_error(400, "invalid_terminal_request", request_id, cors=self._origin_ok())
                except Exception as error:
                    self._respond_error(503, "terminal_provider_unavailable", request_id,
                                        detail=type(error).__name__, cors=self._origin_ok())
                return
            history_route = re.fullmatch(r"/market-data/chart-history/([A-Za-z0-9_.-]{1,64})", route)
            if history_route:
                if "market_data.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id, cors=self._origin_ok())
                    return
                symbol = history_route.group(1)
                runtimes = getattr(engine, "_runtimes", {}) or {}
                matches = [r for r in runtimes.values() if getattr(r, "symbol", None) == symbol]
                history = getattr(engine, "chart_history", None)
                if len(matches) != 1 or history is None:
                    self._respond_error(404, "chart_history_unavailable", request_id, cors=self._origin_ok())
                    return
                runtime = matches[0]
                instrument = getattr(runtime, "instrument", None)
                market = getattr(getattr(getattr(runtime, "_pipeline", None), "context", None), "market", None)
                exchange = getattr(instrument, "exchange", None)
                instrument_id = getattr(instrument, "instrument_id", None)
                timeframe = getattr(market, "timeframe", None)
                try:
                    rows = history.read(exchange, instrument_id, timeframe)
                except Exception:
                    self._respond_error(503, "chart_history_unavailable", request_id, cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data={"symbol": symbol, "exchange": exchange,
                        "instrument_id": instrument_id, "timeframe": timeframe, "rows": rows,
                        "write_error": getattr(runtime, "chart_history_error", None)},
                    data_source="Successfully processed PAPER candle display cache",
                    verification_state="PROCESSED_DISPLAY_CACHE",
                ), request_id=request_id, cors=self._origin_ok())
                return
            provider_history_route = re.fullmatch(
                r"/market-data/provider-history/([A-Za-z0-9_.-]{1,64})", route)
            if provider_history_route:
                if "market_data.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                symbol = provider_history_route.group(1)
                manager = getattr(engine, "subscriptions", None)
                transport = getattr(manager, "transport", None) if manager else None
                try:
                    from data.realtime.verified_rest_candle_transport import (
                        VerifiedRestCandleTransport,
                    )
                    if not isinstance(transport, VerifiedRestCandleTransport):
                        raise ValueError("selected transport is not public REST")
                    if symbol not in transport.stats():
                        raise ValueError("symbol is not subscribed by the selected transport")
                    now = int(transport.clock())
                    bar_seconds = int(transport.bar_seconds)
                    raw_rows = transport.history.candle_rows(
                        symbol, resolution=transport.resolution, end=now, days=2,
                    )
                    rows = []
                    invalid_rows = 0
                    previous = None
                    gaps = 0
                    for raw in raw_rows:
                        try:
                            stamp = int(raw["time"])
                            values = [float(raw[key]) for key in ("open", "high", "low", "close", "volume")]
                            opn, high, low, close, volume = values
                            if (stamp % bar_seconds or not all(math.isfinite(v) for v in values)
                                    or high < max(opn, close) or low > min(opn, close)
                                    or high < low or volume < 0):
                                raise ValueError("invalid OHLCV row")
                        except (KeyError, TypeError, ValueError, OverflowError):
                            invalid_rows += 1
                            continue
                        if stamp + bar_seconds > now:
                            continue
                        if previous is not None and stamp - previous > bar_seconds:
                            gaps += max(0, (stamp - previous) // bar_seconds - 1)
                        previous = stamp
                        rows.append({
                            "timestamp": stamp, "open": opn, "high": high,
                            "low": low, "close": close, "volume": volume,
                            "closed": True, "exchange": "DELTA",
                            "provider_symbol": symbol, "timeframe": transport.resolution,
                        })
                    from data.candle_history_coverage import closed_history_coverage
                    coverage = closed_history_coverage(
                        (row["timestamp"] for row in rows), now - 2 * 86400, now, bar_seconds,
                    )
                    returned_count = len(rows)
                    rows = rows[-120:]
                    latest_age = (now - (rows[-1]["timestamp"] + bar_seconds)
                                  if rows else None)
                    self._send(200, _envelope(
                        request_id,
                        data={
                            "symbol": symbol, "resolution": transport.resolution,
                            "endpoint": getattr(getattr(transport.history, "rest", None), "base_url", None),
                            "source": "Delta public REST historical candles",
                            "rows": rows, "requested_days": 2,
                            "incomplete_history": bool(coverage["missing_closed_buckets"] or invalid_rows),
                            "coverage": coverage,
                            "requested_start": now - 2 * 86400, "requested_end": now,
                            "display_rows_truncated": returned_count > len(rows),
                            "missing_intervals_between_rows": gaps,
                            "invalid_rows": invalid_rows,
                            "latest_candle_age_seconds": latest_age,
                            "stale": latest_age is None or latest_age > transport.max_candle_age_seconds,
                        },
                        data_source="Delta public REST; read-only provider history",
                        verification_state="PROVIDER_CANDLES_NOT_PAPER_PROCESSED",
                    ), request_id=request_id, cors=self._origin_ok())
                except Exception as error:
                    self._respond_error(503, "provider_history_unavailable", request_id,
                                        detail=type(error).__name__, cors=self._origin_ok())
                return
            option_route = re.fullmatch(
                r"/market-data/options/(global|india)/(catalog|chain/([A-Z0-9_-]{1,32})/([0-9]{1,12}))",
                route)
            if option_route:
                if "market_data.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                region, operation, underlying, expiry = option_route.groups()
                try:
                    data = (option_workstation.catalog(region) if operation == "catalog"
                            else option_workstation.chain(region, underlying, int(expiry)))
                except OptionSelectionUnavailable:
                    self._respond_error(400, "option_catalog_or_selection_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                except Exception:
                    self._respond_error(503, "public_option_data_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data=data, data_source="Delta " + region + " public options",
                    verification_state="PUBLIC_MARKET_DATA",
                ), request_id=request_id, cors=self._origin_ok())
                return
            if route in ("/market-data/products", "/market-data/products/india"):
                if "market_data.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                try:
                    region = "INDIA" if route.endswith("/india") else "GLOBAL"
                    products = (_delta_public_product_catalog() if region == "GLOBAL"
                                else _delta_public_product_catalog(region="INDIA"))
                except Exception as exc:
                    self._record_event(
                        "PAPER_PUBLIC_PRODUCT_CATALOG_FAILURE", request_id,
                        principal=principal, reason=type(exc).__name__,
                        method="GET", route=route,
                    )
                    self._respond_error(503, "public_product_catalog_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data={
                        "exchange": "DELTA_" + region,
                        "products": products,
                        "contract_verification": "NOT_ESTABLISHED_BY_CATALOG",
                        "selection_timing": "NEXT_LAUNCH",
                    },
                    data_source="Delta " + region + " public /v2/products catalog",
                    verification_state="CATALOG_ONLY_UNVERIFIED",
                ), request_id=request_id, cors=self._origin_ok())
                return
            ledger_page_match = re.fullmatch(
                r"/paper/account/ledger/([^/]+)/([0-9]{1,19})", route
            )
            if ledger_page_match:
                if "paper_account.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                instrument_id = unquote(ledger_page_match.group(1))
                before_sequence = int(ledger_page_match.group(2))
                if before_sequence <= 1 or before_sequence > 9223372036854775807:
                    self._respond_error(400, "invalid_ledger_cursor", request_id,
                                        cors=self._origin_ok())
                    return
                try:
                    from core.local_paper_account_profile import (
                        canonical_paper_account_instrument_id,
                    )
                    matches = []
                    for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
                        lifecycle_coordinator = getattr(runtime, "_paper_lifecycle", None)
                        exchange = str(getattr(lifecycle_coordinator, "exchange", "") or "")
                        runtime_instrument = str(
                            getattr(lifecycle_coordinator, "instrument_id", "") or ""
                        )
                        if not exchange or not runtime_instrument:
                            continue
                        canonical_id = canonical_paper_account_instrument_id(
                            exchange, runtime_instrument,
                        )
                        if canonical_id == instrument_id:
                            matches.append((runtime, lifecycle_coordinator))
                    if len(matches) != 1:
                        self._respond_error(
                            404 if not matches else 409,
                            "paper_ledger_instrument_unavailable" if not matches
                            else "paper_ledger_instrument_ambiguous",
                            request_id, cors=self._origin_ok(),
                        )
                        return
                    runtime, lifecycle_coordinator = matches[0]
                    reader = getattr(lifecycle_coordinator, "account_ledger_page", None)
                    if not callable(reader):
                        self._respond_error(503, "paper_ledger_page_unavailable",
                                            request_id, cors=self._origin_ok())
                        return
                    page = reader(before_sequence=before_sequence, limit=200)
                    data = {
                        "instrument_id": instrument_id,
                        "instrument": str(getattr(runtime, "symbol", "") or ""),
                        **page,
                    }
                    self._send(200, _envelope(
                        request_id, data=data,
                        data_source="integrity-checked per-instrument PAPER ledger page",
                        data_timestamp=_utc_now(),
                    ), request_id=request_id, cors=self._origin_ok())
                except ValueError:
                    self._respond_error(400, "invalid_ledger_cursor", request_id,
                                        cors=self._origin_ok())
                except Exception:
                    self._respond_error(503, "paper_ledger_page_unavailable",
                                        request_id, cors=self._origin_ok())
                return
            if route == "/market-data/profile":
                if not allow_initial_admin_setup or market_data_profile_store is None:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "market_data.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                try:
                    profile = market_data_profile_store.load()
                except Exception:
                    self._respond_error(503, "market_data_profile_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data=profile,
                    data_source="local PAPER market-data startup profile",
                    verification_state="CONFIGURATION_ONLY",
                ), request_id=request_id, cors=self._origin_ok())
                return
            if route == "/paper/account/starting-capital":
                if not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "paper_account.configure" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                try:
                    if paper_account_profile_store is None:
                        raise ValueError("local PAPER profile storage is unavailable")
                    profile = paper_account_profile_store.load()
                    active = []
                    for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
                        lifecycle = getattr(runtime, "_paper_lifecycle", None)
                        if lifecycle is None:
                            continue
                        identifier = str(getattr(lifecycle, "instrument_id", "") or "")
                        exchange = str(getattr(lifecycle, "exchange", "") or "")
                        if not identifier or not exchange:
                            continue
                        try:
                            persisted = lifecycle._store.load_state()
                        except Exception:
                            persisted = "UNAVAILABLE"
                        from core.local_paper_account_profile import (
                            canonical_paper_account_instrument_id,
                        )
                        active.append({
                            "instrument_id": canonical_paper_account_instrument_id(
                                exchange, identifier,
                            ),
                            "symbol": str(getattr(runtime, "symbol", "") or ""),
                            "starting_balance_explicit": bool(getattr(
                                runtime, "starting_balance_explicit", False)),
                            "new_seed_allowed": persisted is None,
                            "existing_account_state": persisted is not None,
                        })
                    self._send(200, _envelope(
                        request_id, data={**profile, "active_instruments": active,
                                         "local_profile_only": True},
                        data_source="local PAPER per-instrument starting-capital profile",
                        verification_state="CONFIGURATION_ONLY",
                    ), request_id=request_id, cors=self._origin_ok())
                except Exception:
                    self._respond_error(503, "paper_account_profile_unavailable",
                                        request_id, cors=self._origin_ok())
                return
            if route == "/session":
                data = {
                    "operator_id": principal.operator_id,
                    "source_role": principal.role,
                    "application_role": application_role,
                    "expires_at": principal.expires_at,
                    "environment": "PAPER",
                    "permissions": sorted(permissions),
                }
                self._send(200, _envelope(request_id, data=data,
                                          data_source="authenticated operator session"),
                           request_id=request_id, cors=self._origin_ok())
                return
            if route == "/permissions":
                data = {
                    "application_role": application_role,
                    "granted": sorted(permissions),
                    "denied": sorted(ALL_PERMISSIONS - permissions),
                    "future_economic_permissions": sorted(FUTURE_ECONOMIC_PERMISSIONS),
                    "local_development_permissions": sorted(
                        LOCAL_DEVELOPMENT_PERMISSIONS | LOCAL_RESEARCH_PERMISSIONS |
                        LOCAL_MARKET_DATA_PERMISSIONS
                    ),
                    "catalog": permission_catalog(),
                }
                self._send(200, _envelope(request_id, data=data,
                                          data_source="server permission registry"),
                           request_id=request_id, cors=self._origin_ok())
                return
            if route == "/exchanges/delta/credentials":
                if not allow_initial_admin_setup or credential_vault is None:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "exchange_credentials.manage" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                profiles = []
                for profile_id in ("DELTA_INDIA_PRODUCTION",
                                   "DELTA_GLOBAL_PRODUCTION", "DELTA_TESTNET"):
                    profile = _resolve_delta_profile(profile_id)
                    entry = credential_vault.metadata(profile["storage_environment"])
                    entry["environment"] = profile_id
                    entry.update(_delta_profile_fields(profile))
                    profiles.append(entry)
                legacy_sandbox = credential_vault.metadata("SANDBOX")
                if legacy_sandbox.get("configured"):
                    legacy_profile = _resolve_delta_profile("SANDBOX")
                    legacy_sandbox.update(_delta_profile_fields(legacy_profile))
                    profiles.append(legacy_sandbox)
                self._send(200, _envelope(
                    request_id, data={"profiles": profiles,
                                      "credential_authentication": "NOT_TESTED",
                                      "provider_permissions": "NOT_VERIFIED"},
                    data_source="encrypted local credential-vault metadata",
                    verification_state="LIMITED",
                ), request_id=request_id, cors=self._origin_ok())
                return
            if route == "/research/configurations":
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "research.read" not in permissions:
                    self._record_event("PAPER_APP_API_PERMISSION_DENIED", request_id,
                                       principal=principal, permission="research.read",
                                       reason="saved_research_configurations_not_granted",
                                       route=route)
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                try:
                    rows = backtest_service.saved_configurations()
                except Exception:
                    self._respond_error(503, "saved_configurations_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data={"configurations": rows,
                                      "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE"},
                    data_source="local saved diagnostic configurations",
                    verification_state="UNVERIFIED_LOCAL_CACHE",
                ), request_id=request_id, cors=self._origin_ok())
                return
            archive_summary_match = re.fullmatch(
                r"/research/archive/([0-9a-f]{64})", route
            )
            if route.startswith("/research/archive/"):
                if "research.read" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.read",
                        reason="historical_archive_summary_not_granted",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                if archive_summary_match is None:
                    self._respond_error(400, "invalid_archive_fingerprint",
                                        request_id, cors=self._origin_ok())
                    return
                try:
                    from core.monitoring.research_archive_summary import (
                        historical_research_summary,
                    )
                    summary = historical_research_summary(
                        archive_summary_match.group(1)
                    )
                except Exception as exc:
                    self._record_event(
                        "PAPER_RESEARCH_ARCHIVE_SUMMARY_FAILURE", request_id,
                        principal=principal, reason=type(exc).__name__,
                        method="GET", route=route,
                    )
                    self._respond_error(503, "historical_summary_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                if summary is None:
                    self._respond_error(404, "historical_summary_unavailable",
                                        request_id, cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data=summary,
                    data_source="allowlisted historical research archive projection",
                    verification_state="UNVERIFIED_ARCHIVE",
                ), request_id=request_id, cors=self._origin_ok())
                return
            if (route in {"/research/campaigns", "/research/candidates", "/research/ranking", "/research/opportunities", "/research/templates",
                          "/research/strategies",
                          "/research/ai/providers", "/research/reports",
                          "/research/holdout-reservations",
                          "/research/expiry-squeeze/journals",
                          "/research/expiry-squeeze/evaluations"}
                    or route.startswith("/research/reports/")):
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "research.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                if route == "/research/reports":
                    data = {"reports": backtest_service.research_reports(),
                            "classification": "PERSISTED_RESEARCH_REPORTS_NO_PROMOTION"}
                    source, verification = "integrity-checked local research report archive", "RESEARCH_ONLY"
                elif route == "/research/holdout-reservations":
                    try:
                        data = {
                            "reservations": backtest_service.holdout_reservations(),
                            "classification": "ONE_USE_RESEARCH_HOLDOUTS_NO_PROMOTION",
                        }
                    except Exception:
                        self._respond_error(503, "holdout_reservation_history_unavailable",
                                            request_id, cors=self._origin_ok())
                        return
                    source, verification = "durable local holdout reservation ledger", "RESEARCH_ONLY"
                elif route.startswith("/research/reports/"):
                    digest = route[len("/research/reports/"):]
                    try:
                        data = backtest_service.read_research_report(digest)
                    except Exception:
                        self._respond_error(404, "research_report_unavailable",
                                            request_id, cors=self._origin_ok())
                        return
                    source, verification = "content-addressed local research report", str(
                        data.get("classification", "RESEARCH_ONLY")
                    )
                elif route == "/research/strategies":
                    from core.research.strategy_lab import builtin_spec

                    version = ""
                    try:
                        available = backtest_service.available_strategies() or []
                        if available:
                            version = str(available[0].get("strategy_version", "") or "")
                    except Exception:
                        version = ""
                    data = {"strategies": [builtin_spec(version).to_dict()],
                            "classification": "EXECUTABLE_DIAGNOSTIC_ONLY"}
                    source, verification = "versioned strategy registry (builtin)", "RESEARCH_ONLY"
                elif route == "/research/campaigns":
                    data = {"campaigns": backtest_service.list_campaigns(),
                            "classification": "RESEARCH_ONLY_NOT_EXECUTED"}
                    source, verification = "local immutable research campaign registry", "RESEARCH_ONLY"
                elif route == "/research/candidates":
                    data = {"candidate_versions": backtest_service.research_candidates(),
                            "classification": "RESEARCH_ONLY_NOT_REGISTERED"}
                    source, verification = "append-only research candidate lineage registry", "RESEARCH_ONLY_NOT_REGISTERED"
                elif route == "/research/templates":
                    from core.research.discovery.hypothesis_templates import (
                        supported_hypothesis_templates, unsupported_family_notice,
                    )
                    from core.research.discovery.candidate_space import (
                        campaign_vocabulary,
                    )
                    data = {"templates": supported_hypothesis_templates(),
                            "unsupported_families": unsupported_family_notice(),
                            "campaign_vocabulary": campaign_vocabulary(),
                            "classification": "SUPPORTED_COUNTERFACTUAL_TEMPLATES_ONLY"}
                    source, verification = "local supported counterfactual model templates", "RESEARCH_ONLY"
                elif route == "/research/opportunities":
                    data = {"opportunity_archives": backtest_service.opportunity_archives(),
                            "classification": "UNVERIFIED_IMPORTED_JOURNAL"}
                    source, verification = "local content-addressed 9A opportunity archive", "UNVERIFIED_IMPORTED_JOURNAL"
                elif route == "/research/expiry-squeeze/journals":
                    data = {**backtest_service.expiry_squeeze_journals(),
                            "classification": "UNVERIFIED_IMPORTED_SENSEX_JOURNALS"}
                    source, verification = "integrity-checked local SENSEX research journals", "UNVERIFIED_IMPORTED_SOURCE"
                elif route == "/research/expiry-squeeze/evaluations":
                    data = {**backtest_service.expiry_squeeze_evaluations(),
                            "classification": "PERSISTED_CONFIGURED_SENSEX_OBSERVATIONS_NO_PROMOTION"}
                    source, verification = "hash-chained configured SENSEX research observations", "RESEARCH_ONLY_NO_PROMOTION"
                elif route == "/research/expiry-squeeze/recorder":
                    data = {**backtest_service.expiry_squeeze_recorder_status(),
                            "classification": "SENSEX_RECORDER_SESSIONS_RESEARCH_ONLY"}
                    source, verification = "local SENSEX recorder session journals", "RESEARCH_ONLY_NO_PROMOTION"
                elif route == "/research/ai/providers":
                    from core.research.researcher.providers import registered_providers
                    data = {"providers": [{
                        "name": item.name, "available": item.available(),
                        "description": item.description,
                        "note": "" if item.available() else item.unavailable_note(),
                    } for item in registered_providers()],
                            "external_transfer_requires_confirmation": True}
                    source, verification = "configured research advisory provider readiness", "ADVISORY_ONLY"
                else:
                    try:
                        data = backtest_service.research_ranking()
                    except Exception:
                        self._respond_error(503, "research_ranking_unavailable",
                                            request_id, cors=self._origin_ok())
                        return
                    source, verification = "saved local diagnostic result records", "RESEARCH_ONLY_NO_PROMOTION"
                self._send(200, _envelope(
                    request_id, data=data, data_source=source,
                    verification_state=verification,
                ), request_id=request_id, cors=self._origin_ok())
                return
            if route.startswith("/research/discovery"):
                if discovery_scheduler is None or not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "research.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                rest = route[len("/research/discovery"):]
                if rest == "/status":
                    data = discovery_scheduler.status()
                elif rest == "/instruments":
                    data = {"workflows": discovery_scheduler.list_workflows(limit=50),
                            "notifications": discovery_scheduler.notifications(limit=20)}
                elif rest == "/catalog":
                    data = discovery_scheduler.catalogs()
                elif rest == "/strategies":
                    data = {"strategies": discovery_scheduler.library.list_entries()}
                elif rest.startswith("/instruments/"):
                    symbol = rest[len("/instruments/"):]
                    if not symbol or "/" in symbol:
                        self._respond_error(404, "not_found", request_id,
                                            cors=self._origin_ok())
                        return
                    workflow = discovery_scheduler.latest_for_symbol(symbol)
                    if workflow is None:
                        self._respond_error(404, "discovery_workflow_not_found",
                                            request_id, cors=self._origin_ok())
                        return
                    data = workflow
                else:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                self._send(200, _envelope(
                    request_id, data=data,
                    data_source="autonomous discovery scheduler state",
                    verification_state="RESEARCH_ONLY",
                ), request_id=request_id, cors=self._origin_ok())
                return
            if route == "/research/ai/status" or route == "/research/ai/tasks" \
                    or route.startswith("/research/ai/tasks/"):
                if ai_operator is None or not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "research.read" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                if route == "/research/ai/status":
                    data = ai_operator.status_summary()
                elif route == "/research/ai/tasks":
                    data = {"tasks": ai_operator.list_tasks(limit=20)}
                else:
                    task_id = route[len("/research/ai/tasks/"):]
                    if not task_id or "/" in task_id:
                        self._respond_error(404, "not_found", request_id,
                                            cors=self._origin_ok())
                        return
                    data = ai_operator.get_task(task_id)
                    if data is None:
                        self._respond_error(404, "ai_task_not_found", request_id,
                                            cors=self._origin_ok())
                        return
                self._send(200, _envelope(
                    request_id, data=data,
                    data_source="local AI operator state",
                    verification_state="RESEARCH_ONLY",
                ), request_id=request_id, cors=self._origin_ok())
                return
            if route == "/research/backtests" or route.startswith("/research/backtests/"):
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id,
                                        cors=self._origin_ok())
                    return
                if "research.read" not in permissions:
                    self._record_event("PAPER_APP_API_PERMISSION_DENIED", request_id,
                                       principal=principal, permission="research.read",
                                       reason="backtest_results_not_granted", route=route)
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=self._origin_ok())
                    return
                if route == "/research/backtests":
                    assumptions = getattr(backtest_service, "execution_assumptions", None)
                    data = {"jobs": backtest_service.recent(),
                            "queue": (backtest_service.queue_status()
                                      if callable(getattr(backtest_service, "queue_status", None))
                                      else None),
                            "execution_assumptions": assumptions() if callable(assumptions) else None,
                            "available_strategies": (
                                backtest_service.available_strategies()
                                if callable(getattr(backtest_service,
                                                    "available_strategies", None))
                                else []
                            ),
                            "classification": "DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
                            "oos_independence": "NOT_ESTABLISHED"}
                else:
                    history_page = re.fullmatch(
                        r"history(?:/([0-9]{1,9})(?:/([^/]{0,600}))?)?",
                        route[len("/research/backtests/"):],
                    )
                    if history_page:
                        page = int(history_page.group(1) or "0")
                        search = unquote(history_page.group(2) or "")
                        if len(search) > 200:
                            self._respond_error(400, "invalid_research_history_search",
                                                request_id, cors=self._origin_ok())
                            return
                        try:
                            data = backtest_service.job_history(
                                offset=page * 100, limit=100,
                                search=search,
                            )
                        except Exception:
                            self._respond_error(503, "diagnostic_history_unavailable",
                                                request_id, cors=self._origin_ok())
                            return
                        self._send(200, _envelope(
                            request_id, data=data,
                            data_source="persistent local research job archive",
                            verification_state="UNVERIFIED_LOCAL_CACHE",
                        ), request_id=request_id, cors=self._origin_ok())
                        return
                    suffix = route[len("/research/backtests/"):]
                    wants_results = suffix.endswith("/results")
                    wants_reproduction = suffix.endswith("/reproduction")
                    wants_export = suffix.endswith("/export")
                    progress_match = re.fullmatch(
                        r"(.+)/progress/([0-9]{1,3})/([0-9]{1,2})", suffix)
                    if wants_results:
                        job_id = suffix[:-len("/results")]
                    elif wants_reproduction:
                        job_id = suffix[:-len("/reproduction")]
                    elif wants_export:
                        job_id = suffix[:-len("/export")]
                    elif progress_match:
                        job_id = progress_match.group(1)
                    else:
                        job_id = suffix
                    if not job_id or "/" in job_id:
                        self._respond_error(404, "not_found", request_id,
                                            cors=self._origin_ok())
                        return
                    if progress_match:
                        try:
                            data = backtest_service.wait_progress(
                                job_id, int(progress_match.group(2)),
                                int(progress_match.group(3)))
                        except Exception:
                            self._respond_error(404, "diagnostic_progress_unavailable",
                                                request_id, cors=self._origin_ok())
                            return
                    elif wants_export:
                        try:
                            data = backtest_service.export_package(job_id)
                        except Exception:
                            self._respond_error(404, "diagnostic_export_unavailable",
                                                request_id, cors=self._origin_ok())
                            return
                    elif wants_reproduction:
                        try:
                            data = backtest_service.reproduction_verdict_for(job_id)
                        except Exception:
                            self._respond_error(404, "diagnostic_reproduction_unavailable",
                                                request_id, cors=self._origin_ok())
                            return
                    elif wants_results:
                        try:
                            data = backtest_service.get_results(job_id)
                        except (AttributeError, NotImplementedError):
                            data = None
                        if data is None:
                            self._respond_error(404, "diagnostic_results_unavailable",
                                                request_id, cors=self._origin_ok())
                            return
                    else:
                        job = backtest_service.get(job_id)
                        if job is None:
                            self._respond_error(404, "not_found", request_id,
                                                cors=self._origin_ok())
                            return
                        data = job
                self._send(200, _envelope(
                    request_id, data=data,
                    data_source="local diagnostic backtest history",
                    verification_state="UNVERIFIED",
                ), request_id=request_id, cors=self._origin_ok())
                return
            try:
                status, payload = self._snapshot_endpoint(request_id, route, permissions)
            except Exception:
                self._record_event("PAPER_APP_API_SERVICE_FAILURE", request_id,
                                   principal=principal,
                                   reason="read_source_unavailable", route=route)
                status = 503
                payload = _error(request_id, "dependency_unavailable")
            if status == 403:
                rule = _ROUTES.get(route)
                required = rule[0] if rule else "workstation.read"
                self._record_event("PAPER_APP_API_PERMISSION_DENIED", request_id,
                                   principal=principal, permission=required,
                                   reason="required_permission_not_granted", route=route)
            self._send(status, payload, request_id=request_id, cors=self._origin_ok())

        def do_POST(self):  # noqa: N802
            # POST bodies are one-shot operator requests. Closing the
            # connection prevents unread invalid bodies from becoming a later
            # request on the same HTTP/1.1 connection.
            self.close_connection = True
            request_id = _request_id()
            route = self._route_path()
            if not self._local_host():
                self._respond_error(403, "loopback_host_required", request_id)
                return
            if not self._origin_ok(required=True):
                self._record_event("PAPER_APP_API_INVALID_ORIGIN", request_id,
                                   reason="origin_rejected", method="POST", route=route or "invalid")
                self._respond_error(403, "origin_rejected", request_id)
                return
            if route not in ({"/session/login", "/session/logout",
                             "/session/bootstrap"} |
                             _STRATEGY_CONFIGURATION_POST_ROUTES |
                             _LOCAL_EXCHANGE_POST_ROUTES |
                             _LOCAL_PAPER_ACCOUNT_POST_ROUTES |
                             _RESEARCH_BACKTEST_POST_ROUTES |
                             _RESEARCH_CAMPAIGN_POST_ROUTES |
                             _RESEARCH_OPPORTUNITY_POST_ROUTES |
                             _RESEARCH_CONFIGURATION_POST_ROUTES |
                             _RESEARCH_DATASET_POST_ROUTES |
                             _RESEARCH_RUNTIME_ADMISSION_POST_ROUTES |
                             _RESEARCH_EXPIRY_SQUEEZE_POST_ROUTES |
                             _LOCAL_MARKET_DATA_POST_ROUTES |
                             _AI_OPERATOR_POST_ROUTES |
                             _DISCOVERY_POST_ROUTES |
                             _PAPER_LIFECYCLE_RESOLUTION_POST_ROUTES):
                self._record_event("PAPER_APP_API_UNSUPPORTED_METHOD", request_id,
                                   reason="post_route_not_supported", method="POST", route=route or "invalid")
                self._respond_error(405, "operation_not_supported", request_id,
                                    cors=True)
                return
            body, failure = self._body(
                request_id,
                max_bytes=(MAX_DATASET_IMPORT_REQUEST_BYTES
                           if route in (_RESEARCH_DATASET_POST_ROUTES |
                                        _RESEARCH_OPPORTUNITY_POST_ROUTES |
                                        _RESEARCH_EXPIRY_SQUEEZE_POST_ROUTES)
                           else MAX_REQUEST_BYTES),
            )
            if failure:
                self._record_event("PAPER_APP_API_INVALID_REQUEST", request_id,
                                   reason=failure[1], method="POST", route=route)
                self._respond_error(failure[0], failure[1], request_id, cors=True)
                return
            if route == "/session/bootstrap":
                if not allow_initial_admin_setup:
                    self._respond_error(404, "not_found", request_id, cors=True)
                    return
                if (set(body) != {"username", "password", "confirm"} or
                        not isinstance(body.get("username"), str) or
                        not isinstance(body.get("password"), str) or
                        body.get("confirm") is not True):
                    self._respond_error(400, "initial_admin_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    auth.bootstrap_first_admin(body["username"], body["password"])
                except Exception as exc:
                    from core.paper_trading.operator_auth import OperatorAuthError
                    status = 400 if isinstance(exc, (OperatorAuthError, ValueError)) else 503
                    self._respond_error(
                        409 if "already provisioned" in str(exc).lower() else status,
                        "initial_admin_setup_refused", request_id,
                        detail="Initial administrator setup was refused.", cors=True,
                    )
                    return
                self._send(201, _envelope(
                    request_id,
                    data={"admin_created": True,
                          "next_step": "Sign in with the administrator account."},
                    data_source="one-time local administrator setup",
                ), request_id=request_id, cors=True)
                return
            if route == "/session/login":
                if set(body) != {"username", "password"} or not all(
                        isinstance(body.get(key), str) for key in ("username", "password")):
                    self._record_event("PAPER_APP_API_INVALID_REQUEST", request_id,
                                       reason="login_fields_invalid", method="POST", route=route)
                    self._respond_error(400, "invalid_request", request_id, cors=True)
                    return
                try:
                    token, _principal = auth.authenticate(body["username"], body["password"])
                except Exception:
                    self._respond_error(401, "authentication_failed", request_id, cors=True)
                    return
                # This is the only application API response containing the
                # raw session token. It is never logged or persisted in the UI.
                payload = _envelope(request_id, data={"session_token": token},
                                    data_source="local operator authentication")
                self._send(200, payload, request_id=request_id, cors=True)
                return
            identity, failure = self._principal(request_id, route=route)
            if failure:
                self._respond_error(failure[0], failure[1], request_id, cors=True)
                return
            principal, _application_role, permissions = identity
            if route in _PAPER_LIFECYCLE_RESOLUTION_POST_ROUTES:
                if "paper_lifecycle.resolve" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if (set(body) != {"candle_id", "disposition", "reason",
                                  "evidence_references"} or
                        not isinstance(body.get("candle_id"), str) or
                        body.get("disposition") not in {
                            "CONFIRM_NO_EFFECT", "CONFIRM_EXISTING_EFFECT"} or
                        not isinstance(body.get("reason"), str) or
                        not isinstance(body.get("evidence_references"), list)):
                    self._respond_error(400, "invalid_lifecycle_resolution_request",
                                        request_id, cors=True)
                    return
                if body["disposition"] == "CONFIRM_EXISTING_EFFECT":
                    self._respond_error(
                        409, "existing_effect_resolution_not_supported",
                        request_id,
                        detail=("The persisted lifecycle state cannot prove a complete, "
                                "consistent existing effect without changing economic records. "
                                "The unresolved candle remains blocked."),
                        cors=True,
                    )
                    return
                matched = []
                for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
                    coordinator = getattr(runtime, "_paper_lifecycle", None)
                    if coordinator is None:
                        continue
                    try:
                        diagnostics = coordinator.monitoring_diagnostics()
                    except Exception:
                        continue
                    unresolved = diagnostics.get("unresolved_candles", [])
                    if any(str(item.get("candle_id") or "") == body["candle_id"]
                           for item in unresolved if isinstance(item, dict)):
                        matched.append((runtime, coordinator))
                if len(matched) != 1:
                    self._respond_error(409, "unresolved_candle_not_unique_or_unavailable",
                                        request_id, cors=True)
                    return
                try:
                    runtime, coordinator = matched[0]
                    runtime_snapshot = getattr(runtime, "lifecycle_resolution_state", None)
                    if not callable(runtime_snapshot):
                        raise RuntimeError("runtime cannot prove its current account/Trade checkpoint")
                    resolution = coordinator.resolve_no_effect(
                        auth=auth,
                        principal=principal,
                        candle_id=body["candle_id"],
                        reason=body["reason"],
                        evidence_references=body["evidence_references"],
                        runtime_state=runtime_snapshot(),
                    )
                except Exception as exc:
                    self._record_event(
                        "PAPER_APP_API_LIFECYCLE_RESOLUTION_REJECTED", request_id,
                        principal=principal, reason=type(exc).__name__, route=route,
                    )
                    self._respond_error(409, "lifecycle_resolution_rejected",
                                        request_id, detail=str(exc)[:300], cors=True)
                    return
                self._record_event(
                    "PAPER_APP_API_LIFECYCLE_RESOLVED_NO_EFFECT", request_id,
                    principal=principal, route=route, reason="resolved_no_effect",
                )
                self._send(200, _envelope(
                    request_id, data={**resolution, "runtime_restart_required": True},
                    data_source="authenticated PAPER lifecycle resolution",
                ), request_id=request_id, cors=True)
                return
            if route in _LOCAL_PAPER_ACCOUNT_POST_ROUTES:
                if not allow_initial_admin_setup or paper_account_profile_store is None:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "paper_account.configure" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if (set(body) != {"instrument_id", "starting_balance", "confirm"}
                        or body.get("confirm") is not True
                        or not isinstance(body.get("instrument_id"), str)):
                    self._respond_error(400, "invalid_paper_account_seed_request",
                                        request_id, cors=True)
                    return
                try:
                    from core.local_paper_account_profile import (
                        _amount,
                        canonical_paper_account_instrument_id,
                    )
                    normalized_amount, _numeric_amount = _amount(
                        body["starting_balance"]
                    )
                    requested_id = body["instrument_id"]
                    matched = []
                    for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
                        lifecycle = getattr(runtime, "_paper_lifecycle", None)
                        if lifecycle is None:
                            continue
                        runtime_id = canonical_paper_account_instrument_id(
                            getattr(lifecycle, "exchange", ""),
                            getattr(lifecycle, "instrument_id", ""),
                        )
                        if runtime_id == requested_id:
                            matched.append((runtime, lifecycle))
                    if len(matched) != 1:
                        raise ValueError("canonical instrument is not uniquely active")
                    _runtime, lifecycle = matched[0]
                    # Once lifecycle persistence exists, its balance is
                    # authoritative. Never rewrite or reseed an existing account.
                    if lifecycle._store.load_state() is not None:
                        raise ValueError(
                            "this instrument already has a persisted PAPER account; "
                            "its saved balance cannot be reseeded"
                        )
                    prior_profile = paper_account_profile_store.load()
                    previous_amount = prior_profile[
                        "starting_balances_decimal"
                    ].get(requested_id)
                    auth.record_action(
                        principal, "PAPER_LOCAL_ACCOUNT_STARTING_CAPITAL_SAVE_REQUEST",
                        details={"instrument_id": requested_id,
                                 "previous_starting_balance": previous_amount,
                                 "new_starting_balance": normalized_amount,
                                 "validation_result": "VALID",
                                 "apply_timing": "NEXT_LAUNCH"},
                        required_role="PAPER_ADMIN",
                    )
                    profile = paper_account_profile_store.save(
                        requested_id, body["starting_balance"],
                    )
                except Exception:
                    self._respond_error(400, "paper_account_seed_refused",
                                        request_id, cors=True)
                    return
                self._send(200, _envelope(
                    request_id, data=profile,
                    data_source="local PAPER per-instrument starting-capital profile",
                    verification_state="CONFIGURATION_ONLY",
                ), request_id=request_id, cors=True)
                return
            if route in _LOCAL_MARKET_DATA_POST_ROUTES:
                if not allow_initial_admin_setup or market_data_profile_store is None:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "market_data.configure" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="market_data.configure",
                        reason="local_market_data_configuration_not_granted",
                        method="POST", route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if route == "/market-data/public-candle-check":
                    symbol = body.get("symbol")
                    if (set(body) != {"symbol", "confirm"} or
                            body.get("confirm") is not True or
                            not isinstance(symbol, str) or
                            not re.fullmatch(r"[A-Za-z0-9._:-]{1,32}", symbol)):
                        self._respond_error(400, "invalid_public_candle_check_request",
                                            request_id, cors=True)
                        return
                    symbol = symbol.strip().upper()
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_PUBLIC_CANDLE_CHECK_REQUEST",
                            details={"exchange": "DELTA", "symbol": symbol,
                                     "resolution": "1m", "credentials_used": False},
                            required_role="PAPER_ADMIN",
                        )
                        tester = delta_candle_tester or _delta_public_candle_check
                        result = tester(symbol)
                    except Exception as exc:
                        result = {
                            "symbol": symbol,
                            "resolution": "1m",
                            "public_api_state": "UNAVAILABLE",
                            "candle_state": "UNAVAILABLE",
                            "error_type": type(exc).__name__,
                            "credentials_used": False,
                            "candle_finality": "NOT_ESTABLISHED",
                            "provider_permissions": "NOT_VERIFIED",
                        }
                    allowed_fields = {
                        "symbol", "resolution", "endpoint_host", "public_api_state",
                        "candle_state", "row_count", "valid_ohlc_rows",
                        "invalid_ohlc_rows", "timestamps_ordered",
                        "duplicate_timestamps", "internal_gap_intervals",
                        "latest_timestamp", "error_type",
                        "credentials_used", "candle_finality", "provider_permissions",
                    }
                    safe_result = {
                        "symbol": symbol,
                        "resolution": "1m",
                        "credentials_used": False,
                        "candle_finality": "NOT_ESTABLISHED",
                        "provider_permissions": "NOT_VERIFIED",
                    }
                    if isinstance(result, dict):
                        safe_result.update({key: result[key] for key in allowed_fields
                                            if key in result and key not in {
                                                "symbol", "resolution", "credentials_used",
                                                "candle_finality", "provider_permissions",
                                            }})
                    else:
                        safe_result.update({
                            "public_api_state": "INVALID_RESPONSE",
                            "candle_state": "INVALID_RESPONSE",
                        })
                    self._send(200, _envelope(
                        request_id, data=safe_result,
                        data_source="Delta Global public 1m candle diagnostic",
                        verification_state="DIAGNOSTIC_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                base_fields = {"transport", "max_age_seconds", "confirm"}
                allowed_fields = base_fields | {"symbols"}
                if (set(body) not in (base_fields, allowed_fields)
                        or body.get("confirm") is not True
                        or not isinstance(body.get("transport"), str)):
                    self._respond_error(400, "invalid_market_data_profile_request",
                                        request_id, cors=True)
                    return
                try:
                    auth.record_action(
                        principal, "PAPER_LOCAL_MARKET_DATA_PROFILE_SAVE_REQUEST",
                        details={"transport": body["transport"],
                                 "max_age_seconds": body["max_age_seconds"],
                                 "symbols": body.get("symbols"),
                                 "apply_timing": "NEXT_LAUNCH"},
                        required_role="PAPER_ADMIN",
                    )
                    if "symbols" in body:
                        profile = market_data_profile_store.save(
                            body["transport"], body["max_age_seconds"],
                            symbols=body["symbols"],
                        )
                    else:
                        profile = market_data_profile_store.save(
                            body["transport"], body["max_age_seconds"],
                        )
                except Exception:
                    self._respond_error(400, "market_data_profile_refused",
                                        request_id, cors=True)
                    return
                self._send(200, _envelope(
                    request_id, data=profile,
                    data_source="local PAPER market-data startup profile",
                    verification_state="CONFIGURATION_ONLY",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_RUNTIME_ADMISSION_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.run",
                        reason="runtime_admission_operation_not_granted", method="POST",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id, cors=True)
                    return
                if route.endswith("/live-preview"):
                    expected = {"symbol", "timeframe", "confirm"}
                    action = "PAPER_RUNTIME_ADMISSION_LIVE_PREVIEW_REQUEST"
                elif route.endswith("/assess"):
                    expected = {"session_id", "dataset_sha256", "confirm"}
                    action = "PAPER_RUNTIME_ADMISSION_ASSESS_REQUEST"
                elif route.endswith("/reconcile"):
                    expected = {"session_id", "confirm"}
                    action = "PAPER_RUNTIME_ACCUMULATION_RECONCILE_REQUEST"
                elif route.endswith("/bind"):
                    expected = {"admission_id", "dataset_sha256", "start_timestamp",
                                "end_timestamp_exclusive", "confirm"}
                    action = "PAPER_RUNTIME_ADMISSION_BIND_REQUEST"
                else:
                    expected = {"admission_id", "reason", "confirm"}
                    action = "PAPER_RUNTIME_ADMISSION_REVOKE_REQUEST"
                if set(body) != expected or body.get("confirm") is not True:
                    self._respond_error(400, "explicit_runtime_admission_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    auth.record_action(
                        principal, action,
                        details={key: body[key] for key in expected if key != "confirm"},
                        required_role="PAPER_ADMIN",
                    )
                    if route.endswith("/live-preview"):
                        if (not isinstance(body["symbol"], str)
                                or not isinstance(body["timeframe"], str)):
                            raise ValueError("admission preview fields have invalid types")
                        result = backtest_service.preview_live_accumulation_admission(
                            body["symbol"], body["timeframe"])
                    elif route.endswith("/assess"):
                        if (not isinstance(body["session_id"], str)
                                or not isinstance(body["dataset_sha256"], str)):
                            raise ValueError("session_id and dataset_sha256 must be strings")
                        result = backtest_service.assess_runtime_admission(
                            body["session_id"], body["dataset_sha256"])
                    elif route.endswith("/reconcile"):
                        if not isinstance(body["session_id"], str):
                            raise ValueError("session_id must be a string")
                        result = backtest_service.reconcile_accumulation_session(
                            body["session_id"])
                    elif route.endswith("/bind"):
                        if (not isinstance(body["admission_id"], str)
                                or not isinstance(body["dataset_sha256"], str)
                                or isinstance(body["start_timestamp"], bool)
                                or not isinstance(body["start_timestamp"], int)
                                or isinstance(body["end_timestamp_exclusive"], bool)
                                or not isinstance(body["end_timestamp_exclusive"], int)):
                            raise ValueError("admission binding fields have invalid types")
                        result = backtest_service.attach_runtime_admission(
                            body["dataset_sha256"], body["admission_id"],
                            start_timestamp=body["start_timestamp"],
                            end_timestamp_exclusive=body["end_timestamp_exclusive"],
                        )
                    else:
                        if not isinstance(body["admission_id"], str):
                            raise ValueError("admission_id must be a string")
                        result = backtest_service.revoke_runtime_admission(
                            body["admission_id"], reason=body["reason"])
                except Exception as exc:
                    detail = str(exc)[:180]
                    self._respond_error(400, "runtime_admission_operation_refused",
                                        request_id, detail=detail, cors=True)
                    return
                self._send(200, _envelope(
                    request_id, data=result,
                    data_source="canonical runtime-window admission registry",
                    verification_state=result.get("status") or result.get("readiness")
                    or "ASSESSMENT_RECORDED",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_DATASET_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.run",
                        reason="local_dataset_import_not_granted", method="POST",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id, cors=True)
                    return
                is_archive_import = route == "/research/datasets/archive"
                if ((set(body) != {"archive_json", "confirm"} if is_archive_import
                     else set(body) != {"dataset_json", "confirm"})
                        or body.get("confirm") is not True
                        or not isinstance(body.get(
                            "archive_json" if is_archive_import else "dataset_json"), str)):
                    self._respond_error(400, "explicit_dataset_import_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    auth.record_action(
                        principal, "PAPER_LOCAL_RESEARCH_DATASET_IMPORT_REQUEST",
                        details={"json_characters": len(body[
                            "archive_json" if is_archive_import else "dataset_json"]),
                                 "confirm": True},
                        required_role="PAPER_ADMIN",
                    )
                    imported = (backtest_service.import_terminal_archive(body["archive_json"])
                                if is_archive_import
                                else backtest_service.import_dataset(body["dataset_json"]))
                except Exception as exc:
                    from core.monitoring.research_backtest_service import BacktestRequestError
                    if isinstance(exc, BacktestRequestError):
                        self._respond_error(400, "local_dataset_import_refused",
                                            request_id,
                                            detail=str(exc)[:180], cors=True)
                    else:
                        self._respond_error(503, "local_dataset_import_unavailable",
                                            request_id, cors=True)
                    return
                self._send(201, _envelope(
                    request_id, data=imported,
                    data_source="operator-supplied local candle dataset",
                    verification_state=imported.get("timing_class") or "UNVERIFIED_LOCAL_CACHE",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_CONFIGURATION_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.run",
                        reason="saved_research_configuration_not_granted",
                        method="POST", route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if route == "/research/configurations":
                    expected = {"name", "strategy_id", "dataset_sha256",
                                "start_timestamp", "end_timestamp", "confirm"}
                else:
                    expected = {"configuration_id", "confirm"}
                if set(body) != expected or body.get("confirm") is not True:
                    self._respond_error(400, "saved_configuration_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    if route == "/research/configurations":
                        auth.record_action(
                            principal, "PAPER_LOCAL_DIAGNOSTIC_CONFIGURATION_SAVE",
                            details={"name": body.get("name"),
                                     "strategy_id": body.get("strategy_id"),
                                     "dataset_sha256": body.get("dataset_sha256"),
                                     "start_timestamp": body.get("start_timestamp"),
                                     "end_timestamp": body.get("end_timestamp")},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.save_configuration(
                            name=body["name"],
                            strategy_id=body["strategy_id"],
                            dataset_sha256=body["dataset_sha256"],
                            start_timestamp=body["start_timestamp"],
                            end_timestamp=body["end_timestamp"],
                        )
                        message = "saved diagnostic configuration"
                        status = 201
                    else:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DIAGNOSTIC_CONFIGURATION_DELETE",
                            details={"configuration_id": body.get("configuration_id")},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.delete_configuration(
                            body["configuration_id"],
                        )
                        message = "deleted diagnostic configuration"
                        status = 200
                except Exception as exc:
                    from core.monitoring.research_backtest_service import BacktestRequestError
                    if isinstance(exc, BacktestRequestError):
                        code = 400
                    else:
                        code = 503
                    self._send(code, _error(
                        request_id, "saved_configuration_refused" if code == 400
                        else "saved_configurations_unavailable",
                        detail=str(exc)[:180] if code == 400 else None,
                    ), request_id=request_id, cors=True)
                    return
                self._send(status, _envelope(
                    request_id, data=result, data_source=message,
                    verification_state="DIAGNOSTIC_ONLY_UNVERIFIED_LOCAL_CACHE",
                ), request_id=request_id, cors=True)
                return
            if route in _DISCOVERY_POST_ROUTES:
                if discovery_scheduler is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.run",
                        reason="discovery_not_granted", method="POST",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id, cors=True)
                    return
                if route == "/research/discovery/start":
                    if set(body) != {"symbol", "confirm"} \
                            or body.get("confirm") is not True \
                            or not isinstance(body.get("symbol"), str) \
                            or not body["symbol"].strip():
                        self._respond_error(400, "explicit_discovery_start_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_AUTONOMOUS_DISCOVERY_START",
                            details={"symbol": body["symbol"].strip().upper()},
                            required_role="PAPER_ADMIN",
                        )
                        workflow = discovery_scheduler.enqueue(
                            body["symbol"].strip().upper(), source="MANUAL")
                    except Exception as exc:
                        self._send(503, _error(
                            request_id, "discovery_start_unavailable",
                            detail=str(exc)[:180]),
                            request_id=request_id, cors=True)
                        return
                    if workflow.get("state") in ("DETECTED", "REGISTERED"):
                        threading.Thread(
                            target=discovery_scheduler.run_workflow,
                            args=(workflow["workflow_id"],),
                            name="QuantEngineDiscovery", daemon=True,
                        ).start()
                    self._send(202, _envelope(
                        request_id, data=workflow,
                        data_source="autonomous discovery scheduler",
                        verification_state="RESEARCH_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/discovery/cancel":
                    if set(body) != {"workflow_id", "confirm"} \
                            or body.get("confirm") is not True:
                        self._respond_error(400, "explicit_discovery_cancel_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        cancelled = discovery_scheduler.request_cancel(body["workflow_id"])
                    except Exception:
                        self._send(503, _error(request_id, "discovery_cancel_unavailable"),
                                   request_id=request_id, cors=True)
                        return
                    if cancelled is None:
                        self._respond_error(404, "discovery_workflow_not_found",
                                            request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data=cancelled,
                        data_source="autonomous discovery scheduler",
                        verification_state="RESEARCH_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                # reconcile
                if set(body) != {"confirm"} or body.get("confirm") is not True:
                    self._respond_error(400, "explicit_discovery_reconcile_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    manager = getattr(engine, "universe_manager", None)
                    symbols = []
                    if manager is not None and callable(getattr(manager, "executable_symbols", None)):
                        symbols = list(manager.executable_symbols())
                    if not symbols and callable(getattr(backtest_service, "list_datasets", None)):
                        symbols = sorted({d["symbol"] for d in backtest_service.list_datasets()})
                    enqueued = discovery_scheduler.reconcile_existing(symbols)
                except Exception:
                    self._send(503, _error(request_id, "discovery_reconcile_unavailable"),
                               request_id=request_id, cors=True)
                    return
                self._send(202, _envelope(
                    request_id, data={"enqueued": enqueued},
                    data_source="autonomous discovery scheduler",
                    verification_state="RESEARCH_ONLY",
                ), request_id=request_id, cors=True)
                return
            if route in _AI_OPERATOR_POST_ROUTES:
                if ai_operator is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.run",
                        reason="ai_operator_not_granted", method="POST",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id, cors=True)
                    return
                if route == "/research/ai/tasks":
                    if set(body) not in ({"objective", "confirm"},
                                         {"objective", "mode", "confirm"}) \
                            or body.get("confirm") is not True \
                            or not isinstance(body.get("objective"), str) \
                            or not body["objective"].strip() \
                            or len(body["objective"]) > 2000:
                        self._respond_error(400, "explicit_ai_task_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_AI_OPERATOR_TASK_SUBMIT",
                            details={"objective_characters": len(body["objective"]),
                                     "mode": body.get("mode") or "OBSERVE"},
                            required_role="PAPER_ADMIN",
                        )
                        task = ai_operator.submit_objective(
                            body["objective"], body.get("mode") or "OBSERVE")
                    except Exception as exc:
                        from core.ai_operator.safety_policy import SafetyRefusal
                        refused = isinstance(exc, SafetyRefusal)
                        self._send(409 if refused else 503, _error(
                            request_id,
                            "ai_task_refused" if refused else "ai_task_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    if task.get("state") != "BLOCKED":
                        threading.Thread(
                            target=ai_operator.execute, args=(task["task_id"],),
                            name="QuantEngineAiOperator", daemon=True,
                        ).start()
                    self._send(202, _envelope(
                        request_id, data=task,
                        data_source="bounded AI operator workflow",
                        verification_state="RESEARCH_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                # cancel
                if set(body) != {"task_id", "confirm"} or body.get("confirm") is not True:
                    self._respond_error(400, "explicit_ai_task_cancel_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    auth.record_action(
                        principal, "PAPER_AI_OPERATOR_TASK_CANCEL",
                        details={"task_id": body.get("task_id")},
                        required_role="PAPER_ADMIN",
                    )
                    cancelled = ai_operator.cancel_task(body["task_id"])
                except Exception:
                    self._send(503, _error(request_id, "ai_task_cancel_unavailable"),
                               request_id=request_id, cors=True)
                    return
                if cancelled is None:
                    self._respond_error(404, "ai_task_not_found", request_id, cors=True)
                    return
                self._send(200, _envelope(
                    request_id, data=cancelled,
                    data_source="bounded AI operator workflow",
                    verification_state="RESEARCH_ONLY",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_BACKTEST_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal, permission="research.run",
                        reason="diagnostic_backtest_not_granted", method="POST",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id, cors=True)
                    return
                if route == "/research/backtests/cancel":
                    if set(body) != {"job_id", "confirm"} or body.get("confirm") is not True:
                        self._respond_error(400, "explicit_job_cancel_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DIAGNOSTIC_JOB_CANCEL_REQUEST",
                            details={"job_id": body.get("job_id")},
                            required_role="PAPER_ADMIN",
                        )
                        cancelled = backtest_service.cancel_job(body["job_id"])
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        code = "diagnostic_job_cancel_refused" if isinstance(exc, BacktestRequestError) else "diagnostic_job_cancel_unavailable"
                        status = 409 if isinstance(exc, BacktestRequestError) else 503
                        self._send(status, _error(request_id, code,
                                                  detail=str(exc)[:180] if status == 409 else None),
                                   request_id=request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data=cancelled,
                        data_source="bounded local diagnostic queue",
                        verification_state="CANCELLED_BEFORE_EXECUTION",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/backtests/retry":
                    if (set(body) not in ({"job_id", "confirm"},
                                           {"job_id", "priority", "confirm"})
                            or body.get("confirm") is not True):
                        self._respond_error(400, "explicit_job_retry_confirmation_required",
                                            request_id, cors=True)
                        return
                    priority = body.get("priority", 0)
                    if (isinstance(priority, bool) or not isinstance(priority, int)
                            or not -10 <= priority <= 10):
                        self._respond_error(400, "invalid_diagnostic_job_priority",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DIAGNOSTIC_JOB_RETRY_REQUEST",
                            details={"job_id": body.get("job_id"), "priority": priority},
                            required_role="PAPER_ADMIN",
                        )
                        retried = backtest_service.retry_job(body["job_id"], priority=priority)
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(409 if refused else 503, _error(
                            request_id,
                            "diagnostic_job_retry_refused" if refused else "diagnostic_job_retry_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(202, _envelope(
                        request_id, data=retried,
                        data_source="bounded local diagnostic queue",
                        verification_state="RETRY_QUEUED_DIAGNOSTIC_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/backtests/reproduce":
                    if set(body) != {"job_id", "confirm"} or body.get("confirm") is not True:
                        self._respond_error(400, "explicit_job_reproduction_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DIAGNOSTIC_JOB_REPRODUCE_REQUEST",
                            details={"job_id": body.get("job_id")},
                            required_role="PAPER_ADMIN",
                        )
                        reproduced = backtest_service.reproduce_job(body["job_id"])
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(409 if refused else 503, _error(
                            request_id,
                            "diagnostic_job_reproduction_refused" if refused else "diagnostic_job_reproduction_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(202, _envelope(
                        request_id, data=reproduced,
                        data_source="bounded local diagnostic queue",
                        verification_state="REPRODUCTION_QUEUED_DIAGNOSTIC_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                direct_fields = {"strategy_id", "dataset_sha256",
                                 "start_timestamp", "end_timestamp", "confirm"}
                walk_forward_fields = direct_fields | {
                    "walk_forward", "train_bars", "test_bars", "step_bars",
                }
                direct_cost_fields = direct_fields | {"execution_costs"}
                walk_forward_cost_fields = walk_forward_fields | {"execution_costs"}
                saved_fields = {"configuration_id", "confirm"}
                request_fields = set(body) - {"priority"}
                priority = body.get("priority", 0)
                if (request_fields not in (direct_fields, walk_forward_fields,
                                           direct_cost_fields,
                                           walk_forward_cost_fields, saved_fields)
                        or body.get("confirm") is not True
                        or (request_fields in (walk_forward_fields,
                                               walk_forward_cost_fields)
                            and body.get("walk_forward") is not True)
                        or isinstance(priority, bool) or not isinstance(priority, int)
                        or not -10 <= priority <= 10):
                    self._respond_error(400, "explicit_backtest_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    is_saved = request_fields == saved_fields
                    is_walk_forward = request_fields in (walk_forward_fields,
                                                         walk_forward_cost_fields)
                    uses_cost_assumptions = request_fields in (
                        direct_cost_fields, walk_forward_cost_fields,
                    )
                    if not is_saved and not uses_cost_assumptions:
                        # Fail closed: new research submissions must carry
                        # an explicit cost scenario. Zero-cost defaults
                        # from settings may never silently enter a new
                        # research result (saved configurations and
                        # reproductions keep their recorded assumptions).
                        self._respond_error(400, "explicit_cost_scenario_required",
                                            request_id, cors=True)
                        return
                    action = ("PAPER_LOCAL_DIAGNOSTIC_BACKTEST_FROM_CONFIGURATION"
                              if is_saved else
                              "PAPER_LOCAL_DIAGNOSTIC_WALK_FORWARD_REQUEST"
                              if is_walk_forward else
                              "PAPER_LOCAL_DIAGNOSTIC_BACKTEST_REQUEST")
                    auth.record_action(
                        principal,
                        action,
                        details=({"configuration_id": body.get("configuration_id")}
                                 if is_saved else
                                 {"dataset_sha256": body.get("dataset_sha256"),
                                  "start_timestamp": body.get("start_timestamp"),
                                  "end_timestamp": body.get("end_timestamp"),
                                  "priority": priority,
                                  **({"execution_costs": body.get("execution_costs")}
                                     if uses_cost_assumptions else {}),
                                  **({"walk_forward": True,
                                      "train_bars": body.get("train_bars"),
                                      "test_bars": body.get("test_bars"),
                                      "step_bars": body.get("step_bars")}
                                     if is_walk_forward else {})}),
                        required_role="PAPER_ADMIN",
                    )
                    if is_saved:
                        job = (backtest_service.submit_configuration(body["configuration_id"])
                               if priority == 0 else
                               backtest_service.submit_configuration(
                                   body["configuration_id"], priority=priority,
                               ))
                    else:
                        job = backtest_service.submit(
                            strategy_id=body["strategy_id"],
                            dataset_sha256=body["dataset_sha256"],
                            start_timestamp=body["start_timestamp"],
                            end_timestamp=body["end_timestamp"],
                            priority=priority,
                            walk_forward=(
                                {"train_bars": body["train_bars"],
                                 "test_bars": body["test_bars"],
                                 "step_bars": body["step_bars"]}
                                if is_walk_forward else None
                            ),
                            execution_cost_overrides=(body.get("execution_costs")
                                                      if uses_cost_assumptions else None),
                        )
                except Exception as exc:
                    from core.monitoring.research_backtest_service import (
                        BacktestPolicyUnavailable, BacktestRequestError,
                    )
                    if isinstance(exc, BacktestPolicyUnavailable):
                        status, code = 409, "strategy_policy_unavailable"
                    elif isinstance(exc, BacktestRequestError):
                        status, code = 400, "diagnostic_backtest_refused"
                    else:
                        status, code = 503, "diagnostic_backtest_unavailable"
                    self._send(status, _error(
                        request_id, code,
                        detail=str(exc)[:180] if status in (400, 409) else None,
                    ), request_id=request_id, cors=True)
                    return
                self._send(202, _envelope(
                    request_id, data=job,
                    data_source="bounded local diagnostic replay",
                    verification_state="UNVERIFIED_LOCAL_CACHE",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_CAMPAIGN_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if route == "/research/ranking":
                    expected = {"weights", "min_trades"}
                    weights = body.get("weights")
                    min_trades = body.get("min_trades")
                    if (set(body) != expected or not isinstance(weights, dict)
                            or isinstance(min_trades, bool)
                            or not isinstance(min_trades, int)
                            or not 1 <= min_trades <= 1_000_000):
                        self._respond_error(400, "invalid_research_ranking_configuration",
                                            request_id, cors=True)
                        return
                    try:
                        weights = _normalized_research_ranking_weights(weights)
                        auth.record_action(
                            principal, "PAPER_RESEARCH_RANKING_CONFIGURATION",
                            details={"weights": weights, "minimum_trades": min_trades},
                            required_role="PAPER_ADMIN",
                        )
                        ranking = backtest_service.research_ranking(
                            weights=weights, min_trades=min_trades,
                        )
                    except ValueError:
                        self._respond_error(400, "invalid_research_ranking_configuration",
                                            request_id, cors=True)
                        return
                    except Exception:
                        self._respond_error(503, "research_ranking_unavailable",
                                            request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data=ranking,
                        data_source="saved local diagnostic result records",
                        verification_state="RESEARCH_ONLY_NO_PROMOTION",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/candidates/holdout":
                    expected = {"candidate_version_id", "dataset_sha256",
                                "opportunity_sha256", "confirm_unseen_holdout", "confirm"}
                    if (set(body) != expected or body.get("confirm") is not True
                            or body.get("confirm_unseen_holdout") is not True
                            or any(not isinstance(body.get(key), str) for key in (
                                "candidate_version_id", "dataset_sha256", "opportunity_sha256"))):
                        self._respond_error(400, "explicit_unseen_holdout_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_CANDIDATE_HOLDOUT_DIAGNOSTIC",
                            details={"candidate_version_id": body["candidate_version_id"],
                                     "dataset_sha256": body["dataset_sha256"]},
                            required_role="PAPER_ADMIN",
                        )
                        report = backtest_service.run_candidate_holdout_diagnostic(
                            candidate_version_id=body["candidate_version_id"],
                            dataset_sha256=body["dataset_sha256"],
                            opportunity_sha256=body["opportunity_sha256"],
                            confirm_unseen_holdout=True,
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "candidate_holdout_refused" if refused else "candidate_holdout_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(201, _envelope(
                        request_id, data=report,
                        data_source="content-addressed candidate and chronological local holdout replay",
                        verification_state="UNVERIFIED_CHRONOLOGICAL_HOLDOUT_DIAGNOSTIC",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/candidates/validation-suite":
                    expected = {"candidate_version_id", "periods",
                                "confirm_unseen_holdouts", "confirm"}
                    if (set(body) != expected or body.get("confirm") is not True
                            or body.get("confirm_unseen_holdouts") is not True
                            or not isinstance(body.get("candidate_version_id"), str)
                            or not isinstance(body.get("periods"), list)):
                        self._respond_error(400, "explicit_validation_suite_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_CANDIDATE_VALIDATION_SUITE",
                            details={"candidate_version_id": body["candidate_version_id"],
                                     "period_count": len(body["periods"])},
                            required_role="PAPER_ADMIN",
                        )
                        report = backtest_service.run_candidate_validation_suite(
                            candidate_version_id=body["candidate_version_id"],
                            periods=body["periods"],
                            confirm_unseen_holdouts=True,
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "candidate_validation_suite_refused" if refused else "candidate_validation_suite_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(201, _envelope(
                        request_id, data=report,
                        data_source="content-addressed candidate and ordered local holdout periods",
                        verification_state="MULTI_PERIOD_UNVERIFIED_CHRONOLOGICAL_DIAGNOSTIC",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/candidates/save":
                    if (set(body) != {"job_id", "confirm"}
                            or body.get("confirm") is not True
                            or not isinstance(body.get("job_id"), str)):
                        self._respond_error(400, "explicit_candidate_version_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_CANDIDATE_VERSION_SAVE",
                            details={"job_id": body["job_id"]},
                            required_role="PAPER_ADMIN",
                        )
                        candidate = backtest_service.save_candidate_version(body["job_id"])
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "research_candidate_save_refused" if refused else "research_candidate_save_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(201, _envelope(
                        request_id, data=candidate,
                        data_source="completed content-addressed campaign result",
                        verification_state="RESEARCH_ONLY_NOT_REGISTERED",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/candidates/validation-version":
                    if (set(body) != {"report_sha256", "confirm"}
                            or body.get("confirm") is not True
                            or not isinstance(body.get("report_sha256"), str)):
                        self._respond_error(400, "explicit_validation_version_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_VALIDATION_VERSION_SAVE",
                            details={"report_sha256": body["report_sha256"]},
                            required_role="PAPER_ADMIN",
                        )
                        candidate = backtest_service.save_validation_version(
                            body["report_sha256"],
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "research_validation_version_save_refused" if refused else "research_validation_version_save_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(201, _envelope(
                        request_id, data=candidate,
                        data_source="content-addressed multi-period research validation report",
                        verification_state="RESEARCH_ONLY_NOT_REGISTERED_VALIDATION_VERSION",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/campaigns/run":
                    if (set(body) not in ({"campaign_id", "confirm"},
                                           {"campaign_id", "priority", "confirm"})
                            or body.get("confirm") is not True):
                        self._respond_error(400, "explicit_campaign_run_confirmation_required",
                                            request_id, cors=True)
                        return
                    priority = body.get("priority", 0)
                    if (isinstance(priority, bool) or not isinstance(priority, int)
                            or not -10 <= priority <= 10):
                        self._respond_error(400, "invalid_diagnostic_job_priority",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_CAMPAIGN_QUEUE_REQUEST",
                            details={"campaign_id": body.get("campaign_id"),
                                     "priority": priority},
                            required_role="PAPER_ADMIN",
                        )
                        jobs = backtest_service.submit_campaign(
                            body["campaign_id"], priority=priority,
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "research_campaign_run_refused" if refused else "research_campaign_run_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(202, _envelope(
                        request_id, data={"campaign_id": body["campaign_id"],
                                          "jobs": jobs,
                                          "classification": "COUNTERFACTUAL_ONLY_UNVERIFIED_INPUTS"},
                        data_source="bounded frozen 9C counterfactual job queue",
                        verification_state="RESEARCH_ONLY_UNVERIFIED_INPUTS",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/campaigns/report":
                    if (set(body) != {"campaign_id", "confirm"}
                            or body.get("confirm") is not True
                            or not isinstance(body.get("campaign_id"), str)):
                        self._respond_error(400, "explicit_campaign_report_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_CAMPAIGN_REPORT_REQUEST",
                            details={"campaign_id": body["campaign_id"]},
                            required_role="PAPER_ADMIN",
                        )
                        report = backtest_service.campaign_evidence_report(
                            body["campaign_id"]
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "research_campaign_report_refused" if refused else "research_campaign_report_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data=report,
                        data_source="persisted bounded campaign job and result artifacts",
                        verification_state=report["classification"],
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/campaigns/advisory":
                    if (set(body) != {"campaign_id", "confirm"}
                            or body.get("confirm") is not True
                            or not isinstance(body.get("campaign_id"), str)):
                        self._respond_error(400, "explicit_campaign_advisory_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_CAMPAIGN_ADVISORY_REQUEST",
                            details={"campaign_id": body["campaign_id"],
                                     "provider": "deterministic-null"},
                            required_role="PAPER_ADMIN",
                        )
                        report = backtest_service.campaign_advisory_report(
                            body["campaign_id"]
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "research_campaign_advisory_refused" if refused else "research_campaign_advisory_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data=report,
                        data_source="bounded local QuantEngine 9H researcher",
                        verification_state=report["classification"],
                    ), request_id=request_id, cors=True)
                    return
                if route == "/research/campaigns/interpret":
                    if (set(body) != {"campaign_id", "provider", "confirm",
                                      "confirm_external_transfer"}
                            or body.get("confirm") is not True
                            or body.get("confirm_external_transfer") is not True
                            or not isinstance(body.get("campaign_id"), str)
                            or not isinstance(body.get("provider"), str)):
                        self._respond_error(400, "explicit_external_research_transfer_confirmation_required",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_EXTERNAL_AI_INTERPRETATION_REQUEST",
                            details={"campaign_id": body["campaign_id"],
                                     "provider": body["provider"],
                                     "external_transfer_confirmed": True},
                            required_role="PAPER_ADMIN",
                        )
                        report = backtest_service.campaign_advisory_report(
                            body["campaign_id"], provider_name=body["provider"],
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "external_research_interpretation_refused" if refused else "external_research_interpretation_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data=report,
                        data_source="explicitly authorized external advisory provider and local research evidence",
                        verification_state=report["classification"],
                    ), request_id=request_id, cors=True)
                    return
                expected = {"hypothesis", "ranges", "max_experiments",
                            "base_configuration", "confirm"}
                if (set(body) != expected or body.get("confirm") is not True
                        or not isinstance(body.get("ranges"), dict)
                        or not isinstance(body.get("max_experiments"), int)
                        or isinstance(body.get("max_experiments"), bool)):
                    self._respond_error(400, "invalid_research_campaign_request",
                                        request_id, cors=True)
                    return
                try:
                    auth.record_action(
                        principal, "PAPER_RESEARCH_CAMPAIGN_CREATE_REQUEST",
                        details={"max_experiments": body["max_experiments"],
                                 "range_axes": sorted(body["ranges"]),
                                 "hypothesis_id": "assigned_by_campaign_registry"},
                        required_role="PAPER_ADMIN",
                    )
                    result = backtest_service.create_campaign(
                        hypothesis=body["hypothesis"], ranges=body["ranges"],
                        max_experiments=body["max_experiments"],
                        base_configuration=body["base_configuration"],
                    )
                except Exception as exc:
                    from core.monitoring.research_backtest_service import BacktestRequestError
                    if isinstance(exc, BacktestRequestError):
                        self._send(400, _error(request_id,
                                               "research_campaign_refused",
                                               detail=str(exc)[:180]),
                                   request_id=request_id, cors=True)
                    else:
                        self._respond_error(503, "research_campaign_unavailable",
                                            request_id, cors=True)
                    return
                self._send(201, _envelope(
                    request_id, data=result,
                    data_source="local immutable research campaign registry",
                    verification_state="RESEARCH_ONLY_NOT_EXECUTED",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_OPPORTUNITY_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if route == "/research/opportunities/from-backtest":
                    if (set(body) != {"job_id", "confirm"}
                            or body.get("confirm") is not True
                            or not isinstance(body.get("job_id"), str)):
                        self._respond_error(
                            400, "explicit_backtest_opportunity_derivation_confirmation_required",
                            request_id, cors=True,
                        )
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_RESEARCH_BACKTEST_OPPORTUNITY_DERIVATION_REQUEST",
                            details={"job_id": body["job_id"]},
                            required_role="PAPER_ADMIN",
                        )
                        imported = backtest_service.derive_opportunity_archive_from_backtest(
                            body["job_id"],
                        )
                    except Exception as exc:
                        from core.monitoring.research_backtest_service import BacktestRequestError
                        refused = isinstance(exc, BacktestRequestError)
                        self._send(400 if refused else 503, _error(
                            request_id,
                            "backtest_opportunity_derivation_refused" if refused else
                            "backtest_opportunity_derivation_unavailable",
                            detail=str(exc)[:180] if refused else None,
                        ), request_id=request_id, cors=True)
                        return
                    self._send(201, _envelope(
                        request_id, data=imported,
                        data_source="explicitly derived local canonical backtest trades",
                        verification_state=(
                            "BACKTEST_DERIVED_CONDITIONAL_POPULATION_NOT_MARKET_EVENTS"
                        ),
                    ), request_id=request_id, cors=True)
                    return
                if (set(body) != {"opportunity_json", "confirm"}
                        or body.get("confirm") is not True
                        or not isinstance(body.get("opportunity_json"), str)):
                    self._respond_error(400, "explicit_opportunity_import_confirmation_required",
                                        request_id, cors=True)
                    return
                try:
                    auth.record_action(
                        principal, "PAPER_RESEARCH_OPPORTUNITY_IMPORT_REQUEST",
                        details={"byte_count": len(body["opportunity_json"].encode("utf-8")),
                                 "artifact_type": "9A_OPPORTUNITY_JOURNAL"},
                        required_role="PAPER_ADMIN",
                    )
                    imported = backtest_service.import_opportunity_archive(
                        body["opportunity_json"],
                    )
                except Exception as exc:
                    from core.monitoring.research_backtest_service import BacktestRequestError
                    refused = isinstance(exc, BacktestRequestError)
                    self._send(400 if refused else 503, _error(
                        request_id,
                        "opportunity_archive_refused" if refused else "opportunity_archive_unavailable",
                        detail=str(exc)[:180] if refused else None,
                    ), request_id=request_id, cors=True)
                    return
                self._send(201, _envelope(
                    request_id, data=imported,
                    data_source="local immutable content-addressed 9A journal archive",
                    verification_state="UNVERIFIED_IMPORTED_JOURNAL",
                ), request_id=request_id, cors=True)
                return
            if route in _RESEARCH_EXPIRY_SQUEEZE_POST_ROUTES:
                if backtest_service is None or not allow_initial_admin_setup:
                    self._respond_error(404, "operation_unavailable", request_id,
                                        cors=True)
                    return
                if "research.run" not in permissions:
                    self._respond_error(403, "permission_denied", request_id,
                                        cors=True)
                    return
                if route == "/research/expiry-squeeze/journals":
                    required = {"journal_jsonl", "session_id", "confirm"}
                    valid = (set(body) == required and body.get("confirm") is True
                             and isinstance(body.get("journal_jsonl"), str)
                             and isinstance(body.get("session_id"), str))
                elif route == "/research/expiry-squeeze/labels":
                    required = {"journal_sha256", "as_of", "confirm"}
                    optional = {"horizons_minutes"}
                    valid = (required.issubset(body) and set(body).issubset(required | optional)
                             and body.get("confirm") is True
                             and isinstance(body.get("journal_sha256"), str)
                             and isinstance(body.get("as_of"), str)
                             and (body.get("horizons_minutes") is None
                                  or isinstance(body.get("horizons_minutes"), list)))
                elif route == "/research/expiry-squeeze/recorder/start":
                    valid = (set(body) == {"session_id", "expiry", "timestamp", "confirm"}
                             and body.get("confirm") is True
                             and isinstance(body.get("session_id"), str)
                             and isinstance(body.get("expiry"), str)
                             and isinstance(body.get("timestamp"), str))
                elif route == "/research/expiry-squeeze/recorder/stop":
                    required = {"session_id", "timestamp", "confirm"}
                    optional = {"reason"}
                    valid = (required.issubset(body) and set(body).issubset(required | optional)
                             and body.get("confirm") is True
                             and isinstance(body.get("session_id"), str)
                             and isinstance(body.get("timestamp"), str))
                else:
                    required = {"journal_sha256", "instrument", "decision_timestamp",
                                "research_config", "confirm"}
                    optional = {"bid", "ask", "index_bar"}
                    valid = (required.issubset(body) and set(body).issubset(required | optional)
                             and body.get("confirm") is True
                             and isinstance(body.get("journal_sha256"), str)
                             and isinstance(body.get("instrument"), dict)
                             and isinstance(body.get("decision_timestamp"), str)
                             and isinstance(body.get("research_config"), dict))
                if not valid:
                    self._respond_error(400, "invalid_expiry_squeeze_research_request",
                                        request_id, cors=True)
                    return
                try:
                    if route == "/research/expiry-squeeze/journals":
                        payload = body["journal_jsonl"]
                        auth.record_action(
                            principal, "PAPER_SENSEX_RESEARCH_JOURNAL_IMPORT",
                            details={"utf8_bytes": len(payload.encode("utf-8")),
                                     "session_id": body["session_id"],
                                     "provider_authentication": "NOT_ESTABLISHED"},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.import_expiry_squeeze_journal(
                            payload, body["session_id"],
                        )
                        source = "verified local SENSEX journal hash chain"
                        verification = "UNVERIFIED_IMPORTED_SOURCE"
                        status = 201
                    elif route == "/research/expiry-squeeze/labels":
                        auth.record_action(
                            principal, "PAPER_SENSEX_RESEARCH_LABEL_PERSISTENCE",
                            details={"journal_sha256": body["journal_sha256"],
                                     "action_authorized": False},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.persist_expiry_squeeze_labels(
                            body["journal_sha256"], as_of=body["as_of"],
                            horizons_minutes=body.get("horizons_minutes"),
                        )
                        source = "integrity-checked local SENSEX research journal"
                        verification = "CONFIGURED_RESEARCH_OBSERVATION"
                        status = 200
                    elif route == "/research/expiry-squeeze/recorder/start":
                        auth.record_action(
                            principal, "PAPER_SENSEX_RECORDER_SESSION_START",
                            details={"session_id": body["session_id"],
                                     "expiry": body["expiry"],
                                     "action_authorized": False},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.start_expiry_recorder_session(
                            body["session_id"], body["expiry"], body["timestamp"],
                        )
                        source = "local SENSEX recorder session journal"
                        verification = "RESEARCH_ONLY_NO_PROMOTION"
                        status = 201
                    elif route == "/research/expiry-squeeze/recorder/stop":
                        auth.record_action(
                            principal, "PAPER_SENSEX_RECORDER_SESSION_STOP",
                            details={"session_id": body["session_id"],
                                     "action_authorized": False},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.stop_expiry_recorder_session(
                            body["session_id"], body["timestamp"],
                            reason=str(body.get("reason") or "operator_stop"),
                        )
                        source = "local SENSEX recorder session journal"
                        verification = "RESEARCH_ONLY_NO_PROMOTION"
                        status = 200
                    else:
                        auth.record_action(
                            principal, "PAPER_SENSEX_RESEARCH_FEATURE_EVALUATION",
                            details={"journal_sha256": body["journal_sha256"],
                                     "config_id": body["research_config"].get("config_id"),
                                     "action_authorized": False},
                            required_role="PAPER_ADMIN",
                        )
                        result = backtest_service.evaluate_expiry_squeeze_journal(
                            body["journal_sha256"], body["instrument"],
                            decision_timestamp=body["decision_timestamp"],
                            research_config=body["research_config"],
                            bid=body.get("bid"), ask=body.get("ask"),
                            index_bar=body.get("index_bar"),
                        )
                        source = "integrity-checked local SENSEX research journal"
                        verification = "CONFIGURED_RESEARCH_OBSERVATION"
                        status = 200
                except Exception as exc:
                    from core.monitoring.research_backtest_service import BacktestRequestError
                    refused = isinstance(exc, BacktestRequestError)
                    self._send(400 if refused else 503, _error(
                        request_id,
                        "expiry_squeeze_research_refused" if refused
                        else "expiry_squeeze_research_unavailable",
                        detail=str(exc)[:180] if refused else None,
                    ), request_id=request_id, cors=True)
                    return
                self._send(status, _envelope(
                    request_id, data=result, data_source=source,
                    verification_state=verification,
                ), request_id=request_id, cors=True)
                return
            if route in _LOCAL_EXCHANGE_POST_ROUTES:
                required_permission = (
                    "market_data.configure"
                    if route == "/exchanges/delta/public-test"
                    else "exchange_credentials.manage"
                )
                if (not allow_initial_admin_setup or
                        required_permission not in permissions):
                    self._respond_error(404 if not allow_initial_admin_setup else 403,
                                        "operation_unavailable", request_id,
                                        cors=True)
                    return
                if (route != "/exchanges/delta/public-test" and
                        credential_vault is None):
                    self._respond_error(503, "local_credential_vault_unavailable",
                                        request_id, cors=True)
                    return
                if route == "/exchanges/delta/credentials/save":
                    if (set(body) != {"environment", "api_key", "api_secret",
                                      "read_only_confirmed", "confirm"} or
                            body.get("confirm") is not True or
                            body.get("read_only_confirmed") is not True or
                            not isinstance(body.get("environment"), str) or
                            not isinstance(body.get("api_key"), str) or
                            not isinstance(body.get("api_secret"), str)):
                        self._respond_error(400, "invalid_credential_request",
                                            request_id, cors=True)
                        return
                    profile = _resolve_delta_profile(body["environment"])
                    if profile is None:
                        self._respond_error(400, "unsupported_exchange_environment",
                                            request_id, cors=True)
                        return
                    environment = profile["profile_id"]
                    storage_environment = profile["storage_environment"]
                    try:
                        # Audit details intentionally contain no credential text.
                        auth.record_action(
                            principal, "PAPER_LOCAL_DELTA_CREDENTIAL_SAVE_REQUEST",
                            details={"exchange": "DELTA", "environment": environment,
                                     "read_only_confirmed": True},
                            required_role="PAPER_ADMIN",
                        )
                        metadata = credential_vault.save_delta(
                            storage_environment, body["api_key"], body["api_secret"],
                        )
                        metadata = {**metadata, **_delta_profile_fields(profile)}
                    except Exception:
                        self._respond_error(400, "credential_save_refused",
                                            request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data={"credential": metadata,
                                          "provider_permissions": "NOT_VERIFIED"},
                        data_source="encrypted local credential vault",
                        verification_state="LIMITED",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/exchanges/delta/credentials/delete":
                    if (set(body) != {"environment", "confirm"} or
                            body.get("confirm") is not True or
                            not isinstance(body.get("environment"), str)):
                        self._respond_error(400, "invalid_credential_delete_request",
                                            request_id, cors=True)
                        return
                    profile = _resolve_delta_profile(body["environment"])
                    if profile is None:
                        self._respond_error(400, "unsupported_exchange_environment",
                                            request_id, cors=True)
                        return
                    environment = profile["profile_id"]
                    storage_environment = profile["storage_environment"]
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DELTA_CREDENTIAL_DELETE_REQUEST",
                            details={"exchange": "DELTA", "environment": environment},
                            required_role="PAPER_ADMIN",
                        )
                        deleted = credential_vault.delete_delta(storage_environment)
                        credential_metadata = {
                            **credential_vault.metadata(storage_environment),
                            **_delta_profile_fields(profile),
                        }
                    except Exception:
                        self._respond_error(400, "credential_delete_refused",
                                            request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id, data={"deleted": deleted,
                                          "credential": credential_metadata},
                        data_source="encrypted local credential vault",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/exchanges/delta/credentials/test":
                    if (set(body) != {"environment", "confirm"} or
                            body.get("confirm") is not True or
                            not isinstance(body.get("environment"), str)):
                        self._respond_error(400, "invalid_credential_test_request",
                                            request_id, cors=True)
                        return
                    profile = _resolve_delta_profile(body["environment"])
                    if profile is None:
                        self._respond_error(400, "unsupported_exchange_environment",
                                            request_id, cors=True)
                        return
                    environment = profile["profile_id"]
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DELTA_CREDENTIAL_TEST_REQUEST",
                            details={"exchange": "DELTA", "environment": environment,
                                     "read_only_check": "GET_TRADING_PREFERENCES"},
                            required_role="PAPER_ADMIN",
                        )
                        tester = delta_credential_tester or _delta_credential_auth_check
                        result = (tester(credential_vault, profile)
                                  if delta_credential_tester is None
                                  else tester(profile["storage_environment"]))
                    except Exception as exc:
                        result = {
                            "environment": environment,
                            "credential_authentication": "UNAVAILABLE",
                            "provider_permissions": "NOT_VERIFIED",
                            "read_only_check": "GET_TRADING_PREFERENCES",
                            "error_type": type(exc).__name__,
                        }
                    if not isinstance(result, dict):
                        result = {"credential_authentication": "INVALID_RESPONSE"}
                    safe_result = {
                        key: result[key] for key in (
                            "environment", "endpoint_host", "credential_authentication",
                            "read_only_check", "http_status", "retry_count",
                            "error_code", "error_type", "profile_id",
                        ) if key in result
                    }
                    safe_result["environment"] = environment
                    safe_result["profile_id"] = profile["profile_id"]
                    safe_result["provider_permissions"] = "NOT_VERIFIED"
                    self._send(200, _envelope(
                        request_id, data=safe_result,
                        data_source="single signed read-only Delta account-preferences check",
                        verification_state="DIAGNOSTIC_ONLY",
                    ), request_id=request_id, cors=True)
                    return
                if route == "/exchanges/delta/account/read":
                    if (set(body) != {"environment", "confirm"} or
                            body.get("confirm") is not True or
                            not isinstance(body.get("environment"), str)):
                        self._respond_error(400, "invalid_account_read_request",
                                            request_id, cors=True)
                        return
                    profile = _resolve_delta_profile(body["environment"])
                    if profile is None:
                        self._respond_error(400, "unsupported_exchange_environment",
                                            request_id, cors=True)
                        return
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DELTA_WALLET_READ_REQUEST",
                            details={"exchange": "DELTA",
                                     "environment": profile["profile_id"],
                                     "read_only_operation": "GET_WALLET_BALANCES"},
                            required_role="PAPER_ADMIN",
                        )
                        result = _delta_wallet_balance_snapshot(
                            credential_vault, profile,
                        )
                    except Exception as exc:
                        result = {
                            "environment": profile["profile_id"],
                            "profile_id": profile["profile_id"],
                            "endpoint_host": urlsplit(profile["rest_url"]).hostname,
                            "status": "UNAVAILABLE",
                            "error_type": type(exc).__name__,
                            "read_only_operation": "GET_WALLET_BALANCES",
                            "provider_permissions": "NOT_VERIFIED",
                            "balances": [],
                        }
                    if not isinstance(result, dict):
                        result = {"environment": profile["profile_id"],
                                  "status": "INVALID_RESPONSE", "balances": []}
                    safe_result = {
                        key: result[key] for key in (
                            "environment", "profile_id", "endpoint_host", "status",
                            "http_status", "retry_count", "read_only_operation",
                            "error_code", "error_type",
                            "wallet_requires_trading_permission",
                        ) if key in result
                    }
                    safe_result["environment"] = profile["profile_id"]
                    safe_result["profile_id"] = profile["profile_id"]
                    safe_result["provider_permissions"] = "NOT_VERIFIED"
                    safe_balances = []
                    if isinstance(result.get("balances"), list):
                        allowed_balance_fields = {
                            "asset_symbol", "asset_id", "balance", "available_balance",
                            "position_margin", "order_margin", "unrealized_pnl",
                        }
                        for row in result["balances"][:500]:
                            if not isinstance(row, dict):
                                continue
                            safe_balances.append({
                                key: value for key, value in row.items()
                                if key in allowed_balance_fields and
                                isinstance(value, (str, int, float)) and
                                not isinstance(value, bool) and
                                (not isinstance(value, float) or math.isfinite(value))
                            })
                    safe_result["balances"] = safe_balances
                    self._send(200, _envelope(
                        request_id, data=safe_result,
                        data_source="single bounded signed Delta wallet-balance GET",
                        verification_state=("OBSERVED"
                                            if safe_result.get("status") == "AVAILABLE"
                                            else "UNAVAILABLE"),
                    ), request_id=request_id, cors=True)
                    return
                if route == "/exchanges/delta/public-test":
                    if (set(body) != {"environment", "confirm"} or
                            body.get("confirm") is not True or
                            not isinstance(body.get("environment"), str)):
                        self._respond_error(400, "invalid_public_connection_test_request",
                                            request_id, cors=True)
                        return
                    profile = _resolve_delta_profile(body["environment"])
                    if profile is None:
                        self._respond_error(400, "unsupported_exchange_environment",
                                            request_id, cors=True)
                        return
                    environment = profile["profile_id"]
                    try:
                        auth.record_action(
                            principal, "PAPER_LOCAL_DELTA_PUBLIC_API_TEST_REQUEST",
                            details={"exchange": "DELTA", "environment": environment},
                            required_role="PAPER_ADMIN",
                        )
                        tester = delta_connection_tester or _delta_public_api_check
                        result = tester(profile["storage_environment"])
                    except Exception as exc:
                        result = {
                            "environment": environment,
                            "public_api_state": "UNAVAILABLE",
                            "error_type": type(exc).__name__,
                            "credential_authentication": "NOT_TESTED",
                            "provider_permissions": "NOT_VERIFIED",
                        }
                    if not isinstance(result, dict):
                        result = {"environment": environment,
                                  "public_api_state": "INVALID_RESPONSE",
                                  "credential_authentication": "NOT_TESTED",
                                  "provider_permissions": "NOT_VERIFIED"}
                    safe_result = {
                        key: result[key] for key in (
                            "environment", "endpoint_host", "public_api_state",
                            "http_status", "retry_count", "error_type",
                            "credential_authentication", "provider_permissions",
                            "profile_id",
                        ) if key in result
                    }
                    safe_result["profile_id"] = profile["profile_id"]
                    self._send(200, _envelope(
                        request_id, data=safe_result,
                        data_source="Delta public REST reachability check",
                        verification_state="LIMITED",
                    ), request_id=request_id, cors=True)
                    return
            if route in _STRATEGY_CONFIGURATION_POST_ROUTES:
                if STRATEGY_CONFIGURATION_PERMISSION not in permissions:
                    self._record_event(
                        "PAPER_APP_API_PERMISSION_DENIED", request_id,
                        principal=principal,
                        permission=STRATEGY_CONFIGURATION_PERMISSION,
                        reason="strategy_configuration_not_granted", method="POST",
                        route=route,
                    )
                    self._respond_error(403, "permission_denied", request_id, cors=True)
                    return
                if route == "/strategies/builtin/register":
                    if set(body) != {"strategy_version", "confirm"} or body.get("confirm") is not True:
                        self._respond_error(400, "explicit_registration_confirmation_required",
                                            request_id, cors=True)
                        return
                    if not isinstance(body.get("strategy_version"), str):
                        self._respond_error(400, "strategy_version_required", request_id,
                                            cors=True)
                        return
                    try:
                        service = _strategy_registry_service(engine)
                        preview = service.builtin_preview()
                        trades = service.open_trades_provider()
                        if (not preview.get("registration_safe") or trades is None or
                                any(str(getattr(trade, "status", "")).upper() == "OPEN"
                                    for trade in trades)):
                            self._respond_error(409, "builtin_registration_not_safe",
                                                request_id, detail="Reload the preview; runtime scope or open-trade evidence is incomplete.",
                                                cors=True)
                            return
                        auth.record_action(
                            principal, "PAPER_STRATEGY_BUILTIN_REGISTER_REQUEST",
                            details={"strategy_id": preview["strategy_id"],
                                     "strategy_version": body["strategy_version"]},
                            required_role="PAPER_ADMIN",
                        )
                        result = service.register_builtin({
                            "strategy_id": preview["strategy_id"],
                            "name": preview["name"],
                            "strategy_version": body["strategy_version"],
                            "symbols": preview["symbols"],
                            "timeframes": preview["timeframes"],
                            "status": "CONFIGURATION_REQUIRED",
                        }, actor=principal.operator_id)
                    except Exception as exc:
                        from core.risk.strategy_registry import RegistryConflict
                        status = 409 if isinstance(exc, (RegistryConflict, ValueError)) else 503
                        payload = _error(request_id,
                                         "strategy_registration_refused" if status == 409 else "dependency_unavailable",
                                         detail=str(exc)[:240] if status == 409 else None)
                        self._send(status, payload, request_id=request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id,
                        data={"result": result, "activation_available": False,
                              "status": "CONFIGURATION_REQUIRED"},
                        data_source="audited local strategy registry",
                        data_timestamp=_utc_now(),
                    ), request_id=request_id, cors=True)
                    return

                if route == "/strategies/evaluation":
                    if (set(body) != {"strategy_id", "action", "confirm"}
                            or body.get("confirm") is not True):
                        self._respond_error(400, "explicit_strategy_control_confirmation_required",
                                            request_id, cors=True)
                        return
                    strategy_id = body.get("strategy_id")
                    action = body.get("action")
                    if (not isinstance(strategy_id, str)
                            or action not in {"START_EVALUATION", "STOP_EVALUATION",
                                              "ARM_ENTRIES", "DISARM_ENTRIES"}):
                        self._respond_error(400, "invalid_strategy_control_request",
                                            request_id, cors=True)
                        return
                    try:
                        from core.setup.strategy_key import validate_strategy_id
                        strategy_id = validate_strategy_id(strategy_id)
                        entry_state = _paper_entry_runtime_status(engine, strategy_id)
                        evaluation_state = _paper_evaluation_runtime_status(engine, strategy_id)
                        if action in {"START_EVALUATION", "STOP_EVALUATION"}:
                            gate = getattr(engine, "paper_evaluation_gate", None)
                            runtime_state = evaluation_state
                            unavailable_code = "paper_evaluation_control_unavailable"
                        else:
                            gate = getattr(engine, "paper_entry_gate", None)
                            runtime_state = entry_state
                            unavailable_code = "paper_entry_control_unavailable"
                        if gate is None:
                            self._respond_error(409, unavailable_code,
                                                request_id, cors=True)
                            return
                        if not runtime_state["available"]:
                            raise ValueError("strategy has no matching active PAPER runtime")
                        service = _strategy_registry_service(engine)
                        definition = service.manager.definition_for(strategy_id)
                        if action == "START_EVALUATION":
                            service.manager.get(strategy_id).validate()
                            if definition.status not in {
                                    "CONFIGURATION_REQUIRED", "REGISTERED", "PAPER_READY"}:
                                raise ValueError("strategy status is not eligible for PAPER evaluation")
                            if (entry_state.get("starting_capital_required")
                                    and not entry_state.get("starting_capital_available")):
                                raise ValueError(
                                    "explicit starting virtual capital is required for each active instrument; "
                                    "save it in PAPER Account setup and restart"
                                )
                            for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
                                context = getattr(getattr(runtime, "_pipeline", None), "context", None)
                                if str(getattr(context, "strategy_id", "") or "") != strategy_id:
                                    continue
                                lifecycle = getattr(runtime, "_paper_lifecycle", None)
                                if getattr(lifecycle, "_halted", None):
                                    raise ValueError("PAPER lifecycle is halted and requires resolution")
                                symbol = str(getattr(runtime, "symbol", "") or "").upper()
                                market = getattr(context, "market", None)
                                timeframe = str(getattr(market, "timeframe", "") or "").lower()
                                if (symbol not in definition.symbols or
                                        timeframe not in definition.timeframes):
                                    raise ValueError("strategy definition scope does not cover every PAPER runtime")
                            if definition.status == "CONFIGURATION_REQUIRED":
                                definition = service.manager.transition_status(
                                    strategy_id, "REGISTERED",
                                    expected_metadata_version=definition.metadata_version,
                                    source="authenticated-local-paper-evaluation-control",
                                )
                            if definition.status == "REGISTERED":
                                definition = service.manager.transition_status(
                                    strategy_id, "PAPER_READY",
                                    expected_metadata_version=definition.metadata_version,
                                    source="authenticated-local-paper-evaluation-control",
                                )
                        elif action == "ARM_ENTRIES":
                            evaluation_gate = getattr(engine, "paper_evaluation_gate", None)
                            if evaluation_gate is None or not evaluation_gate.is_running(strategy_id):
                                raise ValueError("start PAPER strategy evaluation before arming new entries")
                            if (runtime_state.get("starting_capital_required")
                                    and not runtime_state.get("starting_capital_available")):
                                raise ValueError(
                                    "explicit starting virtual capital is required for each active instrument; "
                                    "save it in PAPER Account setup and restart"
                                )
                            if not runtime_state.get("verified_contracts_available", False):
                                raise ValueError(
                                    "verified contract specification is unavailable for one or more PAPER instruments"
                                )
                            service.manager.get(strategy_id).validate()
                            if definition.status not in {
                                    "CONFIGURATION_REQUIRED", "REGISTERED", "PAPER_READY"}:
                                raise ValueError("strategy status is not eligible for PAPER entries")
                            for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
                                context = getattr(getattr(runtime, "_pipeline", None), "context", None)
                                if str(getattr(context, "strategy_id", "") or "") != strategy_id:
                                    continue
                                lifecycle = getattr(runtime, "_paper_lifecycle", None)
                                if getattr(lifecycle, "_halted", None):
                                    raise ValueError("PAPER lifecycle is halted and requires resolution")
                                symbol = str(getattr(runtime, "symbol", "") or "").upper()
                                market = getattr(context, "market", None)
                                timeframe = str(getattr(market, "timeframe", "") or "").lower()
                                if (symbol not in definition.symbols or
                                        timeframe not in definition.timeframes):
                                    raise ValueError("strategy definition scope does not cover every PAPER runtime")
                            if definition.status == "CONFIGURATION_REQUIRED":
                                definition = service.manager.transition_status(
                                    strategy_id, "REGISTERED",
                                    expected_metadata_version=definition.metadata_version,
                                    source="authenticated-local-paper-entry-control",
                                )
                            if definition.status == "REGISTERED":
                                definition = service.manager.transition_status(
                                    strategy_id, "PAPER_READY",
                                    expected_metadata_version=definition.metadata_version,
                                    source="authenticated-local-paper-entry-control",
                                )
                        auth.record_action(
                            principal,
                            "PAPER_STRATEGY_%s_REQUEST" % (
                                "EVALUATION_CONTROL" if action in {
                                    "START_EVALUATION", "STOP_EVALUATION"} else "ENTRY_CONTROL"),
                            details={"strategy_id": strategy_id,
                                     "requested_action": action,
                                     "runtime_count": runtime_state["runtime_count"]},
                            required_role="PAPER_ADMIN",
                        )
                        if action == "START_EVALUATION":
                            gate.start(strategy_id)
                            definition_status = definition.status
                        elif action == "STOP_EVALUATION":
                            gate.stop(strategy_id)
                            entry_gate = getattr(engine, "paper_entry_gate", None)
                            if entry_gate is not None:
                                entry_gate.disarm(strategy_id)
                            definition_status = definition.status
                        elif action == "ARM_ENTRIES":
                            gate.arm(strategy_id)
                            definition_status = definition.status
                        else:
                            gate.disarm(strategy_id)
                            definition_status = definition.status
                    except Exception as exc:
                        status = 409 if isinstance(exc, ValueError) else 503
                        self._send(status, _error(
                            request_id, "paper_strategy_control_refused",
                            detail=str(exc)[:240] if status == 409 else None,
                        ), request_id=request_id, cors=True)
                        return
                    evaluation_state = _paper_evaluation_runtime_status(engine, strategy_id)
                    entry_state = _paper_entry_runtime_status(engine, strategy_id)
                    self._send(200, _envelope(
                        request_id,
                        data={"strategy_id": strategy_id, "action": action,
                              "evaluation": evaluation_state["mode"],
                              "evaluation_running": evaluation_state["running"],
                              "entries_armed": entry_state["armed"],
                              "armed": entry_state["armed"],
                              "status": definition_status,
                              "runtime_count": evaluation_state["runtime_count"],
                              "open_position_count": evaluation_state.get("open_position_count", 0),
                              "existing_position_management": "CONTINUES",
                              "entry_gate_disarmed_by_stop": action == "STOP_EVALUATION",
                              "direct_order_created": False},
                        data_source="authenticated in-process PAPER strategy and entry gates",
                        verification_state="LIMITED",
                    ), request_id=request_id, cors=True)
                    return

                if route == "/strategies/policy":
                    if set(body) != {"strategy_id", "denominator",
                                     "expected_policy_version", "confirm"} or body.get("confirm") is not True:
                        self._respond_error(400, "explicit_policy_confirmation_required",
                                            request_id, cors=True)
                        return
                    strategy_id = body.get("strategy_id")
                    denominator = body.get("denominator")
                    expected = body.get("expected_policy_version")
                    if (not isinstance(strategy_id, str) or
                            isinstance(denominator, bool) or not isinstance(denominator, int) or
                            not 1 <= denominator <= 20 or isinstance(expected, bool) or
                            not isinstance(expected, int) or expected < 1):
                        self._respond_error(400, "invalid_strategy_policy", request_id,
                                            cors=True)
                        return
                    try:
                        service = _strategy_registry_service(engine)
                        trades = service.open_trades_provider()
                        if trades is None:
                            self._respond_error(409, "open_trade_ownership_unavailable",
                                                request_id, detail="Policy changes require verifiable runtime trade state.",
                                                cors=True)
                            return
                        if any(getattr(trade, "strategy_id", None) == strategy_id and
                               str(getattr(trade, "status", "")).upper() == "OPEN"
                               for trade in trades):
                            self._respond_error(409, "strategy_has_open_trade",
                                                request_id, detail="Policy changes are blocked while this strategy owns an open trade.",
                                                cors=True)
                            return
                        from core.risk.trading_policy import trading_policy_manager
                        policy_manager = trading_policy_manager()
                        definition = policy_manager.definition_for(strategy_id)
                        if definition.status != "CONFIGURATION_REQUIRED":
                            self._respond_error(
                                409, "strategy_not_awaiting_configuration",
                                request_id,
                                detail="This configuration surface only accepts a strategy that remains CONFIGURATION_REQUIRED.",
                                cors=True,
                            )
                            return
                        if definition.policy_version != expected:
                            self._respond_error(409, "stale_policy_version",
                                                request_id, detail="Reload the strategy policy before saving.",
                                                cors=True)
                            return
                        auth.record_action(
                            principal, "PAPER_STRATEGY_POLICY_UPDATE_REQUEST",
                            details={"strategy_id": strategy_id,
                                     "denominator": denominator,
                                     "expected_policy_version": expected},
                            required_role="PAPER_ADMIN",
                        )
                        policy = policy_manager.set_strategy(
                            strategy_id, denominator, source=principal.operator_id,
                            expected_policy_version=expected,
                        )
                        updated = policy_manager.definition_for(strategy_id)
                    except Exception as exc:
                        status = 400 if isinstance(exc, ValueError) else 503
                        payload = _error(request_id,
                                         "strategy_policy_refused" if status == 400 else "dependency_unavailable",
                                         detail=str(exc)[:240] if status == 400 else None)
                        self._send(status, payload, request_id=request_id, cors=True)
                        return
                    self._send(200, _envelope(
                        request_id,
                        data={"strategy_id": strategy_id,
                              "selected_rr": "0.5:%d" % denominator,
                              "rr_numerator": policy.rr_numerator,
                              "rr_denominator": policy.rr_denominator,
                              "policy_version": updated.policy_version,
                              "status": updated.status,
                              "activation_available": False},
                        data_source="audited active strategy policy",
                        data_timestamp=_utc_now(),
                    ), request_id=request_id, cors=True)
                    return

            if body:
                self._record_event("PAPER_APP_API_INVALID_REQUEST", request_id,
                                   principal=principal, reason="logout_body_must_be_empty",
                                   method="POST", route=route)
                self._respond_error(400, "invalid_request", request_id, cors=True)
                return
            try:
                auth.logout(principal)
            except Exception:
                self._respond_error(401, "authentication_required", request_id, cors=True)
                return
            self._send(200, _envelope(request_id,
                                      data={"logged_out": True},
                                      data_source="local operator authentication"),
                       request_id=request_id, cors=True)

        def _unsupported(self, method):
            self.close_connection = True
            request_id = _request_id()
            route = self._route_path()
            if route is not None:
                self._record_event("PAPER_APP_API_UNSUPPORTED_METHOD", request_id,
                                   reason="economic_and_mutation_routes_disabled",
                                   method=method, route=route)
                self._respond_error(405, "operation_not_supported", request_id,
                                    cors=self._origin_ok())
            else:
                self._respond_error(405, "method_not_allowed", request_id)

        def do_PUT(self):  # noqa: N802
            self._unsupported("PUT")

        def do_PATCH(self):  # noqa: N802
            self._unsupported("PATCH")

        def do_DELETE(self):  # noqa: N802
            self._unsupported("DELETE")

        def do_HEAD(self):  # noqa: N802
            self._unsupported("HEAD")

        def do_TRACE(self):  # noqa: N802
            self._unsupported("TRACE")

        def log_message(self, *_args):
            # No request body, authorization header, URL or credential is logged.
            return

    return Handler


class WorkstationApplicationApiServer:
    """Authenticated PAPER workstation API bound to IPv4 loopback."""

    def __init__(self, engine, lifecycle, auth, *, port=APPLICATION_API_PORT,
                 ui_origin="http://127.0.0.1:8788", owns_auth=False,
                 allow_initial_admin_setup=False, credential_vault=None,
                 owns_credential_vault=False, delta_connection_tester=None,
                 delta_credential_tester=None, backtest_service=None,
                 ai_operator=None, discovery_scheduler=None,
                 owns_backtest_service=False,
                 market_data_profile_store=None,
                 paper_account_profile_store=None,
                 delta_candle_tester=None):
        from config.settings import settings
        if (bool(getattr(settings, "LIVE_MODE", False))
                and not bool(getattr(settings, "PAPER_MODE", False))):
            raise RuntimeError("workstation application API refuses a LIVE-configured process")
        for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
            broker = getattr(runtime, "_engine", None)
            if broker is not None and getattr(broker, "dry_run", None) is not True:
                raise RuntimeError("workstation application API refuses a non-dry-run runtime")
        if not auth:
            raise ValueError("configured PAPER operator authentication is required")
        if credential_vault is not None and not allow_initial_admin_setup:
            raise ValueError("local exchange credentials require local development mode")
        try:
            parsed_origin = urlsplit(ui_origin)
            valid_origin = (
                parsed_origin.scheme == "http"
                and parsed_origin.hostname == "127.0.0.1"
                and parsed_origin.port is not None
                and 1 <= parsed_origin.port <= 65535
                and not parsed_origin.path
                and not parsed_origin.query
                and not parsed_origin.fragment
                and not parsed_origin.username
                and not parsed_origin.password
            )
        except (TypeError, ValueError):
            valid_origin = False
        if not valid_origin:
            raise ValueError("workstation application API UI origin must be IPv4 loopback")
        self.engine = engine
        self.lifecycle = lifecycle
        self.auth = auth
        self.owns_auth = bool(owns_auth)
        self.host = "127.0.0.1"
        self.port = int(port)
        self.ui_origin = ui_origin
        self.allow_initial_admin_setup = bool(allow_initial_admin_setup)
        self.credential_vault = credential_vault
        self.owns_credential_vault = bool(owns_credential_vault)
        self.backtest_service = backtest_service
        self.ai_operator = ai_operator
        self.discovery_scheduler = discovery_scheduler
        self.owns_backtest_service = bool(owns_backtest_service)
        self.market_data_profile_store = market_data_profile_store
        self.paper_account_profile_store = paper_account_profile_store
        self._httpd = ThreadingHTTPServer(
            (self.host, self.port),
            _build_handler(
                engine, lifecycle, auth, ui_origin=ui_origin,
                allow_initial_admin_setup=self.allow_initial_admin_setup,
                credential_vault=self.credential_vault,
                delta_connection_tester=delta_connection_tester,
                delta_credential_tester=delta_credential_tester,
                backtest_service=self.backtest_service,
                ai_operator=self.ai_operator,
                discovery_scheduler=self.discovery_scheduler,
                market_data_profile_store=self.market_data_profile_store,
                paper_account_profile_store=self.paper_account_profile_store,
                delta_candle_tester=delta_candle_tester,
            ),
        )
        self.port = int(self._httpd.server_address[1])
        self._thread = None

    def serve_forever_threaded(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="QuantEngineWorkstationApplicationAPI",
            daemon=True,
        )
        self._thread.start()

    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def shutdown(self):
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join(timeout=5.0)
            self._thread = None
        self._httpd.server_close()
        if self.owns_auth:
            self.auth.close()
            self.owns_auth = False
        if self.owns_credential_vault and self.credential_vault is not None:
            self.credential_vault.close()
            self.owns_credential_vault = False
        if self.owns_backtest_service and self.backtest_service is not None:
            self.backtest_service.shutdown()
            self.owns_backtest_service = False


def start_from_settings(engine, lifecycle, *, ui_origin=None):
    from config.settings import settings
    global _ACTIVE
    if not bool(getattr(settings, "PAPER_WORKSTATION_APP_API_ENABLED", False)):
        return None
    db_path = str(getattr(settings, "PAPER_OPERATOR_AUTH_DB", "") or "").strip()
    if not db_path:
        raise RuntimeError("workstation application API enabled without operator-auth database")
    with _ACTIVE_LOCK:
        if _ACTIVE is not None and _ACTIVE.running():
            raise RuntimeError("workstation application API already running")
        local_setup = bool(getattr(settings, "PAPER_LOCAL_DEVELOPMENT_AUTH", False))
        if local_setup and (
                str(getattr(settings, "EXECUTION_MODE", "")).upper() != "PAPER"
                or not bool(getattr(settings, "PAPER_MODE", False))
                or bool(getattr(settings, "LIVE_MODE", False))
                or bool(getattr(settings, "ALLOW_LIVE", False))
                or bool(getattr(settings, "LIVE_EXECUTE", False))):
            raise RuntimeError(
                "local development authentication is restricted to PAPER-only mode"
            )
        owner_sid = getattr(settings, "PAPER_OPERATOR_AUTH_OWNER_SID", "") or None
        allowed_sids = getattr(settings, "PAPER_OPERATOR_AUTH_ALLOWED_SIDS", "") or None
        if local_setup and os.name == "nt":
            from pathlib import Path
            from core.paper_trading.operator_acl import (
                current_process_sid, provision_auth_directory,
            )
            local_app_data = str(os.environ.get("LOCALAPPDATA", "")).strip()
            if not local_app_data:
                raise RuntimeError("local development authentication requires LOCALAPPDATA")
            root = Path(local_app_data).resolve(strict=True)
            target = Path(db_path).resolve(strict=False)
            if root not in target.parents:
                raise RuntimeError("local development operator database must remain under LOCALAPPDATA")
            sid = current_process_sid()
            # The local development store belongs only to the current Windows
            # identity. Production keeps the explicitly configured policy.
            owner_sid = sid
            allowed_sids = (sid,)
            auth_directory = Path(db_path).parent
            auth_directory.parent.mkdir(parents=True, exist_ok=True)
            if not auth_directory.exists():
                provision_auth_directory(
                    auth_directory, owner_sid=owner_sid, allowed_sids=allowed_sids,
                )
        from core.paper_trading.operator_auth import PaperOperatorAuth
        auth = PaperOperatorAuth(
            db_path, windows_owner_sid=owner_sid,
            windows_allowed_sids=allowed_sids,
        )
        credential_vault = None
        backtest_service = None
        ai_operator = None
        discovery_scheduler = None
        market_data_profile_store = None
        paper_account_profile_store = None
        try:
            local_app_data = str(os.environ.get("LOCALAPPDATA", "")).strip()
            if local_setup and local_app_data:
                from pathlib import Path
                from core.local_market_data_profile import LocalMarketDataProfileStore
                market_data_profile_store = LocalMarketDataProfileStore(
                    Path(local_app_data) / "QuantEngine" / "local-platform" /
                    "market-data-profile.json"
                )
                from core.local_paper_account_profile import LocalPaperAccountProfileStore
                paper_account_profile_store = LocalPaperAccountProfileStore(
                    Path(local_app_data) / "QuantEngine" / "local-platform" /
                    "paper-account-profile.json"
                )
            if local_setup and local_app_data:
                from pathlib import Path
                from core.monitoring.research_backtest_service import (
                    ResearchBacktestService, configured_research_worker_limit,
                )
                backtest_service = ResearchBacktestService(
                    state_root=Path(local_app_data) / "QuantEngine" / "research" / "backtests",
                    max_workers=configured_research_worker_limit(
                        os.environ.get("QUANTENGINE_RESEARCH_WORKERS")
                    ),
                )
                from core.ai_operator.operator import AIOperator

                _md_root = (Path(local_app_data) / "QuantEngine" /
                            "paper-lifecycle" / "market-data")
                ai_operator = AIOperator(
                    backtest_service=backtest_service,
                    state_dir=Path(local_app_data) / "QuantEngine" / "research" / "ai-operator",
                    deliveries_journal=_md_root / "closed-candle-deliveries.jsonl",
                    normalized_journal=_md_root / "normalized-events.jsonl",
                )
                from core.research.autonomous_discovery.research_scheduler import (
                    DiscoveryScheduler,
                )
                from core.research.autonomous_discovery.strategy_library import (
                    StrategyLibrary,
                )

                _discovery_root = (Path(local_app_data) / "QuantEngine" /
                                   "research" / "autonomous-discovery")
                discovery_scheduler = DiscoveryScheduler(
                    service=backtest_service,
                    library=StrategyLibrary(_discovery_root / "strategy-library.jsonl"),
                    state_path=_discovery_root / "scheduler-state.json",
                )
                ai_operator.discovery_scheduler = discovery_scheduler
                # Automatic new-instrument trigger: canonical universe
                # refresh notifies the scheduler (idempotent enqueue).
                _universe_manager = getattr(engine, "universe_manager", None)
                if _universe_manager is not None:
                    _universe_manager.discovery_listener = \
                        discovery_scheduler.on_instruments_discovered
                # Initial reconciliation for already-registered instruments.
                def _initial_discovery():
                    try:
                        symbols = []
                        if _universe_manager is not None and callable(
                                getattr(_universe_manager, "executable_symbols", None)):
                            symbols = list(_universe_manager.executable_symbols())
                        if not symbols:
                            symbols = sorted({
                                d["symbol"] for d in backtest_service.list_datasets()})
                        discovery_scheduler.reconcile_existing(symbols)
                        # Enqueue only: automatic backtests must never
                        # starve live ingestion/API responsiveness at
                        # startup. Work runs when started via API/AI.
                    except Exception:
                        pass

                threading.Thread(target=_initial_discovery,
                                 name="QuantEngineDiscoveryReconcile",
                                 daemon=True).start()
            if local_setup and os.name == "nt":
                from pathlib import Path
                from core.exchanges.local_credential_vault import (
                    LocalExchangeCredentialVault,
                )
                local_app_data = str(os.environ.get("LOCALAPPDATA", "")).strip()
                credential_path = (
                    Path(local_app_data) / "QuantEngine" / "exchange-credentials" /
                    "credentials.sqlite3"
                )
                try:
                    credential_vault = LocalExchangeCredentialVault(
                        credential_path, owner_sid=owner_sid,
                        allowed_sids=allowed_sids,
                    )
                except Exception:
                    # Credential management is optional to the read-only
                    # workstation. Never weaken ACL/encryption checks to make
                    # it available; keep login/snapshots running instead.
                    logging.getLogger(__name__).warning(
                        "Local exchange credential vault unavailable; management is disabled."
                    )
            origin = ui_origin or "http://127.0.0.1:%d" % int(
                getattr(settings, "PAPER_MONITORING_PORT", 8788)
            )
            server = WorkstationApplicationApiServer(
                engine, lifecycle, auth,
                port=int(getattr(settings, "PAPER_WORKSTATION_APP_API_PORT",
                                 APPLICATION_API_PORT)),
                ui_origin=origin,
                owns_auth=True,
                allow_initial_admin_setup=local_setup,
                credential_vault=credential_vault,
                owns_credential_vault=credential_vault is not None,
                backtest_service=backtest_service,
                ai_operator=ai_operator,
                discovery_scheduler=discovery_scheduler,
                owns_backtest_service=backtest_service is not None,
                market_data_profile_store=market_data_profile_store,
                paper_account_profile_store=paper_account_profile_store,
            )
            server.serve_forever_threaded()
        except Exception:
            auth.close()
            if credential_vault is not None:
                credential_vault.close()
            if backtest_service is not None:
                backtest_service.shutdown()
            raise
        _ACTIVE = server
        return server


def stop(server):
    global _ACTIVE
    if server is not None:
        server.shutdown()
    with _ACTIVE_LOCK:
        if _ACTIVE is server:
            _ACTIVE = None

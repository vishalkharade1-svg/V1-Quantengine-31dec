"""Loopback-only, GET-only authenticated PAPER monitoring workstation.

The server intentionally has no reference to an EngineLifecycle and exposes
no mutation routes. Its response contract consists only of detached JSON
snapshots. The static shell contains no runtime data and keeps its bearer token
in page memory only.
"""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import hmac
import json
import math
import numbers
from pathlib import Path
import copy
import stat
import threading
import time


_SHELL_PATH = Path(__file__).with_name("dashboard.html")
_ACTIVE = None
_ACTIVE_LOCK = threading.Lock()

# Snapshot/inventory memoization: building every section (file
# inventories hash megabytes of JSON; lifecycle reads hit SQLite)
# took >60s under backtest contention and timed out the dashboard's
# 20s refresh. Cache for a few seconds with single-flight builds;
# inventories additionally key on per-file stat signatures so an
# unchanged directory is never re-read.
_SNAPSHOT_CACHE = {}
_SNAPSHOT_BUILD_LOCK = threading.Lock()
_SNAPSHOT_TTL_SECONDS = 5.0
_INVENTORY_CACHE = {}


def _dir_signature(root):
    try:
        entries = []
        for entry in sorted(Path(root).iterdir(), key=lambda p: p.name):
            try:
                info = entry.stat()
            except OSError:
                continue
            entries.append((entry.name, info.st_size, info.st_mtime_ns))
        return tuple(entries)
    except OSError:
        return None


def _now():
    return datetime.now(timezone.utc).isoformat()


def _token_matches(candidate: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(
        candidate.encode("utf-8"), expected.encode("utf-8")
    )


def _unavailable(reason: str):
    return {"availability": "UNAVAILABLE", "reason": reason, "data": None}


def _result(data, *, source: str, available=True, reason=""):
    return {
        "availability": "AVAILABLE" if available else "UNAVAILABLE",
        "observed_at": _now(),
        "source": source,
        "reason": reason or None,
        "data": data if available else None,
    }


def _json_safe(value):
    from core.monitoring.api_server import _json_safe as safe
    return safe(value)


def _missing_interval_evidence(engine):
    """Expose only continuity gaps already recorded by the selected transport."""
    transport = _market_data_transport_snapshot(engine)
    rows = transport.get("symbols", ()) if isinstance(transport, dict) else ()
    observed = [
        row for row in rows
        if isinstance(row, dict) and row.get("continuity_observation") not in (
            None, "NOT_EXPOSED", "STATUS_UNAVAILABLE"
        )
    ]
    if not observed:
        return _result(
            None, source="selected transport continuity tracker", available=False,
            reason="The selected transport does not expose recorded continuity evidence.",
        )
    records = [
        {
            "symbol": row.get("symbol"),
            "observation": row.get("continuity_observation"),
            "known_missing_candles": row.get("known_missing_candles"),
            "known_gap_ranges": row.get("known_gap_ranges", []),
        }
        for row in observed
    ]
    return _result({
        "records": records,
        "limitations": [
            "No-gap status means no gap is currently recorded for observed candles; it is not a continuity certificate.",
            "This view does not establish provider authenticity, session correctness, or complete history.",
        ],
    }, source="selected transport continuity tracker")


def _indicator_snapshot(engine):
    """Detach the latest already-computed indicator values per PAPER runtime."""
    rows = []
    runtimes = getattr(engine, "_runtimes", None) or {}
    try:
        runtime_items = list(runtimes.items())
    except Exception:
        return rows
    for runtime_key, runtime in runtime_items:
        pipeline = getattr(runtime, "_pipeline", None)
        context = getattr(pipeline, "context", None)
        cache = getattr(context, "indicators", None)
        data = getattr(cache, "data", None)
        if not isinstance(data, dict):
            continue
        try:
            indicator_items = sorted(list(data.items()), key=lambda item: str(item[0]))
        except Exception:
            continue
        market = getattr(context, "market", None)
        instrument_id = (
            getattr(runtime, "instrument_id", None)
            or getattr(market, "instrument_id", None)
        )
        latest_candle = getattr(context, "latest_candle", None)
        candle_timestamp = getattr(latest_candle, "timestamp", None)
        if isinstance(candle_timestamp, bool) or not isinstance(candle_timestamp, numbers.Real):
            candle_timestamp = None
        elif not math.isfinite(float(candle_timestamp)):
            candle_timestamp = None
        else:
            candle_timestamp = float(candle_timestamp)
        for name, raw_values in indicator_items:
            try:
                values = tuple(raw_values) if raw_values is not None else ()
                latest = values[-1] if values else None
                valid = isinstance(latest, numbers.Real) and not isinstance(latest, bool)
                numeric = float(latest) if valid else None
                valid = valid and math.isfinite(numeric)
            except Exception:
                values, numeric, valid = (), None, False
            rows.append({
                "symbol": str(getattr(runtime, "symbol", None) or runtime_key),
                "instrument_id": instrument_id,
                "strategy_id": getattr(context, "strategy_id", None),
                "indicator": str(name),
                "value": numeric if valid else None,
                "status": "AVAILABLE" if valid else "UNAVAILABLE",
                "sample_count": len(values),
                "latest_candle_timestamp": candle_timestamp,
            })
    return rows


def _journal_storage_status(journal):
    """Expose bounded file metadata without reading candle or event rows."""
    path = getattr(journal, "path", None)
    if path is None:
        return {"state": "UNAVAILABLE", "file_present": False,
                "record_count": None, "size_bytes": None}
    record_count = None
    try:
        lock = getattr(journal, "_lock", None)
        if lock is None:
            next_ordinal = getattr(journal, "_next_ordinal", None)
        else:
            with lock:
                next_ordinal = getattr(journal, "_next_ordinal", None)
        if (isinstance(next_ordinal, int) and not isinstance(next_ordinal, bool)
                and next_ordinal >= 1):
            record_count = next_ordinal - 1
        size_bytes = int(Path(path).stat().st_size)
        file_present = True
    except FileNotFoundError:
        size_bytes = 0
        file_present = False
    except Exception:
        return {"state": "UNAVAILABLE", "file_present": None,
                "record_count": record_count, "size_bytes": None}
    if not file_present and record_count not in (None, 0):
        state = "INCONSISTENT"
    elif file_present:
        state = "PRESENT" if size_bytes > 0 else "PRESENT_EMPTY"
    else:
        state = "NOT_CREATED"
    return {"state": state, "file_present": file_present,
            "record_count": record_count, "size_bytes": size_bytes}


def _market_data_transport_snapshot(engine):
    """Return a bounded, detached view of the selected candle transport."""
    manager = getattr(engine, "subscriptions", None)
    transport = getattr(manager, "transport", None) if manager is not None else None
    if transport is None:
        return {
            "status": "NOT_INITIALIZED",
            "transport_type": None,
            "resolution": None,
            "symbols": [],
            "rest_fallback": "NOT_CONFIGURED",
            "storage": {"state": "NOT_CONFIGURED"},
            "detail": "No runtime candle transport object is initialized.",
        }

    transport_type = type(transport).__name__
    try:
        stats_method = getattr(transport, "stats", None)
        stats = stats_method() if callable(stats_method) else None
    except Exception as exc:
        return {
            "status": "STATUS_UNAVAILABLE",
            "transport_type": transport_type,
            "resolution": getattr(transport, "resolution", None),
            "symbols": [],
            "rest_fallback": "NOT_CONFIGURED",
            "storage": {"state": "STATUS_UNAVAILABLE"},
            "error_type": type(exc).__name__,
            "detail": "Transport counters could not be read.",
        }
    if not isinstance(stats, dict):
        stats = {}

    from data.realtime.verified_india_candle_transport import VerifiedIndiaCandleTransport
    if isinstance(transport, VerifiedIndiaCandleTransport):
        journals = [_journal_storage_status(journal)
                    for _, journal in transport.candle_journals()[:100]]
        storage = {
            "state": "AVAILABLE",
            "kind": "CANDLE_REVISIONS",
            "normalized_events": {
                "state": ("UNAVAILABLE" if any(j["state"] == "UNAVAILABLE" for j in journals)
                          else "PRESENT" if any(j["file_present"] for j in journals)
                          else "NOT_CREATED"),
                "file_present": any(j["file_present"] is True for j in journals),
                "record_count": (sum(j["record_count"] for j in journals)
                                 if all(isinstance(j["record_count"], int) for j in journals)
                                 else None),
                "size_bytes": (sum(j["size_bytes"] for j in journals)
                               if all(isinstance(j["size_bytes"], int) for j in journals)
                               else None),
            },
        }
        symbols = []
        for symbol, value in sorted(stats.items())[:100]:
            if not isinstance(value, dict):
                continue
            symbols.append({
                "symbol": symbol,
                "status": value.get("status", "UNKNOWN"),
                "delivered_closed_candles": value.get("MARKET_DATA_ACCEPTED", 0),
                "last_closed_candle_delivery_at": value.get("last_closed_candle_delivery_at"),
                "latest_provider_candle_start": value.get("latest_provider_candle_start"),
                "continuity_observation": value.get("continuity_observation", "UNKNOWN"),
                "known_missing_candles": value.get("known_missing_candles"),
                "known_gap_ranges": value.get("known_gap_ranges", []),
                "dispatch_rejections": sum(count for reason, count in value.items()
                                           if reason.startswith("MARKET_DATA_")
                                           and reason != "MARKET_DATA_ACCEPTED"),
            })
        return {
            "status": "TRANSPORT_OBJECT_PRESENT",
            "transport_type": transport_type,
            "transport_mode": "DELTA_INDIA_PUBLIC_SOCKET",
            "resolution": transport.resolution,
            "symbols": symbols,
            "storage": storage,
            "rest_fallback": "NOT_CONFIGURED",
            "detail": "Public socket observations are process-local. Readiness requires "
                      "a new subscription echo and consecutive candle starts.",
        }

    try:
        from data.realtime.verified_rest_candle_transport import (
            VerifiedRestCandleTransport,
        )
        is_rest = isinstance(transport, VerifiedRestCandleTransport)
    except Exception:
        is_rest = False

    if is_rest:
        import time
        history = getattr(transport, "history", None)
        rest = getattr(history, "rest", None)
        endpoint = str(getattr(rest, "base_url", "") or "")
        endpoint_host = endpoint.split("://", 1)[-1].split("/", 1)[0].lower()
        environment = (
            "INDIA_PRODUCTION" if endpoint_host == "api.india.delta.exchange" else
            "GLOBAL_PRODUCTION" if endpoint_host == "api.delta.exchange" else
            "UNVERIFIED_ENDPOINT"
        )
        try:
            now_epoch = float(transport.clock())
        except Exception:
            now_epoch = time.time()
        bar_seconds = int(getattr(transport, "bar_seconds", 60) or 60)
        poll_interval = float(getattr(transport, "poll_interval", 15.0) or 15.0)
        stale_after_seconds = max(90.0, poll_interval * 3.0)
        symbols = []
        for symbol, value in sorted(stats.items())[:100]:
            if not isinstance(symbol, str) or not isinstance(value, dict):
                continue
            last_error = value.get("last_error")
            last_ok = value.get("last_ok")
            polls = value.get("polls", 0)
            latest_start = value.get("watermark")
            candle_age_seconds = None
            if isinstance(latest_start, (int, float)) and not isinstance(latest_start, bool):
                candle_age_seconds = max(
                    0.0, now_epoch - (float(latest_start) + bar_seconds),
                )
            poll_age_seconds = (
                max(0.0, now_epoch - float(last_ok))
                if isinstance(last_ok, (int, float)) and not isinstance(last_ok, bool)
                else None
            )
            if isinstance(value.get("last_stale_candle_age_seconds"), (int, float)):
                poll_status = "STALE_CANDLE"
            elif last_error:
                poll_status = "LAST_POLL_FAILED"
            elif last_ok is None:
                poll_status = "WAITING_FOR_FIRST_POLL" if not polls else "POLL_STATUS_UNKNOWN"
            elif poll_age_seconds is not None and poll_age_seconds > stale_after_seconds:
                poll_status = "STALE"
            elif candle_age_seconds is not None and candle_age_seconds > stale_after_seconds:
                poll_status = "STALE_CANDLE"
            else:
                poll_status = "LAST_POLL_OK"
            continuity_observation = "NOT_EXPOSED"
            known_missing_candles = None
            known_gap_ranges = []
            stream = getattr(transport, "stream", None)
            continuity = getattr(stream, "continuity", None)
            continuity_status = getattr(continuity, "status", None)
            if callable(continuity_status):
                try:
                    observed = continuity_status(
                        "DELTA", symbol, getattr(transport, "resolution", "")
                    )
                    if isinstance(observed, dict):
                        gaps = observed.get("gaps", ())
                        if isinstance(gaps, (list, tuple)):
                            known_missing_candles = observed.get("missing_candles")
                            for gap in gaps[:100]:
                                after = getattr(gap, "after_start", None)
                                before = getattr(gap, "before_start", None)
                                missing = getattr(gap, "missing_candles", None)
                                if isinstance(gap, dict):
                                    after = gap.get("after_start")
                                    before = gap.get("before_start")
                                    missing = gap.get("missing_candles")
                                known_gap_ranges.append({
                                    "after_start": after,
                                    "before_start": before,
                                    "missing_candles": missing,
                                })
                            continuity_observation = (
                                "UNREPAIRED_GAPS_OBSERVED" if known_gap_ranges
                                else "NO_GAP_RECORDED_IN_OBSERVED_CANDLES"
                            )
                except Exception:
                    continuity_observation = "STATUS_UNAVAILABLE"
            symbols.append({
                "symbol": symbol,
                "continuity_observation": continuity_observation,
                "known_missing_candles": known_missing_candles,
                "known_gap_ranges": known_gap_ranges,
                "status": poll_status,
                "polls": polls,
                "provider_rows_received": value.get("provider_rows_received", 0),
                "provider_rows_validated": value.get("provider_rows_validated", 0),
                "provider_rows_admitted": value.get("provider_rows_admitted", 0),
                "provider_rows_rejected": value.get("provider_rows_rejected", 0),
                "last_stale_candle_age_seconds": value.get("last_stale_candle_age_seconds"),
                "last_provider_response_at": value.get("last_provider_response_at"),
                "empty_primary_windows": value.get("empty_primary_windows", 0),
                "stale_primary_windows": value.get("stale_primary_windows", 0),
                "fallback_windows_used": value.get("fallback_windows_used", 0),
                "rebaselines": value.get("rebaselines", 0),
                "rebaseline_rows_admitted": value.get("rebaseline_rows_admitted", 0),
                "skipped_closed_candidates": value.get("skipped_closed_candidates", 0),
                "last_rebaseline": value.get("last_rebaseline"),
                "last_fallback_days": value.get("last_fallback_days"),
                "delivered_closed_candles": value.get("delivered", 0),
                "consecutive_failures": value.get("failures", 0),
                "last_successful_poll_at": last_ok,
                "poll_age_seconds": poll_age_seconds,
                "stale_after_seconds": stale_after_seconds,
                "candle_age_seconds": candle_age_seconds,
                "accepted_closed_candles": value.get("delivered", 0),
                "last_closed_candle_delivery_at": value.get("last_market_data"),
                "latest_provider_candle_start": latest_start,
                "dispatch_rejections": value.get("dispatch_rejections", 0),
                "dispatch_rejections_by_reason": dict(
                    value.get("dispatch_rejections_by_reason", {})
                    if isinstance(value.get("dispatch_rejections_by_reason", {}), dict)
                    else {}
                ),
                "last_dispatch_reason": value.get("last_dispatch_reason"),
                "callback_return_false": value.get("callback_return_false", 0),
                "last_callback_result": value.get("last_callback_result"),
                "delivery_records_written": value.get("delivery_records_written", 0),
                "last_error_type": last_error if isinstance(last_error, str) else None,
                "last_error_detail": (
                    value.get("last_error_detail")
                    if isinstance(value.get("last_error_detail"), str) else None
                ),
            })
        return {
            "status": "TRANSPORT_OBJECT_PRESENT",
            "transport_type": transport_type,
            "transport_mode": "DELTA_PUBLIC_REST",
            "endpoint": endpoint,
            "environment": environment,
            "websocket_state": "NOT_USED_BY_SELECTED_REST_TRANSPORT",
            "subscription_acknowledgement": "NOT_APPLICABLE_TO_REST",
            "resolution": getattr(transport, "resolution", None),
            "symbols": symbols,
            "rest_fallback": "NOT_CONFIGURED",
            "storage": {
                "state": "AVAILABLE",
                "raw_rest_candles": _journal_storage_status(
                    getattr(transport, "raw_journal", None)
                ),
                "normalized_events": _journal_storage_status(
                    getattr(transport, "normalized_journal", None)
                ),
                "closed_candle_deliveries": _journal_storage_status(
                    getattr(transport, "delivery_journal", None)
                ),
                "limitations": [
                    "File size and writer record counts are storage diagnostics, not content-integrity verification.",
                    "Raw provider rows and normalized events are stored separately; historical rows are not replayed into strategy execution after restart.",
                    "Storage status does not establish provider authenticity or OS-crash and power-loss durability.",
                ],
            },
            "detail": (
                "REST is the selected candle transport. Poll timestamps and counters "
                "are diagnostics; they do not certify source authenticity or continuity."
            ),
        }

    # Socket and replay transports use different statistics. Expose only a
    # bounded set of top-level counters; per-symbol subscription state remains
    # available separately in the runtime snapshot.
    symbols = stats.get("symbols", ())
    if not isinstance(symbols, (list, tuple)):
        symbols = ()
    socket_connected = getattr(transport, "connected", None)
    if not isinstance(socket_connected, bool):
        socket_connected = stats.get("connected")
    return {
        "status": (
            "CONNECTED" if socket_connected is True else
            "DISCONNECTED" if socket_connected is False else
            "TRANSPORT_OBJECT_PRESENT"
        ),
        "transport_type": transport_type,
        "transport_mode": "VERIFIED_CANDLE_STREAM",
        "resolution": stats.get("resolution", getattr(transport, "resolution", None)),
        "last_connected_at": stats.get("last_connected_at"),
        "last_heartbeat_at": stats.get("last_heartbeat_at"),
        "symbol_health": stats.get("symbol_health", {}),
        "symbols": [item for item in symbols if isinstance(item, str)][:100],
        "frames_ingested": stats.get("frames_ingested"),
        "closed_candles_delivered": stats.get("closed_delivered"),
        "unrouted_frames": stats.get("unrouted"),
        "runtime_rejections": stats.get("runtime_rejections"),
        "rest_fallback": "NOT_CONFIGURED",
        "storage": {"state": "NOT_EXPOSED",
                    "detail": "The selected transport does not expose journal metadata."},
        "detail": (
            "Socket state and counters do not certify candle freshness, completeness, "
            "or strategy eligibility. No cross-transport fallback is configured."
        ),
    }


def _known_worker_health(engine, lifecycle):
    """Expose bounded status for worker components with known public seams.

    This is observability only: it does not start, stop, or join any worker.
    Unknown implementation details remain explicitly unknown rather than
    inferring health from the engine's top-level started flag.
    """
    rows = []

    control_thread = getattr(lifecycle, "_thread", None)
    if control_thread is not None and callable(getattr(control_thread, "is_alive", None)):
        alive = bool(control_thread.is_alive())
        rows.append({
            "component": "engine_lifecycle_poll_loop",
            "scope": "application",
            "state": "RUNNING" if alive else "STOPPED",
            "thread_alive": alive,
            "execution_model": "dedicated control thread",
            "error_status": "NOT_EXPOSED",
        })
    else:
        rows.append({
            "component": "engine_lifecycle_poll_loop",
            "scope": "application",
            "state": "UNKNOWN",
            "thread_alive": None,
            "execution_model": "dedicated control thread",
            "error_status": "NOT_EXPOSED",
        })

    monitor = getattr(engine, "position_monitor", None)
    if monitor is not None and callable(getattr(monitor, "status", None)):
        status = monitor.status()
        rows.append({
            "component": "paper_position_quote_monitor", "scope": "application",
            "state": "RUNNING" if status["running"] else "STOPPED",
            "thread_alive": status["running"],
            "execution_model": "bounded public quote polling",
            "error_status": "ERROR_RECORDED" if status["errors"] else "NONE_REPORTED",
            "last_poll_at": status["last_poll_at"],
            "interval_seconds": status["interval_seconds"],
        })

    scheduler = getattr(engine, "refresh_scheduler", None)
    if scheduler is not None:
        thread = getattr(scheduler, "_thread", None)
        in_progress = getattr(scheduler, "refresh_in_progress", None)
        is_async = isinstance(in_progress, bool)
        thread_alive = (
            bool(thread.is_alive())
            if callable(getattr(thread, "is_alive", None)) else None
        )
        error = getattr(scheduler, "last_refresh_error", None)
        rows.append({
            "component": "universe_refresh",
            "scope": "application",
            "state": (
                "RUNNING" if in_progress is True or thread_alive is True else
                "IDLE" if is_async and in_progress is False else
                "SYNCHRONOUS_OR_UNKNOWN"
            ),
            "thread_alive": thread_alive,
            "execution_model": "bounded asynchronous refresh" if is_async else "not exposed",
            "error_status": "ERROR_RECORDED" if error else "NONE_REPORTED",
        })

    subscriptions = getattr(engine, "subscriptions", None)
    workers = getattr(subscriptions, "_workers", None)
    if isinstance(workers, dict):
        for symbol, worker in sorted(workers.items(), key=lambda item: str(item[0]))[:100]:
            worker_state = getattr(worker, "state", None)
            state = getattr(worker_state, "status", None)
            if not isinstance(state, str):
                state = "UNKNOWN"
            error = getattr(worker_state, "last_error", None)
            rows.append({
                "component": "market_data_subscription",
                "scope": str(symbol)[:64],
                "state": state[:40],
                "thread_alive": None,
                "execution_model": "event-driven; polled by lifecycle loop",
                "error_status": "ERROR_RECORDED" if error else "NONE_REPORTED",
            })

    transport = getattr(subscriptions, "transport", None)
    if transport is not None:
        transport_threads = []
        pump_thread = getattr(transport, "_pump_thread", None)
        if callable(getattr(pump_thread, "is_alive", None)):
            transport_threads.append((
                "multiplexed_transport_pump", "shared transport", pump_thread
            ))
        per_symbol_threads = getattr(transport, "_threads", None)
        if isinstance(per_symbol_threads, dict):
            transport_threads.extend(
                ("transport_poll", "symbol " + str(symbol)[:64], thread)
                for symbol, thread in sorted(
                    per_symbol_threads.items(), key=lambda item: str(item[0])
                )[:100]
                if callable(getattr(thread, "is_alive", None))
            )
        if transport_threads:
            for component, scope, thread in transport_threads:
                alive = bool(thread.is_alive())
                rows.append({
                    "component": component,
                    "scope": scope,
                    "state": "RUNNING" if alive else "STOPPED",
                    "thread_alive": alive,
                    "execution_model": "transport thread",
                    "error_status": "NOT_EXPOSED",
                })
        else:
            rows.append({
                "component": "market_data_transport_worker",
                "scope": "shared transport",
                "state": "NOT_EXPOSED",
                "thread_alive": None,
                "execution_model": "transport-specific",
                "error_status": "NOT_EXPOSED",
            })

    return {
        "available": bool(rows),
        "coverage": "KNOWN_COMPONENTS_ONLY",
        "workers": rows[:200],
        "truncated_count": max(0, len(rows) - 200),
        "limitations": [
            "Only lifecycle, universe-refresh, subscription, and recognized transport worker seams are inspected.",
            "A running thread does not establish fresh data, successful processing, or strategy readiness.",
            "Components that expose no worker state remain NOT_EXPOSED or UNKNOWN.",
        ],
    }


def build_workstation_snapshot(engine, lifecycle, *,
                               local_exchange_credentials_available=False,
                               local_diagnostic_backtest_available=False,
                               local_operator_auth_audit_available=False):
    """TTL-cached, single-flight wrapper around the full snapshot build."""
    key = (id(engine), id(lifecycle),
           local_exchange_credentials_available,
           local_diagnostic_backtest_available,
           local_operator_auth_audit_available)
    now = time.monotonic()
    with _SNAPSHOT_BUILD_LOCK:
        cached = _SNAPSHOT_CACHE.get(key)
        if cached is not None and now - cached[0] < _SNAPSHOT_TTL_SECONDS:
            return copy.deepcopy(cached[1])
        snapshot = _build_workstation_snapshot_uncached(
            engine, lifecycle,
            local_exchange_credentials_available=local_exchange_credentials_available,
            local_diagnostic_backtest_available=local_diagnostic_backtest_available,
            local_operator_auth_audit_available=local_operator_auth_audit_available)
        _SNAPSHOT_CACHE.clear()
        _SNAPSHOT_CACHE[key] = (time.monotonic(), copy.deepcopy(snapshot))
        return snapshot


def _build_workstation_snapshot_uncached(engine, lifecycle, *,
                               local_exchange_credentials_available=False,
                               local_diagnostic_backtest_available=False,
                               local_operator_auth_audit_available=False):
    """Build a detached envelope for each dashboard workspace."""
    from core.monitoring import api_server as legacy

    def gather(name, function, *, source, available=None, reason=""):
        try:
            value = function()
            if callable(available):
                is_available = bool(available(value))
            elif available is not None:
                is_available = bool(available)
            else:
                is_available = value is not None
            return _result(_json_safe(value), source=source,
                           available=is_available,
                           reason=reason if not is_available else "")
        except Exception as exc:  # monitoring failures become explicit data
            return _result(None, source=source, available=False,
                           reason="snapshot_unavailable: %s" % type(exc).__name__)

    runtimes = getattr(engine, "_runtimes", None)
    has_runtime = bool(runtimes)
    lifecycle_routes = legacy._build_routes(engine, lifecycle)
    registry_get = lifecycle_routes.get(("GET", "/strategy-registry"))
    policy_get = lifecycle_routes.get(("GET", "/risk-policy"))
    lifecycle_snapshot = _lifecycle_diagnostics(engine)

    def data_snapshot():
        from data.candle_alignment import candle_alignment
        import time
        transport = _market_data_transport_snapshot(engine)
        processed = _processed_closed_candles(engine)
        return {
            "subscriptions": legacy._subscription_snapshot(engine),
            "transport": transport,
            "universe": legacy._universe_snapshot(engine),
            "market": legacy._market_snapshot(engine),
            "processed_closed_candles": processed,
            "candle_alignment": candle_alignment(
                processed, transport, time.time(), required_symbols=processed.keys(),
            ),
            "technical_series": _technical_series_snapshot(engine),
            "paper_stage_observations": _paper_stage_observations(engine),
            "indicators": _indicator_snapshot(engine),
            "market_data_gate_decisions": _market_data_gate_decisions(engine),
            "candle_completeness": _result(
                None, source="PAPER data-quality gate", available=False,
                reason="Per-candle completeness history is not exposed by the current runtime API.",
            ),
            "missing_intervals": _missing_interval_evidence(engine),
            "instrument_master_version": _result(
                None, source="canonical instrument registry", available=False,
                reason="Instrument-master version is not exposed by the current runtime API.",
            ),
            "unresolved_instrument_identities": _result(
                None, source="canonical instrument registry", available=False,
                reason="No unresolved-identity listing is exposed by the current runtime API.",
            ),
            "option_chain": _result(
                None, source="option-chain service", available=False,
                reason="Use the Option Chain workspace for on-demand regional public quotes. This PAPER snapshot does not include them.",
            ),
        }

    sections = {
        "health": gather("health", lambda: legacy._health_snapshot(engine, lifecycle),
                          source="EngineLifecycle + PAPER runtime"),
        "runtime": gather("runtime", lambda: legacy._runtime_status_snapshot(engine),
                           source="RealTimeEngine.statuses", available=lambda x: has_runtime,
                           reason="No PAPER runtime is currently active."),
        "data": gather("data", data_snapshot, source="subscription manager + PAPER market snapshots",
           available=lambda x: has_runtime or bool(getattr(engine, "subscriptions", None)),
           reason="No PAPER runtime/feed snapshot is currently available."),
        "strategies": gather("strategies", registry_get or (lambda: None),
                              source="TradingPolicyManager + StrategyRegistryService"),
        "signals": gather("signals", lambda: legacy._signal_snapshot(engine),
                           source="current PAPER pipeline execution-signal snapshots",
                           available=lambda x: has_runtime,
                           reason="No PAPER strategy runtime is currently active."),
        "risk": gather("risk", lambda: {
            "status": legacy._risk_snapshot(engine),
            "policy": policy_get() if policy_get else None,
            "account_persistence_checkpoints": _account_persistence_checkpoints(engine),
            "trade_persistence_checkpoints": _trade_persistence_checkpoints(engine),
            "account_ledgers": _account_ledger_snapshots(engine),
        }, source="PAPER account state + strategy policy snapshot",
           available=lambda x: has_runtime and x["policy"] is not None,
           reason="PAPER risk or policy data is unavailable."),
        "positions": gather("positions", lambda: legacy._positions_snapshot(engine),
                             source="detached PAPER runtime trade snapshots",
                             available=lambda x: has_runtime,
                             reason="No PAPER runtimes are active."),
        "trades": gather("trades", lambda: {
            "performance": legacy._performance_snapshot(engine),
            "completed": _completed_trades(engine),
            "persisted_history": _persisted_completed_trades(engine),
        }, source="PAPER PerformanceAnalytics + persisted per-strategy lifecycle summary",
           available=lambda x: has_runtime,
           reason="No PAPER runtime trade ledger is available."),
        "orders": gather("orders", lambda: _orders_with_persisted_history(
                              engine, lifecycle_snapshot),
                          source="PAPER executed-intent snapshots",
                          available=lambda x: has_runtime,
                          reason="No PAPER runtime order-intent snapshot is available."),
        "lifecycle": gather("lifecycle", lambda: lifecycle_snapshot,
                             source="PaperLifecycleStore read-only diagnostics",
                             available=lambda x: x["available"],
                             reason="No lifecycle diagnostics are available."),
        "audit": gather("audit", lambda: _audit_events_from_lifecycle(
                            lifecycle_snapshot),
                        source="PaperLifecycleStore event ledger",
                        available=lambda x: x["available"],
                        reason="No lifecycle event ledger is available."),
        "capabilities": gather("capabilities", lambda: _capabilities(
                                    engine, sections=None,
                                    local_exchange_credentials_available=(
                                         local_exchange_credentials_available),
                                     local_diagnostic_backtest_available=(
                                         local_diagnostic_backtest_available),
                                     local_operator_auth_audit_available=(
                                         local_operator_auth_audit_available)),
                                source="static route inventory + current runtime availability"),
        "operations": gather("operations", lambda: {
            "health": legacy._health_snapshot(engine, lifecycle),
            "workers": _known_worker_health(engine, lifecycle),
            "lifecycle_stores": _storage_status(engine),
            "errors": legacy._errors_snapshot(engine),
            "authentication": _authentication_status(),
            "controls_enabled": False,
        }, source="read-only local PAPER monitoring", available=True),
    }
    sections["capabilities"] = gather(
        "capabilities", lambda: _capabilities(
            engine, sections,
            local_exchange_credentials_available=(
                local_exchange_credentials_available),
            local_diagnostic_backtest_available=(
                local_diagnostic_backtest_available),
            local_operator_auth_audit_available=(
                local_operator_auth_audit_available)),
        source="read-only route inventory + live endpoint availability",
    )
    research_archive = research_archive_inventory()
    candle_datasets = local_candle_dataset_inventory()
    research_data = dict(research_archive)
    research_data["local_candle_datasets"] = candle_datasets
    sections["research"] = _result(
        research_data,
        source="read-only research archive inventory + local candle dataset metadata",
        available=bool(research_archive["artifacts"] or candle_datasets["datasets"]),
        reason="No supported local research archive or candle dataset metadata is available.",
    )
    sections["market_intelligence"] = sections["data"]
    return {"observed_at": _now(), "mode": "PAPER_READ_ONLY", "workspaces": sections}


def _research_archive_root():
    """Return the repository's fixed research-results archive directory."""
    return Path(__file__).resolve().parents[2] / "research" / "results"


def _is_reparse_point(path):
    """Detect symlinks and Windows reparse points without following the entry."""
    try:
        info = path.lstat()
    except OSError:
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & reparse_flag)


def research_archive_inventory(root=None):
    """Stat-signature memoized wrapper (see _INVENTORY_CACHE note above)."""
    resolved = Path(root) if root is not None else _research_archive_root()
    signature = _dir_signature(resolved)
    key = ("research_archive", str(resolved))
    if signature is not None:
        cached = _INVENTORY_CACHE.get(key)
        if cached is not None and cached[0] == signature:
            return copy.deepcopy(cached[1])
    result = _research_archive_inventory_uncached(root)
    if signature is not None:
        _INVENTORY_CACHE[key] = (signature, copy.deepcopy(result))
    return result


def _research_archive_inventory_uncached(root=None):
    """Inventory archive metadata only; never return research artifact contents.

    This is not an experiment registry and does not validate source provenance,
    reproducibility, independence, or result correctness. Hashes fingerprint
    the bytes observed at inventory time; they do not establish authenticity.
    """
    archive_root = Path(root) if root is not None else _research_archive_root()
    if _is_reparse_point(archive_root) or not archive_root.is_dir():
        return {
            "catalog_type": "ARCHIVE_FILE_INVENTORY_ONLY",
            "inventory_complete": False,
            "artifacts": [],
            "unreadable_count": 0,
            "limitations": ["Research archive directory is unavailable or is a reparse point."],
        }

    from core.monitoring.research_archive_summary import ARCHIVE_SUMMARY_PROFILES

    artifacts = []
    unreadable_count = 0
    try:
        candidates = sorted(archive_root.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        candidates = []
        unreadable_count = 1

    for path in candidates:
        if path.suffix.lower() not in {".json", ".jsonl"} or _is_reparse_point(path):
            continue
        try:
            before = path.stat()
            if not stat.S_ISREG(before.st_mode):
                continue
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    digest.update(block)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                unreadable_count += 1
                continue
            artifacts.append({
                "name": path.name,
                "size_bytes": after.st_size,
                "filesystem_modified_at": datetime.fromtimestamp(
                    after.st_mtime, timezone.utc
                ).isoformat(),
                "sha256": digest.hexdigest(),
                "status": "UNVERIFIED_ARCHIVE",
                "summary_available": path.name in ARCHIVE_SUMMARY_PROFILES,
            })
        except (OSError, ValueError):
            unreadable_count += 1

    return {
        "catalog_type": "ARCHIVE_FILE_INVENTORY_ONLY",
        "inventory_complete": unreadable_count == 0,
        "artifacts": artifacts,
        "unreadable_count": unreadable_count,
        "limitations": [
            "Metadata and SHA-256 only; artifact contents are not exposed.",
            "Filesystem timestamps are not source timestamps.",
            "File hashes do not establish source authenticity or tamper resistance.",
            "No experiment registry, dataset lineage, reproducibility, OOS independence, or certification is inferred.",
        ],
    }


def local_candle_dataset_inventory(root=None, *, max_file_bytes=32 * 1024 * 1024):
    """Stat-signature memoized wrapper (see _INVENTORY_CACHE note above)."""
    resolved = (
        Path(root) if root is not None else
        Path(__file__).resolve().parents[2] / "data" / "history"
    )
    signature = _dir_signature(resolved)
    key = ("local_candles", str(resolved), max_file_bytes)
    if signature is not None:
        cached = _INVENTORY_CACHE.get(key)
        if cached is not None and cached[0] == signature:
            return copy.deepcopy(cached[1])
    result = _local_candle_dataset_inventory_uncached(
        root, max_file_bytes=max_file_bytes)
    if signature is not None:
        _INVENTORY_CACHE[key] = (signature, copy.deepcopy(result))
    return result


def _local_candle_dataset_inventory_uncached(root=None, *, max_file_bytes=32 * 1024 * 1024):
    """Return metadata-only summaries of local Gate-A candle caches.

    The catalog reads the fixed local history directory and never returns raw
    candle rows. Content hashes identify observed bytes only; they do not
    establish provider authenticity, completeness, or research independence.
    """
    from data.historical_loader import RESOLUTION_SECONDS

    dataset_root = (
        Path(root) if root is not None else
        Path(__file__).resolve().parents[2] / "data" / "history"
    )
    if _is_reparse_point(dataset_root) or not dataset_root.is_dir():
        return {
            "catalog_type": "LOCAL_CANDLE_DATASET_METADATA_ONLY",
            "inventory_complete": False,
            "datasets": [],
            "unreadable_count": 0,
            "unsupported_count": 0,
            "limitations": ["Local candle history directory is unavailable or a reparse point."],
        }

    datasets = []
    unreadable_count = 0
    unsupported_count = 0
    try:
        candidates = sorted(dataset_root.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        candidates = []
        unreadable_count = 1

    for path in candidates:
        if path.suffix.casefold() != ".json" or _is_reparse_point(path):
            continue
        try:
            before = path.stat()
            if not stat.S_ISREG(before.st_mode):
                continue
            if before.st_size > max_file_bytes:
                unreadable_count += 1
                continue
            raw_bytes = path.read_bytes()
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                unreadable_count += 1
                continue
            payload = json.loads(raw_bytes.decode("utf-8"))
            if (not isinstance(payload, dict)
                    or payload.get("schema_version") != "gate-a-raw-v1"
                    or not isinstance(payload.get("raw"), list)):
                unsupported_count += 1
                continue
            timeframe = payload.get("timeframe")
            interval_seconds = RESOLUTION_SECONDS.get(timeframe)
            raw_rows = payload["raw"]
            timestamps = []
            invalid_timestamp_rows = 0
            for row in raw_rows:
                if not isinstance(row, dict):
                    invalid_timestamp_rows += 1
                    continue
                stamp = row.get("time")
                if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
                    invalid_timestamp_rows += 1
                    continue
                if isinstance(stamp, float) and (
                        not math.isfinite(stamp) or not stamp.is_integer()):
                    invalid_timestamp_rows += 1
                    continue
                normalized_stamp = int(stamp)
                if normalized_stamp <= 0:
                    invalid_timestamp_rows += 1
                    continue
                timestamps.append(normalized_stamp)
            ordered = sorted(timestamps)
            duplicate_count = len(ordered) - len(set(ordered))
            gap_count = 0
            irregular_count = 0
            if interval_seconds:
                unique_times = sorted(set(ordered))
                for previous, current in zip(unique_times, unique_times[1:]):
                    delta = current - previous
                    if delta > interval_seconds and delta % interval_seconds == 0:
                        gap_count += delta // interval_seconds - 1
                    elif delta != interval_seconds:
                        irregular_count += 1
            first_timestamp = ordered[0] if ordered else None
            last_timestamp = ordered[-1] if ordered else None
            datasets.append({
                "dataset_id": "local-" + hashlib.sha256(raw_bytes).hexdigest()[:16],
                "name": path.name,
                "size_bytes": after.st_size,
                "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                "schema_version": payload.get("schema_version"),
                "symbol": payload.get("symbol"),
                "timeframe": timeframe,
                "rows_declared": len(raw_rows),
                "timestamps_valid": len(timestamps),
                "invalid_timestamp_rows": invalid_timestamp_rows,
                "duplicate_timestamps": duplicate_count,
                "missing_intervals_estimate": gap_count,
                "irregular_spacing_pairs": irregular_count,
                "start_utc": datetime.fromtimestamp(first_timestamp, timezone.utc).isoformat()
                if first_timestamp is not None else None,
                "end_utc": datetime.fromtimestamp(last_timestamp, timezone.utc).isoformat()
                if last_timestamp is not None else None,
                "requested": payload.get("requested"),
                "received": payload.get("received"),
                "declared_dataset_identity": payload.get("dataset_identity"),
                "filesystem_modified_at": datetime.fromtimestamp(
                    after.st_mtime, timezone.utc
                ).isoformat(),
                "status": "UNVERIFIED_LOCAL_CACHE",
            })
        except (OSError, UnicodeError, ValueError, TypeError, OverflowError):
            unreadable_count += 1

    return {
        "catalog_type": "LOCAL_CANDLE_DATASET_METADATA_ONLY",
        "inventory_complete": unreadable_count == 0,
        "datasets": datasets,
        "unreadable_count": unreadable_count,
        "unsupported_count": unsupported_count,
        "limitations": [
            "Raw candle contents are not returned by this catalog.",
            "SHA-256 identifies observed bytes and is not a provider signature.",
            "Symbol/timeframe labels and coverage counts come from local file metadata.",
            "Timestamp gap counts are diagnostic estimates, not continuity certification.",
            "This catalog does not certify OOS independence, backtest eligibility, or an edge.",
        ],
    }


def _completed_trades(engine):
    rows = []
    for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
        broker = getattr(runtime, "_engine", None)
        registry = getattr(broker, "_registry", None)
        for trade in registry.all() if registry is not None else ():
            if str(getattr(trade, "status", "")).upper() == "CLOSED":
                rows.append(_json_safe(trade))
    return rows[-200:]


def _persisted_completed_trades(engine, *, limit=200):
    """Expose validated lifecycle-store closes separately from runtime analytics.

    These rows are historical lifecycle snapshots, not a reconciled portfolio
    ledger. The bounded record list is separate from the all-closed-row,
    per-runtime/per-strategy summary; neither feeds PerformanceAnalytics.
    """
    runtimes = getattr(engine, "_runtimes", None)
    if not isinstance(runtimes, dict):
        return {"available": False, "records": [], "errors": []}

    records = []
    summary_rows = []
    errors = []
    stores_seen = 0
    runtimes_seen = len(runtimes)
    missing_store_runtimes = []
    for key, runtime in runtimes.items():
        try:
            view = getattr(runtime, "paper_lifecycle", None)
            if view is None:
                missing_store_runtimes.append(str(key)[:120])
                continue
            stores_seen += 1
            state = view.load_state()
            if state is None:
                continue
            closed = state.get("closed_trades", ())
            if not isinstance(closed, (list, tuple)):
                raise ValueError("closed trade history has an invalid shape")
            runtime_name = str(getattr(runtime, "symbol", None) or key)[:120]
            for trade in closed:
                if not isinstance(trade, dict) or str(trade.get("status", "")).upper() != "CLOSED":
                    raise ValueError("lifecycle history contains a non-closed trade")
                row = _json_safe(trade)
                row["history_source"] = "validated_paper_lifecycle_store"
                row["runtime"] = runtime_name
                records.append(row)
                summary_rows.append((runtime_name, row))
        except Exception as exc:
            errors.append({"runtime": str(key)[:120],
                           "reason": "lifecycle_history_unavailable: %s" % type(exc).__name__})

    strategy_performance = _persisted_strategy_performance(summary_rows)
    strategy_performance["complete"] = (
        stores_seen > 0 and stores_seen == runtimes_seen
        and not missing_store_runtimes and not errors
        and strategy_performance["excluded_rows"] == 0
    )
    strategy_performance["scope"] = (
        "ALL_CLOSED_ROWS_IN_CURRENTLY_ATTACHED_LIFECYCLE_STORES"
    )
    strategy_performance["store_count"] = stores_seen
    strategy_performance["runtime_count"] = runtimes_seen
    strategy_performance["runtimes_without_store"] = missing_store_runtimes
    return {
        "available": stores_seen > 0 and not errors,
        "records": records[-limit:],
        "record_limit": limit,
        "history_truncated": len(records) > limit,
        "errors": errors,
        "strategy_performance": strategy_performance,
        "detail": (
            "Recent closed PAPER lifecycle rows are shown separately; strategy summaries cover all closed rows in currently attached stores and do not feed canonical performance aggregates."
            if stores_seen > 0 and not errors else
            "Validated persisted history is unavailable for one or more runtimes."
        ),
    }


def _persisted_strategy_performance(rows):
    """Summarize every validated persisted close by runtime label and strategy ID.

    This read-only diagnostic deliberately excludes drawdown/equity curves and
    cross-instrument aggregation. Missing identity or non-finite P&L rows are
    counted as excluded rather than grouped under an inferred strategy.
    """
    groups = {}
    source_rows = 0
    excluded_rows = 0

    def finite_number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            return math.isfinite(float(value))
        except (OverflowError, TypeError, ValueError):
            return False

    for runtime, trade in rows:
        source_rows += 1
        strategy_id = trade.get("strategy_id")
        pnl = trade.get("pnl")
        if (not isinstance(strategy_id, str) or not strategy_id.strip()
                or not finite_number(pnl)):
            excluded_rows += 1
            continue
        key = (runtime, strategy_id.strip())
        group = groups.setdefault(key, {
            "pnl_values": [], "gross_profit_values": [],
            "gross_loss_values": [], "wins": 0, "losses": 0,
            "breakeven": 0, "cost_values": [], "cost_rows": 0,
        })
        pnl_value = float(pnl)
        group["pnl_values"].append(pnl_value)
        if pnl_value > 0:
            group["wins"] += 1
            group["gross_profit_values"].append(pnl_value)
        elif pnl_value < 0:
            group["losses"] += 1
            group["gross_loss_values"].append(abs(pnl_value))
        else:
            group["breakeven"] += 1
        commission = trade.get("commission")
        slippage = trade.get("slippage")
        if (finite_number(commission) and float(commission) >= 0
                and finite_number(slippage) and float(slippage) >= 0):
            cost = float(commission) + float(slippage)
            if math.isfinite(cost):
                group["cost_values"].append(cost)
                group["cost_rows"] += 1

    summaries = []
    for (runtime, strategy_id), group in sorted(groups.items()):
        try:
            net_profit = math.fsum(group["pnl_values"])
            gross_profit = math.fsum(group["gross_profit_values"])
            gross_loss = math.fsum(group["gross_loss_values"])
        except (OverflowError, ValueError):
            excluded_rows += len(group["pnl_values"])
            continue
        count = len(group["pnl_values"])
        if not all(math.isfinite(value)
                   for value in (net_profit, gross_profit, gross_loss)):
            excluded_rows += count
            continue
        if gross_loss > 0:
            profit_factor = gross_profit / gross_loss
            if not math.isfinite(profit_factor):
                profit_factor = "OVERFLOW"
        elif gross_profit > 0:
            profit_factor = "UNBOUNDED"
        else:
            profit_factor = 0.0
        reported_costs = None
        if group["cost_rows"] == count:
            try:
                costs = math.fsum(group["cost_values"])
                if math.isfinite(costs):
                    reported_costs = costs
            except (OverflowError, ValueError):
                pass
        summaries.append({
            "runtime": runtime,
            "strategy_id": strategy_id,
            "closed_trades": count,
            "wins": group["wins"],
            "losses": group["losses"],
            "breakeven": group["breakeven"],
            "net_profit": net_profit,
            "expectancy": net_profit / count,
            "win_rate": group["wins"] / count * 100.0,
            "profit_factor": profit_factor,
            "reported_costs": reported_costs,
            "cost_rows": group["cost_rows"],
        })
    included_rows = sum(row["closed_trades"] for row in summaries)
    return {
        "groups": summaries,
        "source_closed_rows": source_rows,
        "included_rows": included_rows,
        "excluded_rows": excluded_rows,
    }


def _paper_stage_observations(engine):
    from core.runtime.execution_port import PaperExecutionAdapter
    from core.risk.trading_policy import trading_policy
    from config import risk_settings
    rows = []
    for key, runtime in (getattr(engine, "_runtimes", None) or {}).items():
        broker = getattr(runtime, "_engine", None)
        pipeline = getattr(broker, "_pipeline", None)
        observer = getattr(pipeline, "stage_observations", None)
        snapshot = getattr(observer, "snapshot", None)
        port = getattr(broker, "executor", None)
        paper_port = getattr(broker, "dry_run", False) is True and type(port) is PaperExecutionAdapter
        simulator = getattr(broker, "_simulator", None) if getattr(broker, "dry_run", False) is True else None
        count_closed = getattr(getattr(simulator, "registry", None), "count", None)
        floor = float(risk_settings.TRADING_MIN_RISK_REWARD)
        strategy_id = getattr(getattr(pipeline, "context", None), "strategy_id", None)
        try:
            selected_rr = float(trading_policy(strategy_id).effective_reward_risk) if strategy_id else None
            rr_status = ("UNKNOWN" if selected_rr is None or not math.isfinite(selected_rr) else
                         "BELOW_CONFIGURED_FLOOR" if selected_rr < floor else "MEETS_CONFIGURED_FLOOR")
        except (TypeError, ValueError, OverflowError):
            selected_rr, rr_status = None, "UNKNOWN"
        rows.append({"symbol": str(getattr(runtime, "symbol", None) or key),
                     "status": "PROCESS_LOCAL" if callable(snapshot) else "UNAVAILABLE",
                     "paper_adapter_calls": len(port.executed) if paper_port else None,
                     "simulator_open_position": (getattr(simulator, "current_trade", None) is not None
                                                 if simulator is not None else None),
                     "simulator_closed_trades": count_closed() if callable(count_closed) else None,
                     "selected_reward_risk": selected_rr, "configured_rr_floor": floor,
                     "rr_floor_status": rr_status,
                     "stages": snapshot() if callable(snapshot) else {}})
    return rows


def _technical_series_snapshot(engine):
    """Detached calculations over the bounded processed-candle read model."""
    from types import SimpleNamespace
    import time
    from core.indicators.technical_series import technical_series
    from data.candle_builder import TIMEFRAME_SECONDS

    candles = _processed_closed_candles(engine)
    runtimes = getattr(engine, "_runtimes", None) or {}
    timeframes = {}
    age_limits = {}
    for key, runtime in runtimes.items():
        market = getattr(getattr(getattr(runtime, "_pipeline", None), "context", None),
                         "market", None)
        symbol = str(getattr(runtime, "symbol", "") or key)
        timeframes[symbol] = getattr(market, "timeframe", None)
        age_limits[symbol] = getattr(runtime, "market_data_max_age_seconds", None)
    result = {}
    for symbol, rows in candles.items():
        timeframe = timeframes.get(symbol)
        interval = TIMEFRAME_SECONDS.get(timeframe)
        base = {"source": "PROCESSED_CLOSED_CANDLES", "timeframe": timeframe,
                "session_basis": "UTC_DAY" if interval and 86400 % interval == 0 else None}
        try:
            if not interval:
                raise ValueError("candle timeframe is unavailable")
            if any(row.get("symbol") != symbol for row in rows):
                raise ValueError("candle instrument does not match runtime")
            bars = [SimpleNamespace(**row) for row in rows]
            stamps = [getattr(bar, "timestamp", None) for bar in bars]
            breaks = [i for i in range(1, len(stamps))
                      if interval and stamps[i] - stamps[i - 1] != interval]
            values = technical_series(
                bars, utc_day_interval_seconds=interval if base["session_basis"] else None,
                continuous_interval_seconds=interval,
            )
            latest = values[-1] if values else {}
            age = int(time.time()) - (stamps[-1] + interval) if stamps else None
            limit = age_limits.get(symbol)
            freshness = ("FUTURE_TIMESTAMP" if age is not None and age < 0 else
                         "UNKNOWN" if age is None or not isinstance(limit, (int, float))
                         else "STALE" if age > limit else "FRESH")
            indicators = ("sma", "ema", "rsi", "atr", "adx", "macd", "macd_signal",
                          "bollinger_middle", "supertrend", "volume_average", "vwap")
            result[symbol] = {**base, "status": "AVAILABLE" if values else "UNAVAILABLE",
                              "gap_count": len(breaks),
                              "latest_contiguous_candles": len(stamps) - (breaks[-1] if breaks else 0),
                              "latest_closed_age_seconds": age, "freshness": freshness,
                              "latest_indicator_readiness": {
                                  key: ("NOT_READY" if latest.get(key) is None else
                                        "FUTURE_TIMESTAMP" if freshness == "FUTURE_TIMESTAMP" else
                                        "STALE" if freshness == "STALE" else
                                        "FRESHNESS_UNKNOWN" if freshness == "UNKNOWN" else "READY")
                                  for key in indicators},
                              "values": list(values)}
        except (TypeError, ValueError, OverflowError) as error:
            result[symbol] = {**base, "status": "UNAVAILABLE", "values": [],
                              "reason": str(error)}
    return result


def _processed_closed_candles(engine, *, per_instrument_limit=120):
    """Bounded volatile view of candles successfully processed by PAPER."""
    out = {}
    runtimes = getattr(engine, "_runtimes", None)
    if not isinstance(runtimes, dict):
        return out
    for key, runtime in runtimes.items():
        symbol = str(getattr(runtime, "symbol", "") or key)
        try:
            rows = getattr(runtime, "processed_closed_candles", ())
            out[symbol] = [
                dict(row) for row in list(rows)[-per_instrument_limit:]
                if isinstance(row, dict)
            ]
        except Exception:
            out[symbol] = []
    return out


def _account_persistence_checkpoints(engine):
    """Read per-runtime account versus last committed lifecycle checkpoint."""
    rows = []
    runtimes = getattr(engine, "_runtimes", None)
    if not isinstance(runtimes, dict):
        return rows
    for key, runtime in runtimes.items():
        checker = getattr(runtime, "account_persistence_snapshot", None)
        if not callable(checker):
            rows.append({"instrument": str(key), "status": "UNAVAILABLE",
                         "reason": "runtime does not expose checkpoint comparison"})
            continue
        try:
            row = checker()
            rows.append({"instrument": str(getattr(runtime, "symbol", "") or key),
                         **_json_safe(row)})
        except Exception as exc:
            rows.append({"instrument": str(key), "status": "UNAVAILABLE",
                         "reason": "checkpoint comparison failed: %s" % type(exc).__name__})
    return rows


def _trade_persistence_checkpoints(engine):
    """Read current Trade state against the validated lifecycle checkpoint."""
    rows = []
    runtimes = getattr(engine, "_runtimes", None)
    if not isinstance(runtimes, dict):
        return rows
    for key, runtime in runtimes.items():
        checker = getattr(runtime, "trade_persistence_snapshot", None)
        if not callable(checker):
            rows.append({"instrument": str(key), "status": "UNAVAILABLE",
                         "reason": "runtime does not expose a Trade checkpoint comparison"})
            continue
        try:
            rows.append({"instrument": str(getattr(runtime, "symbol", "") or key),
                         **_json_safe(checker())})
        except Exception as exc:
            rows.append({"instrument": str(key), "status": "UNAVAILABLE",
                         "reason": "Trade checkpoint comparison failed: %s" % type(exc).__name__})
    return rows


def _account_ledger_snapshots(engine):
    """Detached, bounded realized-capital ledgers for active PAPER runtimes."""
    rows = []
    runtimes = getattr(engine, "_runtimes", None)
    if not isinstance(runtimes, dict):
        return rows
    for key, runtime in runtimes.items():
        view = getattr(runtime, "paper_lifecycle", None)
        reader = getattr(view, "account_ledger_snapshot", None)
        instrument = str(getattr(runtime, "symbol", "") or key)
        if not callable(reader):
            rows.append({"instrument": instrument, "availability": "UNAVAILABLE",
                         "reason": "runtime does not expose a persisted account ledger"})
            continue
        try:
            snapshot = reader()
            lifecycle = getattr(runtime, "_paper_lifecycle", None)
            exchange = str(getattr(lifecycle, "exchange", "") or "")
            instrument_key = str(getattr(lifecycle, "instrument_id", "") or "")
            canonical_id = None
            if exchange and instrument_key:
                from core.local_paper_account_profile import (
                    canonical_paper_account_instrument_id,
                )
                canonical_id = canonical_paper_account_instrument_id(
                    exchange, instrument_key,
                )
            rows.append({"instrument": instrument,
                         "instrument_id": canonical_id,
                         **_json_safe(snapshot)})
        except Exception as exc:
            rows.append({"instrument": instrument, "availability": "UNAVAILABLE",
                         "reason": "account ledger snapshot failed: %s" % type(exc).__name__})
    return rows


def _market_data_gate_decisions(engine, *, per_instrument_limit=50):
    """Detached, bounded view of volatile PAPER gate decisions.

    The current decision record has no timestamp or durable history. The
    workstation therefore exposes only its recent in-memory order and does
    not imply source authenticity, candle continuity, or completeness.
    """
    out = {}
    runtimes = getattr(engine, "_runtimes", None)
    if not isinstance(runtimes, dict):
        return out
    for key, runtime in runtimes.items():
        symbol = str(getattr(runtime, "symbol", "") or key)
        try:
            decisions = list(getattr(runtime, "market_data_gate_decisions", ()))[
                -per_instrument_limit:
            ]
            rows = []
            for decision in reversed(decisions):
                accepted = getattr(decision, "accepted", None)
                reason_codes = getattr(decision, "reason_codes", ())
                if not isinstance(accepted, bool):
                    continue
                if not isinstance(reason_codes, (tuple, list)):
                    reason_codes = ()
                rows.append({
                    "accepted": accepted,
                    "reason_codes": [str(code)[:120] for code in reason_codes[:20]],
                    "symbol": str(getattr(decision, "symbol", None) or symbol)[:120],
                    "source": str(getattr(decision, "source", None) or "")[:120],
                })
            out[symbol] = rows
        except Exception:
            out[symbol] = []
    return out


def _lifecycle_diagnostics(engine):
    records = []
    errors = []
    for key, runtime in (getattr(engine, "_runtimes", {}) or {}).items():
        reader = getattr(runtime, "paper_lifecycle_diagnostics", None)
        if not callable(reader):
            errors.append({"runtime": str(key), "reason": "lifecycle_store_unavailable"})
            continue
        try:
            item = reader()
            item["runtime"] = str(key)
            records.append(item)
        except Exception as exc:
            errors.append({"runtime": str(key),
                           "reason": "diagnostics_unavailable: " + type(exc).__name__})
    return {"available": bool(records),
            "records": records, "errors": errors,
            "note": "Unresolved records are observational only; this API cannot resolve them."}


def _orders_with_persisted_history(engine, lifecycle_snapshot):
    """Keep volatile intent snapshots and durable lifecycle rows distinct."""
    from core.monitoring import api_server as legacy
    result = legacy._orders_snapshot(engine)
    if not isinstance(result, dict):
        result = {}
    result = dict(result)
    records = []
    for runtime_record in lifecycle_snapshot.get("records", ()):
        if not isinstance(runtime_record, dict):
            continue
        runtime = str(runtime_record.get("runtime", ""))[:120]
        rows = runtime_record.get("order_history", ())
        if not isinstance(rows, (list, tuple)):
            continue
        for row in rows:
            if isinstance(row, dict):
                records.append(dict(row, runtime=runtime))
    result["persisted_history"] = {
        "available": bool(lifecycle_snapshot.get("available")),
        "records": records[-500:],
        "errors": list(lifecycle_snapshot.get("errors", ())),
        "detail": "Persisted PAPER lifecycle order records are shown separately from volatile runtime intents and do not represent exchange orders.",
    }
    return result


def _audit_events(engine):
    return _audit_events_from_lifecycle(_lifecycle_diagnostics(engine))


def _audit_events_from_lifecycle(records):
    if not records["available"]:
        return {"available": False, "events": [], "errors": records["errors"]}
    return {"available": True,
            "events": [{"runtime": item["runtime"], "events": item["events"]}
                       for item in records["records"]],
            "errors": records["errors"]}


def _storage_status(engine):
    status = []
    for key, runtime in (getattr(engine, "_runtimes", {}) or {}).items():
        reader = getattr(runtime, "paper_lifecycle_diagnostics", None)
        if not callable(reader):
            status.append({"runtime": str(key), "availability": "UNAVAILABLE",
                           "reason": "lifecycle store not exposed"})
            continue
        try:
            diagnostic = reader()
            status.append({"runtime": str(key),
                           "database_health": diagnostic["database_health"],
                           "schema_version": diagnostic["schema_version"],
                           "writer_lease": diagnostic["writer_lease"]})
        except Exception as exc:
            status.append({"runtime": str(key), "availability": "UNAVAILABLE",
                           "reason": "database_status_unavailable: " + type(exc).__name__})
    return status


def _authentication_status():
    from config.settings import settings
    return {
        "monitoring_api": "BEARER_AUTHENTICATED",
        "control_api_enabled": bool(getattr(settings, "CONTROL_API_ENABLED", False)),
        "operator_auth": (
            "CONFIGURED" if bool(getattr(settings, "PAPER_OPERATOR_AUTH_DB", ""))
            else "NOT_CONFIGURED"
        ),
        "operator_actions_exposed": False,
    }


def _capabilities(engine, sections, *, local_exchange_credentials_available=False,
                  local_diagnostic_backtest_available=False,
                  local_operator_auth_audit_available=False):
    runtime_available = bool(getattr(engine, "_runtimes", None))
    checks = {
        "health": True,
        "positions": runtime_available,
        "trades": runtime_available,
        "strategies": True,
        "signals": runtime_available,
        "risk": runtime_available,
        "orders": runtime_available,
        "data": getattr(engine, "subscriptions", None) is not None,
        "lifecycle": any(
            callable(getattr(runtime, "paper_lifecycle_diagnostics", None))
            for runtime in (getattr(engine, "_runtimes", {}) or {}).values()
        ),
        "research": False,
        "backup": False,
        "exchange_credentials": bool(local_exchange_credentials_available),
        "diagnostic_backtest": bool(local_diagnostic_backtest_available),
        "operator_auth_audit": bool(local_operator_auth_audit_available),
        "paper_entry_control": callable(getattr(
            getattr(engine, "paper_entry_gate", None), "is_armed", None)),
    }
    if sections:
        for key in tuple(checks):
            section = sections.get(key)
            if isinstance(section, dict):
                checks[key] = section.get("availability") == "AVAILABLE"
        data = sections.get("data", {})
        data_payload = data.get("data", {}) if isinstance(data, dict) else {}
        for key, field in (("candle_completeness", "candle_completeness"),
                           ("instrument_master", "instrument_master_version"),
                           ("option_chain", "option_chain")):
            entry = data_payload.get(field, {}) if isinstance(data_payload, dict) else {}
            checks[key] = isinstance(entry, dict) and entry.get("availability") == "AVAILABLE"
    catalog = [
        ("Health and PAPER runtime", "health", "core/monitoring/api_server.py", "Lifecycle and runtime status snapshots; does not establish trading readiness."),
        ("Strategy registry and policy visibility", "strategies", "core/risk/strategy_registry.py", "Read-only registry snapshot; registration is not activation."),
        ("Risk and account summaries", "risk", "core/monitoring/api_server.py", "Informational PAPER account and risk snapshots; no control actions."),
        ("Open PAPER positions", "positions", "core/monitoring/api_server.py", "Detached open-trade snapshots from current PAPER runtimes."),
        ("Completed PAPER trade analytics", "trades", "core/analytics/performance.py", "Only completed registered trades are summarized."),
        ("PAPER order intents", "orders", "core/monitoring/api_server.py", "Local simulated intent history; not broker orders."),
        ("Feed and market observability", "data", "core/monitoring/api_server.py", "Subscription and market snapshots; candle completeness may not be exposed."),
        ("Lifecycle rejection and unresolved evidence", "lifecycle", "core/paper_trading/paper_lifecycle_store.py", "Read-only event and order-state diagnostics; no resolution or economic inference."),
        ("Historical archive summaries and dataset metadata", "research", "core/monitoring/paper_workstation.py + core/monitoring/research_archive_summary.py", "Read-only allowlisted summaries and local candle-cache metadata; not a queryable experiment registry, complete result browser, verified provenance, or confirmatory OOS service."),
        ("Local diagnostic backtests", "diagnostic_backtest", "core/monitoring/research_backtest_service.py", "Local-cache replay for authenticated local-development administrators only; diagnostic metrics do not establish source authenticity, OOS independence, or an edge."),
        ("Candle completeness and continuity history", "candle_completeness", "core/exchanges/paper_data_quality_gate.py", "A quality gate exists, but its complete per-candle history is not exposed here."),
        ("Canonical instrument master version", "instrument_master", "core/identity/canonical_instrument.py", "Instrument identity version/provenance is not exposed by this runtime endpoint."),
        ("Option-chain exploration", "option_chain", "core/options/public_workstation.py", "The separate Option Chain workspace loads regional public quotes on demand. This PAPER snapshot does not include them."),
        ("Operator authentication audit", "operator_auth_audit", "core/monitoring/workstation_application_api.py", "Authenticated local security.read users can view only event ID, event type, operator ID, role, and timestamp. Event details and secret material are not exposed."),
        ("Offline local-state backup and restore", "backup", "scripts/local_platform_data.py + core/local_platform_backup.py", "Implemented as an offline CLI, not an in-dashboard action or health check. Stop QuantEngine before use. It does not include machine-bound credentials or operator authentication, merge conflicting stores, or establish crash/power-loss durability."),
        ("Read-only PAPER trading terminal", "signals", "core/monitoring/paper_workstation.py", "Displays current pipeline signal snapshots, feed and lifecycle data only; no signal activation, order preview, or order submission is exposed."),
        ("PAPER account summaries and realized-capital ledger", "risk", "core/monitoring/paper_workstation.py", "A read-only per-instrument append-only ledger reconciles starting/baseline capital and realized net Trade P&L. It is not a shared portfolio ledger and exposes no capital mutation workflow."),
        ("Local Delta credential vault", "exchange_credentials", "core/exchanges/local_credential_vault.py", "Local encrypted storage metadata and explicit operator-managed credentials only; credentials are not used by PAPER execution, provider permissions are not independently verified, and public reachability is not credential authentication."),
        ("Broker connectivity and live execution", None, "core/live", "Blocked by project authorization; no live route is exposed here."),
        ("PAPER control operations", None, "core/monitoring/api_server.py", "Disabled on this read-only workstation service."),
        ("Authenticated PAPER new-entry authorization", "paper_entry_control", "core/runtime/paper_entry_gate.py", "Local PAPER_ADMIN can arm or disarm new entries for the currently wired strategy. The gate starts disarmed after restart; signals and existing-position management continue, and this does not create orders."),
        ("Shared portfolio ledger", None, "Not implemented", "Not authorized and not exposed by this service."),
    ]
    result = []
    for name, key, reference, limitation in catalog:
        if key is None:
            classification = "BLOCKED"
            available = False
            reason = "not exposed by the read-only monitoring surface"
        else:
            available = checks.get(key, False)
            classification = "IMPLEMENTED_LIMITED" if available else "UNVERIFIED"
            if key == "backup":
                # The archive utility is implemented, but its shared process
                # lock deliberately prevents use while this runtime is active.
                # Report implementation and runtime availability separately.
                available = False
                classification = "IMPLEMENTED_LIMITED"
            if key == "research":
                # The bounded archive/dataset inventory is implemented even
                # when this workstation currently has no matching local data.
                # Runtime availability remains a separate field below.
                classification = "IMPLEMENTED_LIMITED"
            if key == "exchange_credentials" and not available:
                classification = "BLOCKED"
            reason = ("The offline backup/restore CLI is implemented but intentionally cannot run while the QuantEngine process lock is held; stop the engine and use scripts/local_platform_data.py."
                      if key == "backup" else
                      "The bounded archive and dataset inventory is implemented, but no supported local archive or candle-cache metadata is currently available."
                      if key == "research" and not available else
                      "The inventory exposes metadata and allowlisted summaries only; it does not establish source authenticity, provenance, OOS independence, or a trading edge."
                      if key == "research" else
                      "requires an authenticated local administrator and an available Windows-protected vault"
                      if key == "exchange_credentials" and not available else
                      "requires the server-granted security.read permission"
                      if key == "operator_auth_audit" and not available else
                      "the required runtime source is not currently available" if not available else "")
        implementation = {
            "IMPLEMENTED_LIMITED": "PARTIAL",
            "PLANNED": "PLANNED",
            "BLOCKED": "BLOCKED",
            "UNVERIFIED": "PARTIAL" if reference.startswith("core/") else "PLANNED",
        }[classification]
        verification = "LIMITED VERIFICATION" if classification == "IMPLEMENTED_LIMITED" else "UNVERIFIED"
        availability = (
            "AVAILABLE" if available else
            "DISABLED" if classification == "BLOCKED" else
            "UNAVAILABLE"
        )
        readiness, readiness_reason = _capability_data_readiness(key, sections)
        result.append({"name": name, "status": classification,
                       "runtime_available": available,
                       "implementation": implementation,
                       "verification": verification,
                       "runtime_availability": availability,
                       "data_readiness": readiness,
                       "data_readiness_reason": readiness_reason,
                       "reason": reason, "source_reference": reference,
                       "limitations": limitation,
                       "last_verified_at": None})
    return result


def _capability_data_readiness(key, sections):
    """Report only data readiness supported by the current snapshot."""
    if key is None:
        return "UNSUPPORTED", "No corresponding read-only data endpoint is exposed."
    if key == "option_chain":
        return "UNKNOWN", "Public option quotes are requested on demand in the Option Chain workspace and are absent from this PAPER snapshot."
    if key in {"research", "diagnostic_backtest", "backup"}:
        if key == "research":
            return "UNVERIFIED", "Archive summaries and local cache metadata are evidence views only; source authenticity, complete lineage, OOS independence, and performance are not established."
        if key == "diagnostic_backtest":
            return "UNVERIFIED", "Local diagnostic results use an unverified cache and do not certify OOS independence or performance."
        return "UNSUPPORTED", "No connected data service is exposed by this runtime."
    if key == "operator_auth_audit":
        return "UNVERIFIED", "The endpoint exposes a limited event-metadata view and does not certify completeness or expose event details."
    if key in {"operator_auth", "live", "control", "portfolio"}:
        return "UNSUPPORTED", "This data is intentionally not exposed or not authorized here."
    if not sections:
        return "UNKNOWN", "No runtime snapshot was supplied."

    def payload(section_key):
        item = sections.get(section_key)
        return item.get("data") if isinstance(item, dict) and item.get("availability") == "AVAILABLE" else None

    if key in {"data", "candle_completeness"}:
        market_data = payload("data")
        subscriptions = market_data.get("subscriptions") if isinstance(market_data, dict) else None
        if not isinstance(subscriptions, dict):
            return "UNKNOWN", "Subscription evidence is unavailable."
        symbols = subscriptions.get("symbols") or []
        if not symbols:
            return "EMPTY", "No instrument subscriptions are present in this snapshot."
        statuses = subscriptions.get("statuses") or {}
        states = [item for item in statuses.values() if isinstance(item, dict)]
        state_names = {str(item.get("status", "UNKNOWN")).upper() for item in states}
        received = 0.0
        for item in states:
            count = item.get("received", 0)
            if (isinstance(count, (int, float)) and not isinstance(count, bool)
                    and math.isfinite(float(count))):
                received += float(count)
        if received <= 0:
            detail = ("Subscriptions are reconnecting or degraded and no received events are recorded."
                      if state_names & {"RECONNECTING", "STALE", "FAILED"} else
                      "No received events are recorded in the visible subscription snapshot.")
            return "EMPTY", detail
        if state_names & {"RECONNECTING", "STALE", "FAILED"}:
            return "STALE", "Events were received previously, but at least one subscription is now reconnecting, stale, or failed."
        if key == "candle_completeness":
            return "UNKNOWN", "Received events do not prove candle completeness or continuity."
        return "INCOMPLETE", "Events are visible; admitted-candle quality is not established here."

    if key in {"positions", "trades", "orders", "lifecycle"}:
        data = payload(key)
        if data is None:
            return "UNKNOWN", "The corresponding runtime data is unavailable."
        if key == "positions":
            rows = [trade for item in (data.values() if isinstance(data, dict) else [])
                    if isinstance(item, dict)
                    for trade in ([item.get("current_trade")] + (item.get("open_trades") or []))
                    if isinstance(trade, dict)]
        elif key == "trades":
            rows = data.get("completed") or [] if isinstance(data, dict) else []
        elif key == "orders":
            rows = [intent for item in (data.values() if isinstance(data, dict) else [])
                    if isinstance(item, dict) for intent in (item.get("intents") or [])]
        else:
            rows = [record for record in (data.get("records") or [])
                    if isinstance(record, dict) for record in (record.get("events") or [])]
        return ("INCOMPLETE", "Records are available; this does not establish overall data completeness.") if rows else (
            "EMPTY", "No records are present in the visible snapshot."
        )

    if key == "strategies":
        data = payload("strategies")
        definitions = data.get("definitions") if isinstance(data, dict) else None
        return ("INCOMPLETE", "Registry definitions are visible; activation and execution are separate.") if definitions else (
            "EMPTY", "No strategy definitions are present in this snapshot."
        )
    if key in {"health", "risk"}:
        return "INCOMPLETE", "Snapshot availability does not establish complete or reconciled evidence."
    return "UNKNOWN", "Data readiness is not established by the current endpoint."


def _build_handler(engine, lifecycle, token):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code, payload, content_type="application/json; charset=utf-8"):
            body = payload if isinstance(payload, bytes) else json.dumps(
                payload, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            from config.settings import settings
            application_api_port = int(getattr(
                settings, "PAPER_WORKSTATION_APP_API_PORT", 8789
            ))
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'; "
                             "connect-src 'self' http://127.0.0.1:%d;" % application_api_port)
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self):
            value = self.headers.get("Authorization", "")
            scheme, _, candidate = value.partition(" ")
            return scheme.casefold() == "bearer" and _token_matches(candidate.strip(), token)

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/dashboard":
                try:
                    from config.settings import settings
                    port = int(getattr(
                        settings, "PAPER_WORKSTATION_APP_API_PORT", 8789
                    ))
                    shell = _SHELL_PATH.read_bytes().replace(
                        b"__APP_API_PORT__", str(port).encode("ascii")
                    )
                    self._send(200, shell, "text/html; charset=utf-8")
                except OSError:
                    self._send(503, {"error": "dashboard_shell_unavailable"})
                return
            if path != "/api/workstation":
                self._send(404, {"error": "not_found"})
                return
            if not self._authorized():
                self._send(401, {"error": "authentication_required",
                                 "detail": "Enter the local PAPER monitoring token."})
                return
            try:
                self._send(200, build_workstation_snapshot(engine, lifecycle))
            except Exception as exc:
                self._send(503, {"availability": "UNAVAILABLE",
                                 "error": "snapshot_unavailable",
                                 "detail": type(exc).__name__})

        def do_POST(self):  # noqa: N802
            self._send(405, {"error": "method_not_allowed",
                             "detail": "This workstation API is read-only."})

        def do_PUT(self):  # noqa: N802
            self.do_POST()

        def do_PATCH(self):  # noqa: N802
            self.do_POST()

        def do_DELETE(self):  # noqa: N802
            self.do_POST()

        def log_message(self, *_args):
            # Avoid logging Authorization headers or request query values.
            return

    return Handler


class PaperMonitoringServer:
    """Dedicated authenticated GET-only HTTP server bound to IPv4 loopback."""

    def __init__(self, engine, lifecycle, *, token, port=8788):
        if not isinstance(token, str) or not token:
            raise ValueError("PAPER monitoring token is required")
        from config.settings import settings
        if (bool(getattr(settings, "LIVE_MODE", False))
                and not bool(getattr(settings, "PAPER_MODE", False))):
            raise RuntimeError("PAPER monitoring refuses a LIVE-configured process")
        for runtime in (getattr(engine, "_runtimes", {}) or {}).values():
            broker = getattr(runtime, "_engine", None)
            if broker is not None and getattr(broker, "dry_run", None) is not True:
                raise RuntimeError("PAPER monitoring refuses a non-dry-run runtime")
        self.engine = engine
        self.lifecycle = lifecycle
        self.token = token
        self.host = "127.0.0.1"
        self.port = int(port)
        self._httpd = ThreadingHTTPServer(
            (self.host, self.port), _build_handler(engine, lifecycle, token)
        )
        self.port = int(self._httpd.server_address[1])
        self._thread = None

    def serve_forever_threaded(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="QuantEnginePaperMonitoring",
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


def start_from_settings(engine, lifecycle):
    from config.settings import settings
    global _ACTIVE
    if not bool(getattr(settings, "PAPER_MONITORING_ENABLED", False)):
        return None
    token = getattr(settings, "PAPER_MONITORING_TOKEN", "") or ""
    if not token:
        raise RuntimeError("PAPER monitoring enabled without token; refusing to start")
    with _ACTIVE_LOCK:
        if _ACTIVE is not None and _ACTIVE.running():
            raise RuntimeError("PAPER monitoring server already running")
        server = PaperMonitoringServer(
            engine, lifecycle, token=token,
            port=int(getattr(settings, "PAPER_MONITORING_PORT", 8788)),
        )
        server.serve_forever_threaded()
        _ACTIVE = server
        return server


def stop(server):
    global _ACTIVE
    if server is not None:
        server.shutdown()
    with _ACTIVE_LOCK:
        if _ACTIVE is server:
            _ACTIVE = None

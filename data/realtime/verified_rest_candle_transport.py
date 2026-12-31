"""Opt-in canonical transport for Delta's public historical-candle endpoint.

The transport seeds one forming-candle baseline and only delivers a candle
after a later bucket start is observed. It stores raw provider rows separately
from normalized events, rejects gaps and ambiguous catch-up batches, and has
no exchange-write or credential interface.
"""

from __future__ import annotations

import math
import numbers
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from pathlib import Path
import logging
import threading
import time
from typing import Any, Callable
from uuid import uuid4

from data.candle_builder import TIMEFRAME_SECONDS
from data.delta.event_journal import NormalizedEventJournal, decode_record
from data.delta.market_events import NormalizedCandle
from data.delta.public_event_stream import DeltaPublicEventStream
from data.delta.raw_candle_journal import RawCandleJournal
from data.delta.runtime_candle_bridge import to_runtime_candle
from data.delta.verified_strategy_dispatch import VerifiedStrategyDispatcher

_LOG = logging.getLogger(__name__)


class RestTransportIntegrityError(RuntimeError):
    """A feed condition that must block this transport instance."""


class StaleProviderCandleError(RestTransportIntegrityError):
    """A stale poll is rejected but may recover when the provider catches up."""


class CandleDeliveryUncertain(RestTransportIntegrityError):
    """The downstream callback may have partially consumed a candle."""


class VerifiedRestCandleTransport:
    """Multiplexed read-only REST transport for closed traded-price candles."""

    _accumulation_recovery_lock = threading.Lock()
    _recovered_accumulation_paths = set()

    def __init__(
        self,
        *,
        resolution: str = "1m",
        data_dir: str | Path,
        history=None,
        clock=None,
        poll_interval_seconds: float = 15.0,
        lookback_days: int = 1,
        max_failures: int = 3,
        max_candle_age_seconds: int = 598,
        accumulation_store_path: str | Path | None = None,
    ):
        if resolution not in TIMEFRAME_SECONDS:
            raise ValueError("unsupported verified REST resolution")
        if data_dir is None or not str(data_dir).strip():
            raise ValueError("verified REST transport requires a data directory")
        self.resolution = resolution
        self.bar_seconds = TIMEFRAME_SECONDS[resolution]
        self.data_dir = Path(data_dir)
        self.history = history if history is not None else self._default_history()
        self.clock = clock or time.time
        interval = float(poll_interval_seconds)
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("poll interval must be finite and positive")
        if isinstance(lookback_days, bool) or not isinstance(lookback_days, numbers.Integral):
            raise ValueError("lookback_days must be a positive integer")
        if isinstance(max_failures, bool) or not isinstance(max_failures, numbers.Integral):
            raise ValueError("max_failures must be a positive integer")
        if (isinstance(max_candle_age_seconds, bool)
                or not isinstance(max_candle_age_seconds, numbers.Integral)):
            raise ValueError("max_candle_age_seconds must be a positive integer")
        if lookback_days <= 0 or max_failures <= 0 or max_candle_age_seconds <= 0:
            raise ValueError("lookback_days, max_failures and max_candle_age_seconds must be positive")
        self.poll_interval = max(5.0, interval)
        # Closed-candle deliveries occur at bar cadence plus polling jitter.
        self.expected_delivery_idle_seconds = self.bar_seconds + 2 * self.poll_interval
        self.lookback_days = int(lookback_days)
        self.max_failures = int(max_failures)
        self.max_candle_age_seconds = int(max_candle_age_seconds)
        self._accumulation_store = None
        self._accumulation_index = None
        self._accumulation_sessions: dict[str, str] = {}
        self._accumulation_error = None
        self._transport_instance_id = uuid4().hex
        if accumulation_store_path is not None:
            try:
                from core.research.accumulation import AccumulationIndex, SessionStore
                self._accumulation_store = SessionStore(accumulation_store_path)
                self._accumulation_index = AccumulationIndex(
                    Path(accumulation_store_path).with_name("accumulation-index.sqlite3"))
                path_key = str(Path(accumulation_store_path).resolve(strict=False)).casefold()
                with self._accumulation_recovery_lock:
                    if path_key not in self._recovered_accumulation_paths:
                        self._accumulation_store.interrupt_active(
                            reason="transport_process_restart_recovery")
                        self._recovered_accumulation_paths.add(path_key)
            except Exception as error:
                self._accumulation_store = None
                self._accumulation_index = None
                self._accumulation_error = type(error).__name__
                _LOG.error("REST accumulation persistence unavailable: %s",
                           self._accumulation_error)

        self.normalized_journal = NormalizedEventJournal(
            self.data_dir / "normalized-events.jsonl"
        )
        self.raw_journal = RawCandleJournal(
            self.data_dir / "raw-rest-candles.jsonl"
        )
        from data.delta.closed_candle_delivery_journal import (
            ClosedCandleDeliveryJournal,
        )
        self.delivery_journal = ClosedCandleDeliveryJournal(
            self.data_dir / "closed-candle-deliveries.jsonl"
        )
        self.stream = DeltaPublicEventStream(event_store=self.normalized_journal)
        self._restore_stream_state()

        self._lock = threading.RLock()
        self._routes: dict[str, tuple[Callable, Callable]] = {}
        self._watermarks: dict[str, int] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._stopped: dict[str, bool] = {}
        self._blocked_symbols: set[str] = set()
        self._blocked_reasons: dict[str, str] = {}
        self._closed = False
        self._stats: dict[str, dict[str, Any]] = {}

    def _block_locked(self, symbol, reason):
        """Block a symbol under self._lock, keeping the first reason."""
        self._blocked_symbols.add(symbol)
        self._blocked_reasons.setdefault(symbol, reason)

    def _start_accumulation_session(self, symbol: str) -> None:
        """Persist a collection session for this opt-in REST subscription."""
        if self._accumulation_store is None:
            return
        from core.research.accumulation import new_session

        session_id = "rest-%s-%s-%s" % (
            self._transport_instance_id, symbol, self.resolution)
        timestamp = datetime.fromtimestamp(
            int(self.clock()), timezone.utc).isoformat()
        session = new_session(
            session_id, provider="DELTA_PUBLIC_REST",
            timeframe=self.resolution, instruments=(symbol,),
            start_timestamp=timestamp,
        )
        session.update({
            "exchange": "DELTA",
            "market_type": "UNKNOWN_NOT_VERIFIED",
            "collection_method": "PUBLIC_REST_CANDLE_POLL",
            "transport_instance_id": self._transport_instance_id,
        })
        self._accumulation_store.create(session)
        self._accumulation_sessions[symbol] = session_id
        self._accumulation_store.apply(
            session_id, "RUNNING", timestamp=timestamp,
            reason="verified REST symbol subscription started",
        )
        with self._lock:
            stats = self._stats.setdefault(symbol, {})
            stats["accumulation_session_id"] = session_id
            stats["accumulation_status"] = "RUNNING"

    def _finish_accumulation_session(self, symbol: str, reason: str) -> None:
        """Persist that collection stopped; reconciliation stays explicit."""
        if self._accumulation_store is None:
            return
        session_id = self._accumulation_sessions.pop(symbol, None)
        if session_id is None:
            return
        try:
            current = self._accumulation_store.get(session_id)
            if current is None or current.get("status") not in (
                    "INITIALIZING", "RUNNING", "RECOVERING"):
                return
            timestamp = datetime.fromtimestamp(
                int(self.clock()), timezone.utc).isoformat()
            self._accumulation_store.apply(
                session_id, "INTERRUPTED", timestamp=timestamp,
                reason=str(reason)[:160],
            )
            with self._lock:
                stats = self._stats.setdefault(symbol, {})
                stats["accumulation_status"] = "INTERRUPTED"
                stats["accumulation_interrupt_reason"] = str(reason)[:160]
        except Exception as error:
            with self._lock:
                self._stats.setdefault(symbol, {})[
                    "accumulation_session_error"] = type(error).__name__
            _LOG.error("REST accumulation session update failed for %s: %s",
                       symbol, type(error).__name__)

    @staticmethod
    def _default_history():
        from core.exchanges.delta.delta_history import DeltaHistory
        return DeltaHistory()

    def _restore_stream_state(self) -> None:
        """Rebuild finality and continuity without replaying candles to runtime."""
        for record in self.normalized_journal.records():
            event = decode_record(record)
            if isinstance(event, NormalizedCandle):
                self.stream.restore_candle(event)

    @staticmethod
    def _row_timestamp(row: Any) -> int:
        if not isinstance(row, dict):
            raise ValueError("REST candle row is not a mapping")
        value = row.get("time")
        if isinstance(value, bool):
            raise ValueError("REST candle timestamp is invalid")
        try:
            number = Decimal(str(value).strip())
        except (InvalidOperation, TypeError, ValueError, OverflowError) as error:
            raise ValueError("REST candle timestamp is invalid") from error
        if (not number.is_finite() or number <= 0
                or number != number.to_integral_value()):
            raise ValueError("REST candle timestamp is invalid")
        return int(number)

    def _state_watermark(self, symbol: str) -> int | None:
        state = self.stream.store.snapshot("DELTA", symbol)
        if state is None:
            return None
        candle = state.candles.get(self.resolution)
        if candle is None:
            return None
        return candle.candle_start_timestamp

    def _fetch(self, symbol: str):
        rows = self.history.candle_rows(
            symbol, self.resolution, days=self.lookback_days,
        )

        def stale(rows_to_check):
            if not rows_to_check:
                return False
            try:
                latest_stamp = self._row_timestamp(rows_to_check[-1])
            except (TypeError, ValueError, OverflowError):
                # Let normal row validation count and report malformed data.
                return False
            return (
                int(self.clock()) - (latest_stamp + self.bar_seconds)
                > self.max_candle_age_seconds
            )

        primary_empty = not rows
        primary_stale = stale(rows)
        if rows and not primary_stale:
            return rows

        # Delta Global has returned empty or stale one-day results, and in
        # some periods also empty two-day results, despite fresh rows being
        # present in the next wider query. Retry with bounded 2x and 3x windows.
        # Every returned row still goes through the standard freshness,
        # continuity, finality, duplicate and dispatch gates below.
        fallback_days = max(self.lookback_days + 1, self.lookback_days * 2)
        wider_days = max(fallback_days + 1, self.lookback_days * 3)
        fallback_attempts = 0
        last_error = None
        for days in (fallback_days, wider_days):
            fallback_attempts += 1
            try:
                candidate = self.history.candle_rows(
                    symbol, self.resolution, days=days,
                )
            except Exception as error:
                last_error = error
                continue
            if candidate:
                rows = candidate
                if not stale(candidate):
                    break

        with self._lock:
            stats = self._stats.setdefault(symbol, {
                "polls": 0, "delivered": 0, "failures": 0,
                "last_ok": None, "last_market_data": None,
                "last_error": None, "last_error_detail": None,
                "watermark": self._watermarks.get(symbol),
                "dispatch_rejections": 0, "last_dispatch_reason": None,
                "rebaselines": 0,
                "provider_rows_received": 0,
                "provider_rows_validated": 0,
                "provider_rows_admitted": 0,
                "provider_rows_rejected": 0,
            })
            if primary_empty:
                stats["empty_primary_windows"] = int(stats.get("empty_primary_windows", 0)) + 1
            if primary_stale:
                stats["stale_primary_windows"] = int(stats.get("stale_primary_windows", 0)) + 1
            stats["fallback_windows_used"] = int(
                stats.get("fallback_windows_used", 0)
            ) + fallback_attempts
            stats["last_fallback_days"] = wider_days if fallback_attempts > 1 else fallback_days
            stats["last_provider_response_at"] = int(self.clock())

        if not rows:
            if last_error is not None:
                raise last_error
            raise ValueError(
                "Delta REST returned no candle rows in %d-day, %d-day or %d-day windows"
                % (self.lookback_days, fallback_days, wider_days)
            )
        return rows

    def _route_active_locked(self, symbol: str, route) -> bool:
        """Whether this exact subscription still owns the symbol route."""
        return (
            not self._closed
            and not self._stopped.get(symbol, True)
            and self._routes.get(symbol) is route
        )

    def _ordered_rows(self, rows) -> list[tuple[int, dict]]:
        if not isinstance(rows, (list, tuple)) or not rows:
            raise ValueError("Delta REST returned no candle rows")
        parsed = []
        seen = set()
        for row in rows:
            stamp = self._row_timestamp(row)
            if stamp % self.bar_seconds:
                raise ValueError("REST candle timestamp is not bucket aligned")
            if stamp in seen:
                raise ValueError("Delta REST returned duplicate candle timestamps")
            seen.add(stamp)
            parsed.append((stamp, row))
        parsed.sort(key=lambda item: item[0])
        return parsed

    def _append_raw(self, symbol: str, row: dict) -> None:
        self.raw_journal.append(
            venue="DELTA", symbol=symbol, resolution=self.resolution,
            retrieved_at=int(self.clock()), row=row,
        )

    @staticmethod
    def _diagnostic_error(error: Exception) -> str:
        """Return a bounded, credential-safe reason for local diagnostics."""
        if isinstance(error, (RestTransportIntegrityError, ValueError)):
            return " ".join(str(error).split())[:240]
        return type(error).__name__

    def _ingest_row(self, symbol: str, row: dict):
        try:
            return self.stream.ingest_rest_candle(
                row, symbol=symbol, resolution=self.resolution,
                receipt_timestamp=int(self.clock()),
            )
        except Exception as error:
            # The stream mutates in-memory market state before appending its
            # normalized journal record. If the append fails, this process
            # cannot prove that state and durable evidence agree.
            with self._lock:
                self._block_locked(symbol, "ingest_failure")
            raise RestTransportIntegrityError(
                "canonical REST ingestion failed; state requires review"
            ) from error

    def _refresh_forming_row(self, symbol: str, watermark: int, parsed) -> None:
        """Keep the latest observed OHLCV before a later bucket closes it."""
        state = self.stream.store.snapshot("DELTA", symbol)
        current = state.candles.get(self.resolution) if state else None
        if current is None or current.candle_start_timestamp != watermark:
            return
        for stamp, row in parsed:
            if stamp != watermark:
                continue
            try:
                observed = tuple(float(row[key]) for key in ("open", "high", "low", "close"))
                volume = float(row["volume"]) if row.get("volume") is not None else None
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise ValueError("REST forming candle has invalid OHLCV") from error
            if (*observed, volume) == (
                    current.open, current.high, current.low, current.close, current.volume):
                return
            self._append_raw(symbol, row)
            result = self._ingest_row(symbol, row)
            if result.status != "APPLIED":
                raise RestTransportIntegrityError("REST forming candle revision was rejected")
            with self._lock:
                stats = self._stats.setdefault(symbol, {})
                stats["provider_rows_admitted"] = int(stats.get("provider_rows_admitted", 0)) + 1
            return

    def _repair_continuity(self, symbol: str, stamps) -> str:
        """Repair tracker gaps covered by real venue stamps; sync store.

        Returns the effective continuity status for live dispatch. When
        the current window cannot cover an older historical gap (downtime
        older than the poll lookback), fetches a wider venue history
        window and repairs from those real rows only. Gaps that end at
        or before the earliest fetched stamp predate verifiable venue
        history and are superseded for live dispatch (the tracker keeps
        them recorded); genuinely missing in-window buckets stay GAP.
        """
        stamps = list(stamps)
        self.stream.continuity.repair("DELTA", symbol, self.resolution, stamps)
        report = self.stream.continuity.status(
            "DELTA", symbol, self.resolution)
        status = report["status"]
        window_stamps = list(stamps)
        if status != "CONTINUOUS":
            try:
                wide_rows = self.history.candle_rows(
                    symbol, self.resolution, days=7)
                wide_stamps = [
                    stamp for stamp, _row in self._ordered_rows(wide_rows)]
            except Exception:
                wide_stamps = []
            if wide_stamps:
                window_stamps.extend(wide_stamps)
                self.stream.continuity.repair(
                    "DELTA", symbol, self.resolution, wide_stamps)
                report = self.stream.continuity.status(
                    "DELTA", symbol, self.resolution)
                status = report["status"]
        if status != "CONTINUOUS" and window_stamps:
            window_start = min(window_stamps)
            supplied = set(window_stamps)

            def _superseded(gap):
                expected = range(gap.after_start + self.bar_seconds,
                                   gap.before_start, self.bar_seconds)
                return all(s < window_start or s in supplied
                           for s in expected)

            if all(_superseded(gap) for gap in report["gaps"]):
                status = "CONTINUOUS"
        self.stream.store.set_gap_status("DELTA", symbol, status)
        return status

    def _consume_new_rows(self, symbol: str, rows, on_candle) -> int:
        raw_count = len(rows) if isinstance(rows, (list, tuple)) else 0
        with self._lock:
            stats = self._stats.setdefault(symbol, {
                "polls": 0, "delivered": 0, "failures": 0,
                "last_ok": None, "last_market_data": None,
                "last_error": None, "last_error_detail": None,
                "watermark": self._watermarks.get(symbol),
                "dispatch_rejections": 0, "last_dispatch_reason": None,
                "rebaselines": 0,
                "provider_rows_received": 0,
                "provider_rows_validated": 0,
                "provider_rows_admitted": 0,
                "provider_rows_rejected": 0,
            })
            stats["provider_rows_received"] = (
                int(stats.get("provider_rows_received", 0)) + raw_count
            )
            stats["last_provider_response_at"] = int(self.clock())
        try:
            parsed = self._ordered_rows(rows)
        except Exception as error:
            with self._lock:
                stats["provider_rows_rejected"] = (
                    int(stats.get("provider_rows_rejected", 0)) + max(1, raw_count)
                )
                stats["last_error_detail"] = self._diagnostic_error(error)
            raise
        with self._lock:
            stats["provider_rows_validated"] = (
                int(stats.get("provider_rows_validated", 0)) + len(parsed)
            )
            watermark = self._watermarks.get(symbol)
        latest_stamp = parsed[-1][0]
        candle_age = int(self.clock()) - (latest_stamp + self.bar_seconds)
        if candle_age > self.max_candle_age_seconds:
            detail = (
                "stale provider candle rejected: age %d seconds exceeds %d seconds"
                % (candle_age, self.max_candle_age_seconds)
            )
            with self._lock:
                stats["provider_rows_rejected"] = (
                    int(stats.get("provider_rows_rejected", 0)) + 1
                )
                stats["last_stale_candle_age_seconds"] = candle_age
                stats["last_error_detail"] = detail
            raise StaleProviderCandleError(detail)
        if watermark is None:
            watermark = self._state_watermark(symbol)

        if watermark is None:
            # Start from a single baseline only. Historical rows are not
            # replayed into an execution runtime during application startup.
            stamp, row = parsed[-1]
            self._append_raw(symbol, row)
            result = self._ingest_row(symbol, row)
            if result.status != "APPLIED":
                with self._lock:
                    stats["provider_rows_rejected"] = int(
                        stats.get("provider_rows_rejected", 0)
                    ) + 1
                raise RestTransportIntegrityError("initial REST candle baseline was rejected")
            with self._lock:
                stats["provider_rows_admitted"] = int(stats.get("provider_rows_admitted", 0)) + 1
            with self._lock:
                self._watermarks[symbol] = stamp
            return 0

        self._refresh_forming_row(symbol, watermark, parsed)
        fresh = [(stamp, row) for stamp, row in parsed if stamp > watermark]
        if not fresh:
            return 0
        if len(fresh) != 1:
            # Never dispatch backfilled bars to the strategy. Ingest the
            # venue rows into stream state (continuity/finality/journal)
            # without dispatching them, so a restart/poll gap re-baselines
            # instead of wedging the symbol until manual review. Missed
            # bars stay visible in the raw journal and transport stats;
            # only the next live closed candle is dispatched.
            admitted = 0
            for _stamp, row in fresh:
                self._append_raw(symbol, row)
                result = self._ingest_row(symbol, row)
                if result.status == "APPLIED":
                    admitted += 1
                    with self._lock:
                        stats = self._stats.setdefault(symbol, {})
                        stats["provider_rows_admitted"] = int(stats.get("provider_rows_admitted", 0)) + 1
            # Venue rows just ingested may cover a historical restored
            # gap (e.g. downtime between restarts). Repair continuity
            # from those real rows only; genuinely missing buckets stay
            # unrepaired and continue to block dispatch below.
            self._repair_continuity(
                symbol, [stamp for stamp, _row in fresh])
            with self._lock:
                self._watermarks[symbol] = fresh[-1][0]
                stats = self._stats.setdefault(symbol, {
                    "polls": 0, "delivered": 0, "failures": 0,
                    "last_ok": None, "last_market_data": None,
                    "last_error": None, "last_error_detail": None,
                    "watermark": fresh[-1][0],
                    "dispatch_rejections": 0, "last_dispatch_reason": None,
                    "rebaselines": 0,
                })
                stats["rebaselines"] = int(stats.get("rebaselines", 0)) + 1
                edges = [watermark, *(stamp for stamp, _row in fresh)]
                missing = sum(max(0, (b - a) // self.bar_seconds - 1)
                              for a, b in zip(edges, edges[1:]))
                stats["rebaseline_rows_admitted"] = int(stats.get("rebaseline_rows_admitted", 0)) + admitted
                stats["skipped_closed_candidates"] = int(stats.get("skipped_closed_candidates", 0)) + len(fresh)
                stats["last_rebaseline"] = {
                    "previous_start": watermark, "latest_start": fresh[-1][0],
                    "rows_admitted": admitted, "missing_intervals_in_response": missing,
                    "closed_candidates_not_dispatched": len(fresh),
                }
                stats["last_error_detail"] = (
                    "re-baselined after %d missed intervals; "
                    "missed bars not dispatched" % (len(fresh) - 1))
            return 0

        stamp, row = fresh[0]
        local_edge_continuous = stamp - watermark == self.bar_seconds
        self._append_raw(symbol, row)
        result = self._ingest_row(symbol, row)
        if result.status != "APPLIED":
            raise RestTransportIntegrityError(
                "new REST candle was rejected by canonical stream"
            )
        with self._lock:
            stats = self._stats.setdefault(symbol, {})
            stats["provider_rows_admitted"] = int(stats.get("provider_rows_admitted", 0)) + 1
        if result.data_gap_status != "CONTINUOUS":
            # A historical restored gap may be covered by the rows this
            # very poll fetched. Repair from those real venue rows and
            # re-check. A non-adjacent live edge remains blocked if repair
            # cannot prove every missing candle from provider rows.
            gap_status = self._repair_continuity(
                symbol, [stamp for stamp, _row in parsed])
            result = replace(result, data_gap_status=gap_status)
            if gap_status != "CONTINUOUS" and not local_edge_continuous:
                raise RestTransportIntegrityError(
                    "REST candle continuity is not established")
        if result.data_gap_status != "CONTINUOUS" and local_edge_continuous:
            # Old unrepaired gaps remain in the continuity tracker and stay
            # visible to operators. They do not make this adjacent live
            # candle edge discontinuous: the prior watermark and this row
            # are consecutive real provider buckets.
            result = replace(result, data_gap_status="CONTINUOUS")

        with self._lock:
            self._watermarks[symbol] = stamp
        if result.closed_candle is None:
            return 0
        decision = to_runtime_candle(result, expected_resolution=self.resolution)
        if decision.candle is None:
            raise ValueError("closed REST candle refused: " + decision.reason)
        dispatch_records = []
        callback_results = []

        def tracked_callback(candle):
            value = on_candle(candle)
            callback_results.append(value)
            return value

        dispatcher = VerifiedStrategyDispatcher(
            tracked_callback, on_decision=dispatch_records.append,
        )
        state = self.stream.store.snapshot("DELTA", symbol)
        if (state is not None and state.data_quality is not None
                and result.data_gap_status == "CONTINUOUS"
                and state.data_quality.gap_status != "CONTINUOUS"):
            state = replace(
                state,
                data_quality=replace(state.data_quality, gap_status="CONTINUOUS"),
            )
        gate_decision = dispatcher.dispatch(decision.candle, state)
        dispatch_stats = dispatcher.stats()
        dispatch_reason = (
            dispatch_records[-1].reason if dispatch_records else "UNKNOWN"
        )
        callback_value = callback_results[-1] if callback_results else None
        callback_result = (
            "ERROR" if dispatch_stats["callback_errors"] else
            "NOT_CALLED" if not gate_decision.allowed else
            "FALSE" if callback_value is False else
            "TRUE" if callback_value is True else "NO_RETURN"
        )
        session_id = self._accumulation_sessions.get(symbol)
        try:
            delivery_record = self.delivery_journal.append(
                observed_at=int(self.clock()),
                symbol=symbol,
                resolution=self.resolution,
                candle_start_timestamp=int(decision.candle.timestamp),
                dispatch_allowed=bool(gate_decision.allowed),
                dispatch_reason=dispatch_reason,
                callback_result=callback_result,
                session_id=session_id,
            )
        except Exception as error:
            with self._lock:
                self._block_locked(symbol, "delivery_journal_failure")
                self._stats.setdefault(symbol, {})["delivery_journal_error"] = (
                    type(error).__name__
                )
            raise CandleDeliveryUncertain(
                "closed-candle delivery evidence could not be persisted"
            ) from error
        if self._accumulation_index is not None and session_id is not None:
            try:
                self._accumulation_index.record(session_id, delivery_record)
            except Exception as error:
                # The append-only delivery journal remains authoritative. A
                # later reconciliation can rebuild this index; admission must
                # remain unavailable while the incremental view is stale.
                with self._lock:
                    self._stats.setdefault(symbol, {})[
                        "accumulation_index_error"] = type(error).__name__
                _LOG.error("REST accumulation index update failed for %s: %s",
                           symbol, type(error).__name__)
        with self._lock:
            stats = self._stats.setdefault(symbol, {
                "polls": 0, "delivered": 0, "failures": 0,
                "last_ok": None, "last_market_data": None,
                "last_error": None, "last_error_detail": None,
                "watermark": self._watermarks.get(symbol),
                "dispatch_rejections": 0, "last_dispatch_reason": None,
                "rebaselines": 0,
            })
            stats["delivery_records_written"] = int(
                stats.get("delivery_records_written", 0)
            ) + 1
            stats["last_callback_result"] = callback_result
            if callback_result == "FALSE":
                stats["callback_return_false"] = int(
                    stats.get("callback_return_false", 0)
                ) + 1
            if not gate_decision.allowed:
                reason = dispatch_reason
                stats["dispatch_rejections"] = int(
                    stats.get("dispatch_rejections", 0)
                ) + 1
                reason_counts = dict(stats.get("dispatch_rejections_by_reason", {}))
                reason_counts[reason] = int(reason_counts.get(reason, 0)) + 1
                stats["dispatch_rejections_by_reason"] = reason_counts
                stats["last_dispatch_reason"] = reason
        if dispatch_stats["callback_errors"]:
            with self._lock:
                self._block_locked(symbol, "callback_uncertain")
            raise CandleDeliveryUncertain(
                "downstream candle delivery outcome is uncertain"
            )
        if not gate_decision.allowed:
            with self._lock:
                self._block_locked(symbol, "dispatcher_refused")
            raise RestTransportIntegrityError(
                "authoritative strategy dispatcher refused REST candle: "
                + (dispatch_records[-1].reason if dispatch_records else "UNKNOWN")
            )
        with self._lock:
            self._stats[symbol]["last_dispatch_reason"] = (
                dispatch_records[-1].reason if dispatch_records else "UNKNOWN"
            )
        return 1

    def subscribe(self, symbol, on_candle, on_down):
        if self._closed:
            raise RuntimeError("transport is closed")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        if not callable(on_candle) or not callable(on_down):
            raise TypeError("on_candle and on_down are required")
        symbol = symbol.strip()
        with self._lock:
            if symbol in self._blocked_symbols:
                detail = self._stats.get(symbol, {}).get("last_error_detail")
                message = "symbol transport is blocked pending operator review"
                if isinstance(detail, str) and detail:
                    message += ": " + detail
                block_reason = self._blocked_reasons.get(symbol, "")
                if block_reason not in {
                        "dispatcher_refused", "poll_integrity",
                        "initial_fetch_integrity"}:
                    _LOG.warning(
                        "verified REST subscribe refused for %s: %s", symbol, message)
                    raise RestTransportIntegrityError(
                        message
                    )
                # Recoverable block (dispatcher refusal / poll integrity):
                # clear it and fall through to the normal subscribe flow,
                # whose fail-fast fetch re-baselines from current venue
                # rows (missed bars are ingested to state / continuity
                # only, never dispatched). Evidence-integrity blocks
                # (callback uncertainty, journal persistence, canonical
                # ingest divergence) remain locked above pending review.
                _LOG.warning(
                    "verified REST subscribe recovering blocked symbol %s via re-baseline: %s", symbol, message)
                self._blocked_symbols.discard(symbol)
                self._blocked_reasons.pop(symbol, None)
                self._routes.pop(symbol, None)
                self._threads.pop(symbol, None)
            if symbol in self._routes:
                existing_thread = self._threads.get(symbol)
                if existing_thread is not None and existing_thread.is_alive():
                    raise ValueError("symbol is already subscribed")
                # Stale route left by a terminated poll thread: clear it
                # so resubscription can proceed. Blocked symbols were
                # already refused above.
                self._routes.pop(symbol, None)
                self._threads.pop(symbol, None)
            route = (on_candle, on_down)
            self._routes[symbol] = route
            self._stopped[symbol] = False
            self._stats.setdefault(symbol, {
                "polls": 0, "delivered": 0, "failures": 0,
                "last_ok": None, "last_market_data": None,
                "last_error": None, "last_error_detail": None,
                "watermark": self._state_watermark(symbol),
                "dispatch_rejections": 0, "last_dispatch_reason": None,
                "rebaselines": 0,
            })
            if self._accumulation_error is not None:
                self._stats[symbol]["accumulation_session_error"] = (
                    self._accumulation_error)

        try:
            self._start_accumulation_session(symbol)
        except Exception as error:
            with self._lock:
                self._stats[symbol]["accumulation_session_error"] = type(error).__name__
            _LOG.error("REST accumulation session start failed for %s: %s",
                       symbol, type(error).__name__)
            self._finish_accumulation_session(symbol, "session_start_incomplete")

        poll_started = False
        try:
            with self._lock:
                stats = self._stats[symbol]
                stats["polls"] = int(stats.get("polls", 0)) + 1
                stats["last_poll_started_at"] = int(self.clock())
                poll_started = True
            rows = self._fetch(symbol)  # fail fast before starting a thread
            with self._lock:
                if not self._route_active_locked(symbol, route):
                    raise RuntimeError("subscription stopped during initial fetch")
                self._consume_new_rows(symbol, rows, on_candle)
                self._stats[symbol]["last_ok"] = int(self.clock())
                self._stats[symbol]["failures"] = 0
                self._stats[symbol]["last_stale_candle_age_seconds"] = None
                self._stats[symbol]["last_error"] = None
                detail = self._stats[symbol].get("last_error_detail")
                if not (isinstance(detail, str) and detail.startswith("re-baselined")):
                    self._stats[symbol]["last_error_detail"] = None
                self._stats[symbol]["watermark"] = self._watermarks.get(symbol)
        except Exception as error:
            with self._lock:
                stats = self._stats[symbol]
                if not poll_started:
                    stats["polls"] = int(stats.get("polls", 0)) + 1
                    stats["last_poll_started_at"] = int(self.clock())
                stats["failures"] = int(stats.get("failures", 0)) + 1
                stats["last_error"] = type(error).__name__
                stats["last_error_detail"] = self._diagnostic_error(error)
                if self._routes.get(symbol) is route:
                    self._routes.pop(symbol, None)
                    self._stopped[symbol] = True
                if (isinstance(error, RestTransportIntegrityError)
                        and not isinstance(error, StaleProviderCandleError)):
                    self._block_locked(symbol, "initial_fetch_integrity")
            self._finish_accumulation_session(symbol, "initial_fetch_failed")
            raise

        thread = threading.Thread(
            target=self._poll_loop, args=(symbol,),
            name="verified-delta-rest-%s" % symbol, daemon=True,
        )
        with self._lock:
            if not self._route_active_locked(symbol, route):
                raise RuntimeError("subscription stopped before poller start")
            self._threads[symbol] = thread
            thread.start()

    def unsubscribe(self, symbol):
        with self._lock:
            name = str(symbol)
            self._stopped[name] = True
            self._routes.pop(name, None)
        self._finish_accumulation_session(name, "subscription_stopped")

    def close(self):
        with self._lock:
            self._closed = True
            for symbol in self._stopped:
                self._stopped[symbol] = True
            self._routes.clear()
            threads = tuple(self._threads.values())
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2.0)
        for symbol in tuple(self._accumulation_sessions):
            self._finish_accumulation_session(symbol, "transport_closed")

    def _poll_loop(self, symbol):
        while True:
            with self._lock:
                if self._closed or self._stopped.get(symbol, True):
                    return
                route = self._routes.get(symbol)
            if route is None:
                return
            on_candle, on_down = route
            try:
                with self._lock:
                    stats = self._stats[symbol]
                    stats["polls"] = int(stats.get("polls", 0)) + 1
                    stats["last_poll_started_at"] = int(self.clock())
                rows = self._fetch(symbol)
                with self._lock:
                    if not self._route_active_locked(symbol, route):
                        return
                    # Serialize result processing with close/unsubscribe. This
                    # prevents an in-flight provider response from reaching the
                    # PAPER callback after the owning route has been stopped.
                    delivered = self._consume_new_rows(symbol, rows, on_candle)
                    now = int(self.clock())
                    stats = self._stats[symbol]
                    stats["failures"] = 0
                    stats["last_ok"] = now
                    stats["last_stale_candle_age_seconds"] = None
                    stats["last_error"] = None
                    stats["last_error_detail"] = None
                    stats["delivered"] += delivered
                    if delivered:
                        stats["last_market_data"] = now
                    stats["watermark"] = self._watermarks.get(symbol)
            except Exception as error:
                with self._lock:
                    if not self._route_active_locked(symbol, route):
                        return
                    stats = self._stats[symbol]
                    stats["failures"] += 1
                    stats["last_error"] = type(error).__name__
                    stats["last_error_detail"] = self._diagnostic_error(error)
                    failures = stats["failures"]
                    integrity_block = (
                        isinstance(error, RestTransportIntegrityError)
                        and not isinstance(error, StaleProviderCandleError)
                    )
                    if integrity_block:
                        self._block_locked(symbol, "poll_integrity")
                    if integrity_block or failures >= self.max_failures:
                        self._stopped[symbol] = True
                        # Clear the dead route/thread so the worker's
                        # scheduled resubscribe can proceed instead of
                        # failing forever on "already subscribed".
                        if self._routes.get(symbol) is route:
                            self._routes.pop(symbol, None)
                            self._threads.pop(symbol, None)
                    if integrity_block or failures >= self.max_failures:
                        _LOG.warning(
                            "verified REST poll stopped for %s: failures=%s "
                            "integrity_block=%s last_error=%s detail=%s",
                            symbol, failures, integrity_block,
                            stats.get("last_error"),
                            stats.get("last_error_detail"))
                        self._finish_accumulation_session(
                            symbol, "poll_stopped_after_provider_or_integrity_failure")
                        try:
                            # Keep the terminal callback ordered before a
                            # concurrent close returns.
                            on_down()
                        except Exception:
                            pass
                        return
            deadline = time.monotonic() + self.poll_interval
            while time.monotonic() < deadline:
                with self._lock:
                    if self._closed or self._stopped.get(symbol, True):
                        return
                time.sleep(max(0.0, min(0.5, deadline - time.monotonic())))

    def stats(self, symbol=None):
        with self._lock:
            def snapshot(value):
                result = dict(value)
                if isinstance(result.get("last_rebaseline"), dict):
                    result["last_rebaseline"] = dict(result["last_rebaseline"])
                if isinstance(result.get("dispatch_rejections_by_reason"), dict):
                    result["dispatch_rejections_by_reason"] = dict(
                        result["dispatch_rejections_by_reason"]
                    )
                return result

            if symbol is not None:
                value = self._stats.get(str(symbol))
                return {} if value is None else {str(symbol): snapshot(value)}
            return {name: snapshot(value) for name, value in self._stats.items()}


def verified_rest_candle_transport_factory(
    *, resolution: str, data_dir: str | Path,
    accumulation_store_path: str | Path | None = None,
):
    """Return a factory compatible with ``build_paper_engine``."""
    return lambda: VerifiedRestCandleTransport(
        resolution=resolution, data_dir=data_dir,
        accumulation_store_path=accumulation_store_path,
    )

"""Opt-in PAPER transport for evidenced Delta India public candles.

Each symbol owns a public socket. A reconnect retains its normalized continuity
state and requires a new subscription echo and consecutive candle starts.
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from pathlib import Path

from core.common.timestamp import normalize_timestamp_or_none
from core.exchanges.paper_data_gate_policy import validate_paper_data_gate_config
from core.history.candle import Candle
from data.delta.candle_session_gate import CandleSessionGate
from data.delta.event_journal import NormalizedEventJournal, decode_record
from data.delta.india_public_evidence import INDIA_PUBLIC_SOCKET, verify_india_public_session
from data.delta.market_events import InvalidMarketFrame, NormalizedCandle, normalize_candlestick_frame
from data.delta.public_event_stream import DeltaPublicEventStream
from data.delta.runtime_candle_bridge import to_runtime_candle
from data.delta.verified_candle_subscription import (
    candle_subscription_payload, is_observed_subscription_snapshot,
)
from data.delta.verified_strategy_dispatch import VerifiedStrategyDispatcher


class _CandleJournalSink:
    """Persist candle revisions without retaining the much larger trade stream."""

    def __init__(self, journal):
        self.journal = journal

    def append(self, event):
        if isinstance(event, NormalizedCandle):
            self.journal.append(event)


class VerifiedIndiaCandleTransport:
    """Read-only public data transport for the PAPER subscription seam."""

    def __init__(self, *, evidence_dir, data_dir, max_age_seconds, resolution="1m",
                 socket_factory=None, clock=None):
        if resolution != "1m":
            raise ValueError("India public evidence currently covers only 1m candles")
        if evidence_dir is None or not str(evidence_dir).strip():
            raise ValueError("India public evidence directory is required")
        if data_dir is None or not str(data_dir).strip():
            raise ValueError("India public candle journal directory is required")
        self.evidence_dir = Path(evidence_dir)
        self.data_dir = Path(data_dir)
        self.max_age = validate_paper_data_gate_config(max_age_seconds, required=True)
        self.resolution = resolution
        self.clock = clock or time.time
        self.socket_factory = socket_factory
        self._lock = threading.RLock()
        self._routes = {}
        self._streams = {}
        self._stats = {}
        self._blocked = set()
        self._closed = False

    def _check_evidence(self, symbol):
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", symbol):
            raise ValueError("invalid public instrument symbol")
        path = self.evidence_dir / (symbol + ".json")
        try:
            bundle = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError("India public evidence unavailable for " + symbol) from error
        verdict = verify_india_public_session(bundle, symbol=symbol, resolution=self.resolution)
        if not verdict.passed:
            raise ValueError("India public evidence did not pass for " + symbol)

    def _acknowledged(self, frame, symbol):
        return (is_observed_subscription_snapshot(
            frame, symbols=[symbol], resolution=self.resolution)
            and any(isinstance(channel, dict) and channel.get("name") == "trades"
                    and channel.get("symbols") == [symbol]
                    for channel in frame.get("channels", [])))

    def _stream_for(self, symbol):
        if symbol not in self._streams:
            journal = NormalizedEventJournal(
                self.data_dir / "delta-india" / (symbol + ".jsonl"))
            stream = DeltaPublicEventStream(
                venue="DELTA_INDIA", event_store=_CandleJournalSink(journal))
            for record in journal.records():
                event = decode_record(record)
                if (not isinstance(event, NormalizedCandle)
                        or event.provenance.venue != "DELTA_INDIA"
                        or event.provenance.instrument != symbol
                        or event.resolution != self.resolution):
                    raise ValueError("India candle journal contains an unexpected event")
                stream.restore_candle(event)
            self._streams[symbol] = stream
        return self._streams[symbol]

    def subscribe(self, symbol, on_candle, on_down):
        if not callable(on_candle) or not callable(on_down):
            raise TypeError("candle and disconnect callbacks are required")
        try:
            self._check_evidence(symbol)
        except ValueError:
            with self._lock:
                if isinstance(symbol, str):
                    self._stats.setdefault(symbol, Counter())["evidence_unavailable"] += 1
            raise
        with self._lock:
            if self._closed or symbol in self._routes or symbol in self._blocked:
                raise ValueError("transport closed or symbol already subscribed")
            stream = self._stream_for(symbol)
            if self.socket_factory is None:
                from websockets.sync.client import connect
                socket = connect(INDIA_PUBLIC_SOCKET, open_timeout=15, close_timeout=2)
            else:
                socket = self.socket_factory(INDIA_PUBLIC_SOCKET)
            try:
                payload = candle_subscription_payload([symbol], self.resolution)
                payload["payload"]["channels"].append({"name": "trades", "symbols": [symbol]})
                socket.send(json.dumps(payload))
                deadline = time.monotonic() + 15
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("India public subscription acknowledgement timed out")
                    frame = json.loads(socket.recv(timeout=remaining))
                    if self._acknowledged(frame, symbol):
                        break
                gate = CandleSessionGate(self.resolution)
                gate.on_connected()
                route = {"socket": socket, "gate": gate, "stream": stream,
                         "on_candle": on_candle, "on_down": on_down,
                         "dispatcher": VerifiedStrategyDispatcher(on_candle)}
                self._routes[symbol] = route
                self._stats.setdefault(symbol, Counter())["connections"] += 1
                self._stats[symbol]["last_connected_at"] = int(self.clock())
                thread = threading.Thread(target=self._pump, args=(symbol, route), daemon=True)
                route["thread"] = thread
                thread.start()
            except Exception:
                self._routes.pop(symbol, None)
                socket.close()
                raise

    def _consume(self, symbol, route, frame, now):
        if not isinstance(frame, dict) or frame.get("sy") != symbol:
            return
        channel = frame.get("type")
        if channel not in ("candlestick_" + self.resolution, "trades"):
            return
        if channel == "candlestick_" + self.resolution:
            start = normalize_timestamp_or_none(frame.get("cst"))
            if (frame.get("res") != self.resolution or start is None
                    or start % 60 != 0 or start > now):
                self._stats[symbol]["invalid_candle_time_or_resolution"] += 1
                return
        result = route["stream"].ingest(frame, receipt_timestamp=now)
        stats = self._stats[symbol]
        stats[result.status] += 1
        if result.status == "APPLIED" and channel == "candlestick_" + self.resolution:
            stats["latest_provider_candle_start"] = normalize_timestamp_or_none(frame.get("cst"))
        if result.status != "APPLIED" or channel == "trades":
            return
        start = normalize_timestamp_or_none(frame.get("cst"))
        gate = route["gate"].observe_candle_start(start)
        if not gate.ready:
            stats["resync_wait"] += 1
        if start is not None and start <= now < start + 60:
            try:
                candle = normalize_candlestick_frame(
                    frame, receipt_timestamp=now, venue="DELTA_INDIA")
            except InvalidMarketFrame:
                return
            route["on_candle"](Candle(
                timestamp=start, open=candle.open, high=candle.high, low=candle.low,
                close=candle.close, volume=candle.volume, closed=False, symbol=symbol))
        if not gate.ready:
            return
        candle = to_runtime_candle(result, expected_resolution=self.resolution).candle
        if candle is None:
            return
        if candle.timestamp + 60 > now or now - candle.timestamp > self.max_age:
            stats["stale_close"] += 1
            return
        state = route["stream"].store.snapshot(
            "DELTA_INDIA", symbol, now=now, stale_after_seconds=self.max_age)
        decision = route["dispatcher"].dispatch(candle, state)
        stats[decision.reason] += 1
        if decision.allowed:
            stats["last_closed_candle_delivery_at"] = now
        if decision.reason == "MARKET_DATA_CALLBACK_ERROR":
            raise RuntimeError("PAPER candle delivery failed")

    def _pump(self, symbol, route):
        socket = route["socket"]
        try:
            while True:
                raw = socket.recv()
                frame = json.loads(raw)
                with self._lock:
                    if self._routes.get(symbol) is not route:
                        return
                    try:
                        self._consume(symbol, route, frame, int(self.clock()))
                    except Exception:
                        # State may have advanced before a journal or callback failure.
                        self._blocked.add(symbol)
                        raise
        except Exception:
            with self._lock:
                if self._routes.get(symbol) is route:
                    self._routes.pop(symbol)
                    route["gate"].on_disconnected()
                    self._stats[symbol]["disconnects"] += 1
                    route["on_down"]()
        finally:
            socket.close()

    def unsubscribe(self, symbol):
        with self._lock:
            route = self._routes.pop(symbol, None)
            if route is not None:
                route["gate"].on_disconnected()
        if route is not None:
            route["socket"].close()
            thread = route["thread"]
            if thread is not threading.current_thread():
                thread.join(timeout=3)

    def close(self):
        with self._lock:
            self._closed = True
            symbols = tuple(self._routes)
        for symbol in symbols:
            self.unsubscribe(symbol)

    def stats(self):
        with self._lock:
            result = {}
            for symbol, stats in self._stats.items():
                route = self._routes.get(symbol)
                stream = self._streams.get(symbol)
                continuity = (stream.continuity.status("DELTA_INDIA", symbol, self.resolution)
                              if stream is not None else {})
                result[symbol] = {
                    **dict(stats),
                    "status": ("BLOCKED" if symbol in self._blocked else
                               "EVIDENCE_UNAVAILABLE" if route is None and stats["evidence_unavailable"]
                               and not stats["connections"] else
                               "DISCONNECTED" if route is None else
                               "READY" if route["gate"].ready and
                               continuity.get("status") == "CONTINUOUS" else "RESYNCHRONIZING"),
                    "continuity_observation": continuity.get("status", "UNKNOWN"),
                    "known_missing_candles": continuity.get("missing_candles"),
                    "known_gap_ranges": [
                        {"after_start": gap.after_start, "before_start": gap.before_start,
                         "missing_candles": gap.missing_candles}
                        for gap in continuity.get("gaps", ())
                    ],
                }
            return result

    def candle_journals(self):
        """Return the opened candle journals for read-only storage diagnostics."""
        with self._lock:
            return tuple((symbol, stream.event_store.journal)
                         for symbol, stream in self._streams.items())


def verified_india_candle_transport_factory(*, resolution, evidence_dir, data_dir, max_age_seconds):
    return lambda: VerifiedIndiaCandleTransport(
        resolution=resolution, evidence_dir=evidence_dir, data_dir=data_dir,
        max_age_seconds=max_age_seconds)

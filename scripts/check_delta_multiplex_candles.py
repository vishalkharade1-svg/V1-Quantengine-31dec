"""Observe the existing Global candle subscription payload on a public socket.

This diagnostic never connects to a PAPER runtime or changes the selected transport.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import time

from data.delta.verified_candle_subscription import (
    candle_subscription_payload, is_observed_subscription_snapshot,
)
from core.common.timestamp import normalize_timestamp_or_none

ENDPOINT = "wss://public-socket.delta.exchange"
SYMBOLS = ("BTCUSDT", "DOGEUSDT", "ETHUSDT", "PAXGUSDT", "SOLUSDT", "XRPUSDT")


def main():
    from websockets.sync.client import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=130)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reconnect", action="store_true",
                        help="resubscribe after a public socket failure until the deadline")
    args = parser.parse_args()
    if args.seconds < 65:
        parser.error("observe at least 65 seconds to check a candle rollover")
    payload = candle_subscription_payload(SYMBOLS, "1m")
    payload["payload"]["channels"].append({"name": "trades", "symbols": sorted(SYMBOLS)})
    counts = Counter()
    starts = {symbol: [] for symbol in SYMBOLS}
    receipts = {symbol: [] for symbol in SYMBOLS}
    ack = False
    sessions = []
    reconnects = 0
    delay = 1.0
    started = datetime.now(timezone.utc).isoformat()
    error = None
    began = time.monotonic()
    deadline = began + args.seconds
    while time.monotonic() < deadline:
        session = {"started_utc": datetime.now(timezone.utc).isoformat(),
                   "subscription_echo_observed": False, "error_type": None}
        sessions.append(session)
        try:
            with connect(ENDPOINT, open_timeout=min(15, max(1, deadline-time.monotonic()))) as socket:
                socket.send(json.dumps(payload))
                while time.monotonic() < deadline:
                    try:
                        raw = socket.recv(timeout=max(0.01, min(15, deadline-time.monotonic())))
                    except TimeoutError:
                        continue
                    try:
                        frame = json.loads(raw)
                        if not isinstance(frame, dict):
                            raise ValueError("non-object frame")
                    except (TypeError, ValueError):
                        counts["malformed"] += 1
                        continue
                    kind = str(frame.get("type", "UNKNOWN"))
                    counts[kind] += 1
                    if is_observed_subscription_snapshot(frame, symbols=SYMBOLS, resolution="1m"):
                        ack = session["subscription_echo_observed"] = True
                    if kind == "candlestick_1m":
                        symbol = frame.get("sy")
                        stamp = normalize_timestamp_or_none(frame.get("cst"))
                        if symbol in starts and stamp is not None:
                            delay = 1.0
                            starts[symbol].append(stamp)
                            receipts[symbol].append(int(time.time()))
        except Exception as exc:
            error = session["error_type"] = type(exc).__name__
            if not args.reconnect or time.monotonic() >= deadline:
                break
            reconnects += 1
            time.sleep(min(max(0, deadline-time.monotonic()), delay * (0.5 + 0.5*random.random())))
            delay = min(30.0, delay * 2)
        finally:
            session["ended_utc"] = datetime.now(timezone.utc).isoformat()
    results = []
    for symbol in SYMBOLS:
        observed = starts[symbol]
        unique = sorted(set(observed))
        results.append({"symbol": symbol, "candle_frames": len(observed),
                        "unique_starts": len(unique), "first_start": unique[0] if unique else None,
                        "last_start": unique[-1] if unique else None,
                        "last_received_at": receipts[symbol][-1] if receipts[symbol] else None,
                        "repeated_start_frames": len(observed) - len(unique),
                        "consecutive_rollovers": sum(b - a == 60 for a, b in zip(unique, unique[1:])),
                        "nonminute_steps": sum(b - a != 60 for a, b in zip(unique, unique[1:]))})
    report = {"endpoint": ENDPOINT, "started_utc": started, "requested_seconds": args.seconds,
              "elapsed_seconds": round(time.monotonic() - began, 2),
              "subscription_echo_observed": ack, "frame_types": dict(counts), "error_type": error,
              "reconnect_attempts": reconnects, "sessions": sessions,
              "symbols": results, "scope": "isolated public socket diagnostic; no PAPER delivery"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

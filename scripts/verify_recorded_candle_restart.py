"""Verify REST journal recovery with recorded rows in an isolated directory.

This replays cached provider observations with a controlled clock. It does not
start a workstation, contact an exchange, or evaluate a strategy.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

from data.realtime.verified_rest_candle_transport import VerifiedRestCandleTransport

SYMBOLS = ("BTCUSDT", "DOGEUSDT", "ETHUSDT", "PAXGUSDT", "SOLUSDT", "XRPUSDT")


def recorded_windows(path: Path) -> dict:
    rows = {symbol: {} for symbol in SYMBOLS}
    with path.open(encoding="utf-8") as source:
        for line in source:
            record = json.loads(line)
            symbol = record.get("symbol")
            row = record.get("row", {})
            stamp = row.get("time")
            if (symbol in rows and record.get("resolution") == "1m"
                    and isinstance(stamp, int) and not isinstance(stamp, bool)
                    and record.get("retrieved_at", 0) >= stamp + 60):
                rows[symbol][stamp] = row
    windows = {}
    for symbol, by_time in rows.items():
        for stamp in sorted(by_time, reverse=True):
            if stamp - 60 in by_time and stamp - 120 in by_time:
                windows[symbol] = [by_time[t] for t in (stamp - 120, stamp - 60, stamp)]
                break
    return windows


def verify(path: Path) -> dict:
    windows = recorded_windows(path)
    results = []
    for symbol in SYMBOLS:
        rows = windows.get(symbol)
        if rows is None:
            results.append({"symbol": symbol, "status": "NO_RECORDED_WINDOW"})
            continue
        clock = [rows[1]["time"] + 60]
        with tempfile.TemporaryDirectory(prefix="qe-candle-restart-") as temp:
            first = VerifiedRestCandleTransport(data_dir=temp, clock=lambda: clock[0])
            before = []
            try:
                first._consume_new_rows(symbol, rows[:1], before.append)
                first._consume_new_rows(symbol, rows[:2], before.append)
            finally:
                first.close()
            clock[0] = rows[2]["time"] + 60
            second = VerifiedRestCandleTransport(data_dir=temp, clock=lambda: clock[0])
            after = []
            try:
                second._consume_new_rows(symbol, rows[:2], after.append)
                old_replayed = len(after)
                second._consume_new_rows(symbol, rows[1:], after.append)
                second._consume_new_rows(symbol, rows[1:], after.append)
            finally:
                second.close()
            before_stamps = [c.timestamp for c in before]
            after_stamps = [c.timestamp for c in after]
            expected = rows[1]["time"]
            passed = (before_stamps == [rows[0]["time"]] and old_replayed == 0
                      and after_stamps == [expected])
            results.append({"symbol": symbol, "status": "PASS" if passed else "FAIL",
                            "recorded_bucket_starts": [r["time"] for r in rows],
                            "before_restart": before_stamps, "old_replayed": old_replayed,
                            "after_restart": after_stamps})
    return {"schema": "quantengine.recorded-candle-restart.v1", "source": "CACHED_REAL_REST",
            "clock": "controlled", "runtime_ingestion": False, "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = verify(args.journal)
    payload = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if all(r["status"] == "PASS" for r in result["results"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())

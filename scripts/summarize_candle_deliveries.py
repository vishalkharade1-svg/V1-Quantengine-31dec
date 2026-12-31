"""Summarize an existing closed-candle delivery journal over a UTC time window."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = ("BTCUSDT", "DOGEUSDT", "ETHUSDT", "PAXGUSDT", "SOLUSDT", "XRPUSDT")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--end", type=int, default=None, help="exclusive Unix timestamp")
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("seconds must be positive")
    end = args.end if args.end is not None else int(datetime.now(timezone.utc).timestamp())
    start = end - args.seconds
    rows = {symbol: [] for symbol in SYMBOLS}
    malformed = 0
    with args.journal.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                item = json.loads(line)
                observed = int(item["observed_at"])
                if start <= observed < end and item.get("symbol") in rows:
                    rows[item["symbol"]].append(item)
            except (ValueError, TypeError, KeyError):
                malformed += 1
    result = []
    for symbol, items in rows.items():
        accepted = [item for item in items if item.get("dispatch_allowed") is True
                    and item.get("callback_result") == "TRUE"]
        stamps = [int(item["candle_start_timestamp"]) for item in accepted]
        unique = sorted(set(stamps))
        result.append({"symbol": symbol, "outcomes": len(items), "accepted": len(accepted),
                       "unique_starts": len(unique), "duplicate_starts": len(stamps) - len(unique),
                       "missing_minutes_between_starts": sum(
                           max(0, (b - a) // 60 - 1) for a, b in zip(unique, unique[1:])),
                       "first_start": unique[0] if unique else None,
                       "last_start": unique[-1] if unique else None,
                       "last_observed_at": max((int(i["observed_at"]) for i in items), default=None)})
    report = {"start_inclusive": start, "end_exclusive": end,
              "scope": "retrospective journal outcomes; no new market observation",
              "malformed_lines_in_journal": malformed, "symbols": result}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

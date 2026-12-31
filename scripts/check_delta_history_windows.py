"""Check public Delta Global historical windows without starting PAPER runtimes."""

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from core.exchanges.delta.delta_history import DeltaHistory
from core.exchanges.delta.delta_rest import DeltaREST


SYMBOLS = ("BTCUSDT", "DOGEUSDT", "ETHUSDT", "PAXGUSDT", "SOLUSDT", "XRPUSDT")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--end", type=int, default=None, help="Unix end timestamp")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    end = args.end if args.end is not None else int(time.time())
    rest = DeltaREST(base_url="https://api.delta.exchange", max_retries=0, timeout=15)
    history = DeltaHistory(rest=rest)
    results = []
    try:
        for symbol in SYMBOLS:
            try:
                rows = history.candle_rows(symbol, "1m", end=end, days=1)
                stamps = [int(row["time"]) for row in rows]
                result = {"symbol": symbol, "rows": len(stamps),
                          "first": stamps[0] if stamps else None,
                          "last": stamps[-1] if stamps else None,
                          "internal_missing_intervals": sum(
                              max(0, (b - a) // 60 - 1) for a, b in zip(stamps, stamps[1:])),
                          "status": "ROWS_RETURNED" if stamps else "EMPTY"}
            except Exception as error:
                result = {"symbol": symbol, "status": "ERROR", "error_type": type(error).__name__}
            results.append(result)
            time.sleep(0.5)
    finally:
        rest.client.close()
    report = {"observed_at_utc": datetime.now(timezone.utc).isoformat(),
              "endpoint": "https://api.delta.exchange/v2/history/candles",
              "resolution": "1m", "start": end - 86400, "end": end,
              "scope": "public historical rows only, not live delivery or PAPER execution",
              "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

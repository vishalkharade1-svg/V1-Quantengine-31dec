"""Observe the terminal's public history reader without starting PAPER execution."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

from core.exchanges.delta.delta_history import DeltaHistory
from core.exchanges.delta.delta_rest import DeltaREST
from core.local_market_data_profile import LocalMarketDataProfileStore
from data.market_terminal import load_history_page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds < 1 or args.interval < 1:
        parser.error("duration and interval must be positive")
    profile_path = (Path(os.environ["LOCALAPPDATA"]) / "QuantEngine" /
                    "local-platform" / "market-data-profile.json")
    profile = LocalMarketDataProfileStore(profile_path).load()
    if profile["transport"] != "DELTA_PUBLIC_REST" or not profile.get("symbols"):
        parser.error("a configured Delta public REST profile is required")
    symbols = profile["symbols"]
    rest = DeltaREST(max_retries=0, timeout=12)
    history = DeltaHistory(rest)
    args.output.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    begin = time.monotonic()
    observations = 0
    previous = None
    longest_span = max_gap = 0
    segment_start = None
    per_symbol = {symbol: {"successful_samples": 0, "error_samples": 0,
                           "empty_samples": 0, "first_latest": None, "last_latest": None}
                  for symbol in symbols}
    try:
        with (args.output / "samples.jsonl").open("x", encoding="utf-8") as output:
            while True:
                now = int(time.time())
                sample = {"observed_at": now, "symbols": {}}
                for symbol in symbols:
                    try:
                        page = load_history_page(history, symbol=symbol, timeframe="1m",
                                                 end=0, count=240, now=now, clock=time.time)
                        sample["symbols"][symbol] = {
                            "count": len(page["candles"]), "earliest": page["earliest"],
                            "latest": page["latest"], "gaps": page["gaps"],
                            "rejected": page["rejected_rows"], "incomplete": page["incomplete"],
                            "wider_window_retry": page["wider_window_retry"],
                            "dataset": page["indicators"]["dataset_reference"],
                        }
                    except Exception as error:
                        sample["symbols"][symbol] = {"error": type(error).__name__}
                if observations == 0:
                    sample["additional_checks"] = {}
                    for tf in ("5m", "1h"):
                        try:
                            page = load_history_page(history, symbol=symbols[0], timeframe=tf,
                                                     end=0, count=60, now=now, clock=time.time)
                            older = load_history_page(history, symbol=symbols[0], timeframe=tf,
                                                      end=page["requested_start"], count=60, now=now,
                                                      clock=time.time)
                            sample["additional_checks"][tf] = {
                                "count": len(page["candles"]), "older_count": len(older["candles"]),
                                "older_end": older["requested_end"], "newer_start": page["requested_start"]}
                        except Exception as error:
                            sample["additional_checks"][tf] = {"error": type(error).__name__}
                output.write(json.dumps(sample, allow_nan=False) + "\n")
                output.flush()
                if previous is None:
                    segment_start = now
                else:
                    gap = now - previous
                    max_gap = max(max_gap, gap)
                    if gap > max(120, args.interval * 2):
                        segment_start = now
                longest_span = max(longest_span, now - segment_start)
                previous = now
                for symbol, value in sample["symbols"].items():
                    stats = per_symbol[symbol]
                    if "error" in value:
                        stats["error_samples"] += 1
                    else:
                        stats["successful_samples"] += 1
                        if not value["count"]:
                            stats["empty_samples"] += 1
                        if value["latest"] is not None:
                            if stats["first_latest"] is None:
                                stats["first_latest"] = value["latest"]
                            stats["last_latest"] = value["latest"]
                observations += 1
                elapsed = time.monotonic() - begin
                if elapsed >= args.seconds:
                    break
                time.sleep(min(args.interval, args.seconds - elapsed))
    finally:
        rest.client.close()
    summary = {"scope": "public historical reader only; no application UI or execution",
               "endpoint": rest.base_url, "symbols": symbols, "started_utc": started,
               "ended_utc": datetime.now(timezone.utc).isoformat(),
               "elapsed_seconds": round(time.monotonic() - begin, 2), "samples": observations,
               "max_sample_gap_seconds": max_gap,
               "longest_contiguous_sample_span_seconds": longest_span,
               "symbols_summary": per_symbol}
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

"""Capture independent public sessions for each requested Global symbol.

No production transport is enabled. Each bundle retains the original frames
and is checked against the existing single-session evidence requirements.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re

from scripts.capture_delta_public_frames import capture
from scripts.verify_delta_global_evidence import verify_single_session

ENDPOINT = "wss://public-socket.delta.exchange"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--seconds", type=float, default=1800)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    symbols = list(dict.fromkeys(s.strip().upper() for s in args.symbols))
    if args.seconds < 65 or not symbols or any(not re.fullmatch(r"[A-Z0-9_-]+", s) for s in symbols):
        parser.error("provide valid symbols and at least 65 seconds")
    args.output_dir.mkdir(parents=True, exist_ok=False)

    def collect(symbol):
        bundle = capture(ENDPOINT, symbol, args.seconds, max_frames=100_000,
                         channels=("trades", "candlestick_1m"), include_control_frames=True)
        target = args.output_dir / (symbol.lower() + ".json")
        with target.open("x", encoding="utf-8") as stream:
            json.dump(bundle, stream, indent=2)
            stream.write("\n")
        verdict = verify_single_session(bundle, required_symbols=(symbol,))
        return {"symbol": symbol, "file": target.name, "passed": verdict.passed,
                "failed_checks": [{"name": c.name, "detail": c.detail} for c in verdict.failures()],
                "frames": len(bundle["frames"]), "observed_channels": bundle["observed_channels"]}

    results = []
    with ThreadPoolExecutor(max_workers=min(6, len(symbols))) as pool:
        futures = {pool.submit(collect, s): s for s in symbols}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                results.append(future.result())
            except Exception as error:
                results.append({"symbol": symbol, "passed": False, "error_type": type(error).__name__})
    report = {"endpoint": ENDPOINT, "requested_seconds": args.seconds,
              "scope": "independent public sessions; no PAPER delivery",
              "results": sorted(results, key=lambda r: r["symbol"])}
    with (args.output_dir / "verification.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

"""Verify and replay one India public market-data capture without a runtime."""
import argparse
from collections import Counter
import json
from pathlib import Path

from data.delta.india_public_evidence import verify_india_public_session
from data.delta.public_event_stream import DeltaPublicEventStream
from data.delta.runtime_candle_bridge import to_runtime_candle


def replay(bundle, symbol):
    verdict = verify_india_public_session(bundle, symbol=symbol)
    if not verdict.passed:
        return {"status": "BLOCKED", "failed_checks": [
            c.name for c in verdict.checks if not c.passed
        ]}
    stream = DeltaPublicEventStream(venue="DELTA_INDIA")
    counts, closed = Counter(), []
    for record in bundle["frames"]:
        frame = record["frame"]
        if frame.get("type") not in ("trades", "candlestick_1m"):
            continue
        receipt = record.get("receipt_unix_ns")
        if isinstance(receipt, bool) or not isinstance(receipt, int) or receipt <= 0:
            return {"status": "BLOCKED", "failed_checks": ["receipt_clock"]}
        result = stream.ingest(frame, receipt_timestamp=receipt // 1_000_000_000)
        counts[result.status] += 1
        if result.closed_candle:
            bridge = to_runtime_candle(result, expected_resolution="1m")
            if bridge.candle is not None:
                closed.append(bridge.candle.timestamp)
    return {"status": "PASS" if closed and not counts["REJECTED"] else "PARTIAL",
            "symbol": symbol, "ingest_counts": dict(counts),
            "closed_candle_timestamps": closed, "stream_stats": stream.stats(),
            "scope": "isolated replay; no strategy or PAPER orders"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--symbol", required=True)
    args = parser.parse_args()
    result = replay(json.loads(args.bundle.read_text(encoding="utf-8")), args.symbol)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

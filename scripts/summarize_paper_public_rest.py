"""Summarize an isolated PAPER REST observation without changing its journals."""
import argparse
from collections import Counter
import json
from pathlib import Path


def read_lines(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def summarize(directory):
    run = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    samples = read_lines(directory / "samples.jsonl")
    deliveries = read_lines(directory / "paper-lifecycle/market-data/closed-candle-deliveries.jsonl")
    if not samples:
        raise ValueError("observation has no samples")
    last = samples[-1]
    result = {}
    for symbol in run["symbols"]:
        transport = last["transport"].get(symbol, {})
        runtime = last["instruments"].get(symbol, {})
        records = [row for row in deliveries if row["symbol"] == symbol]
        accepted = [row["candle_start_timestamp"] for row in records
                    if row["callback_result"] == "TRUE"]
        gaps = [{"after": a, "before": b, "missing": (b-a)//60-1}
                for a, b in zip(accepted, accepted[1:]) if b-a > 60]
        duplicates = len(accepted) - len(set(accepted))
        backwards = sum(b < a for a, b in zip(accepted, accepted[1:]))
        status = ("BLOCKED" if not accepted else "PARTIAL" if gaps or duplicates or backwards
                  else "PASS" if run["elapsed_seconds"] >= 1800 and len(accepted) >= 2 else "PARTIAL")
        result[symbol] = {
            "delivery_status": status,
            "provenance": "REAL_REST" if transport.get("provider_rows_received", 0) else "UNKNOWN",
            "polls": transport.get("polls", 0),
            "provider_rows_received": transport.get("provider_rows_received", 0),
            "provider_rows_validated": transport.get("provider_rows_validated", 0),
            "provider_rows_admitted": transport.get("provider_rows_admitted", 0),
            "failures_current_streak": transport.get("failures", 0),
            "last_error": transport.get("last_error_detail"),
            "fallback_windows_used": transport.get("fallback_windows_used", 0),
            "rebaselines": transport.get("rebaselines", 0),
            "transport_delivered": transport.get("delivered", 0),
            "delivery_records": len(records), "accepted_callbacks": len(accepted),
            "first_start": accepted[0] if accepted else None,
            "last_start": accepted[-1] if accepted else None,
            "duplicate_starts": duplicates, "out_of_order": backwards,
            "delivery_gaps": gaps, "callback_results": dict(Counter(r["callback_result"] for r in records)),
            "processed_bars": runtime.get("processed_bars", 0),
            "stages": runtime.get("stages", {}), "adapter_calls": runtime.get("adapter_calls", 0),
            "open_position": runtime.get("open_position", False),
            "closed_trades": runtime.get("closed_trades", 0),
            "catalog_status": last["catalog_reasons"].get(symbol),
        }
    return {"run": run, "scope": "delivery verdict only; contract eligibility and fills require separate proof",
            "last_sample_utc": last["observed_utc"], "routed": last["routed"],
            "route_errors": last["route_errors"], "unrouted": last["unrouted"],
            "entry_gate": last["entry_gate"], "symbols": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    report = summarize(args.directory)
    output = args.directory / "delivery_evidence.json"
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(output)


if __name__ == "__main__":
    main()

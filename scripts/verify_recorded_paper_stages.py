"""Observe existing PAPER stages on recorded public candles in isolated replay.

Only the replay's process-local evaluation gate is started. New entries remain
disarmed and no workstation or exchange connection is used.
"""
import argparse
import json
from pathlib import Path

from data.realtime.verified_replay import VerifiedTransportReplay, load_capture
from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID


def replay(path, evaluate):
    bundle = load_capture(path)
    harness = VerifiedTransportReplay([bundle.symbol])
    try:
        harness.start()
        gate = harness.engine.paper_evaluation_gate
        if evaluate:
            gate.start(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
        report = harness.run(bundle.records, speed=0.0, measure=False)
        runtime = next(iter(harness.engine._runtimes.values()))
        pipeline = runtime._engine._pipeline
        entry_gate = harness.engine.paper_entry_gate
        return {"symbol": bundle.symbol, "source": bundle.endpoint,
                "evaluation_requested_in_replay": evaluate,
                "entry_armed": entry_gate.is_armed(pipeline.context.strategy_id),
                "closed_delivered": report.transport.get("closed_delivered"),
                "route_errors": report.engine.get("route_errors"),
                "reconcile_errors": report.engine.get("reconcile_errors"),
                "stage_observations": pipeline.stage_observations.snapshot(),
                "paper_adapter_calls": len(runtime.port.executed),
                "paper_report": report.paper}
    finally:
        harness.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = sorted(args.captures.glob("*.json"))
    if not paths:
        parser.error("no capture files found")
    results = []
    for path in paths:
        for evaluate in (False, True):
            results.append(replay(path, evaluate))
    report = {"scope": "isolated replay of recorded public frames; entries disarmed",
              "results": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print("Wrote", args.output, "with", len(results), "replay runs")


if __name__ == "__main__":
    main()

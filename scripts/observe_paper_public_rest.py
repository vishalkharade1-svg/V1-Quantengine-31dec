"""Observe an isolated PAPER runtime using public Delta REST candles.

The output directory must be new. Entry authorization is never enabled.
"""
import argparse
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from unittest.mock import patch


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def _state(value):
    if is_dataclass(value):
        return asdict(value)
    return str(value) if value is not None else None


def snapshot(engine, manager):
    transport = engine.subscriptions.transport
    instruments = {}
    for runtime in engine._runtimes.values():
        broker = runtime._engine
        pipeline = broker._pipeline
        simulator = broker._simulator
        instruments[runtime.symbol] = {
            "processed_bars": runtime.processed_bars,
            "stages": pipeline.stage_observations.snapshot(),
            "adapter_calls": len(runtime.port.executed),
            "open_position": simulator.current_trade is not None,
            "closed_trades": simulator.registry.count(),
            "subscription": _state(engine.subscriptions.status(runtime.symbol)),
        }
    return {"observed_utc": utc_now(),
            "transport": transport.stats() if transport is not None else {},
            "instruments": instruments, "catalog_reasons": dict(manager.reasons),
            "entry_gate": engine.paper_entry_gate.snapshot(),
            "evaluation_gate": engine.paper_evaluation_gate.snapshot(),
            "routed": engine.routed, "route_errors": engine.route_errors,
            "unrouted": engine.unrouted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--interval", type=float, default=60)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--max-age", type=int, default=598)
    parser.add_argument("--evaluate", action="store_true")
    args = parser.parse_args()
    if args.seconds < 1 or args.interval <= 0 or args.max_age <= 0:
        parser.error("duration, interval and maximum age must be positive")
    symbols = list(dict.fromkeys(s.strip().upper() for s in args.symbols if s.strip()))
    if not symbols:
        parser.error("at least one symbol is required")
    args.output_dir.mkdir(parents=True, exist_ok=False)
    environment = {
        "PYTHON_DOTENV_DISABLED": "1", "QE_PAPER_VERIFIED_REST_TRANSPORT": "1",
        "QE_PAPER_VERIFIED_TRANSPORT": "0", "QE_PAPER_VERIFIED_INDIA_SOCKET": "0",
        "QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS": str(args.max_age),
        "QE_PAPER_STARTING_BALANCE_PROFILE_ENABLED": "False",
    }
    with patch.dict(os.environ, environment):
        from core.runtime.paper_main import build_paper_engine, PublicCatalogSymbolUniverseManager
        from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
        manager = PublicCatalogSymbolUniverseManager(symbols=symbols, region="GLOBAL")
        engine, _ = build_paper_engine(universe_manager=manager, timeframe="1m",
            lifecycle_store_dir=args.output_dir / "paper-lifecycle",
            starting_balances_by_instrument_id={}, local_account_seed_profile_enabled=False)
        started = utc_now()
        began = time.monotonic()
        samples = 0
        try:
            engine.start()
            if args.evaluate:
                engine.paper_evaluation_gate.start(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
            deadline = began + args.seconds
            next_sample = began
            with (args.output_dir / "samples.jsonl").open("x", encoding="utf-8") as journal:
                while True:
                    engine.poll()
                    now = time.monotonic()
                    if now >= next_sample or now >= deadline:
                        journal.write(json.dumps(snapshot(engine, manager), default=str) + "\n")
                        journal.flush()
                        samples += 1
                        next_sample = now + args.interval
                    if now >= deadline:
                        break
                    time.sleep(min(1.0, max(0, deadline - now)))
        finally:
            engine.stop()
        summary = {"scope": "isolated production PAPER runtime; entries disarmed",
                   "endpoint": "https://api.delta.exchange/v2/history/candles",
                   "symbols": symbols, "evaluation_requested": args.evaluate,
                   "started_utc": started, "ended_utc": utc_now(),
                   "elapsed_seconds": round(time.monotonic() - began, 2), "samples": samples}
        (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

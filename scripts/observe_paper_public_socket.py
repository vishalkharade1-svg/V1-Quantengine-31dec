"""Exercise the evidence-gated Global socket in an isolated PAPER process.

The workstation profile is unchanged. Entries remain disarmed.
"""
import argparse
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

from scripts.observe_paper_public_rest import snapshot, utc_now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    if args.seconds < 65:
        parser.error("observe at least 65 seconds")
    symbol = args.symbol.strip().upper()
    from data.delta.verified_socket_transport import check_global_evidence
    check_global_evidence(str(args.evidence.resolve()), symbols=[symbol])
    args.output_dir.mkdir(parents=True, exist_ok=False)
    environment = {
        "PYTHON_DOTENV_DISABLED": "1", "QE_PAPER_VERIFIED_TRANSPORT": "1",
        "QE_PAPER_VERIFIED_REST_TRANSPORT": "0", "QE_PAPER_VERIFIED_INDIA_SOCKET": "0",
        "QE_PAPER_MARKET_DATA_MAX_AGE_SECONDS": "598",
        "QE_PAPER_STARTING_BALANCE_PROFILE_ENABLED": "False",
        "DELTA_GLOBAL_EVIDENCE_BUNDLE": str(args.evidence.resolve()),
    }
    with patch.dict(os.environ, environment):
        from core.runtime.paper_main import build_paper_engine, PublicCatalogSymbolUniverseManager
        from core.setup.strategy_key import INSTITUTIONAL_PIPELINE_STRATEGY_ID
        manager = PublicCatalogSymbolUniverseManager(symbols=[symbol], region="GLOBAL")
        engine, _ = build_paper_engine(universe_manager=manager, timeframe="1m",
            lifecycle_store_dir=args.output_dir / "paper-lifecycle",
            starting_balances_by_instrument_id={}, local_account_seed_profile_enabled=False)
        started = utc_now()
        began = time.monotonic()
        try:
            engine.start()
            engine.paper_evaluation_gate.start(INSTITUTIONAL_PIPELINE_STRATEGY_ID)
            deadline = began + args.seconds
            with (args.output_dir / "samples.jsonl").open("x", encoding="utf-8") as stream:
                while True:
                    engine.poll()
                    stream.write(json.dumps(snapshot(engine, manager), default=str) + "\n")
                    stream.flush()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(30, remaining))
        finally:
            engine.stop()
        report = {"scope": "isolated production PAPER socket; entries disarmed",
                  "endpoint": "wss://public-socket.delta.exchange", "symbol": symbol,
                  "started_utc": started, "ended_utc": utc_now(),
                  "elapsed_seconds": round(time.monotonic() - began, 2)}
        (args.output_dir / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

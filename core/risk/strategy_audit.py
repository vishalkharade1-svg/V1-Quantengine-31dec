"""Read-only verifier for a preserved StrategyRegistry audit export."""
import argparse
import json
from pathlib import Path

from core.risk.strategy_registry import StrategyRegistryService


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="preserved quantengine-strategy-audit-v1 JSON export")
    parser.add_argument("--checkpoint", type=Path, help="optional separately preserved checkpoint JSON")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.export.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(json.dumps({"valid": False, "reason": "cannot read valid JSON export: %s" % exc}))
        return 2
    checkpoint = None
    if args.checkpoint is not None:
        try:
            checkpoint = json.loads(args.checkpoint.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            print(json.dumps({"valid": False, "reason": "cannot read valid checkpoint: %s" % exc}))
            return 2
    result = StrategyRegistryService.verify_export(payload, checkpoint=checkpoint)
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())

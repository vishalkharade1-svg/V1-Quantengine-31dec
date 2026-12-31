"""Read public Global product details for the configured PAPER universe."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from core.exchanges.delta.delta_rest import DeltaREST

SYMBOLS = ("BTCUSDT", "DOGEUSDT", "ETHUSDT", "PAXGUSDT", "SOLUSDT", "XRPUSDT")
FIELDS = ("id", "symbol", "contract_type", "contract_value", "contract_unit_currency",
          "tick_size", "minimum_order_size", "min_order_size", "min_size", "lot_size",
          "size_increment", "quantity_step", "settlement_time", "settlement_asset",
          "settling_asset", "underlying_asset", "quote_asset", "state", "trading_status")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rest = DeltaREST(base_url="https://api.delta.exchange", max_retries=0, timeout=15)
    results = []
    try:
        for symbol in SYMBOLS:
            try:
                response = rest.get("/v2/products/" + symbol)
                product = response.get("result") if isinstance(response, dict) else None
                if not isinstance(product, dict) or product.get("symbol") != symbol:
                    raise ValueError("product identity not returned")
                fields = {}
                for key in FIELDS:
                    if key not in product:
                        continue
                    value = product[key]
                    if isinstance(value, dict):
                        value = {k: value[k] for k in ("id", "symbol") if k in value}
                    fields[key] = value
                result = {"symbol": symbol, "status": "RETURNED", "fields": fields}
            except Exception as error:
                result = {"symbol": symbol, "status": "ERROR", "error_type": type(error).__name__}
            results.append(result)
            time.sleep(0.5)
    finally:
        rest.client.close()
    report = {"observed_utc": datetime.now(timezone.utc).isoformat(),
              "endpoint": "https://api.delta.exchange/v2/products/{symbol}",
              "scope": "public product metadata; missing fields remain unverified", "products": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

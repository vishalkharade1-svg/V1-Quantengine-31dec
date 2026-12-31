"""Read-only alignment of processed closed candles across required instruments."""


def candle_alignment(processed, transport, now, *, required_symbols=()):
    resolution = transport.get("resolution")
    seconds = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800,
               "1h": 3600, "2h": 7200, "4h": 14400, "6h": 21600, "1d": 86400}.get(resolution)
    required = [row for row in transport.get("symbols", []) if isinstance(row, dict)
                and isinstance(row.get("symbol"), str)]
    reported = {row["symbol"] for row in required}
    required.extend({"symbol": symbol, "status": "NOT_REPORTED"}
                    for symbol in sorted(set(required_symbols) - reported))
    latest = {}
    for item in required:
        symbol = item["symbol"]
        stamps = [row.get("timestamp") for row in processed.get(symbol, [])
                  if isinstance(row, dict) and row.get("closed") is True
                  and row.get("timeframe") == resolution and row.get("symbol") == symbol
                  and type(row.get("timestamp")) is int and row["timestamp"] > 0
                  and seconds and row["timestamp"] % seconds == 0
                  and row["timestamp"] + seconds <= now]
        latest[symbol] = max(stamps, default=None)
    edge = max((stamp for stamp in latest.values() if stamp is not None), default=None)
    rows = []
    for item in required:
        symbol = item["symbol"]
        stamp = latest[symbol]
        age = now - (stamp + seconds) if stamp is not None and seconds else None
        threshold = item.get("stale_after_seconds")
        lag = (edge - stamp) // seconds if edge is not None and stamp is not None and seconds else None
        status = ("MISSING" if stamp is None else
                  "FEED_DEGRADED" if item.get("status") != "LAST_POLL_OK" else
                  "INTEGRITY_GAP" if item.get("continuity_observation") == "UNREPAIRED_GAPS_OBSERVED" else
                  "AGE_UNKNOWN" if not isinstance(threshold, (int, float)) else
                  "STALE" if age > threshold else "LAGGING" if lag else "ALIGNED")
        rows.append({"symbol": symbol, "status": status, "last_processed_start": stamp,
                     "closed_age_seconds": age, "lag_buckets": lag,
                     "feed_status": item.get("status", "UNKNOWN")})
    return {"status": "ALIGNED" if rows and all(r["status"] == "ALIGNED" for r in rows)
            else "DEGRADED" if rows else "UNKNOWN", "resolution": resolution,
            "source": "PROCESSED_CLOSED_CANDLES", "symbols": rows}

"""Persistent display cache of successfully processed PAPER candles.

This cache is never read by strategy execution. It records the runtime's
instrument identity and preserves whether the freshness gate was configured.
"""
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3


class ProcessedCandleHistory:
    def __init__(self, path):
        self.path = Path(path)

    @staticmethod
    def _identity(exchange, instrument_id, timeframe):
        values = (exchange, instrument_id, timeframe)
        if not all(isinstance(v, str) and v.strip() == v and v for v in values):
            raise ValueError("complete candle identity is required")
        return values

    def record(self, exchange, instrument_id, timeframe, row):
        identity = self._identity(exchange, instrument_id, timeframe)
        stamp = row.get("timestamp")
        prices = [row.get(k) for k in ("open", "high", "low", "close")]
        volume = row.get("volume")
        if (row.get("closed") is not True or isinstance(stamp, bool)
                or not isinstance(stamp, int) or stamp < 0
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           and math.isfinite(v) and v > 0 for v in prices)
                or isinstance(volume, bool) or not isinstance(volume, (int, float))
                or not math.isfinite(volume) or volume < 0):
            raise ValueError("invalid processed candle")
        opening, high, low, close = prices
        if high < max(opening, close) or low > min(opening, close) or high < low:
            raise ValueError("inconsistent processed candle")
        data = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            # Serialize the existence check and insert across concurrent writers.
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS candles (
                exchange TEXT NOT NULL, instrument_id TEXT NOT NULL,
                timeframe TEXT NOT NULL, timestamp INTEGER NOT NULL,
                payload TEXT NOT NULL,
                PRIMARY KEY (exchange, instrument_id, timeframe, timestamp))""")
            key = (*identity, stamp)
            existing = db.execute(
                "SELECT payload FROM candles WHERE exchange=? AND instrument_id=? "
                "AND timeframe=? AND timestamp=?", key).fetchone()
            if existing:
                if existing[0] != data:
                    raise ValueError("conflicting processed candle")
                return
            db.execute("INSERT INTO candles VALUES (?, ?, ?, ?, ?)", (*key, data))

    def read(self, exchange, instrument_id, timeframe, *, limit=7200):
        identity = self._identity(exchange, instrument_id, timeframe)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 7200:
            raise ValueError("invalid history limit")
        if not self.path.exists():
            return []
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            rows = db.execute(
                "SELECT payload FROM candles WHERE exchange=? AND instrument_id=? "
                "AND timeframe=? ORDER BY timestamp DESC LIMIT ?", (*identity, limit)
            ).fetchall()
        return [json.loads(row[0]) for row in reversed(rows)]

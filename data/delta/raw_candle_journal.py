"""Append-only journal of raw public REST candle rows.

This journal stores provider rows separately from normalized market events.
It contains no credentials and refuses malformed, partial, or out-of-order
records during recovery.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import threading
from typing import Iterator


SCHEMA_VERSION = 1


class RawCandleJournalCorruption(ValueError):
    """A persisted raw candle record is not safe to trust."""


@dataclass(frozen=True, slots=True)
class RawCandleRecord:
    schema_version: int
    ordinal: int
    venue: str
    symbol: str
    resolution: str
    retrieved_at: int
    row: dict


class RawCandleJournal:
    """Durable JSONL evidence for individual public REST rows."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        records = list(self.records())
        self._next_ordinal = (records[-1].ordinal if records else 0) + 1

    def append(self, *, venue: str, symbol: str, resolution: str,
               retrieved_at: int, row: dict) -> RawCandleRecord:
        if not isinstance(venue, str) or not venue.strip():
            raise ValueError("venue is required")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        if not isinstance(resolution, str) or not resolution.strip():
            raise ValueError("resolution is required")
        if isinstance(retrieved_at, bool) or not isinstance(retrieved_at, int) or retrieved_at <= 0:
            raise ValueError("retrieved_at must be a positive integer timestamp")
        if not isinstance(row, dict):
            raise ValueError("raw candle row must be a mapping")
        # Round-trip now so unsupported objects and NaN/Infinity never enter
        # the durable evidence file.
        raw_row = json.loads(json.dumps(row, sort_keys=True, allow_nan=False))
        with self._lock:
            record = RawCandleRecord(
                schema_version=SCHEMA_VERSION,
                ordinal=self._next_ordinal,
                venue=venue.strip().upper(),
                symbol=symbol.strip(),
                resolution=resolution.strip(),
                retrieved_at=retrieved_at,
                row=raw_row,
            )
            serialized = json.dumps(
                asdict(record), sort_keys=True, separators=(",", ":"),
                allow_nan=False,
            ) + "\n"
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            self._next_ordinal += 1
            return record

    def records(self) -> Iterator[RawCandleRecord]:
        if not self.path.exists():
            return
        previous = 0
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.endswith("\n"):
                    raise RawCandleJournalCorruption(
                        "partial raw candle record at line %d" % line_number
                    )
                try:
                    value = json.loads(line)
                    record = RawCandleRecord(**value)
                except (TypeError, ValueError, json.JSONDecodeError) as error:
                    raise RawCandleJournalCorruption(
                        "invalid raw candle record at line %d" % line_number
                    ) from error
                if (
                    record.schema_version != SCHEMA_VERSION
                    or record.ordinal != previous + 1
                    or not record.venue
                    or not record.symbol
                    or not record.resolution
                    or isinstance(record.retrieved_at, bool)
                    or not isinstance(record.retrieved_at, int)
                    or record.retrieved_at <= 0
                    or not isinstance(record.row, dict)
                ):
                    raise RawCandleJournalCorruption(
                        "untrusted raw candle record at line %d" % line_number
                    )
                previous = record.ordinal
                yield record

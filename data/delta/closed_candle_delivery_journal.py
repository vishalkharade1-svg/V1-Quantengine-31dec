"""Durable diagnostics for finalized public REST candle delivery attempts.

Records contain instrument/time identity and dispatch/callback outcomes only;
no prices, balances, strategy payloads, or credentials are stored here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import threading
from typing import Iterator

SCHEMA_VERSION = 1
CALLBACK_RESULTS = {"NOT_CALLED", "ERROR", "FALSE", "TRUE", "NO_RETURN"}


class DeliveryJournalCorruption(ValueError):
    """A delivery diagnostic record cannot be trusted."""


@dataclass(frozen=True, slots=True)
class ClosedCandleDeliveryRecord:
    schema_version: int
    ordinal: int
    observed_at: int
    symbol: str
    resolution: str
    candle_start_timestamp: int
    dispatch_allowed: bool
    dispatch_reason: str
    callback_result: str
    # Additive session identity lets the maintenance worker repair an index
    # write without guessing which overlapping runtime session owned a row.
    session_id: str | None = None


class ClosedCandleDeliveryJournal:
    """Append-only JSONL evidence of causally closed candle handoff attempts."""

    def __init__(self, path: str | Path, *, initialize_next_ordinal=True):
        self.path = Path(path)
        self._lock = threading.Lock()
        if initialize_next_ordinal:
            records = list(self.records())
            self._next_ordinal = (records[-1].ordinal if records else 0) + 1
        else:
            self._next_ordinal = None

    def append(
        self, *, observed_at: int, symbol: str, resolution: str,
        candle_start_timestamp: int, dispatch_allowed: bool,
        dispatch_reason: str, callback_result: str,
        session_id: str | None = None,
    ) -> ClosedCandleDeliveryRecord:
        if isinstance(observed_at, bool) or not isinstance(observed_at, int) or observed_at <= 0:
            raise ValueError("observed_at must be a positive integer timestamp")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        if not isinstance(resolution, str) or not resolution.strip():
            raise ValueError("resolution is required")
        if (isinstance(candle_start_timestamp, bool)
                or not isinstance(candle_start_timestamp, int)
                or candle_start_timestamp <= 0):
            raise ValueError("candle_start_timestamp must be a positive integer")
        if not isinstance(dispatch_allowed, bool):
            raise ValueError("dispatch_allowed must be boolean")
        if not isinstance(dispatch_reason, str) or not dispatch_reason.strip():
            raise ValueError("dispatch_reason is required")
        if (session_id is not None
                and (not isinstance(session_id, str) or not session_id.strip())):
            raise ValueError("session_id must be a non-empty string when provided")
        if callback_result not in CALLBACK_RESULTS:
            raise ValueError("callback_result is unsupported")
        if not dispatch_allowed and callback_result not in {"NOT_CALLED", "ERROR"}:
            raise ValueError("rejected dispatch cannot report a successful callback")
        if dispatch_allowed and callback_result == "NOT_CALLED":
            raise ValueError("allowed dispatch must record its callback result")
        with self._lock:
            if self._next_ordinal is None:
                raise RuntimeError("read-only journal instance cannot append records")
            record = ClosedCandleDeliveryRecord(
                schema_version=SCHEMA_VERSION,
                ordinal=self._next_ordinal,
                observed_at=observed_at,
                symbol=symbol.strip().upper(),
                resolution=resolution.strip(),
                candle_start_timestamp=candle_start_timestamp,
                dispatch_allowed=dispatch_allowed,
                dispatch_reason=dispatch_reason.strip()[:160],
                callback_result=callback_result,
                session_id=session_id.strip() if session_id is not None else None,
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
            if self._next_ordinal is not None:
                self._next_ordinal += 1
            return record

    def records(self) -> Iterator[ClosedCandleDeliveryRecord]:
        if not self.path.exists():
            return
        previous = 0
        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.endswith("\n"):
                    raise DeliveryJournalCorruption(
                        "partial delivery record at line %d" % line_number
                    )
                try:
                    value = json.loads(line)
                    record = ClosedCandleDeliveryRecord(**value)
                except (TypeError, ValueError, json.JSONDecodeError) as error:
                    raise DeliveryJournalCorruption(
                        "invalid delivery record at line %d" % line_number
                    ) from error
                if (
                    record.schema_version != SCHEMA_VERSION
                    or record.ordinal != previous + 1
                    or isinstance(record.observed_at, bool)
                    or not isinstance(record.observed_at, int)
                    or record.observed_at <= 0
                    or not record.symbol
                    or not record.resolution
                    or isinstance(record.candle_start_timestamp, bool)
                    or not isinstance(record.candle_start_timestamp, int)
                    or record.candle_start_timestamp <= 0
                    or not isinstance(record.dispatch_allowed, bool)
                    or not record.dispatch_reason
                    or record.callback_result not in CALLBACK_RESULTS
                    or (record.session_id is not None
                        and (not isinstance(record.session_id, str)
                             or not record.session_id.strip()))
                    or (not record.dispatch_allowed
                        and record.callback_result not in {"NOT_CALLED", "ERROR"})
                    or (record.dispatch_allowed
                        and record.callback_result == "NOT_CALLED")
                ):
                    raise DeliveryJournalCorruption(
                        "untrusted delivery record at line %d" % line_number
                    )
                previous = record.ordinal
                yield record

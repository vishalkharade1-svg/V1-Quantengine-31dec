"""Read-only offline replay of verified expiry-squeeze event journals.

The journal is copied to a private temporary snapshot, fully verified before
the first event is yielded, and replayed from that immutable snapshot. This
module has no network, broker, order, risk, or execution dependencies.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from .provider import NormalizedEventSource
from .recorder import (
    SCHEMA,
    _ALLOWED_EVENT_TYPES,
    _SESSION_ID,
    _ZERO_HASH,
    CorruptJournalError,
    RecorderError,
    _hash_event,
    _timestamp,
)


_MAX_REPLAY_BYTES = 50_000_000_000
_MAX_REPLAY_EVENTS = 20_000_000
_COPY_CHUNK_BYTES = 1024 * 1024


def _file_identity(stat: os.stat_result) -> tuple[int, int, int, int]:
    return (
        int(stat.st_dev), int(stat.st_ino), int(stat.st_size),
        int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
    )


def _decode_verified_line(raw_line: bytes, *, line_number: int,
                          session_id: str, expected_sequence: int,
                          previous_hash: str) -> tuple[dict[str, Any], str]:
    if not raw_line.endswith(b"\n"):
        raise CorruptJournalError(f"truncated journal line {line_number}")
    try:
        event = json.loads(raw_line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise CorruptJournalError(f"invalid JSON at line {line_number}") from None
    if not isinstance(event, dict):
        raise CorruptJournalError(f"event at line {line_number} is not an object")
    supplied_hash = event.pop("event_hash", None)
    if event.get("schema") != SCHEMA:
        raise CorruptJournalError(f"unsupported schema at line {line_number}")
    if event.get("session_id") != session_id:
        raise CorruptJournalError(f"session identity mismatch at line {line_number}")
    if event.get("sequence") != expected_sequence:
        raise CorruptJournalError(f"sequence discontinuity at line {line_number}")
    if event.get("event_type") not in _ALLOWED_EVENT_TYPES:
        raise CorruptJournalError(f"unsupported event type at line {line_number}")
    if event.get("previous_event_hash") != previous_hash:
        raise CorruptJournalError(f"hash-chain predecessor mismatch at line {line_number}")
    if not isinstance(event.get("instrument"), Mapping) or not event["instrument"]:
        raise CorruptJournalError(f"invalid instrument at line {line_number}")
    if not isinstance(event.get("payload"), Mapping):
        raise CorruptJournalError(f"invalid payload at line {line_number}")
    for field in ("exchange_timestamp_utc", "received_timestamp_utc"):
        try:
            if _timestamp(event.get(field), field) != event[field]:
                raise CorruptJournalError(f"non-canonical timestamp at line {line_number}")
        except RecorderError:
            raise CorruptJournalError(f"invalid timestamp at line {line_number}") from None
    try:
        actual_hash = _hash_event(event)
    except RecorderError:
        raise CorruptJournalError(f"invalid event value at line {line_number}") from None
    if supplied_hash != actual_hash:
        raise CorruptJournalError(f"event checksum mismatch at line {line_number}")
    return event, actual_hash


def _validate_snapshot(snapshot, session_id: str) -> tuple[int, str]:
    sequence = 0
    previous_hash = _ZERO_HASH
    snapshot.seek(0)
    for line_number, raw_line in enumerate(snapshot, 1):
        _, previous_hash = _decode_verified_line(
            raw_line,
            line_number=line_number,
            session_id=session_id,
            expected_sequence=sequence + 1,
            previous_hash=previous_hash,
        )
        sequence += 1
        if sequence > _MAX_REPLAY_EVENTS:
            raise RecorderError("journal exceeds replay event limit")
    return sequence, previous_hash


def iter_verified_journal_events(
    journal_path: str | Path, session_id: str,
) -> Iterator[dict[str, Any]]:
    """Yield events only after a complete, read-only journal verification.

    The source file is copied up to its initially observed size into a private
    temporary snapshot. If it changes during that copy, replay fails before
    yielding anything. The complete snapshot is then checked in one pass and
    yielded in a second pass, so a corrupt tail cannot expose a valid prefix.
    """
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise RecorderError("session_id must be a safe single identifier")
    path = Path(journal_path)
    if not path.is_file():
        raise RecorderError("journal does not exist or is not a regular file")
    try:
        with path.open("rb") as source, tempfile.TemporaryFile(mode="w+b") as snapshot:
            before = os.fstat(source.fileno())
            if before.st_size > _MAX_REPLAY_BYTES:
                raise RecorderError("journal exceeds replay byte limit")
            remaining = before.st_size
            while remaining:
                chunk = source.read(min(_COPY_CHUNK_BYTES, remaining))
                if not chunk:
                    raise CorruptJournalError("journal changed or ended during snapshot")
                snapshot.write(chunk)
                remaining -= len(chunk)
            after = os.fstat(source.fileno())
            if _file_identity(before) != _file_identity(after):
                raise CorruptJournalError("journal changed during replay snapshot")
            count, _ = _validate_snapshot(snapshot, session_id)
            snapshot.seek(0)
            for line_number in range(1, count + 1):
                raw_line = snapshot.readline()
                try:
                    event = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    # The private snapshot was already fully validated.
                    raise CorruptJournalError(
                        f"verified snapshot changed at line {line_number}"
                    ) from None
                if not isinstance(event, dict):
                    raise CorruptJournalError(
                        f"verified snapshot changed at line {line_number}"
                    )
                yield event
    except RecorderError:
        raise
    except OSError as exc:
        raise RecorderError(f"journal replay failed ({type(exc).__name__})") from None


class JournalReplaySource(NormalizedEventSource):
    """A provider-neutral normalized event source backed by a verified journal."""

    def __init__(self, journal_path: str | Path, session_id: str):
        if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
            raise RecorderError("session_id must be a safe single identifier")
        self.path = Path(journal_path)
        self.session_id = session_id

    def iter_events(self) -> Iterator[Mapping[str, Any]]:
        return iter_verified_journal_events(self.path, self.session_id)

    def prepare_causal_101_bar_window(
        self, instrument: Mapping[str, Any], *, decision_timestamp: str,
    ) -> dict[str, Any]:
        """Build one contract's four-minute history from a verified journal.

        Journal integrity is checked in full before filtering. Instrument
        matching is exact over the normalized identity mapping; no display
        symbol aliases or fuzzy contract selection are used.
        """
        if not isinstance(instrument, Mapping) or not instrument:
            raise RecorderError("instrument must be a non-empty identity mapping")
        try:
            identity = json.dumps(dict(instrument), sort_keys=True,
                                  separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            raise RecorderError("instrument identity must be strict JSON") from None
        selected = []
        for event in self.iter_events():
            if event.get("event_type") != "OPTION_CANDLE_1M":
                continue
            current = event.get("instrument")
            if not isinstance(current, Mapping):
                raise CorruptJournalError("verified option candle has no instrument identity")
            try:
                current_identity = json.dumps(dict(current), sort_keys=True,
                                              separators=(",", ":"), allow_nan=False)
            except (TypeError, ValueError):
                raise CorruptJournalError("verified option candle identity is invalid") from None
            if current_identity == identity:
                selected.append(event)
        from .aggregation import build_causal_101_bar_window

        return build_causal_101_bar_window(selected, decision_timestamp=decision_timestamp)

    def evaluate_instrument_candidate(
        self, instrument: Mapping[str, Any], *, decision_timestamp: str,
        research_config: Mapping[str, Any], bid=None, ask=None, index_bar=None,
    ) -> dict[str, Any]:
        """Return one configurable feature observation from verified journal data."""
        from .features import evaluate_expiry_squeeze_features

        prepared = self.prepare_causal_101_bar_window(
            instrument, decision_timestamp=decision_timestamp,
        )
        evaluation = evaluate_expiry_squeeze_features(
            prepared["window"], research_config, bid=bid, ask=ask,
            index_bar=index_bar,
        )
        evaluation["journal_session_id"] = self.session_id
        return evaluation

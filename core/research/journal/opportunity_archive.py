"""Content-addressed local storage for imported 9A opportunity journals.

The hash identifies imported bytes. It does not prove who created the records
or that their observations came from a particular exchange or candle cache.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from core.research.journal.research_repository import ResearchRepository

MAX_OPPORTUNITY_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_OPPORTUNITY_RECORDS = 100_000


class OpportunityArchiveError(ValueError):
    """An opportunity archive is invalid, ambiguous, or changed."""


def _strict_json(raw):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def constant(token):
        raise ValueError("non-finite JSON value: " + token)

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs,
                      parse_constant=constant)


def _validate_record(record, index):
    if not isinstance(record, dict):
        raise OpportunityArchiveError("opportunity record %d must be an object" % index)
    string_fields = ("canonical_id", "provenance", "exchange", "instrument_id",
                     "timeframe", "direction", "strategy", "setup_id",
                     "terminal_outcome")
    if any(not isinstance(record.get(name, ""), str) for name in string_fields):
        raise OpportunityArchiveError("opportunity record %d has invalid identity fields" % index)
    if any(not isinstance(record.get(name, {}), dict) for name in ("setup", "order", "trade")):
        raise OpportunityArchiveError("opportunity record %d has malformed lifecycle facts" % index)
    if not record.get("canonical_id") and not record.get("setup_id"):
        raise OpportunityArchiveError("opportunity record %d has no stable identity" % index)


class OpportunityArchiveStore:
    """Immutable content-addressed 9A journal artifacts under a fixed root."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe_file(path):
        try:
            if path.is_symlink():
                return False
            info = path.stat()
            if os.name == "nt" and getattr(info, "st_file_attributes", 0) & 0x400:
                return False
            return stat.S_ISREG(info.st_mode)
        except OSError:
            return False

    @staticmethod
    def _parse(raw):
        try:
            payload = _strict_json(raw)
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            raise OpportunityArchiveError("opportunity archive is not strict UTF-8 JSON") from exc
        if (not isinstance(payload, dict)
                or payload.get("schema") != ResearchRepository.SCHEMA
                or not isinstance(payload.get("records"), list)
                or not isinstance(payload.get("events"), list)):
            raise OpportunityArchiveError("opportunity archive schema is unsupported")
        records = payload["records"]
        if not 1 <= len(records) <= MAX_OPPORTUNITY_RECORDS:
            raise OpportunityArchiveError("opportunity record count is outside supported bounds")
        for index, record in enumerate(records, 1):
            _validate_record(record, index)
        try:
            repository = ResearchRepository.from_dict(payload)
        except (TypeError, ValueError, KeyError) as exc:
            raise OpportunityArchiveError("opportunity archive records are invalid") from exc
        recorded_identity = payload.get("content_identity")
        if recorded_identity is not None and recorded_identity != repository.content_identity():
            raise OpportunityArchiveError("opportunity archive content identity does not match")
        return payload, repository

    def import_json(self, text):
        if not isinstance(text, str):
            raise OpportunityArchiveError("opportunity archive JSON text is required")
        try:
            raw = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise OpportunityArchiveError("opportunity archive is not valid UTF-8") from exc
        if not raw or len(raw) > MAX_OPPORTUNITY_ARCHIVE_BYTES:
            raise OpportunityArchiveError("opportunity archive size is outside supported bounds")
        payload, repository = self._parse(raw)
        digest = hashlib.sha256(raw).hexdigest()
        target = self.root / (digest + ".json")
        if target.exists():
            if not self._safe_file(target) or target.read_bytes() != raw:
                raise OpportunityArchiveError("content-addressed opportunity file changed")
            already_present = True
        else:
            fd, temporary = tempfile.mkstemp(prefix="opportunity-", suffix=".tmp", dir=str(self.root))
            already_present = False
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, target)
                except FileExistsError:
                    if not self._safe_file(target) or target.read_bytes() != raw:
                        raise OpportunityArchiveError("content-addressed opportunity file changed")
                    already_present = True
            finally:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
        return self._metadata(digest, target, payload, repository, already_present)

    def read(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise OpportunityArchiveError("opportunity archive fingerprint is invalid")
        path = self.root / (digest + ".json")
        if not self._safe_file(path) or path.stat().st_size > MAX_OPPORTUNITY_ARCHIVE_BYTES:
            raise OpportunityArchiveError("opportunity archive is unavailable")
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise OpportunityArchiveError("opportunity archive is unavailable") from exc
        if hashlib.sha256(raw).hexdigest() != digest:
            raise OpportunityArchiveError("opportunity archive changed after import")
        payload, repository = self._parse(raw)
        return {"sha256": digest, "path": path, "payload": payload,
                "repository": repository, "records": repository.records}

    def catalog(self):
        result = []
        for path in sorted(self.root.glob("*.json"), key=lambda item: item.name):
            digest = path.stem
            if not re.fullmatch(r"[0-9a-f]{64}", digest) or not self._safe_file(path):
                continue
            try:
                loaded = self.read(digest)
            except OpportunityArchiveError:
                continue
            result.append(self._metadata(digest, path, loaded["payload"],
                                         loaded["repository"], True))
        return result

    @staticmethod
    def _metadata(digest, path, payload, repository, already_present):
        records = repository.records
        return {
            "sha256": digest,
            "name": path.name,
            "size_bytes": path.stat().st_size if path.exists() else None,
            "record_count": len(records),
            "event_count": len(repository.events),
            "instruments": sorted({item.instrument_id for item in records if item.instrument_id}),
            "timeframes": sorted({item.timeframe for item in records if item.timeframe}),
            "declared_provenance": dict(sorted({
                value: sum(str(item.provenance) == value for item in records)
                for value in {str(item.provenance) for item in records}
            }.items())),
            "declared_derivation": (dict(payload["derived_from"])
                                    if isinstance(payload.get("derived_from"), dict)
                                    else None),
            "status": "UNVERIFIED_IMPORTED_JOURNAL",
            "content_identity_present": isinstance(payload.get("content_identity"), str),
            "already_present": bool(already_present),
        }

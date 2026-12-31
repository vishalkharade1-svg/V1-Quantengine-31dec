"""
====================================================

QuantEngine -- Phase 17 dataset provenance manifest.

Research-only, deterministic, stdlib-only. One frozen
manifest per acquired dataset covering the mandated
provenance fields. The deterministic manifest_id covers
the CANONICAL subset only: the operational fetched_at
timestamp is recorded for operations but NEVER enters
the id or any research comparison.

Reuses the frozen 11G content_hash (sha256 over the
canonical JSON form) -- no new hashing system.
====================================================
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping

from research.phase11g.provenance.model import content_hash

# §13 mandated provenance fields (canonical, hashed).
CANONICAL_FIELDS = (
    "venue",
    "market",
    "instrument",
    "symbol",
    "timeframe",
    "acquisition_source",
    "acquisition_method",
    "requested_start",
    "requested_end",
    "actual_start",
    "actual_end",
    "row_count",
    "schema_version",
    "normalization_version",
    "dataset_hash",
    "acquisition_status",
)

# Closed acquisition-status vocabulary (gate words only).
ACQUISITION_STATUSES = (
    "COMPLETE",
    "PARTIAL",
    "EMPTY",
    "BLOCKED",
)

_TEXT_FIELDS = (
    "venue", "market", "instrument", "symbol", "timeframe",
    "acquisition_source", "acquisition_method", "schema_version",
    "normalization_version",
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _nonnegative_integer(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("%s must be a non-negative integer" % name)


def _validate_canonical_fields(values):
    for name in _TEXT_FIELDS:
        value = values[name]
        if not isinstance(value, str) or not value.strip():
            raise ValueError("%s must be a non-empty string" % name)
    for name in ("requested_start", "requested_end", "row_count"):
        _nonnegative_integer(name, values[name])
    if values["requested_end"] <= values["requested_start"]:
        raise ValueError("requested_end must be greater than requested_start")
    if not isinstance(values["dataset_hash"], str) or not _SHA256_RE.fullmatch(
            values["dataset_hash"]):
        raise ValueError("dataset_hash must be a lowercase SHA-256 hex digest")
    status = values["acquisition_status"]
    if status not in ACQUISITION_STATUSES:
        raise ValueError("unknown acquisition_status: %r" % status)

    actual_start, actual_end = values["actual_start"], values["actual_end"]
    if (actual_start is None) != (actual_end is None):
        raise ValueError("actual_start and actual_end must both be set or both be absent")
    if actual_start is not None:
        _nonnegative_integer("actual_start", actual_start)
        _nonnegative_integer("actual_end", actual_end)
        if actual_start > actual_end:
            raise ValueError("actual_start must not exceed actual_end")
        if actual_start < values["requested_start"] or actual_end > values["requested_end"]:
            raise ValueError("actual time bounds must lie within requested bounds")

    if values["row_count"] == 0 and actual_start is not None:
        raise ValueError("empty datasets must not declare actual time bounds")
    if values["row_count"] > 0 and actual_start is None:
        raise ValueError("non-empty datasets require actual time bounds")
    if status == "EMPTY" and values["row_count"] != 0:
        raise ValueError("EMPTY acquisition must have zero rows")
    if status == "COMPLETE" and values["row_count"] == 0:
        raise ValueError("COMPLETE acquisition must contain rows")


@dataclasses.dataclass(frozen=True)
class ProvenanceManifest:
    """Immutable provenance record for one dataset.

    fetched_at is operational metadata (wall-clock) and is
    EXCLUDED from canonical_dict()/manifest_id().
    """

    venue: str
    market: str
    instrument: str
    symbol: str
    timeframe: str
    acquisition_source: str
    acquisition_method: str
    requested_start: int
    requested_end: int
    actual_start: int | None
    actual_end: int | None
    row_count: int
    schema_version: str
    normalization_version: str
    dataset_hash: str
    acquisition_status: str
    fetched_at: str = ""

    def __post_init__(self):
        _validate_canonical_fields(self.canonical_dict())
        if not isinstance(self.fetched_at, str):
            raise ValueError("fetched_at must be a string")

    def canonical_dict(self):
        """Hash-covered subset: no wall-clock, no operations."""
        return {k: getattr(self, k) for k in CANONICAL_FIELDS}

    def manifest_id(self):
        return manifest_id(self.canonical_dict())


def manifest_id(canonical):
    """Deterministic sha256 over the canonical mapping."""
    if not isinstance(canonical, Mapping):
        raise TypeError("canonical provenance must be a mapping")
    unknown = set(canonical) - set(CANONICAL_FIELDS)
    if unknown:
        raise ValueError("non-canonical fields: %s" % sorted(unknown))
    missing = [k for k in CANONICAL_FIELDS if k not in canonical]
    if missing:
        raise ValueError("missing canonical fields: %s" % missing)
    normalized = dict(canonical)
    _validate_canonical_fields(normalized)
    return content_hash(normalized)

"""Strict field validation for the canonical research provenance manifest."""
from dataclasses import replace

import pytest

from core.research.acquisition.provenance import (
    ProvenanceManifest,
    manifest_id,
)


def _manifest(**overrides):
    values = {
        "venue": "DELTA",
        "market": "perpetual_futures",
        "instrument": "BTCUSDT",
        "symbol": "BTCUSDT",
        "timeframe": "1m",
        "acquisition_source": "fixture source",
        "acquisition_method": "fixture method",
        "requested_start": 100,
        "requested_end": 400,
        "actual_start": 160,
        "actual_end": 340,
        "row_count": 4,
        "schema_version": "ohlcv-v1",
        "normalization_version": "raw-v1",
        "dataset_hash": "a" * 64,
        "acquisition_status": "COMPLETE",
    }
    values.update(overrides)
    return ProvenanceManifest(**values)


@pytest.mark.parametrize("row_count", [True, 1.5, "4", -1])
def test_row_count_requires_nonnegative_integer(row_count):
    with pytest.raises(ValueError, match="row_count"):
        _manifest(row_count=row_count)


@pytest.mark.parametrize("dataset_hash", ["", "f" * 63, "G" * 64, 123])
def test_dataset_hash_requires_lowercase_sha256(dataset_hash):
    with pytest.raises(ValueError, match="dataset_hash"):
        _manifest(dataset_hash=dataset_hash)


@pytest.mark.parametrize(
    "overrides",
    [
        {"requested_end": 100},
        {"actual_start": None},
        {"actual_start": 350, "actual_end": 340},
        {"actual_start": 90},
        {"actual_end": 401},
        {"row_count": 0},
        {"acquisition_status": "EMPTY"},
        {"acquisition_status": "COMPLETE", "row_count": 0,
                          "actual_start": None, "actual_end": None},
    ],
)
def test_time_row_and_status_fields_must_be_consistent(overrides):
    with pytest.raises(ValueError):
        _manifest(**overrides)


@pytest.mark.parametrize("field", ["venue", "market", "symbol", "timeframe"])
def test_required_identity_text_must_be_nonempty(field):
    with pytest.raises(ValueError, match=field):
        _manifest(**{field: "  "})


def test_operational_fetch_time_is_typed_but_excluded_from_identity():
    manifest = _manifest(fetched_at="2026-11-21T00:00:00Z")
    with pytest.raises(ValueError, match="fetched_at"):
        replace(manifest, fetched_at=123)
    assert manifest_id(manifest.canonical_dict()) == _manifest().manifest_id()


def test_manifest_id_rejects_non_mapping_and_invalid_canonical_values():
    with pytest.raises(TypeError, match="mapping"):
        manifest_id([])
    canonical = _manifest().canonical_dict()
    canonical["row_count"] = True
    with pytest.raises(ValueError, match="row_count"):
        manifest_id(canonical)

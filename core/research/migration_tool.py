"""Non-destructive local->staging migration tooling (dry-run/export/verify).

Builds a manifest of persisted research state (files, byte counts,
SHA-256 fingerprints, record counts), exports copies to a staging
directory, and verifies staging copies against the manifest.
Source files are only ever read. Production cutover is out of scope
and requires explicit owner authorization.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

MIGRATION_SCHEMA = "quantengine.migration.manifest/v1"


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _count_json_records(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict):
        # Known QuantEngine state containers.
        for key in ("workflows", "sessions", "jobs"):
            if isinstance(data.get(key), (list, dict)):
                return len(data[key])
        return len(data)
    if isinstance(data, list):
        return len(data)
    return None


def _count_jsonl(path):
    count = 0
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    count += 1
    except OSError:
        return None
    return count


def build_manifest(sources):
    """sources: iterable of (kind, Path). Returns manifest dict (dry-run)."""
    files = []
    for kind, path in sources:
        p = Path(path)
        if not p.exists():
            files.append({"kind": kind, "path": str(p), "exists": False})
            continue
        entry = {
            "kind": kind,
            "path": str(p),
            "exists": True,
            "bytes": p.stat().st_size,
            "sha256": _sha256(p),
        }
        if p.suffix == ".json":
            entry["record_count"] = _count_json_records(p)
        elif p.suffix == ".jsonl":
            entry["record_count"] = _count_jsonl(p)
        files.append(entry)
    return {
        "schema": MIGRATION_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "DRY_RUN",
        "files": files,
        "total_files": sum(1 for f in files if f.get("exists")),
        "total_bytes": sum(f.get("bytes", 0) for f in files),
        "note": "Manifest only; no records moved. Production cutover requires owner authorization.",
    }


def export_staging(manifest, staging_dir, *, include_kinds=None):
    """Copy manifest files (selected kinds) into staging_dir; write manifest."""
    staging = Path(staging_dir)
    staging.mkdir(parents=True, exist_ok=True)
    copied = []
    for entry in manifest.get("files") or []:
        if not entry.get("exists"):
            continue
        if include_kinds is not None and entry["kind"] not in include_kinds:
            continue
        src = Path(entry["path"])
        dest = staging / entry["kind"] / src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append({"kind": entry["kind"], "name": src.name,
                       "bytes": dest.stat().st_size})
    manifest_copy = dict(manifest)
    manifest_copy["mode"] = "EXPORT"
    manifest_copy["exported_at"] = datetime.now(timezone.utc).isoformat()
    manifest_copy["copied"] = copied
    (staging / "manifest.json").write_text(
        json.dumps(manifest_copy, indent=1, sort_keys=True), encoding="utf-8")
    return {"staging_dir": str(staging), "copied": copied,
            "manifest": str(staging / "manifest.json")}


def verify_staging(staging_dir):
    """Recompute fingerprints/counts in staging vs its manifest."""
    staging = Path(staging_dir)
    manifest = json.loads((staging / "manifest.json").read_text(encoding="utf-8"))
    mismatches = []
    checked = 0
    copied_kinds = {(c["kind"], c["name"]) for c in manifest.get("copied") or []}
    for entry in manifest.get("files") or []:
        key = (entry["kind"], Path(entry["path"]).name)
        if key not in copied_kinds:
            continue
        dest = staging / entry["kind"] / Path(entry["path"]).name
        checked += 1
        if not dest.exists():
            mismatches.append({"kind": entry["kind"], "name": Path(entry["path"]).name,
                               "type": "MISSING_IN_STAGING"})
            continue
        if _sha256(dest) != entry.get("sha256"):
            mismatches.append({"kind": entry["kind"], "name": Path(entry["path"]).name,
                               "type": "SHA256_MISMATCH"})
        if dest.stat().st_size != entry.get("bytes"):
            mismatches.append({"kind": entry["kind"], "name": Path(entry["path"]).name,
                               "type": "SIZE_MISMATCH"})
    return {"ok": not mismatches, "checked_files": checked,
            "mismatches": mismatches,
            "schema": manifest.get("schema")}

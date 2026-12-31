"""Offline, non-secret backup and guarded restore for local PAPER state.

The archive contains PAPER lifecycle data, local diagnostic backtest history,
and non-secret next-launch market-data and starting-capital profiles.
Operator-auth data and the machine-bound exchange credential vault are
deliberately excluded.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
import tempfile
import threading
from urllib.parse import quote
import uuid
import zipfile


ARCHIVE_SCHEMA = "quantengine.local-state-backup.v1"
RESTORE_SCHEMA = "quantengine.local-state-restore.v1"
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024 * 1024
MAX_FILES = 100_000
_DB_SUFFIXES = {".db", ".sqlite", ".sqlite3"}
_TRANSIENT_SUFFIXES = {".tmp", ".wal", ".shm", ".lock"}
_FORBIDDEN_NAME_PARTS = ("credential", "secret", "token", "operator-auth")


class LocalPlatformArchiveError(ValueError):
    """The archive or destination cannot be handled without data loss."""


def restore_marker_path(local_app_data: str | Path) -> Path:
    return Path(local_app_data) / "QuantEngine" / "local-platform" / "restore-in-progress.json"


def assert_no_restore_in_progress(local_app_data: str | Path) -> None:
    """Block application startup while a multi-store restore is incomplete."""
    app_root = Path(local_app_data) / "QuantEngine"
    if _is_reparse(app_root):
        raise LocalPlatformArchiveError("local application-data directory may not be a reparse point")
    marker = restore_marker_path(local_app_data)
    if marker.exists():
        raise LocalPlatformArchiveError(
            "a local-state restore is incomplete; rerun scripts/local_platform_data.py restore "
            "with the same archive before starting QuantEngine"
        )


def _is_reparse(path: Path) -> bool:
    return (path.is_symlink() or
            (callable(getattr(path, "is_junction", None)) and path.is_junction()))


def _safe_parent(path: Path) -> None:
    current = path
    while current != current.parent:
        if current.exists() and _is_reparse(current):
            raise LocalPlatformArchiveError("reparse points are not allowed in local data paths")
        current = current.parent


@contextmanager
def _exclusive_platform_lock(app_root: Path):
    """Share the launcher's lock so backup/restore cannot race application startup."""
    directory = app_root / "local-platform"
    _safe_parent(app_root)
    if _is_reparse(app_root):
        raise LocalPlatformArchiveError("local application-data directory may not be a reparse point")
    directory.mkdir(parents=True, exist_ok=True)
    if _is_reparse(directory):
        raise LocalPlatformArchiveError("local platform state directory may not be a reparse point")
    lock_path = directory / "instance.lock"
    stream = lock_path.open("a+b")
    try:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as exc:
            raise LocalPlatformArchiveError(
                "QuantEngine is running; stop it before backing up or restoring local state"
            ) from exc
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        stream.close()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _sqlite_snapshot(source: Path, destination: Path) -> None:
    uri = source.resolve().as_uri() + "?mode=ro"
    src = dst = None
    try:
        src = sqlite3.connect(uri, uri=True, timeout=10)
        dst = sqlite3.connect(str(destination), timeout=10)
        src.backup(dst)
        result = dst.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise LocalPlatformArchiveError("SQLite backup failed integrity_check")
    except sqlite3.Error as exc:
        raise LocalPlatformArchiveError("a local SQLite database could not be backed up safely") from exc
    finally:
        if dst is not None:
            dst.close()
        if src is not None:
            src.close()


def _ignored_file(path: Path) -> bool:
    name = path.name.lower()
    if name.endswith(("-journal", "-wal", "-shm", ".tmp-")):
        return True
    if path.suffix.lower() in _TRANSIENT_SUFFIXES:
        return True
    return False


def _selected_sources(app_root: Path):
    roots = (
        ("paper-lifecycle", app_root / "paper-lifecycle"),
        ("research/backtests", app_root / "research" / "backtests"),
    )
    found = []
    for archive_root, source_root in roots:
        if not source_root.exists():
            continue
        if _is_reparse(source_root):
            raise LocalPlatformArchiveError("local data roots may not be reparse points")
        for path in sorted(source_root.rglob("*")):
            if _is_reparse(path):
                raise LocalPlatformArchiveError("reparse points are not allowed in backed-up data")
            if not path.is_file() or _ignored_file(path):
                continue
            relative = path.relative_to(source_root).as_posix()
            archive_name = archive_root + "/" + relative
            lowered = archive_name.lower()
            if any(part in lowered for part in _FORBIDDEN_NAME_PARTS):
                raise LocalPlatformArchiveError("a sensitive-looking file exists in an exportable data root")
            found.append((archive_name, path))

    profiles = (
        ("market-data-profile.json", "local-platform/market-data-profile.json"),
        ("paper-account-profile.json", "local-platform/paper-account-profile.json"),
    )
    for filename, archive_name in profiles:
        profile = app_root / "local-platform" / filename
        if _is_reparse(profile):
            raise LocalPlatformArchiveError("local platform profile is not a regular file")
        if not profile.exists():
            continue
        if not profile.is_file():
            raise LocalPlatformArchiveError("local platform profile is not a regular file")
        if filename == "paper-account-profile.json":
            try:
                from core.local_paper_account_profile import LocalPaperAccountProfileStore
                LocalPaperAccountProfileStore(profile).load()
            except Exception as exc:
                raise LocalPlatformArchiveError(
                    "saved PAPER account profile failed validation"
                ) from exc
        found.append((archive_name, profile))
    if len(found) > MAX_FILES:
        raise LocalPlatformArchiveError("too many local state files to archive")
    return found


def _copy_snapshot(source: Path, destination: Path) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in _DB_SUFFIXES:
        _sqlite_snapshot(source, destination)
        return "sqlite_snapshot"
    shutil.copyfile(source, destination)
    return "file_copy"


def create_backup(local_app_data: str | Path, archive_path: str | Path) -> dict:
    """Create a consistent per-store snapshot; refuses to overwrite an archive."""
    local_root_input = Path(local_app_data).expanduser()
    _safe_parent(local_root_input)
    if _is_reparse(local_root_input):
        raise LocalPlatformArchiveError("LOCALAPPDATA may not be a reparse point")
    app_root = local_root_input.resolve(strict=True) / "QuantEngine"
    output = Path(archive_path).expanduser().resolve(strict=False)
    if output.exists():
        raise LocalPlatformArchiveError("backup destination already exists; refusing to overwrite")
    _safe_parent(output.parent)
    try:
        output.relative_to(app_root.resolve(strict=False))
    except ValueError:
        pass
    else:
        raise LocalPlatformArchiveError("backup archive must be outside the QuantEngine data directory")
    output.parent.mkdir(parents=True, exist_ok=True)

    temp_dir = Path(tempfile.mkdtemp(prefix="quantengine-backup-", dir=str(output.parent)))
    temp_archive = temp_dir / "backup.zip"
    snapshot_dir = temp_dir / "snapshot"
    manifest_rows = []
    total_bytes = 0
    try:
        with _exclusive_platform_lock(app_root):
            if (app_root / "local-platform" / "restore-in-progress.json").exists():
                raise LocalPlatformArchiveError(
                    "a restore is incomplete; finish it before creating another backup"
                )
            for archive_name, source in _selected_sources(app_root):
                if source.stat().st_size > MAX_ARCHIVE_BYTES:
                    raise LocalPlatformArchiveError("local state exceeds the supported archive size limit")
                staged = snapshot_dir.joinpath(*PurePosixPath(archive_name).parts)
                kind = _copy_snapshot(source, staged)
                total_bytes += staged.stat().st_size
                if total_bytes > MAX_ARCHIVE_BYTES:
                    raise LocalPlatformArchiveError("local state exceeds the supported archive size limit")
                manifest_rows.append({
                    "path": archive_name,
                    "size": staged.stat().st_size,
                    "sha256": _sha256_file(staged),
                    "kind": kind,
                })

        manifest = {
            "schema": ARCHIVE_SCHEMA,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "files": manifest_rows,
            "excluded": [
                "operator-auth database and sessions; create a new local administrator on the destination laptop",
                "machine-bound encrypted exchange credential vault; re-enter credentials locally if separately authorized",
                "repository datasets and frozen research artifacts; these remain separate source evidence",
                "ephemeral process lock, instance record, and stop request",
            ],
            "consistency": "application stopped and local platform lock held; each SQLite file uses SQLite backup API; stores are not cross-database transactional",
        }
        with zipfile.ZipFile(temp_archive, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=6, allowZip64=True) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True,
                                                           separators=(",", ":")))
            for row in manifest_rows:
                archive.write(snapshot_dir.joinpath(*PurePosixPath(row["path"]).parts),
                              row["path"])
        if temp_archive.stat().st_size > MAX_ARCHIVE_BYTES:
            raise LocalPlatformArchiveError("compressed archive exceeds the supported size limit")
        try:
            os.link(temp_archive, output)
        except FileExistsError as exc:
            raise LocalPlatformArchiveError("backup destination appeared during creation; not overwritten") from exc
        except OSError as exc:
            raise LocalPlatformArchiveError("could not publish backup without overwrite") from exc
        return {
            "archive": str(output),
            "file_count": len(manifest_rows),
            "uncompressed_bytes": sum(row["size"] for row in manifest_rows),
            "archive_sha256": _sha256_file(output),
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _validate_member_name(name: str) -> None:
    if "\\" in name:
        raise LocalPlatformArchiveError("archive member path is malformed")
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise LocalPlatformArchiveError("archive member path escapes the restore destination")
    allowed = (name == "manifest.json"
               or name in {"local-platform/market-data-profile.json",
                           "local-platform/paper-account-profile.json"}
               or name.startswith("paper-lifecycle/")
               or name.startswith("research/backtests/"))
    if not allowed:
        raise LocalPlatformArchiveError("archive contains a path outside the local-state allowlist")
    if any(part in name.lower() for part in _FORBIDDEN_NAME_PARTS):
        raise LocalPlatformArchiveError("archive contains a sensitive-looking path")


def _read_manifest(archive: zipfile.ZipFile):
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise LocalPlatformArchiveError("archive contains duplicate member paths")
    if "manifest.json" not in names:
        raise LocalPlatformArchiveError("backup manifest is missing")
    try:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    except (ValueError, UnicodeError, zipfile.BadZipFile) as exc:
        raise LocalPlatformArchiveError("backup manifest is invalid") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != ARCHIVE_SCHEMA:
        raise LocalPlatformArchiveError("unsupported local-state backup schema")
    rows = manifest.get("files")
    if not isinstance(rows, list) or len(rows) > MAX_FILES:
        raise LocalPlatformArchiveError("backup file catalog is invalid")
    by_path = {}
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"path", "size", "sha256", "kind"}:
            raise LocalPlatformArchiveError("backup file entry is malformed")
        name, size, digest, kind = row["path"], row["size"], row["sha256"], row["kind"]
        if not isinstance(name, str):
            raise LocalPlatformArchiveError("backup file path is invalid")
        _validate_member_name(name)
        if name == "manifest.json" or name in by_path:
            raise LocalPlatformArchiveError("backup file catalog has duplicate or reserved path")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise LocalPlatformArchiveError("backup file size is invalid")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise LocalPlatformArchiveError("backup file digest is invalid")
        if kind not in {"file_copy", "sqlite_snapshot"}:
            raise LocalPlatformArchiveError("backup file kind is unsupported")
        by_path[name] = row
        total += size
    if total > MAX_ARCHIVE_BYTES:
        raise LocalPlatformArchiveError("backup expands beyond the supported size limit")
    if set(names) != {"manifest.json", *by_path}:
        raise LocalPlatformArchiveError("archive and manifest member lists do not agree")
    for info in archive.infolist():
        _validate_member_name(info.filename)
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise LocalPlatformArchiveError("archive symlink members are not accepted")
        if info.file_size > MAX_ARCHIVE_BYTES:
            raise LocalPlatformArchiveError("archive member exceeds size limit")
    return manifest, by_path


def _extract_verified(archive: zipfile.ZipFile, rows: dict, target: Path) -> None:
    for name, row in rows.items():
        destination = target.joinpath(*PurePosixPath(name).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        size = 0
        with archive.open(name, "r") as src, destination.open("xb") as dst:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                size += len(block)
                if size > row["size"] or size > MAX_ARCHIVE_BYTES:
                    raise LocalPlatformArchiveError("archive member expands beyond its declared size")
                digest.update(block)
                dst.write(block)
        if size != row["size"] or digest.hexdigest() != row["sha256"]:
            raise LocalPlatformArchiveError("backup member failed size or SHA-256 verification")
        if destination.suffix.lower() in _DB_SUFFIXES:
            db = None
            try:
                uri = destination.resolve().as_uri() + "?mode=ro"
                db = sqlite3.connect(uri, uri=True)
                result = db.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise LocalPlatformArchiveError("restored SQLite file failed integrity_check")
            except sqlite3.Error as exc:
                raise LocalPlatformArchiveError("restored SQLite file is invalid") from exc
            finally:
                if db is not None:
                    db.close()
        if name == "local-platform/market-data-profile.json":
            try:
                from core.local_market_data_profile import LocalMarketDataProfileStore
                LocalMarketDataProfileStore(destination).load()
            except Exception as exc:
                raise LocalPlatformArchiveError("saved market-data profile failed validation") from exc
        elif name == "local-platform/paper-account-profile.json":
            try:
                from core.local_paper_account_profile import LocalPaperAccountProfileStore
                LocalPaperAccountProfileStore(destination).load()
            except Exception as exc:
                raise LocalPlatformArchiveError("saved PAPER account profile failed validation") from exc


def verify_backup(archive_path: str | Path) -> dict:
    supplied = Path(archive_path).expanduser()
    if _is_reparse(supplied):
        raise LocalPlatformArchiveError("backup path may not be a reparse point")
    path = supplied.resolve(strict=True)
    if not path.is_file() or path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise LocalPlatformArchiveError("backup must be a regular file within size limits")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            manifest, rows = _read_manifest(archive)
            with tempfile.TemporaryDirectory(prefix="quantengine-verify-") as temp:
                _extract_verified(archive, rows, Path(temp))
    except zipfile.BadZipFile as exc:
        raise LocalPlatformArchiveError("backup archive is not a valid ZIP file") from exc
    return {
        "archive": str(path),
        "archive_sha256": _sha256_file(path),
        "created_at_utc": manifest.get("created_at_utc"),
        "file_count": len(rows),
        "uncompressed_bytes": sum(row["size"] for row in rows.values()),
        "excluded": manifest.get("excluded", []),
        "verified": True,
    }


def _group_rows(rows: dict):
    groups = {}
    for name, row in rows.items():
        if name.startswith("paper-lifecycle/"):
            group = "paper-lifecycle"
        elif name.startswith("research/backtests/"):
            group = "research/backtests"
        elif name in {
                "local-platform/market-data-profile.json",
                "local-platform/paper-account-profile.json"}:
            group = name
        else:
            raise LocalPlatformArchiveError("backup file has no restore destination")
        groups.setdefault(group, {})[name] = row
    return groups


def _matches_group(target: Path, group: str, rows: dict) -> bool:
    if group.endswith(".json"):
        row = next(iter(rows.values()))
        return target.is_file() and not _is_reparse(target) and target.stat().st_size == row["size"] and _sha256_file(target) == row["sha256"]
    if not target.is_dir() or _is_reparse(target):
        return False
    actual = {}
    for item in target.rglob("*"):
        if _is_reparse(item):
            return False
        if item.is_file():
            relative = item.relative_to(target).as_posix()
            actual[group + "/" + relative] = item
    if set(actual) != set(rows):
        return False
    return all(actual[name].stat().st_size == row["size"] and
               _sha256_file(actual[name]) == row["sha256"] for name, row in rows.items())


def restore_backup(local_app_data: str | Path, archive_path: str | Path) -> dict:
    """Restore only into absent or byte-identical destinations; never merge data."""
    local_root_input = Path(local_app_data).expanduser()
    _safe_parent(local_root_input)
    if _is_reparse(local_root_input):
        raise LocalPlatformArchiveError("LOCALAPPDATA may not be a reparse point")
    local_root = local_root_input.resolve(strict=True)
    app_root = local_root / "QuantEngine"
    supplied_archive = Path(archive_path).expanduser()
    if _is_reparse(supplied_archive):
        raise LocalPlatformArchiveError("backup path may not be a reparse point")
    archive_path = supplied_archive.resolve(strict=True)
    verified = verify_backup(archive_path)
    archive_digest = verified["archive_sha256"]
    marker_path = restore_marker_path(local_root)
    previous_stage_names = []
    with _exclusive_platform_lock(app_root):
        if _is_reparse(marker_path):
            raise LocalPlatformArchiveError("restore marker may not be a reparse point")
        if marker_path.exists():
            try:
                prior = json.loads(marker_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise LocalPlatformArchiveError("restore marker is unreadable; operator review is required") from exc
            if not isinstance(prior, dict) or prior.get("archive_sha256") != archive_digest:
                raise LocalPlatformArchiveError("a different restore is pending; preserve state and resolve it first")
            candidates = prior.get("staging_directories", [])
            if not isinstance(candidates, list):
                candidates = []
            legacy_candidate = prior.get("staging_directory")
            if isinstance(legacy_candidate, str):
                candidates.append(legacy_candidate)
            previous_stage_names = sorted({
                candidate for candidate in candidates
                if isinstance(candidate, str)
                and candidate.startswith(".restore-staging-")
                and candidate[17:].isalnum()
            })

        stage = app_root / (".restore-staging-" + uuid.uuid4().hex)
        stage.mkdir(parents=True, exist_ok=False)
        marker_written = False
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                manifest, rows = _read_manifest(archive)
                _extract_verified(archive, rows, stage)
            groups = _group_rows(rows)
            destinations = {
                "paper-lifecycle": app_root / "paper-lifecycle",
                "research/backtests": app_root / "research" / "backtests",
                "local-platform/market-data-profile.json": app_root / "local-platform" / "market-data-profile.json",
                "local-platform/paper-account-profile.json": app_root / "local-platform" / "paper-account-profile.json",
            }
            for group, group_rows in groups.items():
                target = destinations[group]
                _safe_parent(target.parent)
                if target.exists() and not _matches_group(target, group, group_rows):
                    raise LocalPlatformArchiveError(
                        "restore destination contains different data; it was not overwritten: " + group
                    )

            marker = {
                "schema": RESTORE_SCHEMA,
                "archive_sha256": archive_digest,
                "started_at_utc": datetime.now(timezone.utc).isoformat(),
                "targets": sorted(groups),
                "staging_directories": sorted(set(previous_stage_names + [stage.name])),
            }
            marker_tmp = marker_path.with_name(
                marker_path.name + "." + uuid.uuid4().hex + ".tmp"
            )
            try:
                with marker_tmp.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(json.dumps(marker, sort_keys=True))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(marker_tmp, marker_path)
            finally:
                try:
                    marker_tmp.unlink()
                except FileNotFoundError:
                    pass
            marker_written = True

            for group, group_rows in groups.items():
                target = destinations[group]
                if target.exists():
                    continue
                source = stage.joinpath(*PurePosixPath(group).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, target)

            for group, group_rows in groups.items():
                if not _matches_group(destinations[group], group, group_rows):
                    raise LocalPlatformArchiveError("restored state failed final verification: " + group)
            for stage_name in set(previous_stage_names + [stage.name]):
                previous_stage = app_root / stage_name
                if previous_stage.exists() and not _is_reparse(previous_stage):
                    shutil.rmtree(previous_stage)
            marker_path.unlink()
            return {"restored": True, "archive_sha256": archive_digest,
                    "file_count": verified["file_count"],
                    "restored_groups": sorted(groups)}
        except BaseException:
            if not marker_written:
                shutil.rmtree(stage, ignore_errors=True)
            # Once the marker is durable, leave it and all restored/staged data
            # intact. Startup stays blocked; rerunning with the same archive is
            # idempotent and can finish remaining stores.
            raise


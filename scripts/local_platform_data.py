"""Create, verify, and safely restore a local PAPER state archive."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core.local_platform_backup import (
    LocalPlatformArchiveError,
    create_backup,
    restore_backup,
    verify_backup,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Back up or restore non-secret QuantEngine local PAPER and research state",
    )
    parser.add_argument(
        "--local-app-data", type=Path,
        help="override LOCALAPPDATA for a separately prepared local data root",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("backup", help="create a non-overwriting offline archive")
    backup.add_argument("archive", type=Path)
    verify = commands.add_parser("verify", help="verify archive hashes and SQLite integrity")
    verify.add_argument("archive", type=Path)
    restore = commands.add_parser("restore", help="restore into absent or identical state paths")
    restore.add_argument("archive", type=Path)
    args = parser.parse_args(argv)

    local_app_data_value = (str(args.local_app_data) if args.local_app_data else
                            os.environ.get("LOCALAPPDATA", "").strip())
    if not local_app_data_value:
        parser.error("LOCALAPPDATA is required unless --local-app-data is supplied")
    local_app_data = Path(local_app_data_value)
    try:
        if args.command == "backup":
            result = create_backup(local_app_data, args.archive)
        elif args.command == "verify":
            result = verify_backup(args.archive)
        else:
            result = restore_backup(local_app_data, args.archive)
    except (LocalPlatformArchiveError, OSError) as exc:
        print("Local data operation refused: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


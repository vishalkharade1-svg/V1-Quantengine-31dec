"""Launch the existing QuantEngine application in local PAPER-only mode.

The launcher strips broker/control credentials from the child process before
importing the application, disables dotenv loading and remote control, and
stores the PAPER lifecycle database under the current user's LocalAppData.
It does not activate strategies or configure their risk/reward policy.
"""

from __future__ import annotations

import os
from pathlib import Path
import runpy
import sys


_REQUIRED_SOURCE_FILES = (
    "main.py",
    "config/settings.py",
    "core/runtime/paper_main.py",
    "core/monitoring/workstation_application_api.py",
)


def _validate_source_tree(repo_root: Path) -> None:
    """Fail with a useful message when run from an incomplete ZIP/export."""
    missing = [
        relative for relative in _REQUIRED_SOURCE_FILES
        if not (repo_root / relative).is_file()
    ]
    if missing:
        raise SystemExit(
            "This folder is not a complete QuantEngine source checkout: "
            f"{repo_root}. Missing required source files: {', '.join(missing)}. "
            "Open PowerShell in the full repository folder and run "
            ".\\start_quantengine.ps1."
        )


def _configure_local_workstation_auth(local_app_data: str, environ=None) -> bool:
    """Configure the browser workstation for the local PAPER runner.

    A local run should be usable without manually exporting the application
    API flag, operator database path, or Windows SID settings. The database
    itself is created by the existing authenticated API startup path.
    """
    env = os.environ if environ is None else environ
    enabled = env.get("PAPER_WORKSTATION_APP_API_ENABLED", "True").strip().lower() == "true"
    if enabled:
        default_db = Path(local_app_data) / "QuantEngine" / "operator-auth" / "operators.sqlite3"
        configured_db = str(env.get("PAPER_OPERATOR_AUTH_DB", "")).strip()
        env["PAPER_OPERATOR_AUTH_DB"] = configured_db or str(default_db)
        # This entrypoint is specifically a local PAPER process. Its
        # workstation auth therefore uses the current OS identity to protect
        # the local store and the browser to bootstrap the first admin.
        env["PAPER_LOCAL_DEVELOPMENT_AUTH"] = "True"
    else:
        env["PAPER_OPERATOR_AUTH_DB"] = ""
        env["PAPER_LOCAL_DEVELOPMENT_AUTH"] = "False"
    env["PAPER_WORKSTATION_APP_API_ENABLED"] = str(enabled)
    return enabled


def _main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    _validate_source_tree(repo_root)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app_data:
        raise SystemExit("LOCALAPPDATA is required for the local PAPER data directory")
    repo_text = str(repo_root)
    if repo_text not in sys.path:
        sys.path.insert(0, repo_text)
    from core.local_platform_backup import (
        LocalPlatformArchiveError,
        assert_no_restore_in_progress,
    )
    try:
        assert_no_restore_in_progress(local_app_data)
    except LocalPlatformArchiveError as exc:
        raise SystemExit("Local PAPER startup blocked: %s" % exc) from exc
    from core.local_market_data_profile import apply_local_market_data_profile
    from core.local_paper_account_profile import apply_local_paper_account_profile
    from core.local_platform_control import LocalPlatformControl
    try:
        market_data_profile = apply_local_market_data_profile(local_app_data, os.environ)
    except Exception as exc:
        raise SystemExit(
            "Saved local market-data profile is invalid or unavailable; "
            "review it through the authenticated dashboard or remove the "
            "profile file before restarting."
        ) from exc
    try:
        account_profile = apply_local_paper_account_profile(local_app_data, os.environ)
    except Exception as exc:
        raise SystemExit(
            "Saved local PAPER account profile is invalid or unavailable; "
            "startup is blocked to protect account state. Preserve the profile "
            "file and have it reviewed before retrying."
        ) from exc
    _configure_local_workstation_auth(local_app_data, os.environ)

    # Remove credential variables without reading or displaying their values.
    for name in (
        "DELTA_API_KEY",
        "DELTA_API_SECRET",
        "DELTA_INDIA_TESTNET_API_KEY",
        "DELTA_INDIA_TESTNET_API_SECRET",
        "QUANTENGINE_TESTNET_AUTH_PUBLIC_KEY",
        "CONTROL_API_TOKEN",
        "REMOTE_VIEW_TOKEN",
        "REMOTE_CONTROL_TOKEN",
        "REMOTE_EMERGENCY_TOKEN",
    ):
        os.environ.pop(name, None)

    os.environ.update({
        "PYTHON_DOTENV_DISABLED": "1",
        "EXECUTION_MODE": "PAPER",
        "PAPER_MODE": "True",
        "LIVE_MODE": "False",
        "ALLOW_LIVE": "False",
        "LIVE_EXECUTE": "False",
        "CONTROL_API_ENABLED": "False",
        "CONTROL_API_TOKEN": "",
        "REMOTE_GATEWAY_ENABLED": "False",
        "PAPER_LIFECYCLE_DIR": str(
            Path(local_app_data) / "QuantEngine" / "paper-lifecycle"
        ),
    })
    # A separate read-only monitoring token is supplied by the operator in
    # the launching shell. No credential value is logged or persisted here.
    os.environ["PAPER_MONITORING_ENABLED"] = str(
        bool(os.environ.get("PAPER_MONITORING_TOKEN", "").strip())
    )
    control = LocalPlatformControl(
        local_app_data, repo_root, interrupt_main=False,
    )
    from core.monitoring.service import register_local_stop_event
    register_local_stop_event(control.stop_event)

    if market_data_profile["transport"] == "DELTA_PUBLIC_REST":
        print(
            "PAPER market data: Delta public REST selected; connectivity and "
            "verified data availability are not yet established. Maximum age "
            "is %s seconds."
            % market_data_profile["max_age_seconds"]
        )
    elif market_data_profile["transport"] == "DELTA_INDIA_PUBLIC_SOCKET":
        print(
            "PAPER market data: Delta India public candle socket selected; "
            "each symbol requires a verified public capture. Maximum age is %s seconds."
            % market_data_profile["max_age_seconds"]
        )
    else:
        print("PAPER market data: verified candle transport disabled by local profile.")
    if account_profile["configured_instrument_ids"]:
        print("PAPER starting capital: explicit per-instrument seeds loaded for next account creation.")
    else:
        print("PAPER starting capital: not explicitly configured; new entries remain blocked until saved and restarted.")

    os.chdir(repo_root)
    # Running this launcher by filename puts ``scripts/`` on sys.path. Keep
    # the project root importable when main.py is executed through runpy.
    sys.argv = [str(repo_root / "main.py")]
    try:
        runpy.run_path(str(repo_root / "main.py"), run_name="__main__")
    except KeyboardInterrupt:
        print("QuantEngine local PAPER shutdown requested; stopping gracefully.")
    finally:
        register_local_stop_event(None)
        control.close()


if __name__ == "__main__":
    _main()

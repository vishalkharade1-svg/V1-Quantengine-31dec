"""Focused tests for explicit local-first administrator setup."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import core.monitoring.workstation_application_api as workstation_application_api
from core.monitoring.workstation_application_api import (
    API_PREFIX, WorkstationApplicationApiServer,
)
from core.paper_trading.operator_auth import PaperOperatorAuth
from unittest.mock import patch


def _auth_store(root: Path):
    path = root / "operator-auth.sqlite3"
    kwargs = {}
    if os.name == "nt":
        from core.paper_trading.operator_acl import (
            current_process_sid, provision_auth_directory,
        )
        sid = current_process_sid()
        directory = root / "operator-auth-protected"
        provision_auth_directory(directory, owner_sid=sid, allowed_sids=(sid,))
        path = directory / "operator-auth.sqlite3"
        kwargs = {"windows_owner_sid": sid, "windows_allowed_sids": (sid,)}
    return PaperOperatorAuth(path, **kwargs)


class TestLocalFirstRunSetup(unittest.TestCase):
    def test_startup_health_probe_uses_the_versioned_workstation_api_route(self):
        root = Path(__file__).resolve().parents[1]
        launcher = (root / "start_quantengine.ps1").read_text(encoding="utf-8")
        diagnostics = (root / "diagnose_quantengine.ps1").read_text(encoding="utf-8")

        expected = "http://127.0.0.1:8789%s/setup/status" % API_PREFIX

        self.assertIn(expected, launcher)
        self.assertIn(expected, diagnostics)
        self.assertIn("initial_admin_required", diagnostics)
        self.assertIn("first administrator required", diagnostics)
        self.assertIn("newer source files", launcher)
        self.assertIn("process was left untouched", launcher)
        self.assertIn("no second engine process was started", launcher)
        dashboard = (root / "core" / "monitoring" / "dashboard.html").read_text(
            encoding="utf-8"
        )
        self.assertIn('id="sourceFreshness"', dashboard)
        self.assertIn("function renderPreAuthFreshness", dashboard)
        self.assertIn("checkPreAuthFreshness();", dashboard)
        self.assertIn('id="localAdminRecoveryHelp"', dashboard)
        self.assertIn("python scripts/recover_local_paper_admin.py", dashboard)
        self.assertIn("adds a separate administrator", dashboard)
        self.assertIn("If the dashboard offers first-administrator setup, use that form instead.", dashboard)

    def test_runtime_freshness_inventory_matches_launcher_and_dashboard_api(self):
        root = Path(__file__).resolve().parents[1]
        launcher = (root / "start_quantengine.ps1").read_text(encoding="utf-8")
        diagnostics = (root / "diagnose_quantengine.ps1").read_text(encoding="utf-8")
        api = (root / "core" / "monitoring" / "workstation_application_api.py").read_text(
            encoding="utf-8"
        )

        def powershell_inventory(source):
            match = re.search(r"\$sourceFiles\s*=\s*@\((.*?)\n\s*\)", source, re.S)
            self.assertIsNotNone(match, "PowerShell runtime source inventory is missing")
            return {value.replace("\\", "/") for value in
                    re.findall(r"'([^']+)'", match.group(1))}

        api_match = re.search(r"source_files\s*=\s*\((.*?)\n\s*\)", api, re.S)
        self.assertIsNotNone(api_match, "dashboard API runtime source inventory is missing")
        api_inventory = set(re.findall(r'"([^\"]+)"', api_match.group(1)))
        expected = powershell_inventory(launcher)

        self.assertGreaterEqual(len(expected), 20)
        self.assertEqual(powershell_inventory(diagnostics), expected)
        self.assertEqual(api_inventory, expected)

    def test_operator_admin_entrypoint_imports_when_started_outside_repository(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "scripts" / "paper_operator_admin.py"
        with tempfile.TemporaryDirectory() as working_directory:
            result = subprocess.run(
                [sys.executable, "-B", str(script), "--help"],
                cwd=working_directory, capture_output=True, text=True,
                timeout=10, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Manage local PAPER operator accounts", result.stdout)

    def test_local_runner_reports_incomplete_export_before_importing_application(self):
        source_root = Path(__file__).resolve().parents[1]
        source_script = source_root / "scripts" / "run_local_paper.py"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = root / "scripts" / "run_local_paper.py"
            script.parent.mkdir(parents=True)
            script.write_text(source_script.read_text(encoding="utf-8"), encoding="utf-8")
            (root / "main.py").write_text(
                "from config.settings import settings\n", encoding="utf-8"
            )
            result = subprocess.run(
                [sys.executable, "-B", str(script)],
                cwd=temporary, capture_output=True, text=True,
                timeout=10, check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a complete QuantEngine source checkout", result.stderr)
        self.assertIn("config/settings.py", result.stderr)
        self.assertNotIn("ModuleNotFoundError", result.stderr)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.auth = _auth_store(Path(self.temp.name))
        self.origin = "http://127.0.0.1:8788"
        self.server = WorkstationApplicationApiServer(
            None, None, self.auth, port=0, ui_origin=self.origin,
            allow_initial_admin_setup=True,
        )
        self.server.serve_forever_threaded()

    def tearDown(self):
        self.server.shutdown()
        self.auth.close()
        self.temp.cleanup()

    def _request(self, route, *, method="GET", body=None):
        headers = {"Origin": self.origin}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            "http://127.0.0.1:%d%s%s" %
            (self.server.port, API_PREFIX, route),
            data=data, headers=headers, method=method,
        )
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def test_local_runner_defaults_to_browser_bootstrap_without_sid_setup(self):
        from scripts.run_local_paper import _configure_local_workstation_auth
        local_data = Path(self.temp.name) / "local-data"
        environ = {}

        enabled = _configure_local_workstation_auth(str(local_data), environ)

        self.assertTrue(enabled)
        self.assertEqual(environ["PAPER_WORKSTATION_APP_API_ENABLED"], "True")
        self.assertEqual(environ["PAPER_LOCAL_DEVELOPMENT_AUTH"], "True")
        self.assertEqual(
            Path(environ["PAPER_OPERATOR_AUTH_DB"]),
            local_data / "QuantEngine" / "operator-auth" / "operators.sqlite3",
        )
        self.assertNotIn("PAPER_OPERATOR_AUTH_OWNER_SID", environ)
        self.assertNotIn("PAPER_OPERATOR_AUTH_ALLOWED_SIDS", environ)

    def test_local_runner_can_explicitly_disable_authenticated_workstation(self):
        from scripts.run_local_paper import _configure_local_workstation_auth
        environ = {"PAPER_WORKSTATION_APP_API_ENABLED": "False",
                   "PAPER_OPERATOR_AUTH_DB": "old-path"}

        enabled = _configure_local_workstation_auth(self.temp.name, environ)

        self.assertFalse(enabled)
        self.assertEqual(environ["PAPER_WORKSTATION_APP_API_ENABLED"], "False")
        self.assertEqual(environ["PAPER_LOCAL_DEVELOPMENT_AUTH"], "False")
        self.assertEqual(environ["PAPER_OPERATOR_AUTH_DB"], "")

    def test_explicit_browser_bootstrap_is_one_time_and_then_login_works(self):
        with patch.object(workstation_application_api,
                          "_local_runtime_source_freshness",
                          return_value={"status": "RESTART_REQUIRED",
                                        "changed_files": ["main.py"]}):
            status, response = self._request("/setup/status")
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["initial_admin_required"], True)
        self.assertEqual(response["data"]["runtime_freshness"], {
            "status": "RESTART_REQUIRED", "changed_files": ["main.py"],
        })

        status, response = self._request(
            "/session/bootstrap", method="POST",
            body={"username": "local-admin", "password": "local-password-1234",
                  "confirm": True},
        )
        self.assertEqual(status, 201, response)
        self.assertEqual(response["data"]["admin_created"], True)

        status, response = self._request("/setup/status")
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["initial_admin_required"], False)

        status, response = self._request(
            "/session/bootstrap", method="POST",
            body={"username": "second-admin", "password": "local-password-5678",
                  "confirm": True},
        )
        self.assertEqual(status, 409, response)

        status, response = self._request(
            "/session/login", method="POST",
            body={"username": "local-admin", "password": "local-password-1234"},
        )
        self.assertEqual(status, 200)
        principal = self.auth.authenticate_session(response["data"]["session_token"])
        self.assertEqual(principal.role, "PAPER_ADMIN")

    def test_bootstrap_requires_explicit_confirmation_and_password_policy(self):
        status, _ = self._request(
            "/session/bootstrap", method="POST",
            body={"username": "local-admin", "password": "short", "confirm": False},
        )
        self.assertEqual(status, 400)
        self.assertTrue(self.auth.initial_admin_required())

    def test_first_run_routes_are_unavailable_outside_local_setup_mode(self):
        other = WorkstationApplicationApiServer(
            None, None, self.auth, port=0, ui_origin=self.origin,
        )
        other.serve_forever_threaded()
        try:
            request = Request(
                "http://127.0.0.1:%d%s/setup/status" %
                (other.port, API_PREFIX), headers={"Origin": self.origin},
            )
            with self.assertRaises(HTTPError) as caught:
                urlopen(request, timeout=3)
            self.assertEqual(caught.exception.code, 404)
        finally:
            other.shutdown()

    def test_local_development_startup_creates_profile_auth_store_without_sid_inputs(self):
        from config.settings import settings
        from core.monitoring.workstation_application_api import (
            start_from_settings, stop,
        )
        with tempfile.TemporaryDirectory() as local_data:
            db_path = Path(local_data) / "QuantEngine" / "operator-auth" / "operators.sqlite3"
            updates = {
                "PAPER_LOCAL_DEVELOPMENT_AUTH": True,
                "PAPER_WORKSTATION_APP_API_ENABLED": True,
                "PAPER_OPERATOR_AUTH_DB": str(db_path),
                "PAPER_OPERATOR_AUTH_OWNER_SID": "",
                "PAPER_OPERATOR_AUTH_ALLOWED_SIDS": "",
                "PAPER_WORKSTATION_APP_API_PORT": 0,
                "PAPER_MONITORING_PORT": 8788,
                "EXECUTION_MODE": "PAPER",
                "PAPER_MODE": True,
                "LIVE_MODE": False,
                "ALLOW_LIVE": False,
                "LIVE_EXECUTE": False,
            }
            with patch.dict(os.environ, {"LOCALAPPDATA": local_data}):
                with patch.multiple(settings, **updates):
                    with patch.object(settings, "LIVE_MODE", True):
                        with self.assertRaisesRegex(RuntimeError, "PAPER-only mode"):
                            start_from_settings(None, None)
                        self.assertFalse(db_path.parent.exists())
                    server = start_from_settings(None, None)
                    try:
                        self.assertTrue(server.running())
                        self.assertTrue(server.auth.initial_admin_required())
                        self.assertTrue(db_path.is_file())
                    finally:
                        stop(server)

    def test_local_platform_lock_rejects_a_second_process(self):
        from core.local_platform_control import LocalPlatformControl
        with tempfile.TemporaryDirectory() as local_data:
            root = Path(__file__).resolve().parents[1]
            control = LocalPlatformControl(local_data, root)
            try:
                record = json.loads(control.instance_path.read_text(encoding="utf-8"))
                self.assertEqual(record["pid"], os.getpid())
                child_code = (
                    "from core.local_platform_control import LocalPlatformControl, "
                    "LocalPlatformAlreadyRunning; import sys; "
                    "\ntry: LocalPlatformControl(sys.argv[1], sys.argv[2])"
                    "\nexcept LocalPlatformAlreadyRunning: print('LOCKED'); sys.exit(0)"
                    "\nelse: sys.exit(9)"
                )
                result = subprocess.run(
                    [sys.executable, "-B", "-c", child_code, local_data, str(root)],
                    cwd=str(root), capture_output=True, text=True, timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("LOCKED", result.stdout)
            finally:
                control.close()
            self.assertFalse(control.instance_path.exists())

    def test_nonce_stop_request_interrupts_main_and_runs_cleanup(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as local_data:
            child_code = '''
import sys, time
from core.local_platform_control import LocalPlatformControl
control = LocalPlatformControl(sys.argv[1], sys.argv[2])
try:
    print("READY", flush=True)
    while True:
        time.sleep(0.05)
except KeyboardInterrupt:
    print("GRACEFUL_STOP", flush=True)
finally:
    control.close()
'''
            child = subprocess.Popen(
                [sys.executable, "-B", "-c", child_code, local_data, str(root)],
                cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            )
            instance_path = Path(local_data) / "QuantEngine" / "local-platform" / "instance.json"
            try:
                deadline = time.monotonic() + 5
                while not instance_path.is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(instance_path.is_file(), "child did not publish its instance record")
                record = json.loads(instance_path.read_text(encoding="utf-8"))
                (instance_path.parent / "stop-request.json").write_text(
                    json.dumps({"nonce": record["nonce"]}), encoding="utf-8",
                )
                stdout, stderr = child.communicate(timeout=5)
                self.assertEqual(child.returncode, 0, stderr)
                self.assertIn("GRACEFUL_STOP", stdout)
                self.assertFalse(instance_path.exists())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_nonce_stop_request_drives_service_lifecycle_shutdown(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as local_data:
            child_code = '''
import json, sys, threading
from core.local_platform_control import LocalPlatformControl
from core.monitoring.service import block_until_stopped, register_local_stop_event
from core.runtime.lifecycle import STATE_RUNNING, STATE_STOPPED

class Lifecycle:
    def __init__(self):
        self.state = STATE_RUNNING
        self.event = threading.Event()
    def wait(self, timeout=None):
        self.event.wait(timeout=timeout)
        return self.state
    def stop(self):
        self.state = STATE_STOPPED
        self.event.set()

control = LocalPlatformControl(sys.argv[1], sys.argv[2], interrupt_main=False)
register_local_stop_event(control.stop_event)
lifecycle = Lifecycle()
try:
    print("READY", flush=True)
    block_until_stopped(lifecycle, None)
    print("SHUTDOWN_COMPLETE", flush=True)
finally:
    register_local_stop_event(None)
    control.close()
'''
            child = subprocess.Popen(
                [sys.executable, "-B", "-c", child_code, local_data, str(root)],
                cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            )
            instance_path = (
                Path(local_data) / "QuantEngine" / "local-platform" / "instance.json"
            )
            try:
                deadline = time.monotonic() + 8
                while not instance_path.is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(instance_path.is_file(), "child did not publish its instance record")
                record = json.loads(instance_path.read_text(encoding="utf-8"))
                stop_path = instance_path.parent / "stop-request.json"
                stop_path.write_text(
                    json.dumps({"nonce": record["nonce"]}), encoding="utf-8",
                )
                stdout, stderr = child.communicate(timeout=8)
                self.assertEqual(child.returncode, 0, stderr)
                self.assertIn("SHUTDOWN_COMPLETE", stdout)
                self.assertFalse(instance_path.exists())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()

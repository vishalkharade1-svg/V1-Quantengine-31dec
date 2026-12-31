from dataclasses import replace
from datetime import datetime, timedelta, timezone
import http.client
import json
import os
import threading

import pytest

from core.paper_trading.operator_auth import (
    LOCAL_ADMIN_RECOVERY_CONFIRMATION,
    ROLE_ADMIN,
    ROLE_RESOLVER,
    OperatorAuthError,
    OperatorPrincipal,
    PaperOperatorAuth,
)
from core.paper_trading.operator_acl import (
    OperatorAclError,
    current_process_sid,
    parse_sid_policy,
    provision_auth_directory,
)
from core.monitoring.api_server import ControlApiServer, _build_routes
from core.runtime.lifecycle import ControlCommandError


class Clock:
    def __init__(self):
        self.value = datetime(2026, 11, 26, tzinfo=timezone.utc)

    def __call__(self):
        return self.value


@pytest.fixture
def auth(tmp_path):
    db_path, acl_kwargs = _test_auth_path(tmp_path, "operator-auth.sqlite3")
    instance = PaperOperatorAuth(db_path, clock=Clock(), **acl_kwargs)
    yield instance
    instance.close()


def _test_auth_path(tmp_path, filename):
    if os.name != "nt":
        return tmp_path / filename, {}
    sid = current_process_sid()
    database_dir = tmp_path / ("protected-" + filename.replace(".", "-"))
    provision_auth_directory(database_dir, owner_sid=sid, allowed_sids=(sid,))
    return database_dir / filename, {
        "windows_owner_sid": sid,
        "windows_allowed_sids": (sid,),
    }


def _bootstrap(auth):
    operator_id = auth.bootstrap_first_admin("first-admin", "first-password-123")
    token, principal = auth.authenticate("FIRST-ADMIN", "first-password-123")
    assert principal.operator_id == operator_id
    return token, principal


def test_bootstrap_persists_scrypt_verifier_not_plaintext(auth):
    operator_id = auth.bootstrap_first_admin("admin", "an-adequate-password")
    row = auth._db.execute("SELECT * FROM operators WHERE operator_id=?", (operator_id,)).fetchone()
    assert row["role"] == ROLE_ADMIN
    assert row["scrypt_n"] == 1 << 15
    assert bytes(row["password_hash"]) != b"an-adequate-password"
    assert b"an-adequate-password" not in auth.path.read_bytes()
    assert len(bytes(row["password_salt"])) == 16
    assert auth.audit_events()[0]["event_type"] == "INITIAL_ADMIN_PROVISIONED"


def test_first_admin_bootstrap_is_one_time(auth):
    auth.bootstrap_first_admin("admin", "an-adequate-password")
    with pytest.raises(OperatorAuthError):
        auth.bootstrap_first_admin("other", "another-good-password")


def test_offline_recovery_adds_separate_admin_without_revoking_existing_sessions(auth):
    original_id = auth.bootstrap_first_admin("original-admin", "original-password-123")
    original_token, original_principal = auth.authenticate(
        "original-admin", "original-password-123"
    )

    recovered_id = auth._provision_local_recovery_admin(
        "recovery-admin", "recovery-password-456",
        confirmation=LOCAL_ADMIN_RECOVERY_CONFIRMATION,
    )

    assert recovered_id != original_id
    assert auth.authenticate_session(original_token).operator_id == original_id
    new_token, new_principal = auth.authenticate(
        "recovery-admin", "recovery-password-456"
    )
    assert new_token
    assert new_principal.operator_id == recovered_id
    assert new_principal.role == ROLE_ADMIN
    rows = auth._db.execute(
        "SELECT operator_id,role,active FROM operators ORDER BY operator_id"
    ).fetchall()
    assert len(rows) == 2
    event = next(
        item for item in auth.audit_events()
        if item["event_type"] == "LOCAL_ADMIN_RECOVERY_PROVISIONED"
    )
    assert event["operator_id"] is None
    assert json.loads(event["details_json"]) == {
        "source": "offline_local_console", "target_operator_id": recovered_id,
    }
    assert original_principal.operator_id == original_id


def test_offline_recovery_requires_confirmation_and_an_existing_active_admin(auth):
    with pytest.raises(OperatorAuthError, match="confirmation"):
        auth._provision_local_recovery_admin(
            "recovery-admin", "recovery-password-456", confirmation=""
        )
    with pytest.raises(OperatorAuthError, match="no active administrator"):
        auth._provision_local_recovery_admin(
            "recovery-admin", "recovery-password-456",
            confirmation=LOCAL_ADMIN_RECOVERY_CONFIRMATION,
        )
    assert auth._db.execute("SELECT count(*) FROM operators").fetchone()[0] == 0


def test_admin_can_provision_distinct_resolver_without_leaking_password(auth):
    _token, admin = _bootstrap(auth)
    operator_id = auth.provision_operator(
        admin, "resolver", "resolver-password-123", role=ROLE_RESOLVER
    )
    token, principal = auth.authenticate("resolver", "resolver-password-123")
    assert token
    assert principal.operator_id == operator_id
    assert principal.role == ROLE_RESOLVER
    assert auth.require(principal, ROLE_RESOLVER) is principal
    with pytest.raises(OperatorAuthError):
        auth.require(principal, ROLE_ADMIN)
    assert b"resolver-password-123" not in auth.path.read_bytes()


def test_invalid_login_is_generic_and_rate_limited(auth):
    auth.bootstrap_first_admin("admin", "an-adequate-password")
    for _ in range(5):
        with pytest.raises(OperatorAuthError, match="invalid credentials"):
            auth.authenticate("admin", "wrong-password-000")
    with pytest.raises(OperatorAuthError, match="try again later"):
        auth.authenticate("admin", "an-adequate-password")
    assert all("password" not in str(event).lower() for event in auth.audit_events())


def test_session_expires_and_logout_revokes(auth):
    _token, principal = _bootstrap(auth)
    token, short = auth.authenticate("first-admin", "first-password-123",
                                     lifetime=timedelta(seconds=10))
    assert auth.authenticate_session(token).operator_id == principal.operator_id
    auth.logout(short)
    with pytest.raises(OperatorAuthError):
        auth.authenticate_session(token)

    clock = auth._clock
    clock.value += timedelta(seconds=11)
    token2, _principal2 = auth.authenticate("first-admin", "first-password-123")
    clock.value += timedelta(minutes=16)
    with pytest.raises(OperatorAuthError, match="expired"):
        auth.authenticate_session(token2)


def test_forged_principal_and_caller_supplied_actor_are_not_authentication(auth):
    _token, admin = _bootstrap(auth)
    forged = replace(admin, operator_id="caller-supplied-admin")
    with pytest.raises(OperatorAuthError):
        auth.require(forged, ROLE_ADMIN)
    with pytest.raises(OperatorAuthError):
        auth.require("admin", ROLE_ADMIN)
    with pytest.raises(OperatorAuthError):
        auth.require(OperatorPrincipal("x", ROLE_ADMIN, "y", "z", b"forged"), ROLE_ADMIN)


def test_role_change_revokes_old_session_and_admin_lockout_is_blocked(auth):
    _token, admin = _bootstrap(auth)
    resolver_id = auth.provision_operator(admin, "resolver", "resolver-password-123")
    resolver_token, _resolver = auth.authenticate("resolver", "resolver-password-123")
    auth.set_operator_role(admin, resolver_id, ROLE_ADMIN)
    with pytest.raises(OperatorAuthError):
        auth.authenticate_session(resolver_token)
    auth.disable_operator(admin, resolver_id)
    with pytest.raises(OperatorAuthError, match="last active administrator"):
        auth.disable_operator(admin, admin.operator_id)


def test_password_reset_revokes_sessions_and_audit_contains_identity_only(auth):
    _token, admin = _bootstrap(auth)
    old_token, resolver = auth.authenticate("first-admin", "first-password-123")
    auth.reset_password(admin, resolver.operator_id, "replacement-password-456")
    with pytest.raises(OperatorAuthError):
        auth.authenticate_session(old_token)
    _new_token, new_principal = auth.authenticate("first-admin", "replacement-password-456")
    assert new_principal.operator_id == admin.operator_id
    events = auth.audit_events()
    assert {item["event_type"] for item in events} >= {
        "INITIAL_ADMIN_PROVISIONED", "LOGIN_SUCCEEDED", "OPERATOR_PASSWORD_RESET"
    }
    assert all("replacement-password-456" not in str(item) for item in events)


def test_invalid_password_lengths_and_roles_are_rejected(auth):
    with pytest.raises(ValueError):
        auth.bootstrap_first_admin("admin", "short")
    auth.bootstrap_first_admin("admin", "an-adequate-password")
    with pytest.raises(ValueError):
        auth.provision_operator(
            auth.authenticate("admin", "an-adequate-password")[1],
            "bad-role", "a-good-password-123", role="ADMIN"
        )


def test_local_paper_api_login_and_logout_use_authenticated_session(tmp_path):
    class Engine:
        runtimes = {}

    db_path, acl_kwargs = _test_auth_path(tmp_path, "api-auth.sqlite3")
    auth = PaperOperatorAuth(db_path, **acl_kwargs)
    try:
        operator_id = auth.bootstrap_first_admin("admin", "an-adequate-password")
        routes = _build_routes(Engine(), object(), auth)
        response = routes[("POST", "/paper-operator/login")](
            {"username": "admin", "password": "an-adequate-password"}
        )
        assert response["operator_id"] == operator_id
        assert response["role"] == ROLE_ADMIN
        assert response["session_token"]
        logout = routes[("POST", "/paper-operator/logout")](
            {"session_token": response["session_token"]}
        )
        assert logout == {"logged_out": True, "operator_id": operator_id}
        with pytest.raises(OperatorAuthError):
            auth.authenticate_session(response["session_token"])
        server = ControlApiServer(Engine(), object(), token="local-test-token")
        assert server.host == "127.0.0.1"
        with pytest.raises(ControlCommandError):
            server.routes[("POST", "/paper-operator/login")](
                {"username": "admin", "password": "an-adequate-password"}
            )
        server.shutdown()
    finally:
        auth.close()


def test_operator_login_endpoint_retains_local_control_api_gate(tmp_path):
    class Engine:
        runtimes = {}

    auth_db, acl_kwargs = _test_auth_path(tmp_path, "api-auth.sqlite3")
    auth = PaperOperatorAuth(auth_db, **acl_kwargs)
    auth.bootstrap_first_admin("admin", "an-adequate-password")
    auth.close()
    server = ControlApiServer(
        Engine(), object(), token="local-control-token",
        paper_operator_auth_db=auth_db,
        paper_operator_auth_owner_sid=acl_kwargs.get("windows_owner_sid", ""),
        paper_operator_auth_allowed_sids=acl_kwargs.get("windows_allowed_sids", ""),
    )
    httpd = server.construct()
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=3)
        body = json.dumps({"username": "admin", "password": "an-adequate-password"})
        conn.request("POST", "/paper-operator/login", body=body,
                     headers={"Content-Type": "application/json"})
        refused = conn.getresponse()
        assert refused.status == 401
        refused.read()
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=3)
        conn.request("POST", "/paper-operator/login", body=body, headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer local-control-token",
        })
        accepted = conn.getresponse()
        payload = json.loads(accepted.read().decode("utf-8"))
        assert accepted.status == 200
        assert payload["role"] == ROLE_ADMIN
        assert payload["session_token"]
        conn.close()
    finally:
        server.shutdown()
        thread.join(timeout=3)


def test_windows_acl_policy_rejects_broad_or_missing_sid_policy():
    if os.name != "nt":
        pytest.skip("Windows ACL integration is platform-specific")
    sid = current_process_sid()
    assert parse_sid_policy(sid, (sid,)) == (sid, (sid,))
    with pytest.raises(OperatorAclError):
        parse_sid_policy(sid, ("S-1-1-0", sid))


def test_windows_auth_database_opens_only_after_acl_verification(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows ACL integration is platform-specific")
    db_path, acl_kwargs = _test_auth_path(tmp_path, "windows-auth.sqlite3")
    auth = PaperOperatorAuth(db_path, **acl_kwargs)
    try:
        assert auth.path == db_path.resolve()
        assert auth.path.is_file()
    finally:
        auth.close()

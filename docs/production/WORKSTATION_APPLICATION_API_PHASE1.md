# Workstation Application API — Phase 1 Implementation Report

**Status: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

This report records the original read-only API implementation. The current
configuration-only strategy endpoint is documented in the 2026-11-30
addendum at the end of this report; no economic operation is authorized.

## Architecture

`core/monitoring/workstation_application_api.py` runs a separate
`ThreadingHTTPServer` bound to `127.0.0.1` (default port `8789`) under
`/api/workstation/v1/`. It is started by the existing PAPER monitoring service
only when `PAPER_WORKSTATION_APP_API_ENABLED=True`. It reuses
`PaperOperatorAuth` directly for account authentication, session creation,
session revalidation, expiry, revocation, lockout, and audit. It does not call
the legacy Control API, the remote gateway, or the economic PAPER lifecycle
facade.

The existing `GET /api/workstation` bearer-token monitor remains a separate
GET-only server on loopback. It did not gain POST, PUT, PATCH, or DELETE
routes. The dashboard shell remains served by that monitoring surface; its
data and login flows call the separate application API. The shell is data-free
before authentication.

## Authentication and role mapping

The dashboard posts username/password to
`POST /api/workstation/v1/session/login`. The existing auth authority returns
a random bearer session token only in that successful login response. The
browser keeps it in page memory, sends it in the `Authorization` header, and
clears it on sign out or reload. It is not placed in local or session storage.
Every protected request revalidates the session against the SQLite auth store.
Operator identity and source role are derived from that validated session;
caller-provided actor fields are rejected.

The central default-deny permission registry is in
`core/monitoring/workstation_permissions.py`:

| Existing authenticated role | Workstation role | Scope |
|---|---|---|
| `PAPER_RESOLVER` | `READ_ONLY_OPERATOR` | Workstation, system, market data, instruments, strategies, performance, risk, audit, operations, and capabilities reads. |
| `PAPER_ADMIN` | `RESOLVER_ADMIN` | The read-only scope above plus research archive, PAPER account/lifecycle, and security audit reads. |

No existing operator role maps to `RESEARCH_OPERATOR` or `PAPER_OPERATOR`.
Those logical roles and permissions exist in the registry, but cannot be
assigned through the existing auth schema. There is no automatic role
promotion, operator-supplied role, or admin fallback. Every unmapped source
role is denied.

All future economic permissions are absent from every role's grants and are
reported `DISABLED`: PAPER deposit, withdrawal, order submit/cancel, position
mutation, lifecycle resolution, credential management, and connection
activation. `live_order.submit` is permanently denied by this phase's
registry. No route implements any of these operations.

## API routes

Implemented:

- `POST /session/login` — only successful login response containing a raw session token.
- `POST /session/logout` — revokes the authenticated session.
- `GET /session` and `GET /permissions` — server-derived identity and grants.
- `GET /overview` — permission-filtered read-only workspace snapshot.
- `GET /status`, `/market-data`, `/instruments`, `/strategies`, `/research/archive`, `/performance`, `/risk`, `/paper/account`, `/paper/lifecycle`, `/audit`, `/operations`, `/capabilities`, and `/security` — read-only data sourced from the existing workstation mappers or the local auth audit store.

Unsupported paths and mutation methods fail closed. Responses carry API
version, correlation ID, response timestamp, PAPER environment, availability,
source, data timestamp, freshness, and verification metadata. Availability
does not imply health or completeness. Read-source failures return a generic
dependency error without stack traces or filesystem paths.

The research endpoint exposes the Research Lab's metadata-only archive
inventory. It does not expose artifact contents or claim experiment
registration, lineage, reproducibility, OOS independence, or a trading edge.

## Browser and local security

The app API validates the exact configured dashboard Origin on login/logout
and when an Origin header is supplied, validates its loopback Host, rejects
query parameters, rejects non-JSON and oversized/ambiguous request bodies,
and returns no CORS credential support. The dashboard uses the configured
API port injected into the static shell; the default dashboard origin is
`http://127.0.0.1:8788`. The API is not exposed through a tunnel, remote
gateway, or public interface.

Security audit events use the existing operator-auth audit table. Login
success/failure and logout are recorded by `PaperOperatorAuth`; the app API
adds allowlisted invalid-session, permission-denial, invalid-origin,
unsupported-method, invalid-request, and service-failure events. Unauthenticated
events have no operator attribution. Passwords and bearer tokens are not
included in audit details or request logs.

Transport is plain HTTP on IPv4 loopback. This is a local-only boundary, not
encrypted transport against a privileged process on the same laptop. Do not
change the binding to a LAN address or expose the server remotely.

## Launcher configuration

The app API is disabled by default. `scripts/run_local_paper.py` preserves
`PAPER_OPERATOR_AUTH_DB` only when
`PAPER_WORKSTATION_APP_API_ENABLED=True`; otherwise it continues to clear that
setting. Enabling requires an explicitly provisioned operator database and,
on Windows, the existing owner/allowed SID ACL configuration. No account or
default password is created by the launcher. See
`LOCAL_PAPER_LAPTOP_RUN_GUIDE.md` for the local provisioning steps.

## Verification

The focused workstation/API validation was rerun on 2026-11-29:

```text
python -B -m unittest tests.test_paper_workstation_readonly tests.test_workstation_application_api_phase1 -v
```

Result: 17 tests passed, 0 failed, exit code 0; unittest duration 23.828
seconds (command elapsed 24.567 seconds). Tests use
temporary SQLite stores and ephemeral loopback servers with dummy engine and
lifecycle objects. They verify unauthenticated denial, session identity,
permission mapping, role denial, permission-filtered snapshots, origin and
preflight checks, request validation, mutation rejection, auth audit behavior,
opt-in startup, monitoring GET-only behavior, and the dashboard's login and
permission-denied handling. They do not start the real QuantEngine runtime,
market feeds, exchange connections, browser, or broker.

The existing authentication and control-endpoint regression subset also ran:

```text
python -B -m unittest tests.test_api_server_9pf.TestAuthentication tests.test_api_server_9pf.TestControlEndpoints -v
```

Result: 11 tests passed, 0 failed, exit code 0; unittest duration 3.420
seconds (command elapsed 4.138 seconds). These tests use test doubles and do
not start the QuantEngine runtime or invoke a broker.

The pytest session guard in `tests/conftest.py` was inspected and not invoked:
the worktree is dirty and the existing manifest contains mismatches, so that
guard would restore files in the source checkout. Tests were run with
`unittest`, which does not load `conftest.py`.

## Remaining limitations

- There is no workstation role assignment UI or schema. `RESEARCH_OPERATOR` and `PAPER_OPERATOR` cannot yet be provisioned in the current auth database.
- The research API is archive metadata only; experiment execution and result validation remain unavailable.
- The PAPER account route is a read-only runtime view, not an authoritative virtual-capital ledger.
- The UI integration has source and dummy-server tests but was not visually inspected in an authenticated browser in this increment.
- Plain loopback HTTP does not provide TLS encryption. The API must remain local.
- No live, broker, order, capital, lifecycle-resolution, or shared-portfolio capability is enabled.

The existing build manifest was not modified. Strict verification ran with
`python scripts/generate_manifest.py --verify --strict` and returned exit code
1 with `MANIFEST_FAIL (14 problems)`: four uncovered new files and ten hash
mismatches on manifest-covered files. The manifest remains untouched because
the preservation instruction forbids rewriting it. Repository-wide
`git diff --check` reports whitespace errors in the extensively modified
worktree; scoped diff checking for files changed in this workstation increment
passed. Python AST parsing passed for nine changed Python files, and inline
JavaScript syntax validation passed for the dashboard script.

The pre-edit snapshot for this API increment is
`C:\Users\Admin\Projects\quantengine-phase1-api-preservation-20261129`.
It contains staged/unstaged patches and 245 path/hash entries. The source
repository remains on `codex/production-hardening-next` at
`501014b59ce2d325846eb751ea2d407a42f5a49f`. No strategy, policy, or runtime
configuration was activated or changed by these validation runs.

## Addendum — Strategy configuration-only API (2026-11-30)

The local authenticated application API now grants `strategies.configure`
only to the existing `PAPER_ADMIN` role, mapped to `RESOLVER_ADMIN`. The
capability is labelled `CONFIGURATION_ONLY` in the permission catalog and does
not grant any economic permission. `PAPER_RESOLVER` remains read-only.

Added routes:

- `GET /api/workstation/v1/strategies/configuration` returns a built-in
  registration preview and requires `strategies.configure`.
- `POST /api/workstation/v1/strategies/builtin/register` accepts an
  operator-entered semantic version and explicit confirmation. It only
  registers the built-in as `CONFIGURATION_REQUIRED` and requires verifiable
  runtime scope and no-open-trade evidence.
- `POST /api/workstation/v1/strategies/policy` accepts a stable strategy ID,
  integer denominator 1–20, current policy version, and explicit confirmation.
  It only accepts a strategy still in `CONFIGURATION_REQUIRED`; it refuses
  missing trade visibility, an open trade, or stale version. It never accepts
  a status or activation field.

The dashboard's Strategy Center presents registration and target selection as
separate explicit actions. It does not select a target for the legacy built-in
or expose a `PAPER_READY` transition. Configuration is persisted by the
existing `StrategyRegistryService` and `TradingPolicyManager` authorities,
with authenticated operator attribution and registry/policy audit records.
The legacy Control API remains disabled by the local launcher. No runtime
policy JSON was changed, no target was saved, and no strategy was activated in
implementing or testing this flow.

Fresh isolated validation ran in
`C:\Users\Admin\Projects\quantengine-strategy-configuration-validation-20261130-001500`.
Four new API tests and eight existing workstation API tests passed with
`python -B -m unittest tests.test_strategy_configuration_workstation_api tests.test_workstation_application_api_phase1 -v`
(12 passed; 40.940 seconds). Strategy registry and R:R policy regressions
passed with `python -B -m pytest --noconftest tests/test_strategy_registry_phase1b.py tests/test_strategy_rr_policy_m10.py -q`
(54 passed in 1.59 seconds). The pytest restoration guard was not invoked;
tests ran in the disposable copy with temporary policy and authentication
stores.

The strict manifest was refreshed through the canonical generator after this
addendum. These focused tests do not establish feed-to-fill operation,
strategy activation, trading readiness, profitability, or live-execution
safety.

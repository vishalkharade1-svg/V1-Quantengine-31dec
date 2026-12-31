# PAPER Lifecycle Compatibility Remediation

**Status: PARTIAL — focused compatibility regressions reconciled; full suite and local application run not performed.**

**Safety: PAPER / RESEARCH ONLY — LIVE NO-GO — NO EDGE ESTABLISHED.**

## Scope and repository state

This follow-up addresses the failing focused lifecycle group reported after
the PAPER lifecycle boundary implementation. Work was developed and tested in
the disposable checkout
`C:\Users\Admin\Projects\quantengine-paper-implementation-validation-20261127-200000`.
The source checkout remained at branch `codex/production-hardening-next`,
HEAD `501014b59ce2d325846eb751ea2d407a42f5a49f`.

No production source changes were needed for the failures reproduced in the
focused run. The maintained tests were updated where they relied on unsafe or
obsolete interfaces, and the synthetic fixtures were completed where the
opening-origin contract is under test.

## Failure classification and fixes

| Observed failure | Classification | Remediation |
|---|---|---|
| Runtime tests accessed `_db` through `PaperLifecycleStoreReadView` | Unsupported private API expectation | Read assertions through a separately opened SQLite `mode=ro` connection; close it explicitly. The public runtime view still does not expose the database handle. |
| Legacy boundary tests instantiated `PaperTradingEngine` without a lifecycle store | Intentional breaking change | Replace old execution expectations with assertions that no-store construction is refused. Supported lifecycle behavior remains covered by SQLite-backed PAPER runtime tests. |
| A test expected an old constructor error string | Incorrect test expectation | Match the current authoritative fenced-store refusal. |
| Synthetic filled Trade rows omitted opening-origin fields | Missing required fixture data | Supply valid identity, geometry, direction, quantity, costs, and timestamp before testing later tampering or closure. No historical data is backfilled. |
| Policy-update test created an unregistered order without IDs | Incorrect test setup | Add stable setup/order IDs and register the intent before exercising policy capture. |
| A repeated restore test passed the public detached engine view to an internal coordinator | Unsupported private API expectation | Exercise the coordinator with the runtime-owned engine object in the internal integration test. Public views remain detached. |
| A refusal test's second candle used an unregistered fake policy manager | Incorrect test setup | Keep the explicit test policy patched for both candle cycles. |

The first cleanup-only failures were caused by the read-only test connection
not being explicitly closed; the helper now closes the connection in `finally`.
This was a Windows temporary-directory file-lock issue, not a runtime-store
failure.

No test was changed to weaken registry ownership, required origin data, writer
fencing, lifecycle coordination, ambiguous-outcome handling, or the closed
engine guard.

## Focused verification

Command, run in the disposable checkout:

```text
python -m pytest tests/test_paper_operator_auth_phase1d.py tests/test_api_server_9pf.py tests/test_paper_runtime_h3_lifecycle.py tests/test_paper_policy_lifecycle_store.py tests/test_paper_lifecycle_writer_fencing_phase1d.py tests/test_paper_runtime_boundary_certification.py -q
```

Result: **111 passed, 6 subtests passed**. The session guard covered 2,822
files and reported no generated files, no restoration actions, and no
start-of-session problems. The canonical test suite was not run. The
application was not started. Broker, market-data acquisition, and deployment
were not exercised.

## Existing backend contracts for future dashboard work

These are source-inspected route contracts, not a claim that the dashboard is
currently enabled or that a capability has live data.

| Dashboard need | Existing route or source | Contract boundary |
|---|---|---|
| Engine health | `GET /health` | Lifecycle health plus timeframe/start state, runtime count, and subscription freshness summary. A fresh subscription state does not prove closed-candle admission. |
| Per-runtime PAPER status | `GET /runtimes` | Delegates to `RealTimeEngine.statuses()` for active symbol runtimes. Empty means no runtime status was returned. |
| Strategy registry and status | `GET /strategy-registry` | Returns definitions, version history, registry audit, and policy snapshot; includes `paper_execution_enabled: false`. Registration/status does not prove an active runtime is executing that strategy. |
| Risk policy | `GET /risk-policy` | Returns the policy manager snapshot. It is an authenticated API route. |
| Open positions | `GET /positions` | Per-symbol current trade and open-ledger snapshots. No closed-trade feed is provided here. |
| Orders/intents | `GET /orders` | Per-symbol `executed_intents` snapshots; this is not an exchange order history. |
| Rejections | No dedicated structured rejection route | `GET /errors` covers refresh scheduler and subscription errors, not the complete Paper lifecycle rejection ledger. Order intent snapshots may not provide a complete rejection audit. |
| Unresolved lifecycle records | No API route found | Store loading fails closed on unresolved records, but a dashboard cannot enumerate or resolve them through a supported route. |
| Operator authentication | `POST /paper-operator/login`, `POST /paper-operator/logout` | Routes exist only when auth is configured. Mutating control, risk, and registry operations require a persisted admin session as well as the API bearer authorization. There is no status endpoint that reveals whether auth is configured. |
| Data-feed health | `GET /health` (`data_feed`) and `GET /subscriptions` | Reports subscription state/freshness/errors; does not certify source authenticity, candle finality, or market-data provenance. |
| Capability inventory | No API route found | A dashboard capability inventory must not be represented as available until a backend contract is implemented. |

Every non-static API route requires a bearer token; the server binds to
`127.0.0.1`. The static dashboard shell, when registered, contains no data.
The local laptop launcher disables the control/API surfaces, so these routes
are not available through that launcher configuration.

### Proposed capability/status envelope for later approval

No endpoint is added here. A future authenticated endpoint may expose an
explicitly versioned envelope with evidence-based capability states such as
`AVAILABLE`, `NOT_CONFIGURED`, `NOT_EXPOSED`, `UNAVAILABLE`, and `UNKNOWN`.
Each entry should identify its source route and limitations. Until implemented,
unresolved-lifecycle visibility and a consolidated capability inventory must
remain `NOT_EXPOSED`; they must not be synthesized from unrelated health or
error data.

## Remaining limitations

- The full canonical suite remains unrun; focused passing results do not prove
  repository-wide compatibility.
- No live application startup or local laptop interaction was performed.
- No live route, broker, deployment, or market-data acquisition was exercised.
- OS-crash and power-loss durability remain **NOT ESTABLISHED**.
- The local launcher may wait for an authorized closed-candle source. Startup
  alone does not verify strategy execution.
- The existing strategy still requires an explicitly saved strategy-specific
  R:R selection; this task did not save a target or activate a strategy.
- The global `git diff --check` currently reports 7,196 whitespace
  diagnostics across the dirty worktree. Repeating the check with
  `core.autocrlf=false` against the preservation-snapshot files in the
  disposable checkout produced the same 7,196 diagnostics and exit code 2.
  The diagnostics are therefore present in the captured baseline; this
  follow-up added none. No broad line-ending normalization was performed.

No commit or push was made.

# Security and Release Readiness Audit

**Audit date:** 2026-11-20  
**Repository:** `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT`  
**Branch / audit HEAD:** `codex/production-hardening-next` / `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Starting and ending application-code SHA:** `501014b59ce2d325846eb751ea2d407a42f5a49f`  
**Classification:** PAPER / RESEARCH ONLY; LIVE NO-GO  
**Scope:** Milestone 1 read-only source and control audit. No application code, tests, execution controls, or preserved export were changed.

## Executive decision

The audited starting configuration is paper-first and the canonical paper runtime uses a dry-run paper adapter. The direct Delta order executor, Delta adapter, and production signed REST transport each require process-minted write authority, with live safety conditions checked before an order/cancel write. Negative tests exercise zero-write refusals. These are meaningful layered controls.

The source does **not** make live execution impossible in every configuration. `ExecutionMode` accepts `LIVE`; `LiveSafetyGate` can mint operator authority when mode is LIVE, `ALLOW_LIVE` and `LIVE_EXECUTE` are true, and credentials are present. Therefore this audit can establish a default posture and conditional gates, not an unconditional source-level LIVE lock. No such configuration was enabled or used during this audit.

Two release-significant gaps remain visible in source: the research minimum R:R is 6.0 in `config/risk_settings.py`, while the mutable monitoring risk-policy manager defaults to 1.0 and accepts policy values down to 1.0; and the historical Delta credential remains an external P0 until the owner independently confirms provider-side revocation or rotation. Windows capture persistence still correctly fails closed; the proposed Windows contract remains unadopted and no native backend was created.

**Release recommendation:** continue PAPER / RESEARCH ONLY. Do not authorize LIVE. Address the R:R policy mismatch and establish owner evidence for credential remediation before any release-readiness claim. The broader state-machine, recovery, research-validity, market-data coverage, and paper economics items below remain unverified or partial.

## Provenance and baseline controls

| Item | Evidence | Result |
|---|---|---|
| Remote | `git remote -v` | `https://github.com/vishalkharade1-svg/ORIGINAL-QUANTENGINE-30OCT.git` |
| Branch and exact HEAD | `git branch --show-current`; `git rev-parse HEAD` | `codex/production-hardening-next`; `501014b59ce2d325846eb751ea2d407a42f5a49f` |
| Working tree before this report | `git status --porcelain=v2` | Existing milestone state: modified `BUILD_MANIFEST.sha256`; untracked `docs/production/`. No staged changes. |
| Python | `python --version` | CPython 3.12.10 |
| Manifest before this report | `python scripts/generate_manifest.py --verify --strict` | `MANIFEST_PASS (0 problems)` |
| Current-tree secret scan | `python scripts/security/scan_secrets.py` | `SECRET_SCAN_PASS`; no secret values were printed. |
| History-aware secret scan | `python scripts/security/scan_secrets.py --check-history` | `SECRET_SCAN_PASS`; this does not establish provider-side revocation. |
| Exact-HEAD GitHub CI | GitHub check-runs REST response for this exact SHA | 8/8 completed successfully: `full-repository-suite`, `phase206`, `repository-secret-scan`, `focused-execution-safety`, Paper data gate Ubuntu/Windows, and Option-chain validation Ubuntu/Windows. These are CI checks, not a substitute for local full-suite result. |

### Full-suite baseline

Canonical command: `python -m pytest tests/ -q`. The clean worktree at the verified baseline SHA completed on Windows 10 Pro 22H2, build 19045, CPython 3.12.10 x64 with **5,334 passed, 43 failed, 67 skipped, 462 subtests passed, and 2 warnings** in 39m18s. Exit status was failure. Preserved output: `C:\Users\Admin\Projects\quantengine-baseline-logs\clean-baseline-full-suite.txt`.

All 43 failures are in `tests/test_phase206_historical_capture_pipeline.py` and `tests/test_phase207_durable_capture_resume.py`. They share the fail-closed platform error in `_open_capture_plan_directory`: this Python/Windows environment lacks `os.O_NOFOLLOW` or `os.O_DIRECTORY`. This does not demonstrate the POSIX implementation is defective; it demonstrates that these persistence tests cannot proceed on this Windows baseline. No skip or assertion change was made.

The prior documentation-branch run also had 18 repository-integrity failures while required reports and manifest changes were present. The separately recorded clean baseline isolates those as checkout/test-fixture state sensitivity; see `PROVENANCE_RESTORATION_BASELINE.md` for the exact names and evidence. Do not interpret the current exact-SHA green CI as erasing that local Windows result.

Focused control regression command:

```text
python -m pytest tests/test_live_block_11.py tests/test_phase193b_authority.py tests/test_api_server_9pf.py tests/test_monitoring_service_9pf.py -q
```

Result: **124 passed**, exit 0, 24.78s; snapshot guard reported 2,690 covered files, no start problems, and a pristine start tree.

## Security and release control matrix

Status labels: **VERIFIED** means the inspected implementation has direct focused test evidence for the stated property; **PARTIAL** means an important layer or scenario is covered but the full end-to-end/platform/recovery claim is not; **UNVERIFIED** means this audit did not establish it; **GAP** means source behavior conflicts with an explicit project requirement or release claim.

| Control | Expected behavior | Actual implementation | Test evidence | Status |
|---|---|---|---|---|
| Safe mode defaults and precedence | Default is paper/analyze; ambiguous or conflicting mode must fail closed. | `config/settings.py` defaults PAPER_MODE true, LIVE_MODE false, ALLOW_LIVE false, LIVE_EXECUTE false. `ExecutionMode.resolve` rejects conflicting flags and invalid overrides. Explicit `EXECUTION_MODE` is authoritative when valid. | `tests/test_live_block_11.py` covers mode resolution, conflicts, invalid/string flags, and paper refusal. | VERIFIED for defaults and parser behavior; not an unconditional LIVE prohibition. |
| Live write authorization | Every production order placement and cancellation must require current LIVE conditions and unforgeable scoped authority before transport. | `DeltaOrderExecutor.execute/cancel` checks `LiveSafetyGate`; `DeltaExchange.place_order/cancel_order` checks write token; production `DeltaSignedREST.post/delete` consumes token bound to host, method, endpoint, payload, and kind. | `test_live_block_11.py`, `test_phase193b_authority.py`, `test_order_executor.py`; focused subset above passed. | PARTIAL: strong inspected Delta path; complete enumeration of every adapter/alternate network writer was not proven. |
| Absolute LIVE-off status | This release must not be able to create production orders under any configuration. | LIVE is an explicit supported mode. `LiveSafetyGate.require` can arm when all explicit conditions, including credentials, pass; the write authority then permits scoped writes. | Tests prove both refusal with missing conditions and successful bounded arming behavior; see Phase193B authority tests. | GAP against an absolute “disabled at every layer” reading. Current environment was not armed; source is conditionally capable. Preserve LIVE NO-GO and require an explicit release-level decision before changing this architecture. |
| Paper/live separation | Canonical paper runtime must route only to paper adapter and make zero exchange writes. | `core/runtime/paper_main.py` describes and assembles `PaperRuntime` / `BrokerEngine(dry_run=True)` with paper execution. | `tests/test_live_block_11.py::test_paper_runtime_uses_paper_adapter_zero_live`, paper runtime boundary tests. | PARTIAL: canonical paper construction has focused evidence; no exhaustive whole-repository dynamic write census was run. |
| Exchange credential handling | Keep values out of reports/logs; do not use historical exposed credential; treat as compromised pending owner evidence. | Settings read values from environment. Safety diagnostics use presence only; API exception sanitizer redacts configured Delta key/secret and control token; transport signs requests. | Secret scans pass; `test_phase193b_authority.py` includes refusal logging not echoing credentials. | PARTIAL: scans only establish current/history scan result; provider revocation and every exception/log path are not proven. P0 remains open. |
| Monitoring API auth and bind | No data/control without bearer auth; bind loopback; empty token refuses startup. | `ControlApiServer` hardcodes `127.0.0.1`; request handler constant-time compares bearer token; `start_api` rejects enabled-with-empty-token. Only static `/dashboard` shell is public when registered. | `tests/test_api_server_9pf.py`, `tests/test_monitoring_service_9pf.py`; 124 focused tests passed. | VERIFIED for the inspected local server and exercised paths; remote gateway is separate and requires its own deploy configuration review. |
| Monitoring controls | Control actions should be paper-only and allowlisted; risk changes should preserve hard risk policy. | POST `/control` allows start/stop/restart/emergency_stop/pause/resume and calls `_assert_paper_capable`. Separate POST `/risk-policy` and `/risk-policy/reset` mutate persisted global/instrument policy; those handlers do not call `_assert_paper_capable`. Policy validator accepts min_rr >= 1.0. | API tests verify allowlisted control, reject LIVE control, and explicitly verify `min_rr=2.0` policy mutation succeeds; out-of-bound test only rejects below 1.0. | GAP/P1: mutable risk settings are outside the paper-only guard, and minimum differs from declared `config/risk_settings.py::MIN_RISK_REWARD = 6.0`. Verify intended scope and enforce one policy floor before claiming policy invariance. |
| Dashboard and preview route reachability | Only document routes reachable from actual entrypoint; data requires auth and modeled data must be labeled. | `scripts/paper_preview.py` passes `preview_routes(engine, transport)` as `extra_routes`; `main.py` calls `run_paper_with_monitoring(engine)` without preview routes. Thus `/preview`, `/candles`, `/evidence` are preview-script routes, not registered by normal `main.py` path. Preview marks PAPER_ONLY and provenance. `/dashboard` shell is data-free/public, data routes require bearer. | `tests/test_api_server_9pf.py`; script source inspection. No live server was started in this audit. | PARTIAL: preview path is wired via dedicated script; normal entrypoint does not expose those extra routes. Runtime reachability was source-traced, not exercised as a process. |
| Risk calculation and limits | Reject nonfinite/invalid data, preserve 6.0 minimum, enforce risk at execution boundary and maintain cost assumptions. | `config/risk_settings.py` declares `MIN_RISK_REWARD = 6.0`; order executor validates contracts/economics, and separate risk gates exist. The monitoring trading policy has a separate default/floor of 1.0. | Risk/execution focused tests exist; this audit’s focused command did not include the full risk math suite. API test proves mutable policy of 2.0 accepted. | GAP/P1 for R:R policy consistency; broader financial correctness, combined exposure, correlated exposure and all portfolio limits remain UNVERIFIED. |
| Market-data validation/freshness | Reject malformed, stale, future, duplicate/out-of-order observations; enabled gates must cover the entry decision path. | Validators and multiplexer detect malformed/stale/future and duplicate/gap cases. Realtime/PaperRuntime quality gate uses `market_data_max_age_seconds`; `None` leaves legacy behavior in some assembly paths. `gated_paper_entrypoints.py` makes age mandatory for wrapped paths. | Focused quality and phase tests exist, but not all entrypoints were executed or proven to require gate. | PARTIAL: mechanisms exist; universal enablement/decision-time coverage is not established. |
| Reconciliation and order lifecycle | Unknown, partial, late, duplicate, and conflicting events must never become false fills or authorize duplicate writes; restart must recover durable state. | Reconciliation, ledger and order-state modules exist. | Related tests exist in the repository. This audit did not independently map every transition or execute the full lifecycle matrix. | UNVERIFIED for complete lifecycle/restart coverage. Do not claim durable complete recovery. |
| Windows capture persistence | Preserve POSIX protections; on unsupported platforms fail closed; no insecure fallback. | `_open_capture_plan_directory` rejects missing no-follow/directory primitives. POSIX descriptor-relative protections remain unchanged. No Windows backend exists; proposed contract remains unadopted. | 43 Phase206/207 failures on Windows baseline share expected fail-closed platform rejection; Phase206/207 assertions were unchanged. See `WINDOWS_PLATFORM_CONTRACT_DECISION.md`. | VERIFIED fail-closed behavior; Windows persistence unsupported. P1 platform limitation, not resolved. |
| CI, dependency and release claims | Report exact-SHA checks; tests do not imply production readiness. | Eight exact-HEAD GitHub checks pass. Current local full suite is not green due the 43 Windows capture failures. README states not production/live ready. | Exact-SHA check-runs above; local baseline log above. | PARTIAL: exact CI green, local Windows full-suite red; no release certification. |

## Monitoring and startup route map

- Normal command path in `main.py` builds the paper engine and calls `run_paper_with_monitoring(engine)`.
- `core/monitoring/service.py` only starts the local API when `CONTROL_API_ENABLED`; when enabled it requires `CONTROL_API_TOKEN`. It binds the server to loopback through `ControlApiServer`.
- Normal built-in API paths include health, universe, subscriptions, runtimes, market, signals, positions, orders, account, risk, performance, and errors, plus control and risk-policy endpoints.
- The preview dashboard/data handlers are defined by `core/monitoring/preview_routes.py`, but registered only by `scripts/paper_preview.py`, which explicitly passes them as `extra_routes`. Do not infer that normal `main.py` serves `/preview`, `/candles`, or `/evidence`.
- `/dashboard` is a public static HTML shell exception. The shell contains no data; API data requests still require the bearer token. No API/server was started during this audit.
- Remote gateway is gated separately by `REMOTE_GATEWAY_ENABLED` and requires the local control API plus TLS and role-token configuration. Its deployed exposure, certificate lifecycle and operator role setup were not inspected end-to-end here.

## Priority defect and follow-up register

| Priority | Status | Defect / evidence | Smallest defensible next action | Acceptance evidence |
|---|---|---|---|---|
| P0 | OPEN — external | Historical Delta credential exposure. Current/history secret scans do not prove provider-side invalidation. | Account owner independently confirms provider-side rotation/revocation. Do not use or auto-rotate the credential. | Dated owner confirmation referencing provider-side action without reproducing secret values; keep LIVE NO-GO until received. |
| P1 | CONFIRMED GAP | R:R policy inconsistency: `config/risk_settings.py` sets `MIN_RISK_REWARD=6.0`; `core/risk/trading_policy.py` defaults/floors at 1.0; API accepts a lower-than-6 value (e.g. test-covered 2.0). | Reconcile authoritative minimum and scope first; then implement one enforced floor through manager, persisted override load, API and consuming decision paths. Do not alter strategy or reduce 6.0. | Tests for global/instrument policy, persisted legacy values, direct manager calls, API requests, and decision consumers all reject <6.0; valid >=6.0 passes; API auth and paper guard remain covered. |
| P1 | OPEN — security scope | `/risk-policy` mutation endpoints are not subject to `_assert_paper_capable`, unlike `/control`; API uses a process-global policy manager. | Determine whether policy mutation is intended only for paper process. If so, apply the same paper-capability check and verify all consumers/configurations. | Negative API tests with LIVE mode and non-dry-run runtime return refusal without changing persisted/in-memory policy. |
| P1 | CONFIRMED platform limitation | Phase206/207 capture directory code fails closed on Windows due unavailable POSIX flags; 43 local baseline failures. Windows proposal is not adopted; OS-crash namespace durability remains unproven. | Continue Windows fail-closed. Resolve durability guarantee and get explicit platform-contract decision before prototype or production code. | Supported platform contract, handle-relative race/reparse/ACL tests, process-crash and OS-crash durability evidence, unchanged POSIX suite. |
| P1 | OPEN — data gating coverage | Paper freshness gate is optional where `market_data_max_age_seconds=None`; gate mechanisms do not establish universal entrypoint coverage. | Inventory real startup assemblies and decide which paper paths must require quality configuration. | Integration tests prove invalid/stale/future/gapped input never reaches any decision/dispatch path in every supported entrypoint. |
| P1 | OPEN — order state and recovery | Complete duplicate/late/partial/unknown acknowledgement behavior and restart reconciliation was not established by this audit. | Map transition authorities and durable state; test all unresolved transitions before claiming restart recovery. | Deterministic state-machine matrix; restart during unknown/partial state; reconciliation mismatch halts new entries; no duplicate write. |
| P1 | OPEN — release baseline | Clean Windows full suite is 5,334 pass / 43 fail / 67 skip / 462 subtests; failures remain fail-closed Phase206/207. | Track platform limitation separately from repository integrity; retain exact output and do not mask failures. | Full suite successful on each explicitly supported platform, or explicit unsupported-platform contract and CI distinction without skipping tests. |
| P2 | OPEN — preview discoverability | Preview routes are reachable through `scripts/paper_preview.py`; ordinary `main.py` does not register them. | Document the dedicated startup and auth procedure, or plan deliberate route wiring after audit. | Clean-environment startup check confirms the documented routes, auth requirements, provenance labeling and shutdown. |
| P2 | OPEN — broad quantitative validation | This audit did not independently validate backtest causal alignment, cost assumptions, accounting, OOS evidence, portfolio correlation/exposure, or option analytics. | Continue phase-by-phase from the master development sequence; do not use existing code presence as proof. | Reproducible calculations, independent references, causal splits, actual-cost reporting and specific adversarial tests. |

## Secret and credential handling

`SECRET_SCAN_PASS` was observed for current tree and Git history. Neither scanner was asked to print matches, and this report contains no secret value or account identifier. A clean scan is repository hygiene evidence only. It is not evidence of credential rotation, revocation, or provider-side invalidation. The historical Delta credential remains compromised for decision purposes until the owner independently confirms revocation or rotation. No credential was used or rotated.

## Windows capture decision boundary

Windows persistence remains fail-closed. The existing POSIX implementation and assertions are preserved. The proposed narrow contract in `WINDOWS_PLATFORM_CONTRACT_DECISION.md` is **not adopted**. The independent review found OS-crash/power-loss durability of the directory entry unproven; therefore no isolated prototype or production implementation is justified yet. Do not claim Windows capture support or durable resume on Windows.

## Audit completion record

- Application behavior changed: **No**.
- Application code/tests changed: **No**.
- Credentials used/rotated: **No**.
- LIVE mode enabled or exchange write attempted: **No**.
- Windows capture backend implemented: **No**.
- Exact starting/ending code SHA: `501014b59ce2d325846eb751ea2d407a42f5a49f`.
- Remaining release posture: **PAPER / RESEARCH ONLY; LIVE NO-GO**.
- Next milestone recommendation: resolve the 6.0 risk-policy inconsistency and document/enforce whether policy mutation is PAPER-only, while leaving external P0 and Windows durability blockers open.

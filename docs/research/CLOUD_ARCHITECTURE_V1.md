# QuantEngine Cloud Deployment Architecture V1

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
**Status:** Implementation-ready configuration + local rehearsal verified.
**No cloud account was created, nothing was deployed, no paid infra touched.**
Production cutover remains owner-authorized only.

## Local architecture audit (actual, verified)

- **Frontend:** single static `core/monitoring/dashboard.html` (no build
  system, no framework), served by the backend; API base is the
  `__APP_API_PORT__` placeholder replaced at serve time.
- **Backend:** Python 3.12 stdlib HTTP servers
  (`workstation_application_api.py` 8789 + `paper_workstation.py` 8788),
  entrypoint `scripts/run_local_paper.py` → `main.py`.
- **Worker processes:** realtime PAPER runtime + research backtest
  workers + discovery scheduler + accumulation via live journals —
  all long-lived, in-process threads. **Cannot run in serverless
  functions.**
- **Persistence:** JSON/JSONL state under `%LOCALAPPDATA%\QuantEngine`
  (scheduler state, journals ~45 MB normalized, deliveries ~4 MB,
  accumulation sessions, backtest results ~13 MB/job), SQLite PAPER
  lifecycle stores (6 files), operator-auth SQLite. Datasets in
  `data/history` (repo-relative, ~17 MB).
- **Local assumptions:** Windows paths (`LOCALAPPDATA`), PowerShell
  launchers, interactive terminal, machine-awake, loopback ports,
  Windows SID ACL provisioning (skipped off-Windows by design).
- **Auth:** scrypt operator passwords, bearer session tokens (page
  memory), role permissions incl. `research.run` server-enforced;
  no built-in rate limiting (documented gap for public exposure).

## Recommended target architecture

```
Browser → Vercel (static dashboard, dist/index.html)
        → /api/workstation/v1/*  (vercel.json rewrite, $WORKER_API_ORIGIN)
        → Persistent worker (Fly.io Machine, region bom)
            ├─ canonical backend (8788 dashboard origin + 8789 API)
            ├─ market-data ingestion (Delta public REST, read-only)
            ├─ journals/sessions/scheduler (volume /data)
            └─ single-writer lease (worker_lease.py, owner+heartbeat)
Storage: worker volume for journals/state (single-writer);
object storage recommended for backups/exports (owner-provisioned).
PostgreSQL: NOT required for V1 (file stores are the existing
contract); revisit only if multi-writer access is ever needed.
```

### Provider comparison (persistent worker)

| Criterion | Fly.io (recommended) | Railway | Render | Linux VPS |
|---|---|---|---|---|
| Persistent process | YES (Machines, no sleep) | YES | YES (paid) | YES |
| Python/Docker | native Docker | Docker/railpack | Docker | manual |
| Restart recovery | machine restart + lease expiry | redeploy restarts | restarts | manual |
| Persistent storage | Volumes (single-writer friendly) | Volumes | Persistent disks (limited) | local disk |
| Region India-adjacent | bom (Mumbai) available* | limited | limited | choose DC |
| Ops burden | low | low | low | high (owner) |
| Baseline cost | ~US$2–6/mo machine + volume (UNVERIFIED at writing; confirm at signup) | ~US$5 hobby | ~US$7 starter | ~US$4–6 |

Vercel Daemons were not assumed (availability/pricing unverified for
this Python workload; serverless functions cannot host the collector).
Vercel serves only the static frontend + rewrites.

## Service boundary

Frontend talks only to `/api/workstation/v1/*` (authenticated,
existing contracts: health, coverage, accumulation, discovery,
backtests, AI operator, expiry-squeeze). Long-running work stays
job/workflow-based (no request waits for backtests). Worker control
(posts) requires `research.run` + confirm + audit, unchanged.

## Worker packaging (implemented)

- `Dockerfile` (repo root): python:3.12-slim, non-root user,
  requirements-pinned deps, HEALTHCHECK on setup/status.
- `deploy/worker/entrypoint.py`: acquires single-writer lease
  (`core/research/worker_lease.py`), heartbeats, supervises the
  canonical backend subprocess, forwards termination, releases the
  lease on exit; refuses start (exit 3) if lease held. (Replaced the
  initial bash entrypoint after audit found it unverifiable without
  bash locally; supervisor verified end-to-end with a fake server
  command in tests. Canonical server-in-container still unverified.)
- `deploy/worker/fly.toml`: bom region, /data volume, ports 8788/8789,
  PAPER-only env (live flags explicitly False).
- `.dockerignore`: excludes .env/secrets/caches/artifacts.
- **Not built this pass:** Docker unavailable in the dev environment
  (`docker: command not found`) — image build is staging-verifiable
  only. Linux auth path (no Windows SID) is coded but unverified
  on Linux; treat first staging boot as the verification gate.

## Migration tooling (implemented + rehearsed)

`core/research/migration_tool.py`: DRY_RUN manifest → EXPORT copies →
VERIFY sha256/counts. Rehearsal against real local stores:
4 files exported/verifed (accumulation sessions, scheduler state,
delivery journal, coverage inventory), strategy-library file absent
(recorded honestly as missing in manifest). Source untouched
(read-only). Staging copy: `%LOCALAPPDATA%\QuantEngine\migration-staging-rehearsal`.
No production import or cutover performed; local data remains canonical.

## Security posture for public exposure

Existing: scrypt auth, session tokens, role permissions, audit
actions, CORS origin handling, secret-free artifacts, LIVE flags
hard-disabled in cloud env template. Gaps to close before public
exposure (owner/staging tasks): rate limiting, secure-cookie session
transport review (current bearer-in-page-memory model), WAF/edge
controls, backup encryption verification, Fly volume backup policy,
secret-manager provisioning (no secrets in repo — env references only).

## Cost estimate (indicative, UNVERIFIED — confirm at signup)

- Vercel frontend: Hobby $0 / Pro ~$20/mo.
- Fly worker shared-cpu-1x 1GB: ~$2–6/mo + volume ~$0.15/GB-month
  + egress (research polling is modest).
- Object storage/backups: ~$0–5/mo at current journal sizes.
- Minimum viable: ~$5–10/mo; expected research usage: ~$10–25/mo.

## Container/Linux audit addendum (follow-up pass)

- `PaperOperatorAuth` is correctly platform-guarded: Windows SID/ACL
  verification runs only under `os.name == "nt"`; elsewhere it creates
  the parent directory and chmods the sqlite file `0o600`. No Linux
  crash path found by inspection; not yet executed on Linux.
- Workstation API SID provisioning is similarly `os.name == "nt"`
  gated; container env (`LOCALAPPDATA=/data`, auth DB under /data)
  satisfies `run_local_paper.py` requirements.
- `bash` is unavailable in the dev environment, so
  `deploy/worker/entrypoint.sh` syntax is **NOT_VERIFIED** locally;
  lease logic itself is unit-tested in Python. First staging boot
  must verify entrypoint execution.
- Accumulation growth check (same pass): +87..88 unique candles per
  symbol since the ACCUM-E2E-2 baseline with still-zero duplicates
  on the owner-operated instance.

## Owner decisions required before staging/production

1. Cloud account + credentials (Fly/Vercel) — never embedded in repo.
2. Paid infra authorization + budget cap.
3. Domain + WORKER_API_ORIGIN value for Vercel rewrites.
4. Backup retention/object-storage bucket.
5. Local→cloud collection ownership transfer (stop local collector,
   final reconciliation, export, staging import, verify, THEN activate
   cloud collector — never both).
6. Public-exposure security review sign-off (rate limiting etc.).

# AI Operator

**Safety state:** PAPER / RESEARCH ONLY — LIVE EXECUTION DISABLED — NO EDGE ESTABLISHED.
The AI Operator plans plain-English objectives into registered-tool
workflows over existing QuantEngine services, enforces permissions
server-side, verifies outcomes, and explains results. It has no shell,
credential, code-modification, or live-execution capability by
construction — those tools do not exist in the registry.

## Components (`core/ai_operator/`)

| Module | Role |
|---|---|
| `safety_policy.py` | Modes (OBSERVE / CONTROLLED_AUTONOMY / HUMAN_APPROVED_ENGINEERING), per-tool minimum mode, prohibited-objective scanning (live enablement, real orders, risk bypass, deletion, shell, secrets, instruction override) |
| `tool_registry.py` | Typed allowlisted tools over existing services: system/market health, candle integrity, dataset provenance, strategy list, risk rejections, research journal, job status, compare, report, run backtest, reproduce, cancel. Arguments validated; unknown keys rejected |
| `planner.py` | Deterministic rule-based NL → plan mapping (health, market-data investigation, strategies, reproducibility, failed jobs, daily report, backtest with dataset SHA). Unknown objectives are BLOCKED with guidance; no tools are invented. No LLM/provider required (safe degraded mode by design) |
| `workflow_manager.py` | Persisted workflow state (PLANNED→RUNNING→COMPLETED/FAILED/BLOCKED/NEEDS_APPROVAL/CANCELLED), per-step idempotent result cache, `$step.path` argument templating, bounded audit JSONL with secret redaction, restart recovery (RUNNING → FAILED `interrupted_by_restart`, never blindly resumed) |
| `operator.py` | Facade: submit → plan → permission-check each step → execute → verify → report. OBSERVE-mode state-changing steps stop at NEEDS_APPROVAL without executing |
| `report_generator.py` | Plain-English headline + checked/passed/failed/needs-attention summary |

## Modes

- **OBSERVE** (default): read-only tools only.
- **CONTROLLED_AUTONOMY**: additionally run/reproduce/cancel research jobs (existing service guards, queue limits and holdout controls still apply).
- **HUMAN_APPROVED_ENGINEERING**: recognised mode, but no registered tool performs code/config/permission changes at any mode; such requests are refused at planning (NEEDS_APPROVAL path exists in the state machine; engineering changes remain a human-reviewed process outside the operator).

## Market-data supervision

`inspect_market_data_health` reads the closed-candle delivery journal:
per-symbol last delivery age, estimated missing intervals in the
retained window, and duplicate-free timestamp checks, with a
HEALTHY/DEGRADED/UNAVAILABLE verdict and plain-English problems.
It never fabricates candles; gaps are reported, and recovery actions
are limited to existing service behaviour (transport re-baseline is
owned by the transport, not the operator).

## Research orchestration

Backtest/reproduce intents reuse StrategySpec validation, dataset
integrity checks, captured-policy snapshots, fingerprints and
reproduction verdicts from the Strategy Lab. The operator cannot
promote strategies, bypass holdout reservations, or alter risk rules.

## API

- `POST /research/ai/tasks` `{objective, mode?, confirm:true}` → 202 task (executed on a daemon worker thread)
- `GET /research/ai/tasks` / `GET /research/ai/tasks/{id}` — task list/detail with progress and report
- `POST /research/ai/tasks/cancel` `{task_id, confirm:true}`
- `GET /research/ai/status` — tool registry, task-state counts, pending approvals

All routes require the existing workstation auth (`research.read` /
local-admin `research.run`); POSTs are audited via `record_action`.

## Dashboard

AI Operator panel in the Research workspace: objective box, mode
select (Observe default), confirm checkbox, task list with state/
progress/report headline and per-task Cancel. Technical step results
remain available via the task API.

## Memory and audit

Bounded persisted state under the service state root (`ai-operator/`):
workflow snapshots (last 100) and append-only audit JSONL (folded at
4 MiB). Objectives and tool args are secret-redacted before storage;
memory never grants permissions.

## Verification evidence

- `tests/test_ai_operator.py` — **19 passed**: planner intents,
  prohibited-objective refusals, permission matrix, OBSERVE→NEEDS_APPROVAL,
  CONTROLLED backtest + idempotent re-execution, mid-run cancel,
  restart recovery, audit completeness + secret redaction, market-data
  stale/gap detection, API routes (202/task completion, 401).
- Regression batch (lab + diagnostic service + research API): **102 passed**;
  dashboard smokes **29/29**; full dashboard script `node --check` clean.
- Genuine E2E (temp script, not persisted): health objective COMPLETED
  against live journals (verdict DEGRADED with sleep-gap problems
  correctly reported); backtest objective on a Class A imported dataset
  COMPLETED with job stamped CLASS_A_POINT_IN_TIME_VERIFIED; live-trading
  injection objective BLOCKED by safety policy.

## Known limitations

- Rule-based planner (no LLM provider wired): paraphrases outside the
  intent vocabulary are BLOCKED with guidance rather than guessed.
- Authenticated live-browser E2E not driven (needs operator login).
- Progress is long-poll based (job progress endpoint), not push.
- Market-health gaps are estimated from the retained delivery journal
  window; symbols absent from the journal are reported UNAVAILABLE
  only when the journal itself is missing/empty.

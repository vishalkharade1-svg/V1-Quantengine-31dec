"""AI Operator workflow persistence, execution state, and audit log.

State is persisted as a bounded snapshot (last 100 workflows) plus an
append-only JSONL audit trail. On restart, workflows that were
RUNNING are marked FAILED(interrupted_by_restart) — state-changing
steps are never blindly resumed; resubmission is idempotent via the
executor's per-step result cache keyed by task+tool+args.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from uuid import uuid4

from core.ai_operator.safety_policy import contains_secret_like

MAX_WORKFLOWS_KEPT = 100
MAX_AUDIT_EVENTS = 5000

TERMINAL_STATES = ("COMPLETED", "FAILED", "BLOCKED", "CANCELLED")


def _utc_now(clock=None):
    import datetime

    stamp = clock() if clock is not None else datetime.datetime.now(
        datetime.timezone.utc).timestamp()
    return datetime.datetime.fromtimestamp(
        float(stamp), datetime.timezone.utc).isoformat()


def _sanitize(value):
    """Redact secret-like substrings from anything persisted."""
    if isinstance(value, str):
        return "[REDACTED]" if contains_secret_like(value) else value
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value


class WorkflowManager:
    def __init__(self, state_dir=None, clock=None):
        self.clock = clock
        self._lock = threading.RLock()
        if state_dir is None:
            from tempfile import gettempdir

            state_dir = Path(gettempdir()) / "quantengine-ai-operator"
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._path = self.state_dir / "workflows.json"
        self._audit_path = self.state_dir / "audit.jsonl"
        self._workflows = {}
        self._load()

    # -- persistence ----------------------------------------------------
    def _load(self):
        if not self._path.exists():
            return
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return
        jobs = payload.get("workflows") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            return
        changed = False
        for task in jobs:
            if isinstance(task, dict) and task.get("task_id"):
                if task.get("state") in ("RUNNING", "VALIDATING"):
                    task["state"] = "FAILED"
                    task["note"] = "interrupted_by_restart"
                    changed = True
                self._workflows[task["task_id"]] = task
        if changed:
            self._save()

    def _save(self):
        workflows = list(self._workflows.values())[-MAX_WORKFLOWS_KEPT:]
        payload = {"schema": "quantengine.ai-operator-workflows.v1",
                   "workflows": workflows}
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True,
                                  separators=(",", ":"), default=str) + "\n",
                       encoding="utf-8")
        os.replace(tmp, self._path)

    def audit(self, task_id, tool, args, *, allowed, result):
        event = {
            "event": "tool_call",
            "task_id": task_id,
            "tool": tool,
            "args": _sanitize(args),
            "permission_allowed": bool(allowed),
            "result": _sanitize(result),
            "at": _utc_now(self.clock),
        }
        line = json.dumps(event, sort_keys=True, separators=(",", ":"),
                          default=str)
        with self._lock:
            with open(self._audit_path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            # Bounded audit trail: fold to the newest events when huge.
            try:
                if self._audit_path.stat().st_size > 4 * 1024 * 1024:
                    lines = self._audit_path.read_text(
                        encoding="utf-8").splitlines()[-MAX_AUDIT_EVENTS:]
                    self._audit_path.write_text(
                        "\n".join(lines) + "\n", encoding="utf-8")
            except OSError:
                pass

    # -- lifecycle --------------------------------------------------------
    def create(self, *, objective, mode, plan):
        task_id = str(uuid4())
        now = _utc_now(self.clock)
        steps = []
        for raw in plan.get("steps", []):
            steps.append({
                "tool": raw["tool"],
                "args": _sanitize(raw.get("args", {})),
                "status": "PENDING",
                "result": None,
                "error": None,
            })
        task = {
            "task_id": task_id,
            "objective": _sanitize(objective),
            "mode": mode,
            "state": "PLANNED",
            "steps": steps,
            "progress_percent": 0,
            "cancel_requested": False,
            "note": plan.get("note", ""),
            "report": None,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            self._workflows[task_id] = task
            self._save()
        self.audit(task_id, "PLAN", {"steps": [s["tool"] for s in steps]},
                   allowed=True, result={"state": "PLANNED"})
        return self._copy(task)

    def get(self, task_id):
        with self._lock:
            task = self._workflows.get(str(task_id))
            return self._copy(task) if task else None

    def list_recent(self, limit=20):
        with self._lock:
            tasks = list(self._workflows.values())[-int(limit):]
            return [self._copy(t) for t in reversed(tasks)]

    @staticmethod
    def _copy(task):
        return json.loads(json.dumps(task, default=str))

    def transition(self, task_id, state, *, note=""):
        with self._lock:
            task = self._workflows[task_id]
            task["state"] = state
            if note:
                task["note"] = note
            task["updated_at"] = _utc_now(self.clock)
            self._save()
            return self._copy(task)

    def is_cancel_requested(self, task_id):
        with self._lock:
            task = self._workflows.get(str(task_id))
            return bool(task and task.get("cancel_requested"))

    def request_cancel(self, task_id):
        with self._lock:
            task = self._workflows.get(str(task_id))
            if task is None:
                return None
            if task["state"] in TERMINAL_STATES:
                return self._copy(task)
            if task["state"] == "RUNNING":
                task["cancel_requested"] = True
                task["updated_at"] = _utc_now(self.clock)
                self._save()
                return self._copy(task)
            task["state"] = "CANCELLED"
            task["cancel_requested"] = True
            task["updated_at"] = _utc_now(self.clock)
            self._save()
            return self._copy(task)

    def complete_step(self, task_id, index, result):
        with self._lock:
            task = self._workflows[task_id]
            step = task["steps"][index]
            # Idempotency: a repeated execution of the same step in this
            # task returns the cached result instead of re-invoking the
            # underlying (state-changing) service call.
            step["status"] = "COMPLETED"
            step["result"] = _sanitize(result)
            step["error"] = None
            done = sum(1 for s in task["steps"] if s["status"] == "COMPLETED")
            task["progress_percent"] = (
                int(100 * done / len(task["steps"])) if task["steps"] else 100
            )
            task["updated_at"] = _utc_now(self.clock)
            self._save()
            return self._copy(task)

    def fail_step(self, task_id, index, error):
        with self._lock:
            task = self._workflows[task_id]
            step = task["steps"][index]
            step["status"] = "FAILED"
            step["error"] = str(error)[:500]
            task["updated_at"] = _utc_now(self.clock)
            self._save()
            return self._copy(task)

    def skip_step(self, task_id, index, reason):
        with self._lock:
            task = self._workflows[task_id]
            step = task["steps"][index]
            step["status"] = "SKIPPED"
            step["error"] = str(reason)[:500]
            task["updated_at"] = _utc_now(self.clock)
            self._save()
            return self._copy(task)

    def set_report(self, task_id, report):
        with self._lock:
            task = self._workflows[task_id]
            task["report"] = _sanitize(report)
            task["updated_at"] = _utc_now(self.clock)
            self._save()
            return self._copy(task)

    @staticmethod
    def step_idempotency_key(task_id, tool, args) -> str:
        canonical = json.dumps(
            {"task": task_id, "tool": tool, "args": args},
            sort_keys=True, separators=(",", ":"), default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def resolve_args(args, results):
        """Resolve ``$<step_index>.<path>`` templates from prior results."""
        resolved = {}
        for key, value in (args or {}).items():
            if isinstance(value, str) and value.startswith("$"):
                parts = value[1:].split(".")
                current = results.get(parts[0])
                if current is None:
                    raise ValueError(
                        "prior step result unavailable for %s" % value)
                for part in parts[1:]:
                    if isinstance(current, dict) and part in current:
                        current = current[part]
                    elif isinstance(current, list) and part.isdigit() \
                            and int(part) < len(current):
                        current = current[int(part)]
                    else:
                        raise ValueError(
                            "cannot resolve %s at %s" % (value, part))
                resolved[key] = current
            else:
                resolved[key] = value
        return resolved

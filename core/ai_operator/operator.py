"""AI Operator facade: submit plain-English objectives, execute safely."""
from __future__ import annotations

import threading

from core.ai_operator.planner import parse_objective
from core.ai_operator.report_generator import build_report
from core.ai_operator.safety_policy import (
    MODE_OBSERVE, SafetyRefusal, normalize_mode, scan_objective,
)
from core.ai_operator.tool_registry import ToolContext, default_registry
from core.ai_operator.workflow_manager import WorkflowManager


class AIOperator:
    """Coordinates registered QuantEngine services behind safety policy.

    Execution is synchronous per task (callers may run it on a worker
    thread); every step is permission-checked, argument-validated,
    audited, and verified. The operator never claims success without
    the tool's returned result.
    """

    def __init__(self, *, backtest_service=None, state_dir=None,
                 deliveries_journal=None, normalized_journal=None,
                 clock=None, discovery_scheduler=None):
        self.backtest_service = backtest_service
        self.discovery_scheduler = discovery_scheduler
        self.deliveries_journal = deliveries_journal
        self.normalized_journal = normalized_journal
        self.clock = clock
        self.manager = WorkflowManager(state_dir)
        self.registry = default_registry()
        self._exec_lock = threading.Lock()

    # -- submission -----------------------------------------------------
    def submit_objective(self, objective, mode=MODE_OBSERVE):
        mode = normalize_mode(mode)
        plan = parse_objective(objective)
        task = self.manager.create(objective=objective, mode=mode, plan=plan)
        if plan.get("blocked_reasons"):
            task = self.manager.transition(
                task["task_id"], "BLOCKED",
                note="; ".join(plan["blocked_reasons"]),
            )
            return task
        return task

    def execute(self, task_id):
        with self._exec_lock:
            return self._execute_locked(task_id)

    def _execute_locked(self, task_id):
        task = self.manager.get(task_id)
        if task is None:
            raise SafetyRefusal("task was not found")
        if task["state"] in ("COMPLETED", "FAILED", "BLOCKED", "CANCELLED"):
            return task
        mode = task["mode"]
        context = ToolContext(
            backtest_service=self.backtest_service,
            discovery_scheduler=self.discovery_scheduler,
            deliveries_journal=self.deliveries_journal,
            normalized_journal=self.normalized_journal,
            clock=self.clock,
            task_id=task_id,
        )
        task = self.manager.transition(task_id, "RUNNING")
        results = {}
        for index, step in enumerate(task["steps"]):
            if self.manager.is_cancel_requested(task_id):
                return self.manager.transition(task_id, "CANCELLED")
            tool = step["tool"]
            spec = self.registry.get(tool)
            if spec is None:
                task = self.manager.fail_step(
                    task_id, index, "tool is not registered: %s" % tool)
                continue
            from core.ai_operator.safety_policy import check_permission

            allowed, reason = check_permission(tool, mode)
            if not allowed:
                task = self.manager.transition(
                    task_id, "NEEDS_APPROVAL", note=reason)
                self.manager.audit(task_id, tool, step.get("args", {}),
                                   allowed=False, result={"reason": reason})
                return task
            try:
                # Idempotency: a step already completed in this task is
                # never re-invoked (state-changing tools included).
                existing = task["steps"][index]
                if existing.get("status") == "COMPLETED" and existing.get("result") is not None:
                    results[str(index)] = existing["result"]
                    continue
                args = self.manager.resolve_args(step.get("args", {}), results)
            except ValueError as exc:
                task = self.manager.skip_step(task_id, index, str(exc)[:300])
                self.manager.audit(task_id, tool, step.get("args", {}),
                                   allowed=True,
                                   result={"skipped": str(exc)[:200]})
                continue
            from core.ai_operator.tool_registry import validate_args

            try:
                args = validate_args(spec, args)
                context.prior_results = dict(results)
                result = spec.handler(context, args)
            except Exception as exc:  # fail closed per step, keep auditing
                task = self.manager.fail_step(
                    task_id, index, "%s: %s" % (type(exc).__name__, str(exc)[:300]))
                self.manager.audit(task_id, tool, step.get("args", {}),
                                   allowed=True,
                                   result={"error": type(exc).__name__})
                continue
            results[str(index)] = result
            task = self.manager.complete_step(task_id, index, result)
            self.manager.audit(task_id, tool, step.get("args", {}),
                               allowed=True, result={"ok": True})
        task = self.manager.get(task_id)
        if task["state"] == "CANCELLED":
            return task
        failed = [s for s in task["steps"] if s["status"] == "FAILED"]
        skipped = [s for s in task["steps"] if s["status"] == "SKIPPED"]
        if failed:
            return self.manager.transition(
                task_id, "FAILED", note="%d step(s) failed" % len(failed))
        if skipped and len(skipped) == len(task["steps"]):
            return self.manager.transition(
                task_id, "BLOCKED", note="all steps were skipped (prerequisites missing)")
        # Transition first so the report headline reflects the final
        # state, then persist the report on the completed workflow.
        self.manager.transition(task_id, "COMPLETED")
        task = self.manager.get(task_id)
        report = build_report(task)
        self.manager.set_report(task_id, report)
        return self.manager.get(task_id)

    # -- queries ---------------------------------------------------------
    def get_task(self, task_id):
        return self.manager.get(task_id)

    def list_tasks(self, limit=20):
        return self.manager.list_recent(limit=limit)

    def cancel_task(self, task_id):
        return self.manager.request_cancel(task_id)

    def status_summary(self):
        tasks = self.manager.list_recent(limit=100)
        counts = {}
        for task in tasks:
            counts[task["state"]] = counts.get(task["state"], 0) + 1
        return {
            "mode_default": MODE_OBSERVE,
            "registered_tools": sorted(self.registry),
            "task_counts": counts,
            "pending_approvals": counts.get("NEEDS_APPROVAL", 0),
            "recent_tasks": tasks[:5],
        }

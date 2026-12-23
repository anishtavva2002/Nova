"""Review-first orchestration for deterministic, registered Nova actions.

Only commands understood by Nova's existing Planner can enter a plan. User text is
never evaluated as code, and plans are never executed during creation.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, replace

from nova.architecture import ActionOutcome, ActionPlan, ExecutionReport
from nova.execution import ActionExecutor
from nova.planning import Planner


@dataclass
class PlanRecord:
    plan_id: str
    goal: str
    steps: tuple[ActionPlan, ...]
    approved: bool = False
    status: str = "pending"


class TaskOrchestrator:
    """Build, review, approve and execute bounded plans in the current process."""

    def __init__(self, executor: ActionExecutor, planner: Planner | None = None, *, authenticator=None) -> None:
        self.executor = executor
        self.planner = planner or Planner()
        self.authenticator = authenticator
        self._plans: dict[str, PlanRecord] = {}

    def _require_authentication(self) -> None:
        if self.authenticator is None:
            raise PermissionError("Authentication is required for task-plan operations.")
        self.authenticator.require_authenticated()

    @staticmethod
    def _commands(goal: str) -> list[str]:
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 2000:
            raise ValueError("A non-empty task of at most 2,000 characters is required.")
        parts = re.split(r"\s+(?:and\s+then|then)\s+", goal.strip(), flags=re.I)
        if len(parts) > 8:
            raise ValueError("A plan can contain at most 8 steps.")
        return [part.strip() for part in parts]

    def create(self, goal: str) -> PlanRecord:
        self._require_authentication()
        commands = self._commands(goal)
        steps = []
        for command in commands:
            plan = self.planner.build(command)
            if plan is None:
                raise ValueError(
                    f"Unsupported step: {command!r}. Only installed Nova actions can be planned."
                )
            # Approval is always handled by this orchestrator, never inherited
            # from command wording such as 'approve run tests'.
            steps.append(replace(plan, approved=False))
        record = PlanRecord(uuid.uuid4().hex[:12], goal.strip(), tuple(steps))
        self._plans[record.plan_id] = record
        return record

    def get(self, plan_id: str) -> PlanRecord | None:
        return self._plans.get(plan_id)

    def list(self) -> tuple[PlanRecord, ...]:
        return tuple(self._plans.values())

    def approve(self, plan_id: str) -> bool:
        self._require_authentication()
        record = self.get(plan_id)
        if record is None or record.status != "pending":
            return False
        record.approved = True
        return True

    def execute(self, plan_id: str) -> ExecutionReport:
        self._require_authentication()
        record = self.get(plan_id)
        if record is None:
            raise ValueError("Plan not found. Plans are available only during this Nova session.")
        if not record.approved:
            raise PermissionError("Review and approve the plan before execution.")
        if record.status != "pending":
            raise ValueError(f"Plan cannot execute from status: {record.status}")
        outcomes: list[ActionOutcome] = []
        for plan in record.steps:
            # Preflight every capability before the first action to avoid partial
            # execution caused by a later permission denial.
            if any(not self.executor.policy.allows(step.capability) for step in plan.steps):
                record.status = "blocked"
                return ExecutionReport(plan, [
                    ActionOutcome(False, "Plan blocked: a required capability is not granted.")
                ], blocked=True)
        record.status = "running"
        for plan in record.steps:
            approved_plan = replace(plan, approved=True)
            report = self.executor.execute(approved_plan)
            outcomes.extend(report.outcomes)
            if report.blocked or not report.success:
                record.status = "failed"
                return ExecutionReport(
                    ActionPlan(plan.domain, record.goal, plan.steps, approved=True),
                    outcomes, blocked=report.blocked,
                )
        record.status = "completed"
        combined = ActionPlan(
            record.steps[0].domain, record.goal,
            tuple(step for plan in record.steps for step in plan.steps),
            approved=True,
        )
        return ExecutionReport(combined, outcomes)

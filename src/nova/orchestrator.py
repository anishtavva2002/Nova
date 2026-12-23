"""Unified Nova entry point with persistent workflow orchestration."""
import json
import re

from nova.app import NovaApp
from nova.architecture import Capability, ExecutionReport
from nova.execution import ActionExecutor, PermissionPolicy
from nova.extensions import ExtensionManager
from nova.formatting import FORMATTERS
from nova.graph import sink_from_environment
from nova.planning import Planner
from nova.task_orchestration import TaskOrchestrator
from nova.workflows import WorkflowManager, WorkflowStore


class NovaEngine:
    def __init__(self, personal_app: NovaApp | None = None,
                 executor: ActionExecutor | None = None,
                 workflow_manager: WorkflowManager | None = None,
                 local_conversation=None) -> None:
        self.personal = personal_app or NovaApp()
        self.local_conversation = local_conversation
        self.planner = Planner()
        self.graph_problem: str | None = None
        if executor is None:
            graph, self.graph_problem = sink_from_environment()
            granted = set(PermissionPolicy.DEFAULT_GRANTED)
            if graph is not None:  # configuring Neo4j is the explicit opt-in
                granted |= {Capability.GRAPH_READ, Capability.GRAPH_WRITE}
            executor = ActionExecutor(
                PermissionPolicy(granted), graph=graph,
                authenticator=self.personal.authenticator,
            )
        self.executor = executor
        if self.executor.authenticator is None:
            self.executor.authenticator = self.personal.authenticator
        self.workflows = workflow_manager or WorkflowManager(
            self.executor, WorkflowStore()
        )
        self.extensions = ExtensionManager(
            self.personal.config.home, authenticator=self.personal.authenticator
        )
        self.tasks = TaskOrchestrator(
            self.executor, self.planner, authenticator=self.personal.authenticator
        )

    def handle(self, text: str) -> str:
        raw = text.strip()
        if raw.casefold() == "ask" or raw.casefold().startswith("ask "):
            if self.local_conversation is None:
                return "Local conversation is disabled. Restart Nova with --ollama to enable it."
            question = raw[3:].strip()
            answer = self.local_conversation.ask(question)
            self.personal.memory.audit("local_chat", f"request_characters={len(question)}")
            return answer
        try:
            task_response = self._handle_task_plan(raw)
        except PermissionError:
            return "Authentication required. Use 'auth login' before this operation."
        if task_response is not None:
            self.personal.memory.audit("task_plan", raw.split(maxsplit=1)[0][:40])
            return task_response
        extension_response = self._handle_extensions(raw)
        if extension_response is not None:
            # Log the command only (never the JSON payload, which may hold sensitive data).
            self.personal.memory.audit("extension_command", " ".join(raw.split()[:4])[:200])
            return extension_response
        try:
            workflow_response = self._handle_workflow(raw)
        except PermissionError:
            return "Authentication required. Use 'auth login' before this operation."
        if workflow_response is not None:
            self.personal.memory.audit("workflow_command", raw[:500])
            return workflow_response
        plan = self.planner.build(raw)
        if plan is None:
            return self.personal.handle(raw).message
        if (self.graph_problem and self.executor.graph is None
                and any(step.action.startswith("graph.") for step in plan.steps)):
            return f"Neo4j graph is disabled: {self.graph_problem}"
        report = self.executor.execute(plan)
        self.personal.memory.audit("unified_action", f"{plan.domain.value}: {plan.goal}; success={report.success}")
        return self._format(report)

    def _require_authentication(self) -> None:
        self.personal.authenticator.require_authenticated()

    def _handle_task_plan(self, text: str) -> str | None:
        match = re.fullmatch(r"plan\s+(.+)", text, re.IGNORECASE | re.DOTALL)
        if match:
            self._require_authentication()
            try:
                record = self.tasks.create(match.group(1))
            except ValueError as exc:
                return f"Could not create plan: {exc}"
            lines = [
                f"Plan {record.plan_id}: {record.goal}",
                "Review-only; nothing has been executed.",
            ]
            for index, plan in enumerate(record.steps, 1):
                for step in plan.steps:
                    lines.append(f"{index}. {step.description} [{step.capability.value}]")
            lines.append(f"To approve: approve plan {record.plan_id}")
            lines.append(f"To execute after approval: execute plan {record.plan_id}")
            return "\n".join(lines)

        match = re.fullmatch(r"approve plan ([a-f0-9]{12})", text, re.IGNORECASE)
        if match:
            self._require_authentication()
            plan_id = match.group(1).lower()
            if not self.tasks.approve(plan_id):
                return "Plan not found or no longer awaiting approval."
            return f"Plan {plan_id} approved. Execute it with: execute plan {plan_id}"

        match = re.fullmatch(r"execute plan ([a-f0-9]{12})", text, re.IGNORECASE)
        if match:
            self._require_authentication()
            try:
                report = self.tasks.execute(match.group(1).lower())
            except (ValueError, PermissionError) as exc:
                return f"Execution refused: {exc}"
            return self._format(report)

        if text.casefold() == "plans list":
            records = self.tasks.list()
            return "\n".join(
                f"{item.plan_id} | {item.status} | approved={item.approved} | {item.goal}"
                for item in records
            ) or "No task plans in this session."
        return None

    def _handle_extensions(self, text: str) -> str | None:
        if not text.casefold().startswith("extensions "):
            return None
        parts = text.split(None, 4)
        try:
            action = parts[1].casefold() if len(parts) > 1 else "help"
            if action == "list" and len(parts) == 2:
                items = self.extensions.discover()
                if not items:
                    return "No extensions found in the local extensions directory."
                return "\n".join(
                    f"{x.name} {x.version} | {'trusted' if self.extensions.store.grants(x) is not None else 'not trusted'} | {x.description}"
                    for x in items
                )
            if action == "inspect" and len(parts) == 3:
                item = self.extensions.get(parts[2])
                grants = self.extensions.store.grants(item)
                return (f"{item.name} {item.version} (API {item.api_version})\n"
                        f"Publisher: {item.publisher}\nDescription: {item.description}\n"
                        f"Entrypoint: {item.entrypoint}\nRequested: {', '.join(item.requested_capabilities) or 'none'}\n"
                        f"Granted: {', '.join(sorted(grants)) if grants else 'none'}\n"
                        "Extensions run in a restricted worker process (no network, no process spawning, writes only to their data folder unless granted), but are not a hardened sandbox. Review source before loading.")
            if action in {"trust", "revoke", "load", "run"}:
                self._require_authentication()
            if action == "trust" and len(parts) == 4:
                grants = {x.strip() for x in parts[3].split(",") if x.strip()}
                self.extensions.trust(parts[2], grants)
                return f"Trust saved for {parts[2]} with grants: {', '.join(sorted(grants))}."
            if action == "revoke" and len(parts) == 3:
                return "Trust revoked and extension unloaded." if self.extensions.revoke(parts[2]) else "No trust record found."
            if action == "load" and len(parts) == 3:
                commands = self.extensions.load(parts[2])
                return "Loaded: " + ", ".join(x.command_id for x in commands) if commands else "Loaded; no commands registered."
            if action == "commands" and len(parts) == 3:
                commands = self.extensions.commands(parts[2])
                return "\n".join(f"{x.command_id} [{x.capability.value}] — {x.description}" for x in commands) or "No commands loaded."
            if action == "run" and len(parts) >= 4:
                payload = json.loads(parts[4]) if len(parts) > 4 else {}
                if not isinstance(payload, dict):
                    return "Payload must be a JSON object."
                return json.dumps(self.extensions.run(parts[2], parts[3], payload), ensure_ascii=False, default=str)
            return "Extension commands: extensions list | inspect <name> | trust <name> <capability[,capability]> | revoke <name> | load <name> | commands <name> | run <name> <command-id> [JSON]"
        except (ValueError, PermissionError, ImportError, TypeError, OSError, RuntimeError,
                json.JSONDecodeError) as exc:
            return f"Extension operation failed: {exc}"

    def _handle_workflow(self, text: str) -> str | None:
        match = re.fullmatch(r"workflow create (inspect|test) (.+)", text, re.IGNORECASE)
        if match:
            self._require_authentication()
            workflow_id = self.workflows.create(match.group(1).casefold(), match.group(2).strip())
            workflow = self.workflows.store.get(workflow_id)
            lines = [f"Created workflow {workflow_id}: {workflow['name']}", "Planned steps:"]
            lines.extend(f"{step['position']}. {step['description']}" for step in workflow["steps"])
            if workflow["kind"] == "test":
                lines.append("The test step is approval-gated. Review the repository, then enter: workflow approve " + workflow_id)
            return "\n".join(lines)
        match = re.fullmatch(r"workflow approve ([a-f0-9]{12})", text, re.IGNORECASE)
        if match:
            self._require_authentication()
            workflow_id = match.group(1).lower()
            if not self.workflows.approve(workflow_id):
                return "Approval was not recorded. Check the workflow ID and ensure it is an unfinished test workflow."
            return f"Workflow {workflow_id} approved. Run it with: workflow run {workflow_id}"
        match = re.fullmatch(r"workflow (run|resume) ([a-f0-9]{12})", text, re.IGNORECASE)
        if match:
            self._require_authentication()
            workflow_id = match.group(2).lower()
            result = self.workflows.run(workflow_id, resume=match.group(1).casefold() == "resume")
            return self._format_workflow(result)
        if text.casefold() == "workflow list":
            items = self.workflows.history()
            if not items:
                return "No workflows have been created yet."
            return "\n".join(
                f"{item['id']} | {item['status']} | {item['kind']} | {item['root']}"
                for item in items
            )
        match = re.fullmatch(r"workflow show ([a-f0-9]{12})", text, re.IGNORECASE)
        if match:
            result = self.workflows.store.get(match.group(1).lower())
            return self._format_workflow(result) if result else "Workflow not found."
        match = re.fullmatch(r"workflow rollback-records ([a-f0-9]{12})", text, re.IGNORECASE)
        if match:
            result = self.workflows.store.get(match.group(1).lower())
            if result is None:
                return "Workflow not found."
            records = result["rollback_records"]
            if not records:
                return "No rollback records have been created yet."
            return "\n".join(
                f"Step {item['step_id']}: {item['strategy']} | {item['status']} | {item['detail']}"
                for item in records
            )
        return None

    @staticmethod
    def _format_workflow(workflow: dict) -> str:
        lines = [
            f"Workflow {workflow['id']} — {workflow['name']}",
            f"Status: {workflow['status']} | Approved: {workflow['approved']}",
        ]
        for step in workflow["steps"]:
            lines.append(f"{step['position']}. [{step['status']}] {step['description']}")
            if step["result"]:
                lines.append("   " + step["result"].get("message", ""))
                data = step["result"].get("data", {})
                if "file_count" in data:
                    lines.append(f"   Files: {data['file_count']}")
                if "symbol_count" in data:
                    lines.append(f"   Python symbols: {data['symbol_count']}")
                if "exit_code" in data:
                    lines.append(f"   Test exit code: {data['exit_code']}")
        lines.append(f"Rollback/audit records: {len(workflow['rollback_records'])}")
        return "\n".join(lines)

    @staticmethod
    def _format(report: ExecutionReport) -> str:
        lines = [f"Plan: {report.plan.goal}"]
        for index, outcome in enumerate(report.outcomes):
            lines.append(outcome.message)
            if index < len(report.plan.steps) and outcome.data:
                formatter = FORMATTERS.get(report.plan.steps[index].action)
                if formatter is not None:
                    lines.extend(formatter(outcome.data))
        if report.blocked:
            lines.append("No action was performed.")
        return "\n".join(lines)

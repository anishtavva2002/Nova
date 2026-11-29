"""Unified Nova entry point with persistent workflow orchestration."""
import json
import re

from nova.architecture import ActionPlan, Domain, ExecutionReport
from nova.app import NovaApp
from nova.execution import ActionExecutor, PermissionPolicy
from nova.planning import Planner
from nova.workflows import WorkflowManager, WorkflowStore
from nova.extensions import ExtensionManager
from nova.task_orchestration import TaskOrchestrator


class NovaEngine:
    def __init__(self, personal_app: NovaApp | None = None,
                 executor: ActionExecutor | None = None,
                 workflow_manager: WorkflowManager | None = None) -> None:
        self.personal = personal_app or NovaApp()
        self.planner = Planner()
        self.executor = executor or ActionExecutor(PermissionPolicy())
        self.workflows = workflow_manager or WorkflowManager(
            self.executor, WorkflowStore()
        )
        self.extensions = ExtensionManager(self.personal.config.home)
        self.tasks = TaskOrchestrator(self.executor, self.planner)

    def handle(self, text: str) -> str:
        raw = text.strip()
        task_response = self._handle_task_plan(raw)
        if task_response is not None:
            self.personal.memory.audit("task_plan", raw[:500])
            return task_response
        extension_response = self._handle_extensions(raw)
        if extension_response is not None:
            self.personal.memory.audit("extension_command", raw[:500])
            return extension_response
        workflow_response = self._handle_workflow(raw)
        if workflow_response is not None:
            self.personal.memory.audit("workflow_command", raw[:500])
            return workflow_response
        plan = self.planner.build(raw)
        if plan is None:
            return self.personal.handle(raw).message
        report = self.executor.execute(plan)
        self.personal.memory.audit("unified_action", f"{plan.domain.value}: {plan.goal}; success={report.success}")
        return self._format(report)

    def _handle_task_plan(self, text: str) -> str | None:
        match = re.fullmatch(r"plan\s+(.+)", text, re.I | re.S)
        if match:
            try:
                record = self.tasks.create(match.group(1))
            except ValueError as exc:
                return f"Could not create plan: {exc}"
            lines = [f"Plan {record.plan_id}: {record.goal}", "Review-only; nothing has been executed."]
            for index, plan in enumerate(record.steps, 1):
                for step in plan.steps:
                    lines.append(f"{index}. {step.description} [{step.capability.value}]")
            lines.append(f"To approve: approve plan {record.plan_id}")
            lines.append(f"To execute after approval: execute plan {record.plan_id}")
            return "\n".join(lines)
        match = re.fullmatch(r"approve plan ([a-f0-9]{12})", text, re.I)
        if match:
            plan_id = match.group(1).lower()
            if not self.tasks.approve(plan_id):
                return "Plan not found or no longer awaiting approval."
            return f"Plan {plan_id} approved. Execute it with: execute plan {plan_id}"
        match = re.fullmatch(r"execute plan ([a-f0-9]{12})", text, re.I)
        if match:
            try:
                report = self.tasks.execute(match.group(1).lower())
            except (ValueError, PermissionError) as exc:
                return f"Execution refused: {exc}"
            return self._format(report)
        if text.casefold() == "plans list":
            records = self.tasks.list()
            return "\n".join(f"{item.plan_id} | {item.status} | approved={item.approved} | {item.goal}" for item in records) or "No task plans in this session."
        return None

    def _handle_extensions(self, text: str) -> str | None:
        if not text.casefold().startswith("extensions "):
            return None
        parts = text.split()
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
                        "Python extensions run with your user privileges. Review source before loading.")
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
                payload = json.loads(" ".join(parts[4:])) if len(parts) > 4 else {}
                if not isinstance(payload, dict):
                    return "Payload must be a JSON object."
                return json.dumps(self.extensions.run(parts[2], parts[3], payload), ensure_ascii=False, default=str)
            return "Extension commands: extensions list | inspect <name> | trust <name> <capability[,capability]> | revoke <name> | load <name> | commands <name> | run <name> <command-id> [JSON]"
        except (ValueError, PermissionError, ImportError, TypeError, OSError, json.JSONDecodeError) as exc:
            return f"Extension operation failed: {exc}"
    def _handle_workflow(self, text: str) -> str | None:
        match = re.fullmatch(r"workflow create (inspect|test) (.+)", text, re.I)
        if match:
            workflow_id = self.workflows.create(match.group(1).casefold(), match.group(2).strip())
            workflow = self.workflows.store.get(workflow_id)
            lines = [f"Created workflow {workflow_id}: {workflow['name']}", "Planned steps:"]
            lines.extend(f"{step['position']}. {step['description']}" for step in workflow["steps"])
            if workflow["kind"] == "test":
                lines.append("The test step is approval-gated. Review the repository, then enter: workflow approve " + workflow_id)
            return "\n".join(lines)
        match = re.fullmatch(r"workflow approve ([a-f0-9]{12})", text, re.I)
        if match:
            workflow_id = match.group(1).lower()
            if not self.workflows.approve(workflow_id):
                return "Approval was not recorded. Check the workflow ID and ensure it is an unfinished test workflow."
            return f"Workflow {workflow_id} approved. Run it with: workflow run {workflow_id}"
        match = re.fullmatch(r"workflow (run|resume) ([a-f0-9]{12})", text, re.I)
        if match:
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
        match = re.fullmatch(r"workflow show ([a-f0-9]{12})", text, re.I)
        if match:
            result = self.workflows.store.get(match.group(1).lower())
            return self._format_workflow(result) if result else "Workflow not found."
        match = re.fullmatch(r"workflow rollback-records ([a-f0-9]{12})", text, re.I)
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
        for outcome in report.outcomes:
            lines.append(outcome.message)
            data = outcome.data
            if "os" in data:
                lines.extend(f"{key}: {value}" for key, value in data.items())
            if "entries" in data:
                lines.extend(f"{'📁' if item['type'] == 'directory' else '📄'} {item['name']}" for item in data["entries"])
            if "matches" in data:
                lines.extend(
                    f"{item['file']}:{item['line']} {item['kind']} {item['qualname']}"
                    for item in data["matches"]
                )
                if data.get("truncated"):
                    lines.append("Result limit reached.")
            if "file_count" in data:
                lines.append(f"Files: {data['file_count']}")
                lines.append("Extensions: " + ", ".join(f"{k}={v}" for k, v in data["extensions"].items()))
                lines.append("Sample: " + ", ".join(data["sample_files"]))
                if data["git_status"] is not None:
                    lines.append("Git status: " + (data["git_status"] or "clean"))
                lines.append("Project code was not executed or modified.")
            if "symbols" in data:
                lines.append(f"Python modules: {data['python_file_count']}; symbols: {data['symbol_count']}")
                lines.extend(
                    f"{item['file']}:{item['line']} {item['kind']} {item['qualname']}"
                    for item in data["symbols"][:40]
                )
                if data.get("truncated"):
                    lines.append("Index limit reached (500 Python files).")
                if data.get("parse_issues"):
                    lines.append(f"Files with parse/size issues: {len(data['parse_issues'])}")
            if "project_markers" in data:
                lines.append("Project markers: " + (", ".join(data["project_markers"]) or "none detected"))
                lines.append("Entrypoints: " + (", ".join(data["entrypoint_candidates"]) or "none detected"))
                lines.append("Top-level directories: " + (", ".join(data["top_level_directories"]) or "none detected"))
                lines.append("Classes: " + (", ".join(item["qualname"] for item in data["classes"]) or "none detected"))
                lines.append("Top-level functions: " + (", ".join(item["name"] for item in data["top_level_functions"]) or "none detected"))
                lines.append(data["note"])
            if "command" in data:
                lines.append("Command: " + " ".join(data["command"]) if isinstance(data["command"], list) else "Command: " + data["command"])
                if "warning" in data:
                    lines.append(data["warning"])
                if "execution_performed" in data:
                    lines.append(f"Execution performed: {data['execution_performed']}")
            if "exit_code" in data:
                lines.append(f"Exit code: {data['exit_code']}")
                lines.append(data.get("output", "") or "(No test output)")
                if data.get("output_truncated"):
                    lines.append("Test output truncated.")
            if data.get("timed_out"):
                lines.append("Test process timed out; inspect the output above.")
        if report.blocked:
            lines.append("No action was performed.")
        return "\n".join(lines)

"""Unified Nova entry point with persistent workflow orchestration."""
import re

from nova.architecture import ActionPlan, Domain, ExecutionReport
from nova.app import NovaApp
from nova.execution import ActionExecutor, PermissionPolicy
from nova.planning import Planner
from nova.workflows import WorkflowManager, WorkflowStore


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

    def handle(self, text: str) -> str:
        raw = text.strip()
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

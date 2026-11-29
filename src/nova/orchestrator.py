"""Unified Nova entry point: deterministic routing, planning, policy and execution."""
from nova.architecture import ActionPlan, Domain, ExecutionReport
from nova.app import NovaApp
from nova.execution import ActionExecutor, PermissionPolicy
from nova.planning import Planner


class NovaEngine:
    def __init__(self, personal_app: NovaApp | None = None,
                 executor: ActionExecutor | None = None) -> None:
        self.personal = personal_app or NovaApp()
        self.planner = Planner()
        self.executor = executor or ActionExecutor(PermissionPolicy())

    def handle(self, text: str) -> str:
        plan = self.planner.build(text)
        if plan is None:
            return self.personal.handle(text).message
        report = self.executor.execute(plan)
        self.personal.memory.audit("unified_action", f"{plan.domain.value}: {plan.goal}; success={report.success}")
        return self._format(report)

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

"""Deterministic command routing and plan construction. No user text is executed."""
import re

from nova.architecture import ActionPlan, Capability, Domain, PlanStep


class CommandRouter:
    def route(self, text: str) -> ActionPlan | None:
        raw = text.strip()
        normalized = " ".join(raw.casefold().split())
        if normalized in {"system status", "system info", "computer status", "show system info"}:
            return ActionPlan(Domain.ENVIRONMENT, "Read basic system information", (
                PlanStep("system.info", "Read OS and runtime information", capability=Capability.SYSTEM_READ),
            ))
        match = re.fullmatch(r"(?:list|show) files(?: in)? (.+)", raw, re.IGNORECASE)
        if match:
            return ActionPlan(Domain.ENVIRONMENT, "List a directory", (
                PlanStep("files.list", "List directory entries", {"path": match.group(1).strip()}, Capability.FILESYSTEM_READ),
            ))
        match = re.fullmatch(r"find files? (.+?)(?: in (.+))?", raw, re.IGNORECASE)
        if match:
            pattern, path = match.group(1).strip(), (match.group(2) or ".").strip()
            return ActionPlan(Domain.ENVIRONMENT, "Find matching files", (
                PlanStep("files.find", "Search filenames without opening file contents",
                         {"pattern": pattern, "path": path}, Capability.FILESYSTEM_READ),
            ))
        match = re.fullmatch(r"inspect project (.+)", raw, re.IGNORECASE)
        if match:
            return ActionPlan(Domain.DEVELOPER, "Inspect a project without running its code", (
                PlanStep("project.inspect", "Summarize project structure and Git status",
                         {"path": match.group(1).strip()}, Capability.PROJECT_INSPECT),
            ))
        match = re.fullmatch(r"(?:index|index python) project (.+)", raw, re.IGNORECASE)
        if match:
            return self._developer_plan("developer.index", "Index Python repository metadata", match.group(1))
        match = re.fullmatch(r"explain project (.+)", raw, re.IGNORECASE)
        if match:
            return self._developer_plan("developer.explain", "Explain project architecture from source metadata", match.group(1))
        match = re.fullmatch(r"find symbol ([A-Za-z_][A-Za-z0-9_]*) in (.+)", raw, re.IGNORECASE)
        if match:
            return self._developer_plan(
                "developer.symbols", f"Find Python symbol {match.group(1)}",
                match.group(2), extra={"symbol": match.group(1)},
            )
        match = re.fullmatch(r"run tests (.+)", raw, re.IGNORECASE)
        if match:
            return self._developer_plan("tests.preview", "Preview bounded test execution", match.group(1))
        match = re.fullmatch(r"approve run tests (.+)", raw, re.IGNORECASE)
        if match:
            return ActionPlan(
                Domain.DEVELOPER, "Run the project's pytest suite after explicit approval", (
                    PlanStep("tests.run", "Execute pytest with a fixed command and 60-second timeout",
                             {"path": match.group(1).strip()}, Capability.PROCESS_EXECUTE),
                ), requires_confirmation=True, approved=True,
            )
        return None

    @staticmethod
    def _developer_plan(action: str, goal: str, path: str, extra: dict | None = None) -> ActionPlan:
        args = {"path": path.strip()}
        if extra:
            args.update(extra)
        return ActionPlan(Domain.DEVELOPER, goal, (
            PlanStep(action, goal, args, Capability.PROJECT_INSPECT),
        ))

class Planner:
    """Turns a routed request into an explicit, inspectable plan."""
    def build(self, text: str) -> ActionPlan | None:
        return CommandRouter().route(text)

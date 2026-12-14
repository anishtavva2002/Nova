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
        graph_plan = self._graph_plan(raw)
        if graph_plan is not None:
            return graph_plan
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
    def _graph_plan(raw: str) -> ActionPlan | None:
        if re.fullmatch(r"graph status", raw, re.IGNORECASE):
            return ActionPlan(Domain.DEVELOPER, "Check the optional Neo4j graph connection", (
                PlanStep("graph.status", "Ping the configured Neo4j database", {}, Capability.GRAPH_READ),
            ))
        match = re.fullmatch(r"graph rebuild (.+)", raw, re.IGNORECASE)
        if match:
            return ActionPlan(Domain.DEVELOPER, "Rebuild the project's code graph in Neo4j", (
                PlanStep("graph.rebuild", "Index Python metadata (no code executed) and replace this project's graph",
                         {"path": match.group(1).strip()}, Capability.GRAPH_WRITE),
            ))
        match = re.fullmatch(r"graph stats (.+)", raw, re.IGNORECASE)
        if match:
            return ActionPlan(Domain.DEVELOPER, "Summarize the project's code graph", (
                PlanStep("graph.stats", "Count graph nodes and relationships",
                         {"path": match.group(1).strip()}, Capability.GRAPH_READ),
            ))
        match = re.fullmatch(r"graph (defines|impact) (\S+) in (.+)", raw, re.IGNORECASE)
        if match:
            kind, module, path = match.group(1).casefold(), match.group(2), match.group(3).strip()
            goal = ("List what a module defines" if kind == "defines"
                    else "List modules that transitively import a module")
            return ActionPlan(Domain.DEVELOPER, goal, (
                PlanStep(f"graph.{kind}", goal, {"path": path, "module": module}, Capability.GRAPH_READ),
            ))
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

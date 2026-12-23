"""Policy-mediated execution for Nova's built-in read-only actions and approved tests."""
from __future__ import annotations

import importlib.util
import os
import platform
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nova.architecture import ActionOutcome, ActionPlan, Capability, ExecutionReport
from nova.auth import AuthenticationManager
from nova.developer import RepositoryIndexer, preview_pytest
from nova.graph import NOT_CONFIGURED, GraphSink, build_graph
from nova.policy import PermissionPolicy
from nova.procutil import kill_tree, new_group_kwargs, scrubbed_env

__all__ = ["ActionExecutor", "PermissionPolicy"]

BLOCK_HINTS = {
    Capability.GRAPH_READ: " (the optional Neo4j graph is not configured; see docs/NEO4J.md)",
    Capability.GRAPH_WRITE: " (the optional Neo4j graph is not configured; see docs/NEO4J.md)",
}


class ActionExecutor:
    SKIP_DIRS = RepositoryIndexer.SKIP_DIRS
    TEST_TIMEOUT_SECONDS = 60
    MAX_TEST_OUTPUT = 12000

    AUTHENTICATED_CAPABILITIES = frozenset({
        Capability.FILESYSTEM_WRITE, Capability.PROCESS_EXECUTE,
        Capability.NETWORK_ACCESS, Capability.GRAPH_WRITE,
    })
    AUTHENTICATED_ACTIONS = frozenset({"tests.run", "graph.rebuild"})

    def __init__(
        self,
        policy: PermissionPolicy | None = None,
        graph: GraphSink | None = None,
        *,
        authenticator: AuthenticationManager | None = None,
    ) -> None:
        self.policy = policy or PermissionPolicy()
        self.authenticator = authenticator
        self.graph = graph
        self.indexer = RepositoryIndexer()
        self._handlers: dict[str, Callable[[dict[str, Any]], ActionOutcome]] = {
            "system.info": self._system_info,
            "files.list": self._files_list,
            "files.find": self._files_find,
            "project.inspect": self._project_inspect,
            "developer.index": self._developer_index,
            "developer.symbols": self._developer_symbols,
            "developer.explain": self._developer_explain,
            "tests.preview": self._tests_preview,
            "tests.run": self._tests_run,
            "graph.status": self._graph_status,
            "graph.rebuild": self._graph_rebuild,
            "graph.stats": self._graph_stats,
            "graph.defines": self._graph_defines,
            "graph.impact": self._graph_impact,
        }

    # ---- public API -------------------------------------------------------------------

    def execute(self, plan: ActionPlan) -> ExecutionReport:
        if plan.requires_confirmation and not plan.approved:
            return ExecutionReport(plan, [
                ActionOutcome(False, "This action requires explicit approval. Review the test preview, then enter: approve run tests <directory>")
            ], blocked=True)
        outcomes: list[ActionOutcome] = []
        for step in plan.steps:
            if (step.capability in self.AUTHENTICATED_CAPABILITIES
                    or step.action in self.AUTHENTICATED_ACTIONS):
                if self.authenticator is None or not self.authenticator.is_authenticated:
                    outcomes.append(ActionOutcome(
                        False, "Authentication required. Use 'auth login' before this action."
                    ))
                    return ExecutionReport(plan, outcomes, blocked=True)
            if not self.policy.allows(step.capability):
                outcomes.append(ActionOutcome(False, f"Blocked by policy: {step.capability.value}{BLOCK_HINTS.get(step.capability, '')}"))
                return ExecutionReport(plan, outcomes, blocked=True)
            try:
                outcomes.append(self._dispatch(step.action, step.arguments))
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                outcomes.append(ActionOutcome(False, f"Action failed safely: {exc}"))
                return ExecutionReport(plan, outcomes)
        return ExecutionReport(plan, outcomes)

    def resolve_directory(self, value: str | Path) -> Path:
        """Resolve a user-supplied directory, enforcing the policy's allowed roots."""
        path = self.policy.check_path(Path(value))
        if not path.exists():
            raise ValueError(f"Path does not exist: {path}")
        if not path.is_dir():
            raise ValueError(f"Expected a directory: {path}")
        return path

    # ---- dispatch ---------------------------------------------------------------------

    def _dispatch(self, action: str, args: dict) -> ActionOutcome:
        handler = self._handlers.get(action)
        if handler is None:
            raise ValueError(f"Unknown action: {action}")
        return handler(args)

    # ---- environment actions ----------------------------------------------------------

    def _system_info(self, args: dict) -> ActionOutcome:
        return ActionOutcome(True, "System information collected.", {
            "os": platform.platform(), "python": platform.python_version(),
            "architecture": platform.machine(), "processor": platform.processor() or "unknown",
        })

    def _files_list(self, args: dict) -> ActionOutcome:
        path = self.resolve_directory(args["path"])
        entries = []
        for item in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))[:200]:
            if item.name in self.SKIP_DIRS or item.name.startswith("."):
                continue
            entries.append({"name": item.name, "type": "directory" if item.is_dir() else "file"})
        return ActionOutcome(True, f"Found {len(entries)} visible entries in {path}.",
                             {"path": str(path), "entries": entries})

    def _files_find(self, args: dict) -> ActionOutcome:
        path = self.resolve_directory(args["path"])
        pattern = args["pattern"]
        if not pattern or len(pattern) > 120 or any(c in pattern for c in ("/", "\\")):
            raise ValueError("Use a filename or glob pattern of at most 120 characters.")
        matches: list[str] = []
        for current, dirs, names in os.walk(path):
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS and not d.startswith(".")
                       and not (Path(current) / d).is_symlink()]
            for name in names:
                if Path(name).match(pattern):
                    matches.append(str(Path(current) / name))
                    if len(matches) >= 100:
                        break
            if len(matches) >= 100:
                break
        return ActionOutcome(True, f"Found {len(matches)} matching file(s).",
                             {"matches": matches, "truncated": len(matches) == 100})

    def _project_inspect(self, args: dict) -> ActionOutcome:
        root = self.resolve_directory(args["path"])
        counts: Counter[str] = Counter()
        files: list[str] = []
        for current, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS and not d.startswith(".")
                       and not (Path(current) / d).is_symlink()]
            for name in names:
                suffix = Path(name).suffix.lower() or "[no extension]"
                counts[suffix] += 1
                if len(files) < 30:
                    files.append(str((Path(current) / name).relative_to(root)))
        git_status = None
        if (root / ".git").exists():
            # Neutralize repo-controlled config (fsmonitor, hooks) that could run commands.
            completed = subprocess.run(
                ["git", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
                 "--no-optional-locks", "status", "--short", "--no-renames"],
                cwd=root, capture_output=True, text=True, timeout=8, check=False, shell=False,
                env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0"},
            )
            git_status = completed.stdout.strip() if completed.returncode == 0 else "Git status unavailable."
        total = sum(counts.values())
        return ActionOutcome(True, f"Inspected {root}: {total} file(s).", {
            "root": str(root), "file_count": total,
            "extensions": dict(counts.most_common()), "sample_files": files,
            "sample_truncated": total > len(files), "git_status": git_status,
            "execution_performed": False})

    # ---- developer actions ------------------------------------------------------------

    def _developer_index(self, args: dict) -> ActionOutcome:
        data = self.indexer.index(self.resolve_directory(args["path"]))
        return ActionOutcome(True, f"Indexed {data['python_file_count']} Python file(s) and {data['symbol_count']} symbol(s).", data)

    def _developer_symbols(self, args: dict) -> ActionOutcome:
        data = self.indexer.find_symbol(self.resolve_directory(args["path"]), args["symbol"])
        return ActionOutcome(True, f"Found {len(data['matches'])} definition(s) for {args['symbol']}.", data)

    def _developer_explain(self, args: dict) -> ActionOutcome:
        data = self.indexer.explain(self.resolve_directory(args["path"]))
        return ActionOutcome(True, f"Generated a static architecture overview for {data['root']}.", data)

    def _tests_preview(self, args: dict) -> ActionOutcome:
        data = preview_pytest(self.resolve_directory(args["path"]))
        return ActionOutcome(True, "Test execution preview only; no project code was run.", data)

    def _tests_run(self, args: dict) -> ActionOutcome:
        root = self.resolve_directory(args["path"])
        preview_pytest(root)
        if importlib.util.find_spec("pytest") is None:
            raise ValueError("pytest is not installed in Nova's current Python environment.")
        command = [sys.executable, "-m", "pytest", "-q"]
        proc = subprocess.Popen(
            command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            shell=False, env=scrubbed_env(), **new_group_kwargs(),
        )
        try:
            stdout, stderr = proc.communicate(timeout=self.TEST_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            stdout, stderr = proc.communicate()
            output = (stdout + "\n" + stderr).strip()[-self.MAX_TEST_OUTPUT:]
            return ActionOutcome(False, "Pytest exceeded the 60-second safety timeout and was terminated.",
                {"root": str(root), "output": output, "execution_performed": True, "timed_out": True})
        output = (stdout + "\n" + stderr).strip()
        return ActionOutcome(proc.returncode == 0,
            f"Pytest finished with exit code {proc.returncode}.",
            {"root": str(root), "command": command, "exit_code": proc.returncode,
             "output": output[-self.MAX_TEST_OUTPUT:],
             "output_truncated": len(output) > self.MAX_TEST_OUTPUT,
             "timeout_seconds": self.TEST_TIMEOUT_SECONDS, "execution_performed": True,
             "environment": "scrubbed (credentials withheld)"})

    # ---- optional Neo4j graph ---------------------------------------------------------

    def _sink(self) -> GraphSink:
        if self.graph is None:
            raise ValueError(NOT_CONFIGURED)
        return self.graph

    def _graph_status(self, args: dict) -> ActionOutcome:
        sink = self._sink()
        sink.ping()
        return ActionOutcome(True, f"Graph backend '{sink.name}' is reachable.", {"backend": sink.name})

    def _graph_rebuild(self, args: dict) -> ActionOutcome:
        sink = self._sink()
        root = self.resolve_directory(args["path"])
        index = self.indexer.index(root, include_graph_data=True)
        counts = sink.rebuild(str(root), build_graph(index, str(root)))
        return ActionOutcome(True, f"Rebuilt the code graph for {root}.", {
            "root": str(root), **counts, "python_file_count": index["python_file_count"],
            "truncated": index["truncated"], "execution_performed": False})

    def _graph_stats(self, args: dict) -> ActionOutcome:
        root = self.resolve_directory(args["path"])
        data = self._sink().stats(str(root))
        return ActionOutcome(True, f"Graph summary for {root}.", {"root": str(root), **data})

    def _graph_defines(self, args: dict) -> ActionOutcome:
        root = self.resolve_directory(args["path"])
        rows = self._sink().defines(str(root), args["module"])
        return ActionOutcome(True, f"{len(rows)} symbol(s) defined in {args['module']}.",
                             {"module": args["module"], "rows": rows})

    def _graph_impact(self, args: dict) -> ActionOutcome:
        root = self.resolve_directory(args["path"])
        rows = self._sink().impact(str(root), args["module"])
        return ActionOutcome(True, f"{len(rows)} module(s) transitively import {args['module']}.",
                             {"module": args["module"], "rows": rows})

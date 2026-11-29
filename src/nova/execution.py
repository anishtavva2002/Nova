"""Policy-mediated execution for Nova's built-in read-only actions and approved tests."""
from pathlib import Path
import importlib.util
import os
import platform
import subprocess
import sys
from collections import Counter

from nova.architecture import ActionOutcome, ActionPlan, Capability, ExecutionReport
from nova.developer import RepositoryIndexer, preview_pytest


class PermissionPolicy:
    DEFAULT_GRANTED = {
        Capability.PERSONAL, Capability.SYSTEM_READ,
        Capability.FILESYSTEM_READ, Capability.PROJECT_INSPECT,
    }

    def __init__(self, granted: set[Capability] | None = None) -> None:
        self.granted = set(self.DEFAULT_GRANTED if granted is None else granted)

    def allows(self, capability: Capability) -> bool:
        return capability in self.granted


class ActionExecutor:
    SKIP_DIRS = RepositoryIndexer.SKIP_DIRS
    TEST_TIMEOUT_SECONDS = 60
    MAX_TEST_OUTPUT = 12000

    def __init__(self, policy: PermissionPolicy | None = None) -> None:
        self.policy = policy or PermissionPolicy()
        self.indexer = RepositoryIndexer()

    def execute(self, plan: ActionPlan) -> ExecutionReport:
        if plan.requires_confirmation and not plan.approved:
            return ExecutionReport(plan, [
                ActionOutcome(False, "This action requires explicit approval. Review the test preview, then enter: approve run tests <directory>")
            ], blocked=True)
        outcomes: list[ActionOutcome] = []
        for step in plan.steps:
            if not self.policy.allows(step.capability):
                outcomes.append(ActionOutcome(False, f"Blocked by policy: {step.capability.value}"))
                return ExecutionReport(plan, outcomes, blocked=True)
            try:
                outcomes.append(self._dispatch(step.action, step.arguments))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                outcomes.append(ActionOutcome(False, f"Action failed safely: {exc}"))
                return ExecutionReport(plan, outcomes)
        return ExecutionReport(plan, outcomes)

    def _dispatch(self, action: str, args: dict) -> ActionOutcome:
        if action == "system.info":
            return ActionOutcome(True, "System information collected.", {
                "os": platform.platform(), "python": platform.python_version(),
                "architecture": platform.machine(), "processor": platform.processor() or "unknown",
            })
        if action == "files.list":
            path = self._directory(args["path"])
            entries = []
            for item in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))[:200]:
                if item.name in self.SKIP_DIRS or item.name.startswith("."):
                    continue
                entries.append({"name": item.name, "type": "directory" if item.is_dir() else "file"})
            return ActionOutcome(True, f"Found {len(entries)} visible entries in {path}.", {"path": str(path), "entries": entries})
        if action == "files.find":
            path = self._directory(args["path"])
            pattern = args["pattern"]
            if not pattern or len(pattern) > 120 or any(c in pattern for c in ("/", "\\\\")):
                raise ValueError("Use a filename or glob pattern of at most 120 characters.")
            matches = []
            for current, dirs, names in os.walk(path):
                dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS and not d.startswith(".")]
                for name in names:
                    if Path(name).match(pattern):
                        matches.append(str(Path(current) / name))
                        if len(matches) >= 100:
                            break
                if len(matches) >= 100:
                    break
            return ActionOutcome(True, f"Found {len(matches)} matching file(s).", {"matches": matches, "truncated": len(matches) == 100})
        if action == "project.inspect":
            root = self._directory(args["path"])
            counts: Counter[str] = Counter()
            files = []
            for current, dirs, names in os.walk(root):
                dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS and not d.startswith(".")]
                for name in names:
                    suffix = Path(name).suffix.lower() or "[no extension]"
                    counts[suffix] += 1
                    if len(files) < 30:
                        files.append(str((Path(current) / name).relative_to(root)))
            git_status = None
            if (root / ".git").exists():
                completed = subprocess.run(
                    ["git", "status", "--short"], cwd=root, capture_output=True,
                    text=True, timeout=8, check=False, shell=False,
                )
                git_status = completed.stdout.strip() if completed.returncode == 0 else "Git status unavailable."
            return ActionOutcome(True, f"Inspected {root}: {sum(counts.values())} file(s).",
                {"root": str(root), "file_count": sum(counts.values()),
                 "extensions": dict(counts.most_common()), "sample_files": files,
                 "sample_truncated": sum(counts.values()) > len(files), "git_status": git_status,
                 "execution_performed": False})
        if action == "developer.index":
            data = self.indexer.index(args["path"])
            return ActionOutcome(True, f"Indexed {data['python_file_count']} Python file(s) and {data['symbol_count']} symbol(s).", data)
        if action == "developer.symbols":
            data = self.indexer.find_symbol(args["path"], args["symbol"])
            return ActionOutcome(True, f"Found {len(data['matches'])} definition(s) for {args['symbol']}.", data)
        if action == "developer.explain":
            data = self.indexer.explain(args["path"])
            return ActionOutcome(True, f"Generated a static architecture overview for {data['root']}.", data)
        if action == "tests.preview":
            data = preview_pytest(args["path"])
            return ActionOutcome(True, "Test execution preview only; no project code was run.", data)
        if action == "tests.run":
            root = self._directory(args["path"])
            preview_pytest(root)
            if importlib.util.find_spec("pytest") is None:
                raise ValueError("pytest is not installed in Nova's current Python environment.")
            try:
                completed = subprocess.run(
                    [sys.executable, "-m", "pytest", "-q"],
                    cwd=root, capture_output=True, text=True, timeout=self.TEST_TIMEOUT_SECONDS,
                    check=False, shell=False,
                )
                output = (completed.stdout + "\n" + completed.stderr).strip()
                return ActionOutcome(completed.returncode == 0,
                    f"Pytest finished with exit code {completed.returncode}.",
                    {"root": str(root), "command": [sys.executable, "-m", "pytest", "-q"],
                     "exit_code": completed.returncode, "output": output[-self.MAX_TEST_OUTPUT:],
                     "output_truncated": len(output) > self.MAX_TEST_OUTPUT,
                     "timeout_seconds": self.TEST_TIMEOUT_SECONDS, "execution_performed": True})
            except subprocess.TimeoutExpired as exc:
                output = (str(exc.stdout or "") + "\n" + str(exc.stderr or ""))[-self.MAX_TEST_OUTPUT:]
                return ActionOutcome(False, "Pytest exceeded the 60-second safety timeout.",
                    {"root": str(root), "output": output, "execution_performed": True, "timed_out": True})
        raise ValueError(f"Unknown action: {action}")

    @staticmethod
    def _directory(value: str) -> Path:
        path = Path(value).expanduser().resolve()
        if not path.exists():
            raise ValueError(f"Path does not exist: {path}")
        if not path.is_dir():
            raise ValueError(f"Expected a directory: {path}")
        return path

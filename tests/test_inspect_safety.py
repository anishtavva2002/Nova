import shutil
import subprocess

import pytest

from nova.execution import ActionExecutor


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_inspect_does_not_run_repo_configured_commands(tmp_path):
    marker = tmp_path / "ran.txt"
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    hook = tmp_path / "hook.sh"
    hook.write_text(f"#!/bin/sh\necho ran > {marker}\n")
    hook.chmod(0o755)
    subprocess.run(["git", "config", "core.fsmonitor", str(hook)], cwd=repo, check=True)
    (repo / "a.txt").write_text("x")
    ActionExecutor()._dispatch("project.inspect", {"path": str(repo)})
    assert not marker.exists()


def test_find_rejects_backslash_patterns(tmp_path):
    with pytest.raises(ValueError):
        ActionExecutor()._dispatch("files.find", {"path": str(tmp_path), "pattern": "..\\x"})

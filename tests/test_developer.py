
from nova.architecture import Capability
from nova.auth import AuthenticationManager
from nova.developer import RepositoryIndexer
from nova.execution import ActionExecutor, PermissionPolicy
from nova.orchestrator import NovaEngine
from nova.planning import Planner


def test_indexer_discovers_python_symbols_without_importing(tmp_path):
    (tmp_path / "app.py").write_text(
        "class Engine:\n    def start(self):\n        return True\n\ndef build():\n    return Engine()\n",
        encoding="utf-8",
    )
    result = RepositoryIndexer().index(tmp_path)
    assert result["python_file_count"] == 1
    assert {item["qualname"] for item in result["symbols"]} == {"Engine", "Engine.start", "build"}


def test_symbol_search_is_case_insensitive(tmp_path):
    (tmp_path / "module.py").write_text("class NovaCore:\n    pass\n", encoding="utf-8")
    result = RepositoryIndexer().find_symbol(tmp_path, "novacore")
    assert len(result["matches"]) == 1
    assert result["matches"][0]["line"] == 1


def test_indexer_skips_hidden_and_dependency_directories(tmp_path):
    (tmp_path / "main.py").write_text("def visible(): pass", encoding="utf-8")
    hidden = tmp_path / ".venv"
    hidden.mkdir()
    (hidden / "hidden.py").write_text("def secret(): pass", encoding="utf-8")
    result = RepositoryIndexer().index(tmp_path)
    assert result["python_file_count"] == 1
    assert all(item["name"] != "secret" for item in result["symbols"])


def test_explain_project_reports_markers_and_entrypoints(tmp_path):
    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")
    (tmp_path / "main.py").write_text("def run(): pass", encoding="utf-8")
    result = RepositoryIndexer().explain(tmp_path)
    assert "README.md" in result["project_markers"]
    assert "main.py" in result["entrypoint_candidates"]


def test_run_tests_preview_does_not_execute(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text("def test_ok(): assert True", encoding="utf-8")
    plan = Planner().build(f"run tests {tmp_path}")
    report = ActionExecutor().execute(plan)
    assert report.success
    assert report.outcomes[0].data["execution_performed"] is False


def test_test_execution_requires_explicit_approval(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text("def test_ok(): assert True", encoding="utf-8")
    plan = Planner().build(f"approve run tests {tmp_path}")
    executor = ActionExecutor(PermissionPolicy(granted={Capability.PROJECT_INSPECT}))
    report = executor.execute(plan)
    assert report.blocked
    assert not report.success


def test_approved_test_execution_uses_process_capability(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text("def test_ok(): assert True", encoding="utf-8")
    plan = Planner().build(f"approve run tests {tmp_path}")
    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    executor = ActionExecutor(PermissionPolicy(
        granted={Capability.PROJECT_INSPECT, Capability.PROCESS_EXECUTE}
    ), authenticator=auth)
    report = executor.execute(plan)
    assert report.success
    assert report.outcomes[0].data["execution_performed"] is True
    assert report.outcomes[0].data["exit_code"] == 0


def test_unified_engine_exposes_developer_commands(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-home"))
    project = tmp_path / "sample"
    project.mkdir()
    (project / "app.py").write_text("class Service: pass", encoding="utf-8")
    engine = NovaEngine()
    response = engine.handle(f"find symbol Service in {project}")
    assert "Service" in response

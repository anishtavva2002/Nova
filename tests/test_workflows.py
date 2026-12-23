
import shutil

from nova.architecture import Capability
from nova.auth import AuthenticationManager
from nova.execution import ActionExecutor, PermissionPolicy
from nova.orchestrator import NovaEngine
from nova.workflows import WorkflowManager, WorkflowStore


def make_manager(tmp_path, grants=None):
    store = WorkflowStore(tmp_path / "workflows.db")
    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    executor = ActionExecutor(PermissionPolicy(
        granted=grants if grants is not None else {
            Capability.PERSONAL, Capability.SYSTEM_READ,
            Capability.FILESYSTEM_READ, Capability.PROJECT_INSPECT,
        }
    ), authenticator=auth)
    return WorkflowManager(executor, store), store


def test_inspection_workflow_runs_in_order_and_persists_history(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("class App: pass\n", encoding="utf-8")
    manager, store = make_manager(tmp_path)
    workflow_id = manager.create("inspect", root)

    result = manager.run(workflow_id)

    assert result["status"] == "completed"
    assert [step["status"] for step in result["steps"]] == ["completed"] * 3
    assert len(result["rollback_records"]) == 3
    assert all(item["strategy"] == "not_required_read_only" for item in result["rollback_records"])
    assert store.get(workflow_id)["status"] == "completed"


def test_test_workflow_pauses_at_approval_gate(tmp_path):
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_ok.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    manager, _ = make_manager(tmp_path, {
        Capability.PROJECT_INSPECT, Capability.PROCESS_EXECUTE,
    })
    workflow_id = manager.create("test", root)

    result = manager.run(workflow_id)

    assert result["status"] == "waiting_approval"
    assert [step["status"] for step in result["steps"][:4]] == ["completed"] * 4
    assert result["steps"][4]["status"] == "blocked"
    assert result["steps"][4]["result"]["data"]["execution_performed"] is False


def test_approved_test_workflow_runs_and_records_manual_rollback_review(tmp_path):
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_ok.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    manager, _ = make_manager(tmp_path, {
        Capability.PROJECT_INSPECT, Capability.PROCESS_EXECUTE,
    })
    workflow_id = manager.create("test", root)
    assert manager.approve(workflow_id)

    result = manager.run(workflow_id)

    assert result["status"] == "completed"
    assert result["steps"][-1]["result"]["data"]["exit_code"] == 0
    assert result["rollback_records"][-1]["strategy"] == "manual_review"
    assert result["rollback_records"][-1]["status"] == "not_automatically_reversible"


def test_failed_step_can_be_resumed_after_fix(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("def ready(): pass\\n", encoding="utf-8")
    manager, _ = make_manager(tmp_path)
    workflow_id = manager.create("inspect", root)

    # Simulate the project directory being removed after workflow creation.
    shutil.rmtree(root)
    first = manager.run(workflow_id)
    assert first["status"] == "failed"
    assert first["steps"][0]["status"] == "failed"

    root.mkdir()
    (root / "main.py").write_text("def ready(): pass\\n", encoding="utf-8")
    resumed = manager.run(workflow_id, resume=True)
    assert resumed["status"] == "completed"


def test_running_step_is_recovered_after_interruption(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("def ready(): pass\n", encoding="utf-8")
    manager, store = make_manager(tmp_path)
    workflow_id = manager.create("inspect", root)
    first_step = store.pending_steps(workflow_id)[0]
    store.set_step(first_step["id"], "running")
    store.set_status(workflow_id, "running")

    result = manager.run(workflow_id, resume=True)

    assert result["status"] == "completed"
    assert all(step["status"] == "completed" for step in result["steps"])


def test_workflow_commands_are_available_in_unified_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-home"))
    project = tmp_path / "project"
    project.mkdir()
    (project / "app.py").write_text("class Service: pass\n", encoding="utf-8")
    engine = NovaEngine()
    engine.personal.authenticator.enroll("correct horse battery staple", "correct horse battery staple")
    created = engine.handle(f"workflow create inspect {project}")
    workflow_id = created.split()[2].rstrip(":")
    assert "Created workflow" in created
    result = engine.handle(f"workflow run {workflow_id}")
    assert "Status: completed" in result
    assert "Rollback/audit records: 3" in result


def test_workflow_rejects_unknown_or_missing_ids(tmp_path):
    manager, _ = make_manager(tmp_path)
    try:
        manager.run("not-a-real-id")
    except ValueError as exc:
        assert "not found" in str(exc).lower()
    else:
        raise AssertionError("Expected an unknown workflow to fail")



def test_workflow_mutations_fail_closed_without_authentication(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    manager = WorkflowManager(ActionExecutor(), WorkflowStore(tmp_path / "locked.db"))
    try:
        manager.create("inspect", root)
    except PermissionError as exc:
        assert "Authentication" in str(exc)
    else:
        raise AssertionError("Unauthenticated workflow creation must be blocked")

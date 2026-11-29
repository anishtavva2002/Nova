from nova.architecture import Capability
from nova.execution import ActionExecutor, PermissionPolicy
from nova.orchestrator import NovaEngine
from nova.task_orchestration import TaskOrchestrator


def make_orchestrator(grants=None):
    policy = PermissionPolicy(granted=grants if grants is not None else {
        Capability.PERSONAL, Capability.SYSTEM_READ, Capability.FILESYSTEM_READ,
        Capability.PROJECT_INSPECT,
    })
    return TaskOrchestrator(ActionExecutor(policy))


def test_plan_creation_never_executes_and_requires_approval():
    orchestrator = make_orchestrator()
    plan = orchestrator.create("system status then system info")
    assert plan.status == "pending"
    assert not plan.approved
    assert len(plan.steps) == 2
    try:
        orchestrator.execute(plan.plan_id)
    except PermissionError:
        pass
    else:
        raise AssertionError("Unapproved plan must not execute")


def test_approved_multistep_plan_executes_in_order():
    orchestrator = make_orchestrator()
    plan = orchestrator.create("system status then system info")
    assert orchestrator.approve(plan.plan_id)
    report = orchestrator.execute(plan.plan_id)
    assert report.success
    assert len(report.outcomes) == 2
    assert plan.status == "completed"


def test_unknown_step_rejects_entire_plan():
    orchestrator = make_orchestrator()
    try:
        orchestrator.create("system status then run arbitrary shell command")
    except ValueError as exc:
        assert "Unsupported step" in str(exc)
    else:
        raise AssertionError("Unknown step must be rejected")


def test_permission_preflight_prevents_partial_execution():
    orchestrator = make_orchestrator({Capability.PERSONAL})
    plan = orchestrator.create("system status then inspect project .")
    orchestrator.approve(plan.plan_id)
    report = orchestrator.execute(plan.plan_id)
    assert report.blocked
    assert plan.status == "blocked"


def test_task_plan_cli_review_approve_execute(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path / "nova-home"))
    project = tmp_path / "project"
    project.mkdir()
    (project / "main.py").write_text("class Demo: pass\n", encoding="utf-8")
    engine = NovaEngine()
    preview = engine.handle(f"plan inspect project {project} then index project {project}")
    assert "Review-only" in preview
    plan_id = preview.splitlines()[0].split()[1].rstrip(":")
    assert "Files" not in preview
    assert "approved" in engine.handle(f"approve plan {plan_id}").lower()
    result = engine.handle(f"execute plan {plan_id}")
    assert "Plan:" in result
    assert "Inspected" in result
    assert "Indexed" in result


def test_test_execution_requires_plan_approval():
    orchestrator = make_orchestrator({
        Capability.PROJECT_INSPECT, Capability.PROCESS_EXECUTE,
    })
    plan = orchestrator.create("approve run tests .")
    assert plan.steps[0].requires_confirmation
    orchestrator.approve(plan.plan_id)
    report = orchestrator.execute(plan.plan_id)
    # The test path may fail if the current directory is not a project with pytest;
    # the key invariant is that it passes the explicit approval gate.
    assert report.outcomes

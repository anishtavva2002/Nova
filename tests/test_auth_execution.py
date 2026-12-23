from nova.architecture import ActionPlan, Capability, Domain, PlanStep
from nova.auth import AuthenticationManager
from nova.execution import ActionExecutor
from nova.policy import PermissionPolicy


def test_read_only_system_action_does_not_require_authentication():
    plan = ActionPlan(
        Domain.SYSTEM,
        "Read system information",
        (PlanStep("system.info", "Read system information", capability=Capability.SYSTEM_READ),),
    )
    executor = ActionExecutor(PermissionPolicy({Capability.SYSTEM_READ}))
    report = executor.execute(plan)
    assert report.success


def test_process_execution_requires_authentication_and_capability(tmp_path):
    plan = ActionPlan(
        Domain.DEVELOPER,
        "Run repository tests",
        (PlanStep(
            "tests.run", "Execute repository tests", {"path": str(tmp_path)},
            Capability.PROCESS_EXECUTE,
        ),),
    )
    policy = PermissionPolicy({Capability.PROCESS_EXECUTE})
    locked = ActionExecutor(policy)
    denied = locked.execute(plan)
    assert denied.blocked
    assert "Authentication required" in denied.outcomes[0].message

    auth = AuthenticationManager(tmp_path / "auth.json")
    auth.enroll("correct horse battery staple", "correct horse battery staple")
    auth.logout()
    executor = ActionExecutor(policy, authenticator=auth)
    denied = executor.execute(plan)
    assert denied.blocked
    assert "Authentication required" in denied.outcomes[0].message

    assert auth.authenticate("correct horse battery staple")
    # Authentication does not grant the execution capability by itself.
    denied = ActionExecutor(PermissionPolicy(set()), authenticator=auth).execute(plan)
    assert denied.blocked
    assert "Blocked by policy" in denied.outcomes[0].message



def test_execution_action_cannot_bypass_auth_by_claiming_read_capability(tmp_path):
    plan = ActionPlan(
        Domain.DEVELOPER,
        "Attempt to execute tests under a read capability",
        (PlanStep(
            "tests.run", "Execute repository tests", {"path": str(tmp_path)},
            Capability.PROJECT_INSPECT,
        ),),
    )
    executor = ActionExecutor(PermissionPolicy({Capability.PROJECT_INSPECT}))
    report = executor.execute(plan)
    assert report.blocked
    assert "Authentication required" in report.outcomes[0].message


def test_authentication_lockout_persists_across_manager_instances(tmp_path):
    import pytest

    credential_path = tmp_path / "auth.json"
    first = AuthenticationManager(
        credential_path, max_attempts=2, lockout_seconds=30
    )
    first.enroll("correct horse battery staple", "correct horse battery staple")
    first.logout()
    assert first.authenticate("wrong password") is False
    assert first.authenticate("wrong password") is False

    restarted = AuthenticationManager(
        credential_path, max_attempts=2, lockout_seconds=30
    )
    with pytest.raises(PermissionError, match="locked"):
        restarted.authenticate("correct horse battery staple")

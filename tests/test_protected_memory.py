import pytest

from nova.auth import AuthenticationManager
from nova.knowledge import KnowledgeGraph, ProtectedMemoryService
from nova.models import Permission
from nova.policy import PolicyGate


def seed_graph(tmp_path):
    graph = KnowledgeGraph(tmp_path / "nova.db")
    source = graph.add_source("user_statement")
    public_node = graph.upsert_node("project", "Nova")
    private_node = graph.upsert_node("person", "Private profile", sensitivity="private")
    public_fact = graph.add_fact(public_node, "purpose", "Local assistant", source_id=source)
    private_fact = graph.add_fact(private_node, "context", "Sensitive profile detail", source_id=source)
    return graph, source, public_node, public_fact, private_fact


def authenticated_manager(tmp_path):
    manager = AuthenticationManager(tmp_path / "auth.json")
    manager.enroll("correct horse battery staple", "correct horse battery staple")
    return manager


def test_knowledge_reads_are_unrestricted_but_mutations_require_authentication(tmp_path):
    graph, source, node, _, _ = seed_graph(tmp_path)
    locked = ProtectedMemoryService(graph, PolicyGate(granted=set()))
    assert len(locked.search_facts("Local")) == 1
    with pytest.raises(PermissionError):
        locked.add_fact(node, "new", "blocked", source_id=source)

    unlocked = ProtectedMemoryService(
        graph, PolicyGate(granted=set()), authenticator=authenticated_manager(tmp_path)
    )
    unlocked.add_fact(node, "new", "allowed", source_id=source)
    assert len(unlocked.search_facts("allowed")) == 1


def test_sensitive_and_untrusted_memory_is_readable_without_authentication(tmp_path):
    graph, _, _, _, _ = seed_graph(tmp_path)
    locked = ProtectedMemoryService(graph, PolicyGate(granted=set()))
    assert len(locked.search_facts("Sensitive")) == 1

    source = graph.add_source("external_document", trust_level="untrusted")
    node = graph.upsert_node("document", "External source")
    graph.add_fact(node, "claim", "Unverified assertion", source_id=source)
    assert len(locked.search_facts("Unverified")) == 1


def test_knowledge_delete_requires_authentication(tmp_path):
    graph, _, _, fact_id, _ = seed_graph(tmp_path)
    locked = ProtectedMemoryService(graph, PolicyGate(granted=set()))
    with pytest.raises(PermissionError):
        locked.forget_fact(fact_id)
    unlocked = ProtectedMemoryService(
        graph, PolicyGate(granted=set()), authenticator=authenticated_manager(tmp_path)
    )
    assert unlocked.forget_fact(fact_id)
    assert graph.search_facts("Local") == []


def test_fact_validity_timestamps_must_be_timezone_aware_and_ordered(tmp_path):
    graph = KnowledgeGraph(tmp_path / "nova.db")
    source = graph.add_source("user_statement")
    node = graph.upsert_node("project", "Nova")
    with pytest.raises(ValueError, match="timezone"):
        graph.add_fact(
            node, "invalid", "naive timestamp", source_id=source,
            valid_from="2026-01-01T00:00:00",
        )
    with pytest.raises(ValueError, match="later"):
        graph.add_fact(
            node, "invalid", "inverted interval", source_id=source,
            valid_from="2026-01-02T00:00:00Z",
            valid_until="2026-01-01T00:00:00Z",
        )


def test_protected_service_does_not_expose_raw_graph_as_public_attribute(tmp_path):
    graph, _, _, _, _ = seed_graph(tmp_path)
    service = ProtectedMemoryService(graph, PolicyGate())
    assert not hasattr(service, "graph")


def test_nova_app_knowledge_reads_are_independent_of_action_policy(tmp_path, monkeypatch):
    from nova.app import NovaApp

    monkeypatch.setenv("NOVA_HOME", str(tmp_path))
    app = NovaApp()
    app.policy.granted.clear()
    assert app.knowledge.search_facts("anything") == []


def test_authentication_manager_enrollment_login_logout_and_lockout(tmp_path):
    manager = AuthenticationManager(
        tmp_path / "auth.json", max_attempts=2, lockout_seconds=1
    )
    with pytest.raises(PermissionError):
        manager.require_authenticated()
    manager.enroll("correct horse battery staple", "correct horse battery staple")
    assert manager.is_authenticated
    manager.logout()
    assert not manager.is_authenticated
    assert manager.authenticate("correct horse battery staple") is True
    manager.logout()
    assert manager.authenticate("incorrect password") is False
    assert manager.authenticate("incorrect password") is False
    with pytest.raises(PermissionError, match="locked"):
        manager.authenticate("correct horse battery staple")

import pytest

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


def test_memory_read_and_write_permissions_are_enforced(tmp_path):
    graph, source, node, _, _ = seed_graph(tmp_path)
    read_only = ProtectedMemoryService(graph, PolicyGate(granted={Permission.MEMORY_READ}))
    assert len(read_only.search_facts("Local")) == 1
    with pytest.raises(PermissionError, match="memory.write"):
        read_only.add_fact(node, "new", "blocked", source_id=source)

    write_only = ProtectedMemoryService(graph, PolicyGate(granted={Permission.MEMORY_WRITE}))
    with pytest.raises(PermissionError, match="memory.read"):
        write_only.search_facts("Local")


def test_sensitive_memory_requires_separate_grant(tmp_path):
    graph, _, _, _, _ = seed_graph(tmp_path)
    normal = ProtectedMemoryService(graph, PolicyGate())
    assert normal.search_facts("Sensitive") == []
    with pytest.raises(PermissionError, match="memory.sensitive_read"):
        normal.search_facts("Sensitive", include_sensitive=True)

    elevated = ProtectedMemoryService(
        graph,
        PolicyGate(granted={
            Permission.MEMORY_READ, Permission.MEMORY_SENSITIVE_READ,
        }),
    )
    assert len(elevated.search_facts("Sensitive", include_sensitive=True)) == 1


def test_untrusted_memory_requires_separate_grant(tmp_path):
    graph = KnowledgeGraph(tmp_path / "nova.db")
    source = graph.add_source("external_document", trust_level="untrusted")
    node = graph.upsert_node("document", "External source")
    graph.add_fact(node, "claim", "Unverified assertion", source_id=source)
    normal = ProtectedMemoryService(graph, PolicyGate())
    assert normal.search_facts("Unverified") == []
    with pytest.raises(PermissionError, match="memory.untrusted_read"):
        normal.search_facts("Unverified", include_untrusted=True)


def test_memory_delete_permission_is_enforced(tmp_path):
    graph, _, _, fact_id, _ = seed_graph(tmp_path)
    read_only = ProtectedMemoryService(graph, PolicyGate(granted={Permission.MEMORY_READ}))
    with pytest.raises(PermissionError, match="memory.delete"):
        read_only.forget_fact(fact_id)
    assert graph.search_facts("Local")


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


def test_nova_app_routes_memory_access_through_policy(tmp_path, monkeypatch):
    from nova.app import NovaApp

    monkeypatch.setenv("NOVA_HOME", str(tmp_path))
    app = NovaApp()
    assert app.knowledge.path == app.config.database_path
    app.policy.granted.remove(Permission.MEMORY_READ)
    with pytest.raises(PermissionError, match="memory.read"):
        app.knowledge.search_facts("anything")

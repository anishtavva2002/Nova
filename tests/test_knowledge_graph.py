import pytest

from nova.knowledge import KnowledgeGraph, MemoryRetriever


def make_graph(tmp_path):
    graph = KnowledgeGraph(tmp_path / "knowledge.db")
    source = graph.add_source("user_statement", source_reference="conversation:test")
    return graph, source


def test_nodes_facts_and_provenance_round_trip(tmp_path):
    graph, source = make_graph(tmp_path)
    project = graph.upsert_node("project", "Nova", metadata={"status": "active"})
    fact_id = graph.add_fact(project, "purpose", "Local-first personal AI assistant",
                             source_id=source, confidence=0.95)
    facts = graph.search_facts("personal AI")
    assert len(facts) == 1
    assert facts[0].id == fact_id
    assert facts[0].subject_name == "Nova"
    assert facts[0].source_type == "user_statement"
    assert facts[0].trust_level == "user"
    assert graph.get_node(project).metadata["status"] == "active"


def test_relationships_are_traversable_and_bounded(tmp_path):
    graph, source = make_graph(tmp_path)
    nova = graph.upsert_node("project", "Nova")
    repo = graph.upsert_node("repository", "Nova GitHub")
    task = graph.upsert_node("task", "Build memory graph")
    graph.add_relationship(nova, repo, "REFERENCES", source_id=source)
    graph.add_relationship(nova, task, "HAS_TASK", source_id=source)
    results = graph.related(nova, depth=2, limit=1)
    assert len(results) == 1
    assert results[0].relation_type in {"REFERENCES", "HAS_TASK"}


def test_user_correction_can_supersede_without_erasing_history(tmp_path):
    graph, source = make_graph(tmp_path)
    person = graph.upsert_node("person", "User")
    old = graph.add_fact(person, "preferred_language", "Python", source_id=source)
    new = graph.add_fact(person, "preferred_language", "Java", source_id=source,
                         supersedes_fact_id=old)
    assert graph.search_facts("Python") == []
    assert graph.search_facts("Java")[0].id == new
    assert len(graph.audit_history()) >= 4


def test_sensitive_facts_are_excluded_by_default(tmp_path):
    graph, source = make_graph(tmp_path)
    person = graph.upsert_node("person", "Account", sensitivity="private")
    graph.add_fact(person, "note", "Private account context", source_id=source)
    assert graph.search_facts("Private") == []
    assert len(graph.search_facts("Private", include_sensitive=True)) == 1


def test_secret_like_values_are_rejected(tmp_path):
    graph, source = make_graph(tmp_path)
    project = graph.upsert_node("project", "Nova")
    with pytest.raises(ValueError, match="credential"):
        graph.add_fact(project, "config", "api_key=supersecretvalue123", source_id=source)


def test_validation_rejects_unknown_types_and_relationships(tmp_path):
    graph, source = make_graph(tmp_path)
    with pytest.raises(ValueError):
        graph.upsert_node("shell_command", "danger")
    node = graph.upsert_node("project", "Nova")
    with pytest.raises(ValueError):
        graph.add_relationship(node, node, "CAN_EXECUTE", source_id=source)


def test_like_wildcards_are_literal_and_limits_are_clamped(tmp_path):
    graph, source = make_graph(tmp_path)
    node = graph.upsert_node("concept", "Percent")
    graph.add_fact(node, "literal", "100%_safe", source_id=source)
    assert len(graph.search_facts("%_safe", limit=500)) == 1
    assert graph.search_facts("not-present", limit=0) == []


def test_forget_is_audited(tmp_path):
    graph, source = make_graph(tmp_path)
    node = graph.upsert_node("project", "Nova")
    fact_id = graph.add_fact(node, "temporary", "remove me", source_id=source)
    assert graph.forget_fact(fact_id)
    assert not graph.forget_fact(fact_id)
    assert graph.audit_history()[0]["operation"] == "delete"


def test_retriever_returns_compact_bounded_context(tmp_path):
    graph, source = make_graph(tmp_path)
    node = graph.upsert_node("project", "Nova")
    other = graph.upsert_node("technology", "SQLite")
    graph.add_fact(node, "storage", "SQLite is authoritative", source_id=source)
    graph.add_relationship(node, other, "USES", source_id=source)
    result = MemoryRetriever(graph).retrieve("SQLite", max_items=5)
    assert len(result["facts"]) == 1
    assert len(result["relationships"]) == 1


def test_private_subject_cannot_be_downgraded_to_public_fact(tmp_path):
    graph, source = make_graph(tmp_path)
    node = graph.upsert_node("person", "Private Person", sensitivity="private")
    with pytest.raises(ValueError, match="less sensitive"):
        graph.add_fact(node, "profile", "should stay private", source_id=source,
                       sensitivity="public")


def test_untrusted_sources_are_excluded_until_explicitly_requested(tmp_path):
    graph = KnowledgeGraph(tmp_path / "knowledge.db")
    source = graph.add_source("external_document", trust_level="untrusted")
    node = graph.upsert_node("document", "External note")
    graph.add_fact(node, "claim", "unverified claim", source_id=source)
    assert graph.search_facts("unverified") == []
    assert len(graph.search_facts("unverified", include_untrusted=True)) == 1


def test_untrusted_relationships_are_not_traversed_by_default(tmp_path):
    graph = KnowledgeGraph(tmp_path / "knowledge.db")
    source = graph.add_source("external_document", trust_level="untrusted")
    first = graph.upsert_node("project", "Nova")
    second = graph.upsert_node("technology", "Unknown dependency")
    graph.add_relationship(first, second, "DEPENDS_ON", source_id=source)
    assert graph.related(first) == []
    assert len(graph.related(first, include_untrusted=True)) == 1


def test_node_sensitivity_cannot_be_lowered_implicitly(tmp_path):
    graph, _ = make_graph(tmp_path)
    graph.upsert_node("person", "Private Person", sensitivity="private")
    with pytest.raises(ValueError, match="cannot be lowered"):
        graph.upsert_node("person", "Private Person", sensitivity="public")


def test_retriever_marks_context_truncation(tmp_path):
    graph, source = make_graph(tmp_path)
    node = graph.upsert_node("project", "Nova")
    graph.add_fact(node, "first", "matching phrase alpha", source_id=source)
    graph.add_fact(node, "second", "matching phrase beta", source_id=source)
    result = MemoryRetriever(graph).retrieve("matching phrase", max_items=1)
    assert len(result["facts"]) == 1
    assert result["truncated"] is True

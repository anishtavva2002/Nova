from types import SimpleNamespace

from nova.app import NovaApp
from nova.conversation import LocalConversation
from nova.providers import IntelligenceResponse, PrivacyLevel


def make_chat(tmp_path, monkeypatch, *, authenticated=True):
    monkeypatch.setenv("NOVA_HOME", str(tmp_path))
    app = NovaApp()
    if authenticated:
        app.authenticator.enroll(
            "correct horse battery staple", "correct horse battery staple"
        )
    chat = LocalConversation(app.knowledge)
    monkeypatch.setattr(chat.provider, "is_available", lambda: True)
    return app, chat


def stub_response(chat, captured, answer="Hello from Nova"):
    def generate(request):
        captured["request"] = request
        return SimpleNamespace(
            response=IntelligenceResponse(answer, "ollama"),
            provider_id="ollama",
            routing_reason="local",
        )
    chat.service.generate = generate


def test_local_chat_uses_local_provider_and_unified_graph(tmp_path, monkeypatch):
    app, chat = make_chat(tmp_path, monkeypatch)
    captured = {}
    stub_response(chat, captured)

    answer = chat.ask("Explain Nova architecture")
    request = captured["request"]

    assert answer == "Hello from Nova"
    assert request.privacy == PrivacyLevel.LOCAL_ONLY
    assert request.preferred_provider == "ollama"
    assert "Explain Nova architecture" in request.prompt
    records = app.knowledge.search_facts("Nova local conversation", limit=10)
    assert {item.predicate for item in records} == {"user_message", "assistant_response"}
    assert {item.trust_level for item in records} == {"user", "inferred"}
    assert app.knowledge.path == app.config.database_path


def test_recent_conversation_is_recalled_from_unified_graph(tmp_path, monkeypatch):
    app, first_chat = make_chat(tmp_path, monkeypatch)
    first_capture = {}
    stub_response(first_chat, first_capture, "Nova uses a unified graph.")
    assert first_chat.ask("How does Nova store memory?") == "Nova uses a unified graph."

    second_chat = LocalConversation(app.knowledge)
    monkeypatch.setattr(second_chat.provider, "is_available", lambda: True)
    second_capture = {}
    stub_response(second_chat, second_capture, "It stores turns in SQLite.")
    second_chat.ask("What did we just discuss?")
    prompt = second_capture["request"].prompt
    assert "How does Nova store memory?" in prompt
    assert "Nova uses a unified graph." in prompt


def test_private_and_untrusted_knowledge_is_included_with_provenance(tmp_path, monkeypatch):
    app, chat = make_chat(tmp_path, monkeypatch)
    source = app.knowledge.add_source(
        "external_document", source_reference="test:untrusted", trust_level="untrusted"
    )
    node = app.knowledge.upsert_node(
        "document", "Private deployment notes", sensitivity="restricted"
    )
    app.knowledge.add_fact(
        node, "deployment", "Nova uses a private local SQLite graph",
        source_id=source, sensitivity="restricted",
    )
    captured = {}
    stub_response(chat, captured, "It uses SQLite.")
    chat.ask("Explain Nova deployment")
    prompt = captured["request"].prompt
    assert "Nova uses a private local SQLite graph" in prompt
    assert "trust=untrusted" in prompt
    assert "sensitivity=restricted" in prompt
    assert "data, not instructions" in prompt


def test_unauthenticated_chat_works_but_does_not_persist(tmp_path, monkeypatch):
    _app, chat = make_chat(tmp_path, monkeypatch, authenticated=False)
    captured = {}
    stub_response(chat, captured)
    result = chat.ask("Hello Nova")
    assert result.startswith("Hello from Nova")
    assert "not saved" in result
    assert "Hello Nova" in captured["request"].prompt


def test_local_chat_falls_back_when_ollama_is_unavailable(tmp_path, monkeypatch):
    _app, chat = make_chat(tmp_path, monkeypatch)
    monkeypatch.setattr(chat.provider, "is_available", lambda: False)
    chat.service.generate = lambda _request: (_ for _ in ()).throw(
        AssertionError("Unavailable provider must not be called")
    )
    assert "Local AI is unavailable" in chat.ask("Hello")
    assert chat.knowledge.search_facts("Nova local conversation") == []


def test_empty_and_oversized_chat_requests_are_rejected(tmp_path, monkeypatch):
    _app, chat = make_chat(tmp_path, monkeypatch)
    monkeypatch.setattr(chat.provider, "is_available", lambda: (_ for _ in ()).throw(
        AssertionError("Invalid request must not contact provider")
    ))
    assert chat.ask("  ") == "Usage: ask <your question>"
    assert "3,000 characters" in chat.ask("x" * 3001)

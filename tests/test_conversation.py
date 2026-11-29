from types import SimpleNamespace

from nova.conversation import LocalConversation
from nova.providers import IntelligenceResponse, PrivacyLevel


def test_local_chat_uses_local_provider_and_persists_turn(tmp_path, monkeypatch):
    chat = LocalConversation(tmp_path / "nova.db")
    captured = {}

    monkeypatch.setattr(chat.provider, "is_available", lambda: True)

    def generate(request):
        captured["request"] = request
        return SimpleNamespace(
            response=IntelligenceResponse("Hello from Nova", "ollama"),
            provider_id="ollama",
            routing_reason="local",
        )

    monkeypatch.setattr(chat.service, "generate", generate)

    answer = chat.ask("Explain Nova architecture")
    request = captured["request"]

    assert answer == "Hello from Nova"
    assert request.privacy == PrivacyLevel.LOCAL_ONLY
    assert request.preferred_provider == "ollama"
    assert "Explain Nova architecture" in request.prompt
    turns = chat.store.recent_turns()
    assert len(turns) == 1
    assert turns[0]["user_text"] == "Explain Nova architecture"
    assert turns[0]["response_text"] == "Hello from Nova"


def test_local_chat_includes_relevant_user_approved_memory(tmp_path, monkeypatch):
    chat = LocalConversation(tmp_path / "nova.db")
    chat.store.remember("preferred_language", "Java", category="preference")
    monkeypatch.setattr(chat.provider, "is_available", lambda: True)
    captured = {}

    def generate(request):
        captured["prompt"] = request.prompt
        return SimpleNamespace(
            response=IntelligenceResponse("Java is suitable here.", "ollama"),
            provider_id="ollama",
            routing_reason="local",
        )

    monkeypatch.setattr(chat.service, "generate", generate)
    chat.ask("Tell me about Java development")
    assert "preferred_language: Java" in captured["prompt"]


def test_local_chat_falls_back_when_ollama_is_unavailable(tmp_path, monkeypatch):
    chat = LocalConversation(tmp_path / "nova.db")
    monkeypatch.setattr(chat.provider, "is_available", lambda: False)

    def should_not_generate(_request):
        raise AssertionError("Unavailable provider must not be called")

    monkeypatch.setattr(chat.service, "generate", should_not_generate)
    result = chat.ask("Hello")
    assert "Local AI is unavailable" in result
    assert chat.store.recent_turns() == []


def test_empty_chat_request_is_rejected_without_provider_check(tmp_path, monkeypatch):
    chat = LocalConversation(tmp_path / "nova.db")

    def should_not_check():
        raise AssertionError("Empty request must not contact provider")

    monkeypatch.setattr(chat.provider, "is_available", should_not_check)
    assert chat.ask("  ") == "Usage: ask <your question>"

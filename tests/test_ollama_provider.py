import json

import pytest

from nova.ollama_provider import OllamaError, OllamaProvider, OllamaSettings
from nova.providers import IntelligenceRequest, PrivacyLevel, ProviderRegistry
from nova.service import IntelligenceService


class FakeHTTPResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, *args):
        return json.dumps(self.payload).encode("utf-8")


def test_settings_reject_remote_endpoint():
    with pytest.raises(ValueError, match="loopback"):
        OllamaSettings(base_url="http://example.com:11434")


def test_settings_reject_invalid_context():
    with pytest.raises(ValueError):
        OllamaSettings(context_tokens=256)


def test_health_check_uses_local_tags_endpoint(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, timeout))
        return FakeHTTPResponse({})

    monkeypatch.setattr("nova.ollama_provider._open_local", fake_urlopen)
    provider = OllamaProvider()
    assert provider.is_available()
    assert calls[0][0] == "http://127.0.0.1:11434/api/tags"
    assert calls[0][1] == 1.0


def test_health_check_returns_false_when_ollama_is_down(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("nova.ollama_provider._open_local", fail)
    assert not OllamaProvider().is_available()


def test_generate_posts_bounded_request_and_unloads_model(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeHTTPResponse({
            "message": {"content": "Hello from Nova"},
            "prompt_eval_count": 12,
            "eval_count": 4,
        })

    monkeypatch.setattr("nova.ollama_provider._open_local", fake_urlopen)
    provider = OllamaProvider(OllamaSettings(model="llama3.2", keep_alive=0))
    result = provider.generate(IntelligenceRequest(
        "chat", "Hello", max_output_tokens=100
    ))

    request = captured["request"]
    payload = json.loads(request.data.decode("utf-8"))
    assert request.full_url.endswith("/api/chat")
    assert payload["model"] == "llama3.2"
    assert payload["stream"] is False
    assert payload["keep_alive"] == 0
    assert payload["options"]["num_ctx"] == 4096
    assert payload["options"]["num_predict"] == 100
    assert captured["timeout"] == 60.0
    assert result.text == "Hello from Nova"
    assert result.provider_id == "ollama"
    assert result.input_tokens == 12
    assert result.output_tokens == 4


def test_generate_rejects_prompt_over_context_budget(monkeypatch):
    def should_not_be_called(*args, **kwargs):
        raise AssertionError("HTTP request must not be sent")

    monkeypatch.setattr("nova.ollama_provider._open_local", should_not_be_called)
    provider = OllamaProvider(OllamaSettings(context_tokens=512, max_output_tokens=128))
    request = IntelligenceRequest("chat", "x" * 2000, max_output_tokens=128)
    with pytest.raises(OllamaError, match="context budget"):
        provider.generate(request)


def test_generate_rejects_malformed_response(monkeypatch):
    class BadResponse(FakeHTTPResponse):
        def read(self, *args):
            return b'{"unexpected": true}'

    monkeypatch.setattr("nova.ollama_provider._open_local", lambda *a, **k: BadResponse({}))
    with pytest.raises(OllamaError, match="message.content"):
        OllamaProvider().generate(IntelligenceRequest("chat", "hello"))


def test_service_routes_and_executes_registered_provider():
    class FakeProvider:
        provider_id = "local-test"
        from nova.providers import ProviderKind
        kind = ProviderKind.LOCAL
        capabilities = frozenset({"chat"})
        max_context_tokens = 2048

        def is_available(self):
            return True

        def generate(self, request):
            from nova.providers import IntelligenceResponse
            return IntelligenceResponse("response", self.provider_id)

    registry = ProviderRegistry()
    registry.register(FakeProvider())
    result = IntelligenceService(registry).generate(
        IntelligenceRequest("chat", "hello", required_capabilities=frozenset({"chat"}))
    )
    assert result.response.text == "response"
    assert result.provider_id == "local-test"
    assert "local" in result.routing_reason


def test_service_does_not_route_private_request_to_remote_provider():
    class RemoteProvider:
        provider_id = "remote-test"
        from nova.providers import ProviderKind
        kind = ProviderKind.REMOTE
        capabilities = frozenset({"chat"})
        max_context_tokens = 8192

        def is_available(self):
            return True

        def generate(self, request):
            raise AssertionError("Remote provider must not receive private data")

    registry = ProviderRegistry()
    registry.register(RemoteProvider())
    service = IntelligenceService(registry)
    with pytest.raises(Exception):
        service.generate(IntelligenceRequest(
            "chat", "private", privacy=PrivacyLevel.PRIVATE,
            required_capabilities=frozenset({"chat"})
        ))


def test_generate_rejects_oversized_response(monkeypatch):
    class LargeResponse(FakeHTTPResponse):
        def read(self, amount=None):
            return b"x" * 4_000_001

    monkeypatch.setattr("nova.ollama_provider._open_local", lambda *a, **k: LargeResponse({}))
    with pytest.raises(OllamaError, match="4 MB"):
        OllamaProvider().generate(IntelligenceRequest("chat", "hello"))


def test_local_transport_ignores_proxy_and_disables_redirects(monkeypatch):
    from urllib.request import Request as RequestForTest

    from nova.ollama_provider import _open_local

    captured = {}

    class FakeOpener:
        def open(self, request, timeout):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            return FakeHTTPResponse({})

    def fake_build_opener(*handlers):
        captured["handlers"] = handlers
        return FakeOpener()

    monkeypatch.setattr("nova.ollama_provider.build_opener", fake_build_opener)
    _open_local(RequestForTest("http://127.0.0.1:11434/api/tags"), 1.0)
    assert any(type(item).__name__ == "ProxyHandler" for item in captured["handlers"])
    assert any(type(item).__name__ == "_NoRedirect" for item in captured["handlers"])

import pytest

from nova.providers import (
    IntelligenceRequest,
    IntelligenceResponse,
    PrivacyLevel,
    ProviderKind,
    ProviderRegistry,
)
from nova.resources import ResourceManager
from nova.routing import IntelligenceRouter, NoProviderAvailable


class FakeProvider:
    def __init__(self, provider_id, kind, capabilities=frozenset(), available=True,
                 max_context_tokens=4096):
        self.provider_id = provider_id
        self.kind = kind
        self.capabilities = frozenset(capabilities)
        self.max_context_tokens = max_context_tokens
        self.available = available

    def is_available(self):
        return self.available

    def generate(self, request):
        return IntelligenceResponse("ok", self.provider_id)


def test_request_validates_inputs():
    with pytest.raises(ValueError):
        IntelligenceRequest("", "hello")
    with pytest.raises(ValueError):
        IntelligenceRequest("chat", "hello", complexity=6)


def test_registry_rejects_duplicate_provider():
    registry = ProviderRegistry()
    registry.register(FakeProvider("local", ProviderKind.LOCAL))
    with pytest.raises(ValueError):
        registry.register(FakeProvider("local", ProviderKind.LOCAL))


def test_router_never_sends_local_only_request_remote():
    registry = ProviderRegistry()
    registry.register(FakeProvider("remote", ProviderKind.REMOTE, {"reasoning"}))
    with pytest.raises(NoProviderAvailable):
        IntelligenceRouter(registry).select(
            IntelligenceRequest("reason", "private data",
                                required_capabilities=frozenset({"reasoning"}))
        )


def test_router_uses_remote_for_complexity_only_when_allowed():
    registry = ProviderRegistry()
    registry.register(FakeProvider("local", ProviderKind.LOCAL, {"reasoning"}))
    registry.register(FakeProvider("remote", ProviderKind.REMOTE, {"reasoning"},
                                   max_context_tokens=32000))
    router = IntelligenceRouter(registry)
    private = router.select(IntelligenceRequest(
        "reason", "prompt", complexity=5, required_capabilities=frozenset({"reasoning"})
    ))
    allowed = router.select(IntelligenceRequest(
        "reason", "prompt", complexity=5, privacy=PrivacyLevel.REMOTE_ALLOWED,
        required_capabilities=frozenset({"reasoning"})
    ))
    assert private.provider_id == "local"
    assert allowed.provider_id == "remote"


def test_router_checks_capabilities_and_availability():
    registry = ProviderRegistry()
    registry.register(FakeProvider("offline", ProviderKind.LOCAL, {"chat"}, available=False))
    registry.register(FakeProvider("basic", ProviderKind.LOCAL, {"chat"}))
    decision = IntelligenceRouter(registry).select(
        IntelligenceRequest("chat", "prompt", required_capabilities=frozenset({"chat"}))
    )
    assert decision.provider_id == "basic"


def test_router_honors_preferred_provider_when_eligible():
    registry = ProviderRegistry()
    registry.register(FakeProvider("large-local", ProviderKind.LOCAL, {"chat"}, max_context_tokens=64000))
    registry.register(FakeProvider("preferred", ProviderKind.LOCAL, {"chat"}, max_context_tokens=2048))
    decision = IntelligenceRouter(registry).select(
        IntelligenceRequest("chat", "prompt", preferred_provider="preferred",
                            required_capabilities=frozenset({"chat"}))
    )
    assert decision.provider_id == "preferred"


def test_resource_manager_loads_lazily_and_unloads_lru():
    created = []
    closed = []

    class Resource:
        def __init__(self, name):
            self.name = name
            created.append(name)

        def close(self):
            closed.append(self.name)

    manager = ResourceManager(max_loaded=1)
    manager.register("first", lambda: Resource("first"))
    manager.register("second", lambda: Resource("second"))
    assert created == []
    with manager.lease("first") as item:
        assert item.name == "first"
    with manager.lease("second") as item:
        assert item.name == "second"
    assert created == ["first", "second"]
    assert closed == ["first"]
    assert manager.snapshot().loaded == ("second",)
    assert manager.unload("second")
    assert closed == ["first", "second"]


def test_active_resource_cannot_be_unloaded():
    manager = ResourceManager()
    manager.register("worker", object)
    with manager.lease("worker"):
        with pytest.raises(RuntimeError):
            manager.unload("worker")
    assert manager.unload("worker")


def test_resource_manager_rejects_invalid_limits():
    with pytest.raises(ValueError):
        ResourceManager(max_loaded=0)

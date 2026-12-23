"""Provider contracts and registry for Nova's model-optional intelligence layer.

This module has no third-party dependencies and never starts a provider by itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol, runtime_checkable


class ProviderKind(str, Enum):
    DETERMINISTIC = "deterministic"
    LOCAL = "local"
    REMOTE = "remote"


class PrivacyLevel(str, Enum):
    LOCAL_ONLY = "local_only"
    PRIVATE = "private"
    REMOTE_ALLOWED = "remote_allowed"


@dataclass(frozen=True)
class IntelligenceRequest:
    """A normalized request presented to the intelligence router."""

    task: str
    prompt: str
    complexity: int = 1
    privacy: PrivacyLevel = PrivacyLevel.LOCAL_ONLY
    required_capabilities: frozenset[str] = field(default_factory=frozenset)
    preferred_provider: str | None = None
    max_output_tokens: int = 1024

    def __post_init__(self) -> None:
        if not self.task.strip():
            raise ValueError("Task must not be empty.")
        if not self.prompt.strip():
            raise ValueError("Prompt must not be empty.")
        if not 1 <= self.complexity <= 5:
            raise ValueError("Complexity must be between 1 and 5.")
        if not 1 <= self.max_output_tokens <= 32768:
            raise ValueError("max_output_tokens must be between 1 and 32768.")


@dataclass(frozen=True)
class IntelligenceResponse:
    text: str
    provider_id: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class Provider(Protocol):
    """Contract implemented by optional deterministic, local or remote providers."""

    provider_id: str
    kind: ProviderKind
    capabilities: frozenset[str]
    max_context_tokens: int

    def is_available(self) -> bool:
        """Return whether the provider can serve a request without starting it."""
        ...

    def generate(self, request: IntelligenceRequest) -> IntelligenceResponse:
        """Generate a response. Implementations own their connection lifecycle."""
        ...


class ProviderRegistry:
    """Small in-memory registry; registration never initializes provider resources."""

    def __init__(self) -> None:
        self._providers: dict[str, Provider] = {}

    def register(self, provider: Provider) -> None:
        provider_id = provider.provider_id.strip()
        if not provider_id:
            raise ValueError("Provider ID must not be empty.")
        if provider_id in self._providers:
            raise ValueError(f"Provider '{provider_id}' is already registered.")
        if provider.max_context_tokens < 1:
            raise ValueError("Provider max_context_tokens must be positive.")
        self._providers[provider_id] = provider

    def get(self, provider_id: str) -> Provider:
        try:
            return self._providers[provider_id]
        except KeyError as exc:
            raise KeyError(f"Unknown provider: {provider_id}") from exc

    def all(self) -> tuple[Provider, ...]:
        return tuple(self._providers.values())

    def remove(self, provider_id: str) -> bool:
        return self._providers.pop(provider_id, None) is not None

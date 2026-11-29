"""Capability- and privacy-aware provider selection for Nova."""
from __future__ import annotations

from dataclasses import dataclass

from nova.providers import (
    IntelligenceRequest,
    PrivacyLevel,
    Provider,
    ProviderKind,
    ProviderRegistry,
)


@dataclass(frozen=True)
class RoutingDecision:
    provider_id: str
    reason: str


class NoProviderAvailable(RuntimeError):
    """Raised when no configured provider satisfies a request."""


class IntelligenceRouter:
    """Select providers without forcing every request through an LLM.

    Deterministic application skills remain the preferred path for known commands.
    This router handles requests explicitly delegated to the intelligence layer.
    """

    def __init__(self, registry: ProviderRegistry) -> None:
        self.registry = registry

    @staticmethod
    def _eligible(provider: Provider, request: IntelligenceRequest) -> bool:
        if not provider.is_available():
            return False
        if not request.required_capabilities.issubset(provider.capabilities):
            return False
        if request.privacy in {PrivacyLevel.LOCAL_ONLY, PrivacyLevel.PRIVATE}:
            if provider.kind == ProviderKind.REMOTE:
                return False
        return True

    def select(self, request: IntelligenceRequest) -> RoutingDecision:
        providers = list(self.registry.all())
        if request.preferred_provider:
            preferred = [p for p in providers if p.provider_id == request.preferred_provider]
            if not preferred:
                raise NoProviderAvailable(
                    f"Preferred provider '{request.preferred_provider}' is not registered."
                )
            providers = preferred + [p for p in providers if p.provider_id != request.preferred_provider]

        eligible = [p for p in providers if self._eligible(p, request)]
        if not eligible:
            raise NoProviderAvailable(
                "No configured provider satisfies availability, privacy and capability requirements."
            )

        if request.privacy == PrivacyLevel.REMOTE_ALLOWED and request.complexity >= 4:
            eligible.sort(key=lambda p: (
                p.kind != ProviderKind.REMOTE, -p.max_context_tokens, p.provider_id
            ))
            reason = "Remote processing is explicitly allowed for a high-complexity request."
        else:
            eligible.sort(key=lambda p: (
                p.kind == ProviderKind.REMOTE, -p.max_context_tokens, p.provider_id
            ))
            reason = "Selected the best eligible local provider; remote use was not required."

        chosen = eligible[0]
        if request.preferred_provider == chosen.provider_id:
            reason = f"Selected the explicitly preferred provider '{chosen.provider_id}'."
        return RoutingDecision(chosen.provider_id, reason)

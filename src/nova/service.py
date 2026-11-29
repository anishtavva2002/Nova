"""Execution service joining provider routing and generation."""
from __future__ import annotations

from dataclasses import dataclass

from nova.providers import IntelligenceRequest, IntelligenceResponse, ProviderRegistry
from nova.routing import IntelligenceRouter


@dataclass(frozen=True)
class IntelligenceResult:
    response: IntelligenceResponse
    provider_id: str
    routing_reason: str


class IntelligenceService:
    """Route and execute one intelligence request.

    The service does not create providers or enable remote access. The application
    must explicitly register configured providers before calling it.
    """

    def __init__(self, registry: ProviderRegistry) -> None:
        self.registry = registry
        self.router = IntelligenceRouter(registry)

    def generate(self, request: IntelligenceRequest) -> IntelligenceResult:
        decision = self.router.select(request)
        provider = self.registry.get(decision.provider_id)
        response = provider.generate(request)
        if response.provider_id != decision.provider_id:
            raise RuntimeError(
                "Provider response identity did not match the selected provider."
            )
        return IntelligenceResult(
            response=response,
            provider_id=decision.provider_id,
            routing_reason=decision.reason,
        )

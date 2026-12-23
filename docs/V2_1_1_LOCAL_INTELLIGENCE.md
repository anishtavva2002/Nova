# Nova v2.1.1 — Local Intelligence Integration

## Ollama adapter

Nova now includes an optional Ollama adapter implemented with Python's standard library. It connects to an already-running local Ollama service; it does not launch Ollama, download models, or require a new package dependency.

Defaults:
- Model: `llama3.2` (configurable)
- Endpoint: `http://127.0.0.1:11434`
- Context: 4096 tokens (configurable)
- Output limit: 1024 tokens maximum by default
- Request timeout: 60 seconds
- Health-check timeout: 1 second
- Model retention: `keep_alive=0`, asking Ollama to unload the model after generation

The adapter only accepts loopback endpoints, bypasses environment-configured HTTP proxies, rejects redirects, and caps response bodies at 4 MB. This prevents a provider configured as local from silently forwarding prompts to a LAN, proxy, or internet host. A future remote provider must be a separate integration with explicit opt-in.

## Usage

```python
from nova.ollama_provider import OllamaProvider, OllamaSettings
from nova.providers import IntelligenceRequest, ProviderRegistry
from nova.service import IntelligenceService

registry = ProviderRegistry()
registry.register(OllamaProvider(OllamaSettings(model="llama3.2")))

service = IntelligenceService(registry)
result = service.generate(
    IntelligenceRequest(
        task="chat",
        prompt="Explain dependency injection in Java.",
        complexity=3,
        required_capabilities=frozenset({"chat"}),
        max_output_tokens=512,
    )
)
print(result.response.text)
print("Provider:", result.provider_id)
print("Routing:", result.routing_reason)
```

Start Ollama and pull a model separately using Ollama's official instructions. Nova never performs either action automatically. If Ollama is not running or the model is unavailable, the adapter reports an error; existing deterministic Nova commands continue to work.

## Scope

This milestone adds a working provider execution service and local Ollama adapter. It does not yet wire free-form prompts into the existing CLI's unknown-command handler. That integration will be a separate change after command UX, consent and fallback behavior are designed and tested.

## Tests

Run `python -m pytest -q`. Tests mock the HTTP boundary and do not require Ollama, a downloaded model, network access, or API credentials.

# Nova v2.1 — Adaptive Core Foundation

## Design objective

Nova should reduce idle resource consumption without imposing a ceiling on its capabilities. Capability breadth and resource consumption are separate concerns: optional components are loaded only when needed, and provider choice is based on task requirements, privacy and explicit configuration.

## What this foundation adds

- **Provider contracts:** a dependency-free interface for deterministic, local and remote intelligence providers.
- **Provider registry:** registering a provider does not start a model, open a network connection or allocate inference resources.
- **Adaptive routing:** checks provider availability, declared capabilities, request complexity and privacy requirements.
- **Resource lifecycle manager:** lazily creates components, bounds loaded resources and concurrent leases, and evicts least-recently-used idle components.
- **No mandatory model:** Nova continues to work without Ollama, API keys, cloud connectivity or additional dependencies.

## Privacy behavior

LOCAL_ONLY and PRIVATE requests cannot be routed to a remote provider. Remote providers are eligible only when the caller explicitly sets REMOTE_ALLOWED. This setting is a routing permission, not a guarantee that a provider is trustworthy; users must still configure and evaluate each provider.

## Resource lifecycle

ResourceManager accepts factories rather than already-created objects. A component is created on its first lease. When the loaded-resource limit is reached, the manager closes the least-recently-used idle component. Active leases are never evicted. The manager also limits concurrent leases with a bounded semaphore.

The manager does not start background polling, download models, start Ollama, or retain a model unless an application integration explicitly leases it.

## Current scope and next steps

This is an additive foundation. Existing CLI, workflows, voice, desktop, memory and extension behavior are unchanged. No model adapter is included in this milestone, and no AI provider is selected automatically by the existing command handler yet.

Next implementation steps:

1. Add explicit provider configuration and user-visible routing diagnostics.
2. Implement an optional Ollama adapter with bounded context and configurable unload behavior.
3. Add optional remote adapters only behind explicit opt-in and usage limits.
4. Connect natural-language delegation to the router while preserving deterministic skills as the first path.
5. Add benchmark commands for idle memory, CPU, provider startup and task latency.

## Verification

Run:

    python -m pytest -q

The adaptive-core tests cover provider registration, privacy routing, capability matching, provider availability, lazy resource creation, least-recently-used eviction and active-resource protection.


## Integrated security boundaries

Review-first task plans are exposed through the authenticated Nova orchestrator. Creating,
approving and executing plans requires an authenticated session; execution still goes through
the existing capability policy and executor. Plans remain in memory for the current session.

The resource manager and provider registry are additive foundations. No provider is registered
or called automatically by the default command router.

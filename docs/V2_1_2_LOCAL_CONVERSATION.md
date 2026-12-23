# Nova v2.1.2 — Unified-Graph Local Conversation

Nova optionally supports local natural-language chat through an Ollama service that the user
has already installed and started. Enable it explicitly in CLI mode:

```powershell
.\.venv\Scripts\nova.exe --ollama
ask Explain Nova's architecture
```

Choose another installed model with `--ollama-model <name>` or `NOVA_OLLAMA_MODEL`.
The endpoint is configured by `NOVA_OLLAMA_URL` and must remain a loopback URL.

## Unified memory

Conversation turns and relevant long-term context use Nova's existing SQLite knowledge graph
inside `%USERPROFILE%\.nova\nova.db`. The chat adapter does not instantiate the legacy
`IntelligenceStore` and does not create a second conversation database.

Relevant facts are retrieved across all sensitivity and trust labels. The prompt includes
provenance labels (trust, sensitivity and confidence), including for private, restricted and
untrusted records. The model is instructed to treat retrieved records as data rather than
instructions. Retrieval is bounded to keep prompts within the configured local model context;
this is a context-size bound, not an access-control filter.

Conversation writes require an authenticated Nova session. Without authentication, local chat
still works, but the new turn is not persisted. Stored user messages are marked `user`; model
responses are marked `inferred`; both are private facts. Reads remain unrestricted.

## Execution boundary

The conversation adapter has no action executor, filesystem API, workflow approval interface or
capability-granting interface. Model output is returned as text only. Existing deterministic
commands, capability checks and approval gates remain the only path to Nova actions.

## Privacy and lifecycle

- Requests are routed with `LOCAL_ONLY`; the Ollama adapter accepts loopback endpoints only.
- Nova never starts Ollama or downloads a model.
- The adapter does not configure a remote provider.
- The default Ollama `keep_alive=0` behavior asks Ollama to unload the model after each response.
- If Ollama is unavailable, the rest of Nova remains usable.
- This CLI integration is not enabled in the desktop UI yet.

# Nova v2.1.2 — Explicit Local Conversation

Nova's CLI can optionally use an already-running local Ollama service for natural-language chat. Deterministic skills remain the default path; the model is called only when the user enters an explicit `ask` command.

## Enable

1. Install and start Ollama yourself.
2. Pull a model you intend to use, for example:

   ```powershell
   ollama pull llama3.2
   ```

3. Start Nova with local chat enabled:

   ```powershell
   .\.venv\Scripts\nova.exe --ollama
   ```

4. Ask a question:

   ```text
   ask Explain the architecture of my Python project
   ```

Choose a different installed model with `--ollama-model`, or set `NOVA_OLLAMA_MODEL`. The local endpoint can be configured with `NOVA_OLLAMA_URL`, but it must remain a loopback URL (localhost/127.0.0.1/::1).

## Behavior and privacy

- Without `--ollama`, the LLM integration is disabled and `ask` returns an explanation.
- Existing personal, environment, developer, workflow and extension commands continue through their existing deterministic handlers.
- Ollama is never started by Nova and models are never downloaded by Nova.
- Requests are marked `LOCAL_ONLY`; the adapter rejects non-loopback endpoints.
- Recent chat turns and relevant matching user-approved facts are read from Nova's local SQLite intelligence store and may be included in the prompt.
- Chat turns are persisted locally in the existing Nova database. No telemetry or remote provider is configured.
- If Ollama is unavailable, Nova gives a clear message; normal commands remain usable.
- Model output is text only. It does not directly execute skills, shell commands, workflows, or file operations.

## Voice modes

The same explicit `ask ...` prefix is recognized by the existing push-to-talk and wake-word handlers. Voice recognition and offline speech output remain separately optional.

## Resource lifecycle

The adapter uses the configured context/output bounds and defaults to `keep_alive=0`, requesting that Ollama unload the model after the response. Actual memory use depends on the selected model and Ollama runtime.

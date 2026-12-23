# Nova v2.0 — Unified Local Assistant

[![Nova CI](https://github.com/anishtavva2002/Nova/actions/workflows/tests.yml/badge.svg)](https://github.com/anishtavva2002/Nova/actions/workflows/tests.yml)

Nova is a local-first, deterministic assistant with three connected domains: personal productivity, operating-environment awareness and developer project intelligence. Its core requires no LLM, cloud account or network connection.

![Nova demo: calculator, project inspection, credential-folder block and approval gate](docs/demo.gif)

## Why Nova

Most assistants send your files and commands to a cloud LLM. Nova takes the opposite approach:
every request is matched to a fixed pattern, turned into an inspectable plan, and run only if
a capability policy allows it. That makes it predictable, auditable and fully offline, at the
cost of understanding only the commands it knows. It is not a chatbot.

## Capabilities

- **Personal:** SQLite notes, tasks, approved aliases, audit history and user-approved local intelligence.
- **Environment:** read-only OS/runtime information, bounded directory listing/search, project inventory and Git status.
- **Developer:** bounded Python AST indexing, class/function navigation, static architecture summaries and explicitly approved pytest execution.
- **Desktop and voice:** optional Windows-first PySide6 desktop UI, push-to-talk, opt-in local Vosk wake-word recognition and offline text-to-speech.
- **Workflows:** persistent multi-step repository inspection/testing workflows, resumable progress, approval gates, execution history and rollback/audit records.

## Platform support

The core (personal, environment, developer and workflow features, CLI) is pure Python and runs
on Windows, Linux and macOS; CI tests Windows and Ubuntu. The desktop UI and wake-word voice
mode are Windows-first.

## Quick setup on Linux / macOS

```
git clone https://github.com/anishtavva2002/Nova.git
cd Nova
bash scripts/setup.sh
.venv/bin/nova --unified
```

## Quick setup on Windows

    git clone https://github.com/anishtavva2002/Nova.git
    cd Nova
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

Python 3.11+ is required. The setup script creates `.venv`, installs all Python packages from `requirements.txt`, downloads the optional offline Indian-English Vosk model and configures `NOVA_VOSK_MODEL`. Use `-SkipVoiceModel` to omit the model download.

## Run

    .\.venv\Scripts\nova.exe --unified
    .\.venv\Scripts\nova.exe --desktop

## Developer commands

    inspect project <directory>
    index project <directory>
    explain project <directory>
    find symbol <PythonSymbol> in <directory>
    run tests <directory>
    approve run tests <directory>

## Optional Neo4j code graph

    graph status
    graph rebuild <directory>
    graph stats <directory>
    graph defines <module-path> in <directory>
    graph impact <module-path> in <directory>

Off by default. Install `pip install -e ".[graph]"` and set `NOVA_NEO4J_PASSWORD` to enable it (local host
only). See [docs/NEO4J.md](docs/NEO4J.md).

## Optional intelligence foundation

Nova includes dependency-free provider contracts, privacy-aware routing, lazy resource lifecycle
management and an optional standard-library Ollama adapter. These APIs are not activated by
default and do not change deterministic command routing. Ollama must already be running locally;
Nova never starts it or downloads models. See [docs/V2_1_ADAPTIVE_CORE.md](docs/V2_1_ADAPTIVE_CORE.md)
and [docs/V2_1_1_LOCAL_INTELLIGENCE.md](docs/V2_1_1_LOCAL_INTELLIGENCE.md).

## Optional local conversation

Install and start Ollama yourself, then launch Nova with:

    .\.venv\Scripts\nova.exe --ollama
    ask Explain Nova's architecture

Optionally select an already-installed model:

    .\.venv\Scripts\nova.exe --ollama --ollama-model llama3.2

The flag enables unified mode automatically. Nova never starts Ollama or downloads models.
Conversation turns and relevant knowledge-graph facts are stored/retrieved through the existing
SQLite unified knowledge graph; no separate conversation database is created. Private and
untrusted records remain retrievable and are labeled with provenance in the model context.
If the session is not authenticated, chat still works but the new turn is not persisted.
Model output is text only and cannot execute actions. See
[docs/V2_1_2_LOCAL_CONVERSATION.md](docs/V2_1_2_LOCAL_CONVERSATION.md).

## Review-first task plans

Use `plan <command> then <command>` to create a bounded plan, then
`approve plan <id>` and `execute plan <id>`. All three operations require an authenticated
session. Plans use only installed deterministic commands and do not grant new capabilities. See
[docs/V2_1_3_SKILL_ORCHESTRATION.md](docs/V2_1_3_SKILL_ORCHESTRATION.md).

## Workflow commands

    workflow create inspect <directory>
    workflow create test <directory>
    workflow list
    workflow show <workflow-id>
    workflow run <workflow-id>
    workflow resume <workflow-id>
    workflow approve <workflow-id>
    workflow rollback-records <workflow-id>

Inspection workflows are read-only. Test workflows stop for approval before test execution. Approval does not bypass Nova's process-execution capability policy; process execution is denied by default.

Workflow state is stored locally in `%USERPROFILE%\.nova\workflows.db`. Completed steps are retained when a workflow is resumed. Rollback records document read-only steps and flag test execution for manual side-effect review; arbitrary test side effects are not automatically reversible.

## Extensions (v2.0 foundation)

Place reviewed extensions under %USERPROFILE%\.nova\extensions\<name>. In nova --unified use extensions list, inspect, trust, load, commands, run and revoke. See docs/V2_EXTENSION_SDK.md. Each loaded extension runs in its own restricted worker process: scrubbed environment, no network, no process spawning and writes only to its data folder (`~/.nova/extension_data/<name>`) unless the matching capability is granted, plus timeouts and size limits. This is defense in depth, not a hardened sandbox; see SECURITY.md. Set `NOVA_EXTENSIONS_INPROCESS=1` to restore the legacy in-process mode (no isolation).

## Safety

See [SECURITY.md](SECURITY.md) for the full threat model. Directory actions are confined to your home folder, working directory and temp folder (extend with `NOVA_ALLOWED_ROOTS`).


Nova uses deterministic routing, typed action plans and capability-mediated execution. It does not accept arbitrary shell commands, silently modify project files, or require a cloud LLM. Aegis remains a separate security/isolation project.

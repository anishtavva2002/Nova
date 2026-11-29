# Nova v2.0 — Unified Local Assistant

Nova is a local-first, deterministic assistant with three connected domains: personal productivity, operating-environment awareness and developer project intelligence. Its core requires no LLM, cloud account or network connection.

## Capabilities

- **Personal:** SQLite notes, tasks, approved aliases, audit history and user-approved local intelligence.
- **Environment:** read-only OS/runtime information, bounded directory listing/search, project inventory and Git status.
- **Developer:** bounded Python AST indexing, class/function navigation, static architecture summaries and explicitly approved pytest execution.
- **Desktop and voice:** optional Windows-first PySide6 desktop UI, push-to-talk, opt-in local Vosk wake-word recognition and offline text-to-speech.
- **Workflows:** persistent multi-step repository inspection/testing workflows, resumable progress, approval gates, execution history and rollback/audit records.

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

Place reviewed extensions under %USERPROFILE%\.nova\extensions\<name>. In nova --unified use extensions list, inspect, trust, load, commands, run and revoke. See docs/V2_EXTENSION_SDK.md. Extensions run in-process with your user privileges; capability grants are cooperative checks, not a sandbox.

## Safety

Nova uses deterministic routing, typed action plans and capability-mediated execution. It does not accept arbitrary shell commands, silently modify project files, or require a cloud LLM. Aegis remains a separate security/isolation project.


## Optional local chat (v2.1)

Install/start Ollama yourself, then run:

    .\.venv\Scripts\nova.exe --ollama
    ask Explain the architecture of my project

Nova only sends an explicit `ask` request to the configured loopback Ollama endpoint. Existing commands remain deterministic and work without Ollama. Nova does not start Ollama or download models. See [docs/V2_1_2_LOCAL_CONVERSATION.md](docs/V2_1_2_LOCAL_CONVERSATION.md) for configuration, privacy and resource behavior.

## Review-first task orchestration (v2.1.3)

In `--unified` mode, compose supported actions into an explicit plan:

    plan inspect project . then index project .
    plans list
    approve plan <plan-id>
    execute plan <plan-id>

Plan creation is review-only and never runs actions. Every step must match an installed deterministic Nova command. Nova preflights all required capabilities before execution, then uses the existing policy-mediated executor. Plans are session-scoped and limited to eight steps. See [docs/V2_1_3_SKILL_ORCHESTRATION.md](docs/V2_1_3_SKILL_ORCHESTRATION.md).

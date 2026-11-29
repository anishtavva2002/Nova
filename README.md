# Nova v1.4 — Unified Local Assistant

Nova is a local-first, deterministic assistant with three connected domains: personal productivity, operating-environment awareness and developer intelligence. Its core requires no LLM or cloud account.

## Capabilities

**Personal:** SQLite notes, tasks, approved aliases, audit history and explicit local intelligence with user-approved facts.

**Environment:** read-only OS/runtime information, bounded directory listing and filename search, project inventory and Git status.

**Developer intelligence:** bounded Python repository indexing, AST-based class/function/method navigation, static architecture summaries and explicitly approved pytest execution.

**Desktop and voice:** optional Windows-first PySide6 desktop interface, push-to-talk, opt-in local Vosk wake-word recognition and offline text-to-speech. The original CLI remains supported.

## Quick setup on Windows

    git clone https://github.com/anishtavva2002/Nova.git
    cd Nova
    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

Python 3.11+ is required. The setup script creates `.venv`, installs all Python dependencies from `requirements.txt`, downloads the Indian-English Vosk model and configures `NOVA_VOSK_MODEL`.

## Run

    .\.venv\Scripts\nova.exe --unified
    .\.venv\Scripts\nova.exe --desktop

Run tests:

    .\.venv\Scripts\python.exe -m pytest -q

## Developer commands

    inspect project <directory>
    index project <directory>
    explain project <directory>
    find symbol <PythonSymbol> in <directory>
    run tests <directory>
    approve run tests <directory>

Indexing is static and read-only: Nova parses Python AST metadata without importing project code. It skips hidden, dependency and build directories, limits scans to 500 Python files and skips source files larger than 1 MB.

The `run tests` command is preview-only. After reviewing the project, `approve run tests` executes only `python -m pytest -q` with `shell=False`, a 60-second timeout and bounded output. Test suites are arbitrary code and may have side effects; approve only trusted repositories. Process execution is not granted by default in the permission policy.

## Architecture and safety

Interface -> deterministic planner -> typed plan -> permission policy -> bounded executor -> structured report.

No arbitrary shell execution, silent file modifications, automatic source imports, background surveillance or network actions are enabled. Aegis remains a separate security/isolation project.

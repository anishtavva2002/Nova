# Nova v1.3 — Unified Local Assistant

Nova is a local-first, deterministic assistant with three connected domains: personal productivity, operating-environment awareness and developer project inspection. Its core requires no LLM, cloud account or network connection.

## v1.3 capabilities

**Personal:** SQLite notes, tasks, approved aliases, audit history and explicit local intelligence with user-approved facts.

**Environment and developer:** read-only OS/runtime information, bounded directory listing and filename search, project inventory and Git status.

**Desktop and voice:** optional Windows-first PySide6 desktop interface, push-to-talk, opt-in local Vosk wake-word recognition, and offline text-to-speech through pyttsx3. The original CLI remains supported.

## Install on Windows

    git clone https://github.com/anishtavva2002/Nova.git
    cd Nova
    py -3.11 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install --upgrade pip
    python -m pip install -e ".[dev]"

For desktop and voice support:

    python -m pip install -e ".[desktop,voice,dev]"

Set the path to a separately downloaded Vosk model:

    $env:NOVA_VOSK_MODEL = "C:\path\to\vosk-model"

## Run

    nova                  # original personal CLI
    nova --unified        # unified CLI
    nova --desktop        # desktop UI
    nova --voice          # push-to-talk, one command per turn
    nova --wake-word      # opt-in continuous wake-word mode

Run tests with python -m pytest. See docs/COMMANDS.md, docs/ARCHITECTURE.md, docs/UNIFIED_CORE.md, docs/V1_3_DESKTOP_VOICE.md and docs/ROADMAP.md.

## Architecture and safety

Interface -> deterministic planner -> typed plan -> permission policy -> executor -> structured report.

Voice is an optional adapter around the same command handler. Wake-word activation is disabled by default. Speech recognition and output run locally; Nova does not save or transmit microphone audio. Environment and developer inspection remain bounded and read-only. No arbitrary shell execution, silent file modifications, background surveillance or network actions are enabled.

Aegis remains a separate security/isolation project; future integration will use a narrow adapter contract.

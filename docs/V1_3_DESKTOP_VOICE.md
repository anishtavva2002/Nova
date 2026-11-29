# Nova v1.3 — Desktop and Voice

Nova v1.3 adds an optional Windows-first desktop shell, local speech output, push-to-talk and explicit opt-in wake-word recognition. The deterministic core and CLI remain available without optional desktop or voice features.

## One-command Windows setup

From a fresh clone, run:

    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

This creates `.venv`, installs every Python dependency from the root `requirements.txt`, downloads the small Indian-English Vosk model (~36 MB) from the official Vosk model host, and configures the user-level `NOVA_VOSK_MODEL` environment variable. Restart terminals after setup if they do not see the new user environment variable.

To skip the model download:

    powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -SkipVoiceModel

## Components

- PySide6 provides the desktop window.
- pyttsx3 provides offline text-to-speech through an installed system voice.
- Vosk and sounddevice provide offline speech recognition.
- The Vosk model is downloaded separately from the Python packages because it is a sizeable model asset, not a pip dependency.

## Run

    .\.venv\Scripts\nova.exe
    .\.venv\Scripts\nova.exe --unified
    .\.venv\Scripts\nova.exe --desktop
    .\.venv\Scripts\nova.exe --voice
    .\.venv\Scripts\nova.exe --wake-word

Wake-word recognition is disabled by default. In desktop mode, enable it with the checkbox; unchecking it requests a stop. In CLI mode, stop with Ctrl+C. Audio is processed locally and is not written to disk or transmitted by Nova.

## Safety and limitations

- Desktop and voice packages are installed by the full setup script; the core CLI remains available without them if installed separately.
- Speech output, push-to-talk and wake-word capture run in worker threads in the desktop UI.
- The small Indian-English model is a lightweight default; recognition quality varies by accent, microphone and background noise.
- Microphone permissions and device compatibility depend on Windows configuration.
- Wake-word detection is Vosk-based keyword spotting, not a dedicated low-power always-listening engine. It can consume CPU and may have false activations.
- Nova still requires explicit user commands; no background file changes, arbitrary shell execution or unapproved actions are introduced.

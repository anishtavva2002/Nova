# Nova v1.3 — Desktop and Voice

Nova v1.3 adds an optional Windows-first desktop shell, local speech output, push-to-talk and explicit opt-in wake-word recognition. The deterministic core and CLI remain available without desktop or voice packages.

## Install

    python -m pip install -e ".[desktop,voice,dev]"

- PySide6 provides the desktop window.
- pyttsx3 provides offline text-to-speech through an installed system voice.
- Vosk and sounddevice provide offline speech recognition. Download a Vosk model separately and set NOVA_VOSK_MODEL to its directory.

    $env:NOVA_VOSK_MODEL = "C:\path\to\vosk-model"

## Run

    nova
    nova --unified
    nova --desktop
    nova --voice
    nova --wake-word

Wake-word recognition is disabled by default. In desktop mode, enable it with the checkbox; unchecking it requests a stop. In CLI mode, stop with Ctrl+C. Audio is processed locally and is not written to disk or transmitted by Nova.

## Safety and limitations

- Desktop and voice packages are optional; the standard CLI does not import Qt or pyttsx3.
- Speech output, push-to-talk and wake-word capture run in worker threads in the desktop UI.
- A Vosk model must be downloaded separately; no model is bundled.
- Microphone permissions and device compatibility depend on Windows configuration.
- Wake-word detection is Vosk-based keyword spotting, not a dedicated low-power always-listening engine. It can consume CPU and may have false activations.
- Nova still requires explicit user commands; no background file changes, arbitrary shell execution or unapproved actions are introduced.

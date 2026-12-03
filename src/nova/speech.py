"""Optional offline speech output and activation adapters for Nova."""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass

from nova.voice import VoiceUnavailable, listen_once


class SpeechOutput:
    """Local text-to-speech. The optional pyttsx3 package is loaded lazily."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._lock = threading.Lock()

    def speak(self, text: str) -> None:
        if not self.enabled or not text:
            return
        try:
            import pyttsx3
        except ImportError as exc:
            raise VoiceUnavailable('Install speech extras with: pip install -e ".[desktop]"') from exc
        with self._lock:
            engine = pyttsx3.init()
            try:
                engine.say(str(text))
                engine.runAndWait()
            finally:
                engine.stop()


@dataclass(frozen=True)
class VoiceSettings:
    wake_word_enabled: bool = False
    wake_word: str = "nova"


class VoiceController:
    """Push-to-talk and opt-in local wake-word controller."""

    def __init__(self, settings: VoiceSettings | None = None) -> None:
        self.settings = settings or VoiceSettings()
        self._stop = threading.Event()

    def push_to_talk(self) -> str:
        return listen_once()

    def stop(self) -> None:
        self._stop.set()

    def listen_for_wake_word(self, on_command: Callable[[str], None]) -> None:
        if not self.settings.wake_word_enabled:
            raise VoiceUnavailable("Wake-word listening is disabled. Enable it explicitly first.")
        wake = self.settings.wake_word.casefold().strip()
        if not wake:
            raise ValueError("Wake word cannot be empty")
        try:
            import json

            import sounddevice as sd
            from vosk import KaldiRecognizer, Model
        except ImportError as exc:
            raise VoiceUnavailable('Install voice extras with: pip install -e ".[voice]"') from exc
        from nova.voice import _model_path

        model = Model(str(_model_path()))
        recognizer = KaldiRecognizer(model, 16000)
        self._stop.clear()
        armed = False
        print(f"Nova microphone active locally. Say '{wake}' to activate; Ctrl+C to stop.")
        with sd.RawInputStream(samplerate=16000, blocksize=8000, dtype="int16", channels=1) as stream:
            while not self._stop.is_set():
                data, overflowed = stream.read(4000)
                if overflowed or not recognizer.AcceptWaveform(bytes(data)):
                    continue
                text = json.loads(recognizer.Result()).get("text", "").strip()
                if not text:
                    continue
                words = text.split()
                if not armed and wake in [word.casefold().strip(".,!?") for word in words]:
                    remaining = [word for word in words if word.casefold().strip(".,!?") != wake]
                    if remaining:
                        on_command(" ".join(remaining))
                    else:
                        armed = True
                        print("Nova > I'm listening. Speak your command.")
                elif armed:
                    armed = False
                    on_command(text)

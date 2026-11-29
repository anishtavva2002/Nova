"""Optional offline Vosk microphone adapter. Requires a local model directory."""
import json
import os
from pathlib import Path


class VoiceUnavailable(RuntimeError):
    """Raised when optional local voice dependencies or models are unavailable."""


def _load_voice_dependencies():
    try:
        import sounddevice as sd
        from vosk import KaldiRecognizer, Model
    except ImportError as exc:
        raise VoiceUnavailable('Install voice extras with: pip install -e ".[voice]"') from exc
    return sd, KaldiRecognizer, Model


def _model_path() -> Path:
    value = os.environ.get("NOVA_VOSK_MODEL")
    path = Path(value).expanduser() if value else None
    if path is None or not path.is_dir():
        raise VoiceUnavailable("Set NOVA_VOSK_MODEL to a downloaded Vosk model directory first.")
    return path


def listen_once() -> str:
    sd, KaldiRecognizer, Model = _load_voice_dependencies()
    model = Model(str(_model_path()))
    recognizer = KaldiRecognizer(model, 16000)
    print("Listening once (offline). Speak now...")
    audio = sd.rec(int(5 * 16000), samplerate=16000, channels=1, dtype="int16")
    sd.wait()
    recognizer.AcceptWaveform(audio.tobytes())
    return json.loads(recognizer.FinalResult()).get("text", "").strip()

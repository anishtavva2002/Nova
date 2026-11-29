import pytest

from nova.speech import SpeechOutput, VoiceController, VoiceSettings
from nova.voice import VoiceUnavailable


def test_tts_disabled_is_noop():
    SpeechOutput(enabled=False).speak("hello")


def test_tts_empty_text_is_noop():
    SpeechOutput().speak("")


def test_wake_word_is_opt_in():
    assert VoiceController().settings.wake_word_enabled is False


def test_wake_word_validation_precedes_device_access():
    controller = VoiceController(VoiceSettings(wake_word_enabled=True, wake_word="  "))
    with pytest.raises(ValueError, match="Wake word cannot be empty"):
        controller.listen_for_wake_word(lambda command: None)


def test_wake_word_disabled_does_not_open_microphone():
    with pytest.raises(VoiceUnavailable, match="disabled"):
        VoiceController().listen_for_wake_word(lambda command: None)


def test_stop_sets_event():
    controller = VoiceController()
    controller.stop()
    assert controller._stop.is_set()

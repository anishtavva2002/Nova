import argparse

from nova.app import NovaApp
from nova.orchestrator import NovaEngine


def main() -> None:
    parser = argparse.ArgumentParser(description="Nova local-first personal assistant")
    parser.add_argument("--voice", action="store_true", help="push-to-talk, one offline command per turn")
    parser.add_argument("--wake-word", action="store_true", help="opt-in continuous local wake-word mode")
    parser.add_argument("--desktop", action="store_true", help="launch optional Windows desktop interface")
    parser.add_argument("--unified", action="store_true", help="enable personal, environment and developer routing")
    args = parser.parse_args()

    if args.desktop:
        from nova.desktop import launch_desktop
        raise SystemExit(launch_desktop(unified=args.unified))

    app = NovaApp()
    engine = NovaEngine(personal_app=app) if args.unified else None
    handler = engine.handle if engine else app.handle
    mode = "unified" if args.unified else "personal"

    if args.wake_word:
        from nova.speech import SpeechOutput, VoiceController, VoiceSettings
        from nova.voice import VoiceUnavailable
        controller = VoiceController(VoiceSettings(wake_word_enabled=True))
        speaker = SpeechOutput()
        def respond(command):
            result = handler(command)
            print(f"You > {command}\nNova > {result}")
            try:
                speaker.speak(str(result))
            except VoiceUnavailable as exc:
                print(f"Nova > {exc}")
        try:
            controller.listen_for_wake_word(respond)
        except (VoiceUnavailable, KeyboardInterrupt) as exc:
            print(f"Nova > {exc or 'Voice mode stopped.'}")
        return

    print(f"Nova v1.5 | {mode} mode | Local-first | LLM-free")
    print("Type 'help' for commands. Type 'exit' to quit.")
    if not args.voice:
        while app.running:
            try:
                text = input("\nYou > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nNova > Goodbye.")
                break
            if text:
                print(f"Nova > {handler(text)}")
        return

    from nova.speech import SpeechOutput
    from nova.voice import VoiceUnavailable, listen_once
    speaker = SpeechOutput()
    while app.running:
        try:
            text = listen_once()
            if not text:
                print("Nova > I didn't catch that. Try again.")
                continue
            result = handler(text)
            print(f"You > {text}\nNova > {result}")
            speaker.speak(str(result))
        except (VoiceUnavailable, KeyboardInterrupt) as exc:
            print(f"Nova > {exc or 'Voice mode stopped.'}")
            break


if __name__ == "__main__":
    main()

import argparse

from nova.app import NovaApp
from nova.orchestrator import NovaEngine


def main() -> None:
    parser = argparse.ArgumentParser(description="Nova local-first personal assistant")
    parser.add_argument("--voice", action="store_true", help="push-to-talk, one offline command per turn")
    parser.add_argument("--wake-word", action="store_true", help="opt-in continuous local wake-word mode")
    parser.add_argument("--desktop", action="store_true", help="launch optional Windows desktop interface")
    parser.add_argument("--unified", action="store_true", help="enable personal, environment and developer routing")
    parser.add_argument("--ollama", action="store_true", help="enable explicit local chat with an already-running Ollama service")
    parser.add_argument("--ollama-model", default=None, help="installed local Ollama model (default: llama3.2)")
    args = parser.parse_args()

    if args.desktop and args.ollama:
        parser.error("--ollama is currently available in CLI modes, not the desktop UI.")

    if args.desktop:
        from nova.desktop import launch_desktop
        raise SystemExit(launch_desktop(unified=args.unified))

    app = NovaApp()
    engine = None
    if args.unified or args.ollama:
        local_conversation = None
        if args.ollama:
            from nova.conversation import LocalConversation
            local_conversation = LocalConversation(app.knowledge, model=args.ollama_model)
        engine = NovaEngine(personal_app=app, local_conversation=local_conversation)
    handler = engine.handle if engine else app.handle
    mode = "unified" if engine else "personal"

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

    intelligence = "local Ollama enabled" if args.ollama else "LLM-free"
    print(f"Nova v2.0 | {mode} mode | Local-first | {intelligence}")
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

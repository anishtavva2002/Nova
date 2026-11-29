import argparse

from nova.app import NovaApp
from nova.orchestrator import NovaEngine


def main() -> None:
    parser = argparse.ArgumentParser(description="Nova local-first personal assistant")
    parser.add_argument("--voice", action="store_true", help="push-to-talk, one offline command per turn")
    parser.add_argument("--wake-word", action="store_true", help="opt-in continuous local wake-word mode")
    parser.add_argument("--desktop", action="store_true", help="launch optional Windows desktop interface")
    parser.add_argument("--unified", action="store_true", help="enable personal, environment and developer routing")
    parser.add_argument("--ollama", action="store_true", help="opt in to local Ollama chat using: ask <question>")
    parser.add_argument("--ollama-model", help="local Ollama model name (default: llama3.2)")
    args = parser.parse_args()

    if args.desktop:
        from nova.desktop import launch_desktop
        raise SystemExit(launch_desktop(unified=args.unified))

    app = NovaApp()
    engine = NovaEngine(personal_app=app) if args.unified else None
    base_handler = engine.handle if engine else app.handle
    conversation = None
    if args.ollama:
        from nova.conversation import LocalConversation
        conversation = LocalConversation(app.config.database_path, model=args.ollama_model)

    def handler(command):
        raw = command.strip()
        # A pending confirmation owns the next input; never let chat bypass it.
        if app.pending_confirmation is None and (
            raw.casefold() == "ask" or raw.casefold().startswith("ask ")
        ):
            if conversation is None:
                return "Local chat is disabled. Restart Nova with --ollama to enable 'ask <question>'."
            return conversation.ask(raw[3:].strip())
        result = base_handler(command)
        return result.message if hasattr(result, "message") else result

    mode = "unified" if args.unified else "personal"
    intelligence = "Ollama enabled (local-only)" if conversation else "LLM disabled"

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

    print(f"Nova v2.1 | {mode} mode | Local-first | {intelligence}")
    print("Type 'help' for commands. Type 'ask <question>' for local chat. Type 'exit' to quit.")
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

from nova.auth import AuthenticationManager
from nova.config import NovaConfig
from nova.context import SessionContext
from nova.intent import IntentParser
from nova.knowledge import KnowledgeGraph, ProtectedMemoryService
from nova.learning import LearningEngine
from nova.memory import MemoryStore
from nova.models import Permission, SkillResult
from nova.policy import PolicyGate
from nova.skills.builtin import build_registry


class NovaApp:
    def __init__(self) -> None:
        self.config = NovaConfig.load()
        self.memory = MemoryStore(self.config.database_path)
        self.policy = PolicyGate()
        self.authenticator = AuthenticationManager(self.config.auth_path)
        # NMG uses isolated kg_* tables in the existing local database; no second DB file.
        graph = KnowledgeGraph(self.config.database_path)
        # Expose unrestricted knowledge; ActionExecutor separately gates file/process execution.
        self.knowledge = ProtectedMemoryService(
            graph, self.policy, authenticator=self.authenticator
        )
        self.memory_retriever = self.knowledge
        self.learning = LearningEngine(self.memory)
        self.parser = IntentParser(self.learning.aliases())
        self.skills = build_registry()
        self.context = SessionContext()
        self.running = True
        self.pending_confirmation: tuple[str, dict] | None = None

    def authenticate(self, password: str) -> bool:
        return self.authenticator.authenticate(password)

    def logout(self) -> None:
        self.authenticator.logout()

    def handle(self, text: str) -> SkillResult:
        raw = text.strip()
        if raw.casefold() in {"auth login", "auth logout", "auth status"}:
            return self._handle_auth_command(raw.casefold())
        if not raw:
            return SkillResult(False, "Please enter a command.")
        if self.pending_confirmation:
            return self._handle_confirmation(raw)
        intent = self.parser.parse(raw)
        if intent.name == "exit":
            self.running = False
            return SkillResult(True, "Goodbye. Your local memory is saved.")
        if intent.name == "unknown":
            self.memory.audit("unrecognized", raw)
            return SkillResult(False, "I don't recognize that command yet. Type 'help' for examples, or teach me a supported phrase.")
        skill = self.skills.get(intent.name)
        if skill is None:
            return SkillResult(False, "That capability is not installed.")
        if skill.permission in {Permission.MEMORY_WRITE, Permission.MEMORY_DELETE, Permission.EXTERNAL_OPEN}:
            if not self.authenticator.is_authenticated:
                return SkillResult(False, "Authentication required. Use 'auth login' first.")
        if not self.policy.allows(skill.permission):
            self.memory.audit("denied", intent.name)
            return SkillResult(False, "Permission denied by Nova's local policy.")
        result = skill.execute(intent, self.memory)
        self.memory.audit("skill", f"{intent.name}: {'success' if result.success else 'failure'}")
        self.context.remember(intent.name, intent.entities)
        if result.confirmation_required:
            self.pending_confirmation = (intent.name, result.data)
        if intent.name == "learn.alias" and result.success:
            self.parser = IntentParser(self.learning.aliases())
        return result

    def _handle_auth_command(self, command: str) -> SkillResult:
        from getpass import getpass

        if command == "auth status":
            status = "authenticated" if self.authenticator.is_authenticated else "not authenticated"
            return SkillResult(True, f"Nova authentication: {status}.")
        if command == "auth logout":
            self.logout()
            return SkillResult(True, "Nova session locked.")
        try:
            if not self.authenticator.is_configured:
                password = getpass("Create Nova password (minimum 12 characters): ")
                confirmation = getpass("Confirm Nova password: ")
                self.authenticator.enroll(password, confirmation)
                return SkillResult(True, "Nova authentication configured; session unlocked.")
            password = getpass("Nova password: ")
            if self.authenticate(password):
                return SkillResult(True, "Authentication successful; session unlocked.")
            return SkillResult(False, "Authentication failed.")
        except (ValueError, PermissionError, OSError) as exc:
            return SkillResult(False, f"Authentication failed: {exc}")

    def _handle_confirmation(self, answer: str) -> SkillResult:
        pending = self.pending_confirmation
        self.pending_confirmation = None
        if answer.casefold() not in {"yes", "y", "confirm"}:
            self.memory.audit("confirmation_cancelled", pending[0])
            return SkillResult(True, "Cancelled. No action was taken.")
        if pending[0] in {"open.url", "note.delete"} and not self.authenticator.is_authenticated:
            return SkillResult(False, "Authentication expired. No action was taken; use 'auth login'.")
        if pending[0] == "open.url":
            import webbrowser
            url = pending[1]["url"]
            try:
                opened = webbrowser.open(url, new=2)
            except Exception:
                opened = False
            self.memory.audit("external_open", url if opened else "browser launch failed")
            return SkillResult(bool(opened), "Opening the link in your browser." if opened else "I couldn't open the link on this device.")
        if pending[0] == "note.delete":
            note_id = pending[1]["note_id"]
            deleted = self.memory.delete_note(note_id)
            self.memory.audit("note_delete", f"#{note_id}: {'deleted' if deleted else 'not found'}")
            return SkillResult(deleted, f"Deleted note #{note_id}." if deleted else f"Note #{note_id} no longer exists.")
        return SkillResult(False, "Confirmation expired or action is unsupported.")

    def run(self) -> None:
        print("Nova v1.0 | Local-first | LLM-free")
        print("Type 'help' for commands. Type 'exit' to quit.")
        while self.running:
            try:
                text = input("\nYou > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nNova > Goodbye.")
                break
            if text:
                result = self.handle(text)
                print(f"Nova > {result.message}")

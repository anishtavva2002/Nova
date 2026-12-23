"""Nova extension SDK foundation: explicit trust and cooperative capabilities."""
import hashlib
import importlib.util
import json
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nova.architecture import Capability
from nova.procutil import (
    assign_windows_job,
    close_windows_job,
    kill_tree,
    new_group_kwargs,
    scrubbed_env,
)

API_VERSION = 1
_NAME = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_COMMAND = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
WORKER_SCRIPT = Path(__file__).with_name("extension_worker.py")
CALL_TIMEOUT_SECONDS = 30
LOAD_TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 1_000_000


def _folder_digest(root: Path) -> str:
    """Hash every regular file (path + content) so trust covers the code, not just the manifest."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Extensions must not contain symlinks.")
        if "__pycache__" in path.parts or not path.is_file():
            continue
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@dataclass(frozen=True)
class ExtensionManifest:
    name: str
    version: str
    api_version: int
    description: str
    entrypoint: str
    requested_capabilities: tuple[str, ...]
    publisher: str
    digest: str
    directory: Path

    @classmethod
    def read(cls, directory: str | Path):
        root = Path(directory).resolve(strict=True)
        path = root / "manifest.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
            raise ValueError("Expected a regular manifest.json no larger than 32 KB.")
        raw = path.read_bytes()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Manifest must be UTF-8 JSON.") from exc
        if not isinstance(data, dict):
            raise ValueError("Manifest must be a JSON object.")
        name, version, api = data.get("name"), data.get("version"), data.get("api_version")
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("Invalid extension name.")
        if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise ValueError("Version must use semantic version format.")
        if api != API_VERSION:
            raise ValueError(f"Unsupported extension API version: {api!r}.")
        description = data.get("description", "")
        publisher = data.get("publisher", "Unspecified")
        entry = data.get("entrypoint")
        if not isinstance(description, str) or len(description) > 500:
            raise ValueError("Invalid extension description.")
        if not isinstance(publisher, str) or len(publisher) > 120:
            raise ValueError("Invalid publisher.")
        if not isinstance(entry, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.py:[A-Za-z_][A-Za-z0-9_]*", entry):
            raise ValueError("Entrypoint must be module.py:factory.")
        requested = data.get("capabilities", [])
        known = {item.value for item in Capability}
        if not isinstance(requested, list) or any(not isinstance(x, str) for x in requested):
            raise ValueError("Capabilities must be a list.")
        if len(set(requested)) != len(requested) or any(x not in known for x in requested):
            raise ValueError("Unknown or duplicate capabilities.")
        module = (root / entry.split(":", 1)[0]).resolve()
        if root not in module.parents or not module.is_file() or module.is_symlink():
            raise ValueError("Entrypoint must be a regular Python file inside the extension folder.")
        return cls(name, version, api, description, entry, tuple(sorted(requested)),
                   publisher, _folder_digest(root), root)


@dataclass(frozen=True)
class ExtensionCommand:
    command_id: str
    description: str
    capability: Capability
    handler: Callable[[dict[str, Any]], Any]


class ExtensionAPI:
    def __init__(self, manifest: ExtensionManifest, grants: set[str], data_dir: Path | None = None):
        self.manifest = manifest
        self.grants = frozenset(grants)
        self.data_dir = data_dir  # the only folder an isolated extension may write to
        self._commands = {}

    def register_command(self, command_id, description, capability, handler):
        if not isinstance(command_id, str) or not _COMMAND.fullmatch(command_id) or command_id in self._commands:
            raise ValueError("Invalid or duplicate command ID.")
        if not callable(handler):
            raise TypeError("Handler must be callable.")
        if capability.value not in self.manifest.requested_capabilities or capability.value not in self.grants:
            raise PermissionError(f"Capability not requested and granted: {capability.value}")
        if not isinstance(description, str) or len(description) > 300:
            raise ValueError("Description must be at most 300 characters.")
        self._commands[command_id] = ExtensionCommand(command_id, description, capability, handler)

    @property
    def commands(self):
        return tuple(self._commands[key] for key in sorted(self._commands))


class ExtensionWorker:
    """Parent-side handle for an extension running in its own process."""

    def __init__(self, manifest: ExtensionManifest, grants: set[str], data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        # Run a private, digest-verified snapshot rather than the mutable install directory.
        if _folder_digest(manifest.directory) != manifest.digest:
            raise PermissionError("Extension changed before its execution snapshot was created.")
        self._snapshot_root = Path(tempfile.mkdtemp(prefix="nova-extension-"))
        self._snapshot_dir = self._snapshot_root / manifest.name
        self.proc = None
        self._job_handle = None
        try:
            shutil.copytree(manifest.directory, self._snapshot_dir, symlinks=False,
                           ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            if _folder_digest(self._snapshot_dir) != manifest.digest:
                raise PermissionError("Extension changed while its execution snapshot was created.")
            config = {"directory": str(self._snapshot_dir), "digest": manifest.digest,
                      "grants": sorted(grants), "data_dir": str(data_dir)}
            self.proc = subprocess.Popen(
                [sys.executable, "-I", str(WORKER_SCRIPT), json.dumps(config)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", cwd=data_dir, env=scrubbed_env(), **new_group_kwargs())
            # The worker waits for this bootstrap line. On Windows, assign it to the
            # OS-enforced Job Object before allowing any extension code to execute.
            self._job_handle = assign_windows_job(self.proc)
            assert self.proc.stdin is not None
            self.proc.stdin.write("NOVA_WORKER_START\n")
            self.proc.stdin.flush()
        except BaseException:
            if self.proc is not None:
                if self.proc.poll() is None:
                    kill_tree(self.proc)
                close_windows_job(self._job_handle)
                for stream in (self.proc.stdin, self.proc.stdout):
                    if stream:
                        stream.close()
            shutil.rmtree(self._snapshot_root, ignore_errors=True)
            raise
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._next_id = 0
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _read(self, timeout: float) -> dict:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            self.close()
            raise TimeoutError(f"Extension did not respond within {timeout:g}s and was terminated.") from None
        if line is None:
            raise RuntimeError("Extension process exited unexpectedly.")
        if len(line) > MAX_RESPONSE_BYTES:
            self.close()
            raise RuntimeError("Extension response was too large; process terminated.")
        return json.loads(line)

    def handshake(self) -> list[dict]:
        reply = self._read(LOAD_TIMEOUT_SECONDS)
        if not reply.get("ok"):
            self.close()
            error = str(reply.get("error", "Extension failed to load."))
            kind, _, detail = error.partition(": ")
            known = {"PermissionError": PermissionError, "ValueError": ValueError,
                     "TypeError": TypeError, "ImportError": ImportError}
            raise known.get(kind, ImportError)(detail or error)
        return reply["commands"]

    def call(self, command_id: str, payload: dict[str, Any]) -> Any:
        with self._lock:
            if self.proc.poll() is not None:
                raise RuntimeError("Extension process is not running; load it again.")
            self._next_id += 1
            assert self.proc.stdin is not None
            try:
                self.proc.stdin.write(json.dumps({"id": self._next_id, "command": command_id,
                                                  "payload": payload}, default=str) + "\n")
                self.proc.stdin.flush()
            except OSError as exc:
                raise RuntimeError("Extension process is not accepting commands.") from exc
            reply = self._read(CALL_TIMEOUT_SECONDS)
        if not reply.get("ok"):
            raise RuntimeError(f"Extension error: {reply.get('error', 'unknown')}")
        return reply.get("result")

    def close(self) -> None:
        if self.proc.poll() is None:
            kill_tree(self.proc)
        for stream in (self.proc.stdin, self.proc.stdout):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        close_windows_job(self._job_handle)
        self._job_handle = None
        shutil.rmtree(self._snapshot_root, ignore_errors=True)


@dataclass
class _Loaded:
    commands: tuple[ExtensionCommand, ...]
    worker: ExtensionWorker | None = None
    module_id: str | None = None


class ExtensionStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS extension_trust(
                name TEXT PRIMARY KEY, digest TEXT NOT NULL, grants TEXT NOT NULL, trusted_at TEXT NOT NULL)""")

    def trust(self, manifest, grants):
        if not grants or not grants.issubset(set(manifest.requested_capabilities)):
            raise ValueError("Grant at least one capability requested by this extension.")
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT OR REPLACE INTO extension_trust VALUES(?,?,?,?)",
                       (manifest.name, manifest.digest, json.dumps(sorted(grants)),
                        datetime.now(UTC).isoformat()))

    def grants(self, manifest):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT digest,grants FROM extension_trust WHERE name=?",
                             (manifest.name,)).fetchone()
        return set(json.loads(row[1])) if row and row[0] == manifest.digest else None

    def revoke(self, name):
        with sqlite3.connect(self.path) as db:
            cursor = db.execute("DELETE FROM extension_trust WHERE name=?", (name,))
            return cursor.rowcount > 0


class ExtensionManager:
    """Discovers, trusts, loads and runs extensions.

    By default each loaded extension runs in its own restricted worker process
    (``isolated=True``). ``NOVA_EXTENSIONS_INPROCESS=1`` or ``isolated=False`` restores the
    legacy in-process mode, which offers no isolation.
    """

    def __init__(self, home, isolated: bool | None = None, *, authenticator=None):
        self.home = Path(home).expanduser().resolve()
        self.root = self.home / "extensions"
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = ExtensionStore(self.home / "extensions.db")
        self.authenticator = authenticator
        if isolated is None:
            isolated = os.environ.get("NOVA_EXTENSIONS_INPROCESS") != "1"
        self.isolated = isolated
        self._loaded: dict[str, _Loaded] = {}

    def _require_authentication(self):
        if self.authenticator is None:
            raise PermissionError("Authentication is required for extension operations.")
        self.authenticator.require_authenticated()

    def discover(self):
        found = []
        for folder in sorted(self.root.iterdir()):
            if folder.is_symlink() or not folder.is_dir():
                continue
            try:
                item = ExtensionManifest.read(folder)
                if item.name == folder.name:
                    found.append(item)
            except (OSError, ValueError):
                continue
        return found

    def get(self, name):
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("Invalid extension name.")
        folder = (self.root / name).resolve()
        if self.root not in folder.parents or not folder.is_dir():
            raise ValueError(f"Extension not found: {name}")
        item = ExtensionManifest.read(folder)
        if item.name != name:
            raise ValueError("Folder and manifest names differ.")
        return item

    def trust(self, name, grants):
        self._require_authentication()
        self.store.trust(self.get(name), grants)

    def revoke(self, name):
        self._require_authentication()
        self.unload(name)
        return self.store.revoke(name)

    def unload(self, name):
        loaded = self._loaded.pop(name, None)
        if loaded and loaded.worker:
            loaded.worker.close()
        if loaded and loaded.module_id:
            sys.modules.pop(loaded.module_id, None)

    def close(self):
        for name in list(self._loaded):
            self.unload(name)

    def load(self, name):
        self._require_authentication()
        manifest = self.get(name)
        grants = self.store.grants(manifest)
        if grants is None:
            raise PermissionError("Extension is untrusted or its files changed since it was trusted.")
        self.unload(name)
        if self.isolated:
            return self._load_isolated(name, manifest, grants)
        return self._load_inprocess(name, manifest, grants)

    def _load_isolated(self, name, manifest, grants):
        worker = ExtensionWorker(manifest, grants, self.home / "extension_data" / name)
        try:
            described = worker.handshake()
        except BaseException:
            worker.close()
            raise
        commands = tuple(
            ExtensionCommand(item["id"], item["description"], Capability(item["capability"]),
                             (lambda payload, cid=item["id"]: worker.call(cid, payload)))
            for item in described)
        self._loaded[name] = _Loaded(commands, worker=worker)
        return commands

    def _load_inprocess(self, name, manifest, grants):
        module_file, factory_name = manifest.entrypoint.split(":", 1)
        module_id = "_nova_extension_" + name
        spec = importlib.util.spec_from_file_location(module_id, manifest.directory / module_file)
        if spec is None or spec.loader is None:
            raise ImportError("Could not load extension entrypoint.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_id] = module
        try:
            spec.loader.exec_module(module)
            factory = getattr(module, factory_name, None)
            if not callable(factory):
                raise TypeError("Extension factory is missing.")
            api = ExtensionAPI(manifest, grants)
            factory(api)
            self._loaded[name] = _Loaded(api.commands, module_id=module_id)
            return api.commands
        except Exception:
            sys.modules.pop(module_id, None)
            self._loaded.pop(name, None)
            raise

    def commands(self, name):
        item = self._loaded.get(name)
        return item.commands if item else ()

    def run(self, name, command_id, payload=None):
        self._require_authentication()
        command = next((x for x in self.commands(name) if x.command_id == command_id), None)
        if command is None:
            raise ValueError(f"Command is not loaded: {name}:{command_id}")
        grants = self.store.grants(self.get(name))
        if grants is None or command.capability.value not in grants:
            raise PermissionError("Trust or capability grant is missing.")
        return command.handler(payload or {})

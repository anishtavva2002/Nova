"""Nova extension SDK foundation: explicit trust and cooperative capabilities."""
import hashlib
import importlib.util
import json
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from nova.architecture import Capability

API_VERSION = 1
_NAME = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_COMMAND = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")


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
                   publisher, hashlib.sha256(raw).hexdigest(), root)


@dataclass(frozen=True)
class ExtensionCommand:
    command_id: str
    description: str
    capability: Capability
    handler: Callable[[dict[str, Any]], Any]


class ExtensionAPI:
    def __init__(self, manifest: ExtensionManifest, grants: set[str]):
        self.manifest = manifest
        self.grants = frozenset(grants)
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
                        datetime.now(timezone.utc).isoformat()))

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
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.root = self.home / "extensions"
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = ExtensionStore(self.home / "extensions.db")
        self._loaded = {}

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
        self.store.trust(self.get(name), grants)

    def revoke(self, name):
        loaded = self._loaded.pop(name, None)
        if loaded:
            sys.modules.pop(loaded[2], None)
        return self.store.revoke(name)

    def load(self, name):
        manifest = self.get(name)
        grants = self.store.grants(manifest)
        if grants is None:
            raise PermissionError("Extension is untrusted or its manifest changed.")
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
            instance = factory(api)
            self._loaded[name] = (api, instance, module_id)
            return api.commands
        except Exception:
            sys.modules.pop(module_id, None)
            self._loaded.pop(name, None)
            raise

    def commands(self, name):
        item = self._loaded.get(name)
        return item[0].commands if item else ()

    def run(self, name, command_id, payload=None):
        command = next((x for x in self.commands(name) if x.command_id == command_id), None)
        if command is None:
            raise ValueError(f"Command is not loaded: {name}:{command_id}")
        grants = self.store.grants(self.get(name))
        if grants is None or command.capability.value not in grants:
            raise PermissionError("Trust or capability grant is missing.")
        return command.handler(payload or {})

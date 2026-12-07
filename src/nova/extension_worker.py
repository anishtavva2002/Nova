"""Out-of-process host for a single trusted Nova extension.

Run as ``python -I extension_worker.py '<json config>'``. Talks to the parent over
JSON lines on stdin/stdout. This is defense in depth, not a hardened sandbox: it removes the
extension from Nova's own process (memory, open databases, environment secrets) and denies
network, process spawning and file writes outside its data folder through an audit hook.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Make ``nova`` importable regardless of how the parent was installed (-I ignores PYTHONPATH).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SENSITIVE = {".ssh", ".gnupg", ".aws", ".kube", ".docker", ".azure"}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
PROCESS_EVENTS = {
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn",
    "os.fork", "os.forkpty", "_posixsubprocess.fork_exec",
}
NETWORK_EVENTS = {
    "socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo",
    "socket.gethostbyname", "socket.gethostbyaddr", "socket.sendmsg",
}
PATH_MUTATORS = {  # event -> indexes of path arguments that must stay inside the data folder
    "os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.truncate": (0,),
    "os.chmod": (0,), "os.rename": (0, 1), "os.link": (0, 1), "os.symlink": (1,),
    "shutil.copyfile": (1,), "shutil.copymode": (1,), "shutil.copystat": (1,),
    "shutil.rmtree": (0,), "shutil.move": (0, 1), "os.utime": (0,),
}


def _as_path(value) -> Path | None:
    if isinstance(value, bytes):
        value = os.fsdecode(value)
    if isinstance(value, (str, os.PathLike)):
        try:
            return Path(os.fspath(value)).resolve()
        except (OSError, ValueError):
            return None
    return None


def _install_audit_policy(grants: set[str], data_dir: Path) -> None:
    allow_process = "process.execute" in grants
    allow_network = "network.access" in grants
    allow_write = "filesystem.write" in grants
    scratch = data_dir.resolve()
    devnull = Path(os.devnull)

    def inside_scratch(path: Path | None) -> bool:
        return path is not None and (path == scratch or scratch in path.parents or path == devnull)

    def hook(event: str, args: tuple) -> None:
        if event in PROCESS_EVENTS and not allow_process:
            raise PermissionError("Extension lacks the process.execute capability.")
        if event in NETWORK_EVENTS and not allow_network:
            raise PermissionError("Extension lacks the network.access capability.")
        if event in ("ctypes.dlopen", "ctypes.call_function"):
            raise PermissionError("Native library access is blocked for extensions.")
        if event == "open" and len(args) >= 3:
            path = _as_path(args[0])
            if path is None:
                return
            if any(part.casefold() in SENSITIVE for part in path.parts):
                raise PermissionError("Credential folders are blocked for extensions.")
            flags = args[2] if isinstance(args[2], int) else 0
            mode = args[1] if isinstance(args[1], str) else ""
            writing = bool(flags & WRITE_FLAGS) or any(c in mode for c in "wax+")
            if writing and not allow_write and not inside_scratch(path):
                raise PermissionError("Extensions may only write inside their data folder.")
        elif event in PATH_MUTATORS and not allow_write:
            for index in PATH_MUTATORS[event]:
                if index < len(args) and not inside_scratch(_as_path(args[index])):
                    raise PermissionError("Extensions may only change files inside their data folder.")

    sys.addaudithook(hook)


def _apply_limits() -> None:
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_FSIZE, (16 * 2**20, 16 * 2**20))
        resource.setrlimit(resource.RLIMIT_AS, (2 * 2**30, 2 * 2**30))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        pass  # not available on this platform; the parent still enforces timeouts


def main() -> int:
    config = json.loads(sys.argv[1])
    # Reserve the real stdio for the protocol; extension prints go to stderr.
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    inbox = os.fdopen(os.dup(0), "r", encoding="utf-8")
    # The parent assigns OS-level process limits before releasing the worker.
    # No extension code is imported until this explicit bootstrap handshake succeeds.
    if inbox.readline() != "NOVA_WORKER_START\\n":
        return 2
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def send(message: dict) -> None:
        channel.write(json.dumps(message, ensure_ascii=False, default=str) + "\n")
        channel.flush()

    import importlib.util

    from nova.extensions import ExtensionAPI, ExtensionManifest

    directory = Path(config["directory"])
    data_dir = Path(config["data_dir"])
    grants = set(config["grants"])
    try:
        manifest = ExtensionManifest.read(directory)
        if manifest.digest != config["digest"]:
            raise PermissionError("Extension changed after trust was granted.")
        _apply_limits()
        _install_audit_policy(grants, data_dir)
        module_file, factory_name = manifest.entrypoint.split(":", 1)
        spec = importlib.util.spec_from_file_location("_nova_extension_" + manifest.name,
                                                      directory / module_file)
        if spec is None or spec.loader is None:
            raise ImportError("Could not load extension entrypoint.")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        factory = getattr(module, factory_name, None)
        if not callable(factory):
            raise TypeError("Extension factory is missing.")
        api = ExtensionAPI(manifest, grants, data_dir=data_dir)
        factory(api)
        handlers = {c.command_id: c for c in api.commands}
        send({"ok": True, "commands": [
            {"id": c.command_id, "description": c.description, "capability": c.capability.value}
            for c in api.commands]})
    except Exception as exc:  # report any load failure to the parent
        send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1

    for line in inbox:
        request = None
        try:
            request = json.loads(line)
            command = handlers.get(request["command"])
            if command is None or command.capability.value not in grants:
                raise PermissionError("Command is unknown or its capability is not granted.")
            result = command.handler(request.get("payload") or {})
            send({"id": request["id"], "ok": True, "result": result})
        except Exception as exc:  # isolate handler failures from the protocol loop
            send({"id": request.get("id") if isinstance(request, dict) else None,
                  "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

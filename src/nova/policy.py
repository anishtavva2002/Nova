"""Single home for Nova's grant-based policy classes.

``PolicyGate`` guards personal skills and memory access (Permission);
``PermissionPolicy`` guards planned actions (Capability) and confines
filesystem access to allowed roots. Both share the same GrantSet mechanics.
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Generic, TypeVar

from nova.architecture import Capability
from nova.models import Permission

T = TypeVar("T")

# Directory names that commonly hold credentials; never readable through Nova.
SENSITIVE_DIR_NAMES = frozenset({".ssh", ".gnupg", ".aws", ".kube", ".docker", ".azure"})


class GrantSet(Generic[T]):
    DEFAULT_GRANTED: frozenset = frozenset()

    def __init__(self, granted: Iterable[T] | None = None) -> None:
        self.granted: set[T] = set(self.DEFAULT_GRANTED if granted is None else granted)

    def allows(self, item: T) -> bool:
        return item in self.granted


class PolicyGate(GrantSet[Permission]):
    # Elevated memory scopes are deliberately NOT granted by default.
    DEFAULT_GRANTED = frozenset({
        Permission.NONE, Permission.MEMORY_READ, Permission.MEMORY_WRITE,
        Permission.MEMORY_DELETE, Permission.EXTERNAL_OPEN,
    })


def default_allowed_roots() -> tuple[Path, ...]:
    """Home, working directory, temp directory, plus ``NOVA_ALLOWED_ROOTS`` (os.pathsep-separated)."""
    candidates = [Path.home(), Path.cwd(), Path(tempfile.gettempdir())]
    extra = os.environ.get("NOVA_ALLOWED_ROOTS", "")
    candidates.extend(Path(item) for item in extra.split(os.pathsep) if item.strip())
    roots: list[Path] = []
    for item in candidates:
        try:
            resolved = item.expanduser().resolve()
        except OSError:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


class PermissionPolicy(GrantSet[Capability]):
    DEFAULT_GRANTED = frozenset({
        Capability.PERSONAL, Capability.SYSTEM_READ,
        Capability.FILESYSTEM_READ, Capability.PROJECT_INSPECT,
    })

    def __init__(self, granted: Iterable[Capability] | None = None,
                 allowed_roots: Iterable[str | Path] | None = None) -> None:
        super().__init__(granted)
        roots = default_allowed_roots() if allowed_roots is None else allowed_roots
        self.allowed_roots = tuple(Path(item).expanduser().resolve() for item in roots)

    def check_path(self, path: Path) -> Path:
        """Return the resolved path, or raise ValueError if it is outside the allowed roots."""
        resolved = Path(path).expanduser().resolve()
        if not any(resolved == root or root in resolved.parents for root in self.allowed_roots):
            raise ValueError(
                f"Path is outside Nova's allowed folders: {resolved}. "
                "Set NOVA_ALLOWED_ROOTS to permit additional folders."
            )
        if any(part.casefold() in SENSITIVE_DIR_NAMES for part in resolved.parts):
            raise ValueError(f"Access to credential folders is blocked: {resolved}")
        return resolved

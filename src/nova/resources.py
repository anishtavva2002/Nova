"""Lazy resource lifecycle management for optional Nova components."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from threading import BoundedSemaphore, RLock
from time import monotonic
from typing import Callable, Iterator, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class ResourceSnapshot:
    loaded: tuple[str, ...]
    active: tuple[str, ...]
    max_loaded: int
    max_concurrent: int


@dataclass
class _Entry:
    value: object
    users: int = 0
    last_used: float = 0.0


class ResourceManager:
    """Load expensive components only when leased, with bounded concurrency.

    Factories are called lazily. When capacity is reached, the least-recently-used
    idle component is closed before another is loaded. Active components are never
    evicted. A component may expose close() to release external resources.
    """

    def __init__(self, *, max_loaded: int = 1, max_concurrent: int = 1) -> None:
        if max_loaded < 1 or max_concurrent < 1:
            raise ValueError("Resource limits must be at least one.")
        self.max_loaded = max_loaded
        self.max_concurrent = max_concurrent
        self._factories: dict[str, Callable[[], object]] = {}
        self._loaded: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = RLock()
        self._slots = BoundedSemaphore(max_concurrent)

    def register(self, name: str, factory: Callable[[], T]) -> None:
        key = name.strip()
        if not key:
            raise ValueError("Resource name must not be empty.")
        with self._lock:
            if key in self._factories:
                raise ValueError(f"Resource '{key}' is already registered.")
            self._factories[key] = factory

    def _close(self, value: object) -> None:
        close = getattr(value, "close", None)
        if callable(close):
            close()

    def _evict_one(self) -> bool:
        candidates = [(name, entry) for name, entry in self._loaded.items()
                      if entry.users == 0]
        if not candidates:
            return False
        name, entry = min(candidates, key=lambda item: item[1].last_used)
        self._close(entry.value)
        del self._loaded[name]
        return True

    def _load(self, name: str) -> _Entry:
        if name not in self._factories:
            raise KeyError(f"Unknown resource: {name}")
        entry = self._loaded.get(name)
        if entry is not None:
            return entry
        while len(self._loaded) >= self.max_loaded:
            if not self._evict_one():
                raise RuntimeError("All resource slots are currently in use.")
        value = self._factories[name]()
        entry = _Entry(value=value, last_used=monotonic())
        self._loaded[name] = entry
        return entry

    @contextmanager
    def lease(self, name: str) -> Iterator[object]:
        self._slots.acquire()
        entry: _Entry | None = None
        try:
            with self._lock:
                entry = self._load(name)
                entry.users += 1
                entry.last_used = monotonic()
                self._loaded.move_to_end(name)
            yield entry.value
        finally:
            if entry is not None:
                with self._lock:
                    entry.users -= 1
                    entry.last_used = monotonic()
            self._slots.release()

    def unload(self, name: str) -> bool:
        with self._lock:
            entry = self._loaded.get(name)
            if entry is None:
                return False
            if entry.users:
                raise RuntimeError(f"Resource '{name}' is currently in use.")
            self._close(entry.value)
            del self._loaded[name]
            return True

    def unload_all(self) -> None:
        with self._lock:
            active = [name for name, entry in self._loaded.items() if entry.users]
            if active:
                raise RuntimeError("Cannot unload active resources: " + ", ".join(active))
            for entry in self._loaded.values():
                self._close(entry.value)
            self._loaded.clear()

    def snapshot(self) -> ResourceSnapshot:
        with self._lock:
            loaded = tuple(self._loaded)
            active = tuple(name for name, entry in self._loaded.items() if entry.users)
            return ResourceSnapshot(loaded, active, self.max_loaded, self.max_concurrent)

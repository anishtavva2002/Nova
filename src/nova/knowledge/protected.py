"""Policy-enforced facade for Nova's unified memory store.

Keep the raw repository behind this service. Memory is context only and never
provides authority to perform actions.
"""
from pathlib import Path
from typing import Any

from nova.knowledge.repository import KnowledgeGraph
from nova.knowledge.retrieval import MemoryRetriever
from nova.models import Permission
from nova.policy import PolicyGate


class ProtectedMemoryService:
    """Capability-checked API for every NMG read and write operation."""

    def __init__(self, graph: KnowledgeGraph, policy: PolicyGate) -> None:
        self.__graph = graph
        self.__retriever = MemoryRetriever(graph)
        self.__policy = policy

    @property
    def path(self) -> Path:
        return self.__graph.path

    def _require(self, permission: Permission) -> None:
        if not self.__policy.allows(permission):
            raise PermissionError(f"Nova policy denied {permission.value}.")

    def _check_read_options(self, *, include_sensitive: bool, include_untrusted: bool) -> None:
        self._require(Permission.MEMORY_READ)
        if include_sensitive:
            self._require(Permission.MEMORY_SENSITIVE_READ)
        if include_untrusted:
            self._require(Permission.MEMORY_UNTRUSTED_READ)

    def add_source(self, source_type: str, *, source_reference: str | None = None,
                   trust_level: str = "user") -> str:
        self._require(Permission.MEMORY_WRITE)
        return self.__graph.add_source(
            source_type, source_reference=source_reference, trust_level=trust_level
        )

    def upsert_node(self, node_type: str, name: str, *, sensitivity: str = "internal",
                    metadata: dict | None = None) -> str:
        self._require(Permission.MEMORY_WRITE)
        return self.__graph.upsert_node(
            node_type, name, sensitivity=sensitivity, metadata=metadata
        )

    def add_fact(self, subject_id: str, predicate: str, value: str, *, source_id: str,
                 confidence: float = 1.0, sensitivity: str | None = None,
                 valid_from: str | None = None, valid_until: str | None = None,
                 supersedes_fact_id: str | None = None) -> str:
        self._require(Permission.MEMORY_WRITE)
        return self.__graph.add_fact(
            subject_id, predicate, value, source_id=source_id, confidence=confidence,
            sensitivity=sensitivity, valid_from=valid_from, valid_until=valid_until,
            supersedes_fact_id=supersedes_fact_id,
        )

    def add_relationship(self, source_node_id: str, target_node_id: str,
                         relation_type: str, *, source_id: str,
                         confidence: float = 1.0) -> str:
        self._require(Permission.MEMORY_WRITE)
        return self.__graph.add_relationship(
            source_node_id, target_node_id, relation_type,
            source_id=source_id, confidence=confidence,
        )

    def validate_legacy_record(self, **kwargs) -> None:
        """Validate a proposed migration record without writing to memory."""
        self.__graph.validate_legacy_record(**kwargs)

    def import_legacy_record(self, **kwargs):
        """Write one legacy record atomically after checking memory-write policy."""
        self._require(Permission.MEMORY_WRITE)
        return self.__graph.import_legacy_record(**kwargs)

    def get_node(self, node_id: str, *, include_sensitive: bool = False):
        self._check_read_options(include_sensitive=include_sensitive, include_untrusted=False)
        node = self.__graph.get_node(node_id)
        if node is not None and node.sensitivity in {"private", "restricted"} and not include_sensitive:
            return None
        return node

    def search_facts(self, query: str, *, limit: int = 20,
                     include_sensitive: bool = False,
                     include_untrusted: bool = False):
        self._check_read_options(
            include_sensitive=include_sensitive, include_untrusted=include_untrusted
        )
        return self.__graph.search_facts(
            query, limit=limit, include_sensitive=include_sensitive,
            include_untrusted=include_untrusted,
        )

    def related(self, node_id: str, *, depth: int = 1, limit: int = 20,
                include_sensitive: bool = False, include_untrusted: bool = False):
        self._check_read_options(
            include_sensitive=include_sensitive, include_untrusted=include_untrusted
        )
        return self.__graph.related(
            node_id, depth=depth, limit=limit, include_sensitive=include_sensitive,
            include_untrusted=include_untrusted,
        )

    def retrieve(self, query: str, *, max_items: int = 20,
                 include_sensitive: bool = False,
                 include_untrusted: bool = False) -> dict[str, Any]:
        self._check_read_options(
            include_sensitive=include_sensitive, include_untrusted=include_untrusted
        )
        return self.__retriever.retrieve(
            query, max_items=max_items, include_sensitive=include_sensitive,
            include_untrusted=include_untrusted,
        )

    def forget_fact(self, fact_id: str, *, reason: str = "user-requested deletion") -> bool:
        self._require(Permission.MEMORY_DELETE)
        return self.__graph.forget_fact(fact_id, reason=reason)

    def audit_history(self, *, limit: int = 50) -> list[dict]:
        self._require(Permission.MEMORY_READ)
        return self.__graph.audit_history(limit=limit)

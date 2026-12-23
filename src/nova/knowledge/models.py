"""Typed records returned by the unified memory graph."""
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MemoryNode:
    id: str
    node_type: str
    name: str
    sensitivity: str
    metadata: dict[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MemoryFact:
    id: str
    subject_id: str
    subject_name: str
    predicate: str
    value: str
    source_id: str
    source_type: str
    trust_level: str
    confidence: float
    sensitivity: str
    valid_from: str
    valid_until: str | None
    supersedes_fact_id: str | None
    created_at: str


@dataclass(frozen=True)
class MemoryRelationship:
    id: str
    source_node_id: str
    target_node_id: str
    relation_type: str
    source_id: str
    confidence: float
    created_at: str

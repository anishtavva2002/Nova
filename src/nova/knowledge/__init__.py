"""Nova's local-first unified memory graph.

SQLite is authoritative. This package stores context; it never grants capabilities
or authorizes filesystem, network, process, or extension actions.
"""
from nova.knowledge.protected import ProtectedMemoryService
from nova.knowledge.repository import KnowledgeGraph
from nova.knowledge.retrieval import MemoryRetriever

__all__ = ["KnowledgeGraph", "MemoryRetriever", "ProtectedMemoryService"]
